"""Motore di codifica di VideoOptimizer (usato da convert.py).

Contiene: lancio di ffmpeg con avanzamento, VMAF, ricerca della qualita',
codifica completa in MKV, file di stato per l'interfaccia grafica.
"""
import datetime
import json
import os
import re
import subprocess
import time
from pathlib import Path

import settings
from analyze import AUDIO_BROWSER, TITOLO_BROWSER, _commento, _lang, audio_pronto, lingue_mute, traccia_predefinita
from percorsi import esteso, messaggio, temporaneo

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / "stato"
STATE_DIR.mkdir(exist_ok=True)

CFG = settings.load_config()
FFPROBE = settings.ffprobe_path(CFG)
FFMPEG = settings.ffmpeg_path(CFG)

NVENC_PRESET = CFG.get("nvenc_preset", "p5")
# codec che la RTX decodifica in hardware (NVDEC) a 8/10 bit 4:2:0; gli altri restano sulla CPU
# mpeg4 (DivX/Xvid) resta alla CPU: NVDEC rovina i file con GMC o con certi B-frame (scena a 50 invece di 99)
NVDEC_CODECS = {"h264", "hevc", "vp9", "av1", "mpeg2video", "mpeg1video", "vc1", "wmv3", "vp8"}

CLIP_SEC = 30
CLIP_POS = (0.2, 0.5, 0.8)
VMAF_MIN_CLIP_GAP = 2.0    # nessuno spezzone piu' di 2 punti sotto il target
SCENA_SEC = 2              # una scena rovinata: due secondi consecutivi
THREADS = os.cpu_count() or 16
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ENCODERS = {
    # intervalli centrati sui valori emersi nei primi test (NVENC 27-30, QSV 19-24, x265 20-24)
    "nvenc": {"range": (18, 36), "label": "NVENC (NVIDIA)"},
    "qsv":   {"range": (12, 30), "label": "Quick Sync (Intel)"},
    "x265":  {"range": (12, 30), "label": "x265 medium (CPU)"},
}
AUDIO_COPY = {"aac", "ac3", "eac3", "mp3", "mp2", "dts", "vorbis"}
VIDEO_EXT = {e.lower() for e in CFG["video_extensions"]}


class Aborted(Exception):
    """Lavoro interrotto dall'utente."""


# ------------------------------------------------------------ stato / stop
class Status:
    """File JSON letto dall'interfaccia grafica. Scritto in modo atomico."""

    def __init__(self, name):
        self.path = STATE_DIR / f"{name}_status.json"
        self.stop_flag = STATE_DIR / f"{name}.stop"
        self.data = {}
        self._last = 0.0

    def set(self, force=False, **kw):
        self.data.update(kw)
        self.data["pid"] = os.getpid()
        self.data["updated"] = time.time()
        now = time.time()
        if force or now - self._last > 0.5:
            # Su Windows la sostituzione fallisce ("Accesso negato") se in quell'istante
            # l'interfaccia sta leggendo il file: si riprova qualche volta e, al limite,
            # si salta l'aggiornamento. Lo stato non deve mai far fallire una codifica.
            tmp = self.path.with_suffix(".tmp")
            for attempt in range(10):
                try:
                    tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
                    os.replace(tmp, self.path)
                    self._last = now
                    return
                except OSError:
                    time.sleep(0.05 * (attempt + 1))
            if force:  # ultimo tentativo per gli aggiornamenti importanti: scrittura diretta
                try:
                    self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
                except OSError:
                    pass

    def stop_requested(self):
        return self.stop_flag.exists()


# ------------------------------------------------------------------ ffmpeg
def run(cmd, cwd=None, log=None, abort=None):
    """Esegue un comando; ritorna (exit code, secondi, coda di stderr)."""
    t0 = time.time()
    with open(os.devnull, "w") as devnull:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NOWIN)
        err = b""
        while True:
            try:
                _, e = p.communicate(timeout=1)
                err = e or b""
                break
            except subprocess.TimeoutExpired:
                if abort and abort():
                    p.kill()
                    p.communicate()
                    raise Aborted()
    dt = time.time() - t0
    text = err.decode("utf-8", "replace")
    if log:
        with open(log, "a", encoding="utf-8", errors="backslashreplace") as f:
            f.write("\n$ " + " ".join(map(str, cmd)) + f"\n# exit {p.returncode} in {dt:.1f}s\n" + text[-4000:])
    return p.returncode, dt, text


def run_progress(cmd, duration, on_progress=None, log=None, abort=None):
    """Come run() ma legge l'avanzamento di ffmpeg (-progress) e chiama on_progress(frazione, fps)."""
    cmd = list(cmd)
    cmd[1:1] = ["-progress", "pipe:1", "-nostats"]
    t0 = time.time()
    errfile = open(log, "a", encoding="utf-8", errors="backslashreplace") if log else subprocess.DEVNULL
    if log:
        errfile.write("\n$ " + " ".join(map(str, cmd)) + "\n")
        errfile.flush()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errfile, creationflags=NOWIN, text=True,
                         encoding="utf-8", errors="replace")
    fps = 0.0
    try:
        for line in p.stdout:
            k, _, v = line.strip().partition("=")
            if k == "fps":
                try:
                    fps = float(v)
                except ValueError:
                    pass
            elif k == "out_time_us" and duration:
                try:
                    frac = min(1.0, int(v) / 1e6 / duration)
                except ValueError:
                    continue
                if on_progress:
                    on_progress(frac, fps)
            if abort and abort():
                p.kill()
                p.wait()
                raise Aborted()
        p.wait()
    finally:
        if log:
            errfile.write(f"# exit {p.returncode} in {time.time() - t0:.1f}s\n")
            errfile.close()
    return p.returncode, time.time() - t0


def probe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                       capture_output=True, creationflags=NOWIN)
    if r.returncode != 0:
        righe = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(messaggio(righe[-1]) if righe else "ffprobe fallito")
    return json.loads(r.stdout.decode("utf-8", "replace"))


def main_video(info):
    vids = [s for s in info["streams"] if s["codec_type"] == "video"
            and not (s.get("disposition") or {}).get("attached_pic")
            and s.get("codec_name") not in ("png", "bmp", "gif", "mjpeg")]
    if not vids:
        raise RuntimeError("nessuna traccia video")
    return vids[0]


def parse_fps(v):
    try:
        a, b = (v.get("avg_frame_rate") or "0/0").split("/")
        f = float(a) / float(b)
        return f if 1 < f < 300 else 25.0
    except (ValueError, ZeroDivisionError):
        return 25.0


def deint_filter(v):
    fo = (v.get("field_order") or "").lower()
    return "bwdif=mode=0," if fo in ("tt", "bb", "tb", "bt") else ""


# ------------------------------------------------------------------- VMAF
def scene(frames, fps, passo=5):
    """Media di ogni finestra di due secondi, spostata di un punteggio alla volta: [(inizio in secondi, media)]."""
    if not frames:
        return []
    w = min(len(frames), max(1, round(SCENA_SEC * fps / passo)))
    somma, out = sum(frames[:w]), []
    for i in range(len(frames) - w + 1):
        if i:
            somma += frames[i + w - 1] - frames[i - 1]
        out.append((i * passo / fps, round(somma / w, 2)))
    return out


def vmaf(distorted, reference, cwd, logname, pre_ref="", subsample=1, ref_stream=None, abort=None, threads=THREADS,
         conta=False, per_tempo=None):
    """Ritorna dict con mean, min, p1 (1o percentile) del VMAF e frames, i punteggi in ordine.

    conta: aggiunge "contati", i fotogrammi decodificati di file nuovo e originale.
    per_tempo: fotogrammi al secondo; si abbinano per tempo invece che per numero.
    """
    ref_sel = f"1:{ref_stream}" if ref_stream is not None else "1:v:0"
    # I fotogrammi vengono abbinati per numero d'ordine, non per timestamp: l'MKV arrotonda i
    # tempi al millisecondo e un abbinamento per timestamp a volte confronta il fotogramma sbagliato.
    renum = f"setpts=PTS-STARTPTS,fps={per_tempo:.6f}" if per_tempo else "settb=AVTB,setpts=N/25/TB"
    graph = (f"[0:v:0]{renum},format=yuv420p10le[d];"
             f"[{ref_sel}]{pre_ref}{renum},format=yuv420p10le[r];"
             f"[d][r]libvmaf=n_threads={threads}:n_subsample={subsample}:log_fmt=json:log_path={logname}")
    code, dt, err = run([FFMPEG, "-hide_banner", "-loglevel", "verbose" if conta else "error", "-i", str(distorted),
                         "-fflags", "+genpts", "-i", str(reference), "-lavfi", graph, "-f", "null", "-"],
                        cwd=cwd, abort=abort)
    p = Path(cwd) / logname
    if code != 0 or not p.exists():
        p.unlink(missing_ok=True)
        return {"error": err[-500:]}
    data = json.loads(p.read_text(encoding="utf-8"))
    punteggi = [f["metrics"]["vmaf"] for f in data.get("frames", [])]
    frames = sorted(punteggi)
    pooled = data["pooled_metrics"]["vmaf"]
    p.unlink()
    return {"mean": round(pooled["mean"], 2), "min": round(pooled["min"], 2),
            "p1": round(frames[max(0, int(len(frames) * 0.01) - 1)], 2) if frames else None, "secs": round(dt, 1),
            "frames": punteggi, **({"contati": _contati(err)} if conta else {})}


def _contati(err):
    """Fotogrammi decodificati dei due ingressi, dal resoconto finale di ffmpeg."""
    n = {int(a): int(b) for a, b in re.findall(r"Input stream #(\d+):\d+ \(video\):.*?(\d+) frames decoded", err)}
    return n.get(0, 0), n.get(1, 0)


# ---------------------------------------------------------------- encoder
def video_args(enc, q, anime=False):
    if enc == "nvenc":
        # p5: misurato 2-2,5x piu' veloce di p7 con bitrate e VMAF entro l'1% (dicembre 2026)
        return ["-c:v", "hevc_nvenc", "-preset", NVENC_PRESET, "-tune", "hq", "-rc", "vbr", "-cq", str(q), "-b:v", "0",
                "-multipass", "fullres", "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32",
                "-bf", "4", "-b_ref_mode", "middle", "-profile:v", "main10", "-pix_fmt", "p010le"]
    if enc == "qsv":
        return ["-c:v", "hevc_qsv", "-preset", "veryslow", "-global_quality", str(q),
                "-profile:v", "main10", "-pix_fmt", "p010le"]
    if enc == "x265":
        a = ["-c:v", "libx265", "-preset", "medium"]
        if anime:
            a += ["-tune", "animation"]
        return a + ["-crf", str(q), "-pix_fmt", "yuv420p10le", "-profile:v", "main10", "-x265-params", "log-level=error"]
    raise ValueError(enc)


def make_clips(src, vidx, dur, deint, clipdir, log, abort=None, inizi=None, durata=CLIP_SEC):
    """Spezzoni senza perdita: tre a posizioni fisse, oppure quelli che cominciano a "inizi" (secondi)."""
    clipdir.mkdir(parents=True, exist_ok=True)
    refs = []
    n = len(CLIP_POS) if dur > CLIP_SEC * 4 else 1
    positions = CLIP_POS if n == 3 else (0.5,)
    if inizi is None:
        inizi = [max(0.0, dur * pos - durata / 2) for pos in positions]
    for i, start in enumerate(inizi):
        ref = clipdir / f"ref{i}.mkv"
        if not ref.exists():
            code, _, err = run([FFMPEG, "-hide_banner", "-y", "-fflags", "+genpts", "-ss", f"{start:.2f}", "-i", str(src),
                                "-t", str(durata), "-map", f"0:{vidx}", "-vf", (deint or "") + "null",
                                "-c:v", "ffv1", "-level", "3", "-an", "-sn", "-dn", str(ref)], log=log, abort=abort)
            if code != 0:
                raise RuntimeError(f"estrazione spezzone fallita: {err[-300:]}")
        refs.append(ref)
    return refs


def try_quality(enc, q, refs, anime, clipdir, log, src_fps=25.0, abort=None):
    sizes, scores, secs = 0, [], 0.0
    for i, ref in enumerate(refs):
        out = clipdir / f"{enc}_{q}_{i}.mkv"
        code, dt, err = run([FFMPEG, "-hide_banner", "-y", "-i", str(ref), *video_args(enc, q, anime), "-an", str(out)],
                            log=log, abort=abort)
        if code != 0:
            return {"error": err[-300:]}
        secs += dt
        sizes += out.stat().st_size
        v = vmaf(out, ref, clipdir, f"vmaf_{enc}_{q}_{i}.json", abort=abort)
        out.unlink(missing_ok=True)
        if "error" in v:
            return {"error": v["error"]}
        scores.append(v)
    mean = sum(s["mean"] for s in scores) / len(scores)
    nframes = CLIP_SEC * len(refs) * src_fps
    return {"q": q, "scena": min(m for s in scores for _, m in scene(s["frames"], src_fps, 1) or [(0, 0.0)]), "bytes": sizes, "kbps": round(sizes * 8 / (CLIP_SEC * len(refs)) / 1000),
            "vmaf_mean": round(mean, 2), "vmaf_clip_min": min(s["mean"] for s in scores),
            "vmaf_p1": min((s["p1"] for s in scores if s["p1"] is not None), default=None),
            "enc_secs": round(secs, 1), "fps": round(nframes / secs, 1) if secs else None}


def search(enc, refs, anime, clipdir, log, cache, target=95.0, src_fps=25.0, abort=None, on_try=None,
           intervallo=None, scena_min=None):
    """Ricerca binaria del q piu' alto (piu' compresso) che resta sopra il target VMAF.

    Con scena_min conta solo la scena peggiore degli spezzoni; intervallo sostituisce quello dell'encoder.
    """
    lo, hi = intervallo or ENCODERS[enc]["range"]

    def ok(q):
        key = str(q)
        if on_try:
            on_try(q)
        if key not in cache:
            cache[key] = try_quality(enc, q, refs, anime, clipdir, log, src_fps, abort)
        r = cache[key]
        if "error" in r:
            raise RuntimeError(r["error"])
        if scena_min is not None:
            return r["scena"] >= scena_min
        return r["vmaf_mean"] >= target and r["vmaf_clip_min"] >= target - VMAF_MIN_CLIP_GAP

    floor = lo
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if ok(mid):
            lo = mid
        else:
            hi = mid - 1
    if lo == floor and not ok(floor):  # nemmeno la qualita' massima dell'intervallo basta
        return floor, False
    return lo, True


def _base_input(src, hw=False):
    args = [FFMPEG, "-hide_banner", "-y"]
    if Path(src).suffix.lower() in (".avi", ".mpg", ".mpeg", ".vob", ".ts", ".m2ts"):
        args += ["-fflags", "+genpts"]
    if hw:
        args += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
    return args + ["-i", str(src)]


SKIP_DIRS = {d.lower() for d in CFG.get("skip_dirs", [])}


def list_files(root, recursive=True, extra_ext=()):
    """Video (ed eventuali file accessori) sotto root, saltando cestini, miniature e file temporanei."""
    root = Path(root)
    videos, extras = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if recursive and d.lower() not in SKIP_DIRS)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            ext = p.suffix.lower()
            if name.endswith((".part.mkv", ".vo-tmp.mkv")):
                continue
            if ext in VIDEO_EXT:
                videos.append(p)
            elif ext in extra_ext:
                extras.append(p)
    return videos, extras


def data_originale(src, info):
    """Data di creazione del video, in UTC: quella scritta nel file; se manca o non e' credibile (1970, 2036...),
    la piu' vecchia tra creazione e modifica del file su disco (una copia rinnova la prima, non la seconda)."""
    def credibile(d):
        return 1990 <= d.year and d.timestamp() <= time.time() + 86400

    tags = {k.lower(): v for k, v in (info["format"].get("tags") or {}).items()}
    date = []
    try:
        d = datetime.datetime.fromisoformat(str(tags.get("creation_time", "")).strip().replace(" ", "T", 1))
        date = [d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)]
    except ValueError:
        pass
    if not date or not credibile(date[0]):
        try:
            st = esteso(src).stat()
        except OSError:
            return None
        date = sorted(d for s in (st.st_mtime, getattr(st, "st_birthtime", st.st_mtime))
                      if credibile(d := datetime.datetime.fromtimestamp(max(s, 0), datetime.timezone.utc)))
    return date[0].astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ") if date else None


def data_tag(src, info):
    return ["-metadata", f"creation_time={d}"] if (d := data_originale(src, info)) else []


def opt_tag(how):
    """Etichetta nel MKV: alla rilettura il file risulta gia' ottimizzato e non viene rielaborato."""
    return ["-metadata", f"VIDEOOPTIMIZER={how} {time.strftime('%Y-%m-%d')}"]


def gpu_decodable(v):
    """Vero se il video si puo' decodificare e filtrare tutto sulla GPU NVIDIA."""
    if v.get("codec_name") not in NVDEC_CODECS:
        return False
    pf = v.get("pix_fmt") or ""
    if pf not in ("yuv420p", "yuvj420p", "yuv420p10le", "nv12", "p010le"):
        return False
    if v.get("codec_name") == "h264" and "10" in pf:  # H.264 10 bit: NVDEC non lo supporta
        return False
    return True


def _aggiunte(auds):
    """Tracce da affiancare con un AAC per il browser: quella predefinita, se non si sente, e una per ogni altra lingua muta."""
    def utile(a):  # uno stereo che non si puo' copiare (WMA, FLAC) diventa AAC comunque: una seconda traccia sarebbe un doppione
        return a.get("codec_name") not in AUDIO_BROWSER and (a.get("codec_name") in AUDIO_COPY or int(a.get("channels") or 2) > 2)
    ref = traccia_predefinita(auds)
    out = [] if audio_pronto(auds) else [ref]
    for lingua in lingue_mute(auds):
        if not (out and _lang(out[0]) == lingua):
            sue = [a for a in auds if _lang(a) == lingua and not _commento(a)]
            out.append(ref if ref in sue else sue[0])
    return [a for a in out if utile(a)]


def _audio_sub_args(streams, audio="doppio"):
    """Ritorna (tracce audio da mappare, argomenti, note).

    audio: "aac" = tutto cio' che un browser non legge diventa AAC
    stereo; "doppio" = una traccia AAC per ogni lingua, davanti, per il browser (suona la prima che conosce), e dietro gli originali.
    Nel doppio la predefinita resta l'originale: chi la rispetta, come una TV, continua a usare il multicanale.
    """
    auds = [s for s in streams if s["codec_type"] == "audio"]
    ref = traccia_predefinita(auds)
    order = [(a, audio == "aac", False) for a in auds]  # (traccia, per il browser, aggiunta)
    if not audio_pronto(auds):
        order.sort(key=lambda x: x[0] is not ref)  # la predefinita davanti alle altre
    nuove = _aggiunte(auds) if audio == "doppio" else []
    if nuove and nuove[0] is ref:
        order = [(a, True, True) for a in nuove] + [(a, False, False) for a in auds]
    elif nuove:  # la predefinita si sente gia': le altre lingue vanno dopo, o il browser suonerebbe quelle
        k = next((i for i, (a, *_) in enumerate(order) if a.get("codec_name") in AUDIO_BROWSER), 0) + 1
        order[k:k] = [(a, True, True) for a in nuove]
    maps, args, notes = [], [], []
    for i, (a, for_browser, aggiunta) in enumerate(order):
        maps += ["-map", f"0:{a['index']}"]
        c = a.get("codec_name", "")
        ch = int(a.get("channels") or 2)
        if aggiunta:
            args += [f"-metadata:s:a:{i}", f"title={TITOLO_BROWSER}", f"-disposition:a:{i}", "0"]
        elif nuove and a is ref:
            args += [f"-disposition:a:{i}", "default"]
        if c in (AUDIO_BROWSER if for_browser else AUDIO_COPY):
            args += [f"-c:a:{i}", "copy"]
            notes.append(f"{c} copiato")
            continue
        for k in ("BPS", "BPS-eng"):  # il bitrate scritto nei metadati e' quello della traccia di partenza
            args += [f"-metadata:s:a:{i}", f"{k}="]
        if for_browser:
            args += [f"-c:a:{i}", "aac", f"-ac:a:{i}", str(min(ch, 2)), f"-b:a:{i}", "192k"]
            notes.append(f"{c} -> AAC 192k" + (" stereo" if ch > 2 else "") + (" aggiunto" if aggiunta else ""))
        elif ch > 2:
            args += [f"-c:a:{i}", "eac3", f"-b:a:{i}", "640k"]
            notes.append(f"{c} -> E-AC-3 640k")
        else:
            args += [f"-c:a:{i}", "aac", f"-b:a:{i}", "256k"]
            notes.append(f"{c} -> AAC 256k")
    for i, s in enumerate(s for s in streams if s["codec_type"] == "subtitle"):
        args += [f"-c:s:{i}", "srt" if s.get("codec_name") == "mov_text" else "copy"]
        if s.get("lingua_indicata"):
            args += [f"-metadata:s:s:{i}", f"language={s['tags']['language']}"]
    return maps, args, notes


def _maps(vidx, audio_maps):
    return ["-map", f"0:{vidx}", *audio_maps, "-map", "0:s?", "-map", "0:t?",
            "-map_metadata", "0", "-map_chapters", "0"]


def full_encode(src, dst, info, q, deint, log, on_progress=None, abort=None, enc="nvenc", anime=False,
                audio="doppio"):
    """Codifica completa in MKV (NVENC, Quick Sync o x265). Scrive su un file .part e lo rinomina solo a fine lavoro.

    Con NVENC, se il formato lo permette, decodifica e conversione restano sulla GPU (NVDEC + filtri CUDA):
    a parita' di risultato la CPU resta libera (misurato: 4 codifiche insieme dal 90-99% al 15-25% di CPU).
    Se la via GPU fallisce si ripete il file con la decodifica sulla CPU.
    """
    v = main_video(info)
    dur = float(info["format"].get("duration") or 0)
    a_maps, a_args, notes = _audio_sub_args(info["streams"], audio)
    part = temporaneo(dst, ".part.mkv")
    color = []
    for k, flag in (("color_primaries", "-color_primaries"), ("color_transfer", "-color_trc"), ("color_space", "-colorspace")):
        val = v.get(k)
        if val and val not in ("unknown", "reserved"):
            color += [flag, val]

    def build(hw):
        args = _base_input(src, hw) + _maps(v["index"], a_maps)
        vargs = video_args(enc, q, anime)
        if hw:
            i = vargs.index("-pix_fmt")
            del vargs[i:i + 2]  # la conversione a 10 bit la fa scale_cuda
            args += ["-vf", ("bwdif_cuda=mode=0," if deint else "") + "scale_cuda=format=p010le"]
        elif deint:
            args += ["-vf", deint.rstrip(",")]
        return args + vargs + color + a_args + opt_tag(f"{enc} q{q}") + data_tag(src, info) + \
            ["-c:t", "copy", "-max_muxing_queue_size", "4096", "-f", "matroska", str(part)]

    attempts = [True, False] if enc == "nvenc" and gpu_decodable(v) else [False]
    for hw in attempts:
        code, dt = run_progress(build(hw), dur, on_progress, log, abort)
        if code == 0:
            os.replace(part, dst)
            notes.append("decodifica GPU" if hw else "decodifica CPU")
            return dt, notes
        part.unlink(missing_ok=True)
        if abort and abort():
            break
    raise RuntimeError(f"codifica fallita (exit {code}), vedi {log}")


def remux(src, dst, info, log, on_progress=None, abort=None, audio="doppio"):
    """Copia le tracce in un MKV senza ricodificare il video (audio incompatibile convertito)."""
    v = main_video(info)
    dur = float(info["format"].get("duration") or 0)
    a_maps, a_args, notes = _audio_sub_args(info["streams"], audio)
    part = temporaneo(dst, ".part.mkv")
    args = _base_input(src) + _maps(v["index"], a_maps) + ["-c:v", "copy"] + a_args + opt_tag("remux") + data_tag(src, info) + \
        ["-c:t", "copy", "-max_muxing_queue_size", "4096", "-f", "matroska", str(part)]
    code, dt = run_progress(args, dur, on_progress, log, abort)
    if code != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"remux fallito (exit {code}), vedi {log}")
    os.replace(part, dst)
    return dt, notes


def verify_output(dst, src_info):
    """Controlla che l'output sia leggibile e abbia la stessa durata dell'originale."""
    out = probe(dst)
    d_in = float(src_info["format"].get("duration") or 0)
    d_out = float(out["format"].get("duration") or 0)
    if d_in and abs(d_in - d_out) > max(2.0, d_in * 0.01):
        raise RuntimeError(f"durata diversa: originale {d_in:.0f}s, nuovo {d_out:.0f}s")
    return out
