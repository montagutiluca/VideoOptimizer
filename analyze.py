"""Analisi dei dati di ffprobe: compatibilita' con la TV, stima del risparmio,
azione consigliata. Le regole sono qui, separate dalla scansione, cosi' si
possono cambiare e rigenerare il report senza rileggere i file dal NAS.
"""
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "inventory.db"

# ---------------------------------------------------------------- TV ------
# Profilo predefinito: TV Samsung del 2016 (gruppo 16TV_PREMIUM), riproduzione diretta.
# Fonte: Samsung Developers, "2016 TV Video Specifications".
TV_NAME = "TV Samsung 2016 (profilo predefinito)"
LEGACY_VIDEO = {"mpeg4", "msmpeg4v1", "msmpeg4v2", "msmpeg4v3", "mpeg2video", "mpeg1video",
                "vc1", "wmv1", "wmv2", "wmv3", "h263", "flv1", "vp6", "vp6f", "rv30", "rv40", "rv10", "rv20", "mjpeg"}
AUDIO_OK = {"aac", "ac3", "eac3", "mp3", "mp2", "mp1", "vorbis", "wmav1", "wmav2", "wmapro",
            "adpcm_ima_wav", "adpcm_ms", "pcm_s16le", "pcm_s24le", "pcm_s16be", "pcm_u8", "pcm_bluray", "pcm_dvd", "dts"}
AUDIO_NO = {"truehd", "mlp"}
# Audio che anche i browser riproducono: AC-3, E-AC-3 e DTS nel browser restano muti.
AUDIO_BROWSER = {"aac", "mp3"}
# Ogni file deve andare bene sia per la TV sia per il browser, senza transcodifica: prima si controlla questo, poi il peso.
REGOLE = 3   # cambia quando cambiano le regole: analisi e conversioni fatte con quelle vecchie non valgono piu'
VIDEO_BROWSER = {"h264", "hevc", "vp8", "vp9", "av1"}
EXT_BROWSER = {"mkv", "mp4", "m4v", "mov", "webm"}
TITOLO_BROWSER = "Stereo (browser)"   # traccia AAC aggiunta davanti all'originale
ANIME_DIRS = ("cartoni", "anime", "cartoon", "manga")
FILM_DIRS = {"film", "telefilm", "serie tv"}
SUB_OK = {"subrip", "srt", "text", "mov_text", "microdvd", "webvtt"}
SUB_IMAGE = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}
SUB_STYLED = {"ass", "ssa"}

# ---------------------------------------------------- stima risparmio ------
# Modello calibrato sui test (30 file, NVENC HEVC 10 bit, VMAF >= 95, dicembre 2026).
# Il bitrate necessario dipende soprattutto da tipo di contenuto e risoluzione, poco
# dal bitrate di partenza. Si esprime in bit per pixel per fotogramma (bpp):
#   kbps stimati = bpp x larghezza x altezza x fps / 1000
# Valori = mediane misurate per categoria.
TARGET_BPP = {
    "animation": {2160: 0.020, 1440: 0.024, 1080: 0.027, 720: 0.027, 576: 0.054, 0: 0.054},
    "live":      {2160: 0.024, 1440: 0.032, 1080: 0.038, 720: 0.045, 576: 0.080, 0: 0.080},
}
# Rapporto minimo nuovo/vecchio bitrate ottenibile in funzione del codec di origine
# (misurato sui file a basso bitrate, dove il limite si raggiunge). HEVC -> HEVC con
# NVENC non fa risparmiare: in un test su un film 1080p HDR 8,9 -> 8,7 Mbps.
CODEC_RATIO = {"mpeg2video": 0.25, "mpeg1video": 0.25, "mpeg4": 0.60, "msmpeg4v3": 0.60, "msmpeg4v2": 0.60,
               "wmv3": 0.60, "vc1": 0.60, "wmv2": 0.55, "h263": 0.55, "flv1": 0.55, "rv40": 0.65,
               "h264": 0.78, "vp8": 0.70, "vp9": 0.60, "hevc": 1.0, "av1": 1.0}
# Stima di bitrate per tracce audio senza metadati (kbps).
AUDIO_DEFAULT_KBPS = {"truehd": 3500, "mlp": 3500, "flac": 900, "alac": 900, "dts": 1509, "eac3": 640,
                      "ac3": 448, "aac": 160, "opus": 128, "vorbis": 160, "mp3": 192, "mp2": 224}

OPT_TAG = "VIDEOOPTIMIZER"  # etichetta scritta nei file prodotti dalla conversione

# Velocita' di codifica (frame/s) sul PC dell'utente: complessiva con 4 codifiche NVENC p5
# in parallelo e decodifica su GPU (misurata dicembre 2026; SD stimato), ridotta del 25%
# per la ricerca della qualita' sugli spezzoni.
SPEED_NVENC = {2160: 130, 1080: 490, 720: 980, 0: 1800}
SPEED_X265 = {2160: 12, 1080: 50, 720: 120, 0: 300}      # CPU desktop a 20 core, x265 medium

CODEC_FAMILY = {
    "h264": "H.264", "hevc": "HEVC", "av1": "AV1", "vp9": "VP9", "vp8": "VP9",
    "mpeg4": "MPEG-4 (DivX/Xvid)", "msmpeg4v3": "MPEG-4 (DivX/Xvid)", "msmpeg4v2": "MPEG-4 (DivX/Xvid)",
    "msmpeg4v1": "MPEG-4 (DivX/Xvid)", "mpeg2video": "MPEG-2", "mpeg1video": "MPEG-2",
    "vc1": "VC-1 / WMV", "wmv1": "VC-1 / WMV", "wmv2": "VC-1 / WMV", "wmv3": "VC-1 / WMV",
}


def res_class(height, width):
    # Usa anche la larghezza: i film 2.39:1 hanno altezze "strane" (es. 1920x800).
    if width >= 3200 or height >= 1800:
        return 2160
    if width >= 2200 or height >= 1300:
        return 1440
    if width >= 1700 or height >= 900:
        return 1080
    if width >= 1100 or height >= 650:
        return 720
    if height >= 500:
        return 576
    return 0


def estimate_target_kbps(content, rc, w, h, fps, hdr=False):
    """Bitrate video atteso dopo la ricodifica NVENC a VMAF 95 (modello calibrato sui test)."""
    bpp = TARGET_BPP.get(content, TARGET_BPP["live"])[rc]
    eff_fps = fps if fps <= 30 else 30 * (fps / 30) ** 0.6   # piu' fotogrammi, meno bit per fotogramma
    t = bpp * w * h * (eff_fps or 25) / 1000
    return t * 1.15 if hdr else t


RES_LABEL = {2160: "4K", 1440: "1440p", 1080: "1080p", 720: "720p", 576: "SD", 0: "SD"}


def _num(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _tag_bps(stream):
    tags = stream.get("tags") or {}
    for k, v in tags.items():
        if k.upper() == "BPS" or k.upper().startswith("BPS-"):
            n = _num(v)
            if n:
                return n
    return None


def _fps(s):
    for key in ("avg_frame_rate", "r_frame_rate"):
        v = s.get(key) or "0/0"
        try:
            a, b = v.split("/")
            if float(b):
                f = float(a) / float(b)
                if 1 < f < 300:
                    return f
        except ValueError:
            pass
    return 0.0


def _bitdepth(s):
    raw = s.get("bits_per_raw_sample")
    if raw and str(raw).isdigit():
        return int(raw)
    pf = s.get("pix_fmt") or ""
    for d in (12, 10):
        if str(d) in pf:
            return d
    return 8


def _lang(s):
    return ((s.get("tags") or {}).get("language") or "und").lower()


def browser_audio(path, content):
    """Vero se l'audio deve potersi sentire nel browser: solo per gli anime.

    Decide la prima cartella riconosciuta: Film\\Animazione resta un film e tiene l'audio originale per la TV.
    """
    for part in Path(path).parts[:-1]:
        low = part.lower()
        names = [n for n in low.split("\\") if n]  # la radice di rete contiene anche il nome della condivisione
        if any(n in FILM_DIRS for n in names):
            return False
        if any(h in n for n in names for h in ANIME_DIRS):
            return True
    return content == "animation"


def audio_mode(path, content):
    """Come trattare l'audio: "aac" = tutto in AAC stereo, "doppio" = AAC davanti e originale dietro."""
    return "aac" if browser_audio(path, content) else "doppio"


def _commento(a):
    title = ((a.get("tags") or {}).get("title") or "").lower()
    return bool((a.get("disposition") or {}).get("comment")) or "comment" in title


def traccia_predefinita(auds):
    return next((a for a in auds if (a.get("disposition") or {}).get("default")), auds[0] if auds else None)


def audio_pronto(auds):
    """Vero se nel browser si sente la traccia giusta: suona la prima che conosce, qualunque sia la predefinita."""
    ref = traccia_predefinita(auds)
    suonata = next((a for a in auds if a.get("codec_name") in AUDIO_BROWSER), None)
    if ref is None or suonata is ref:
        return True
    if suonata is None or _commento(suonata):
        return False
    if (suonata.get("tags") or {}).get("title") == TITOLO_BROWSER:
        return True
    return ref.get("codec_name") not in AUDIO_BROWSER and _lang(suonata) == _lang(ref) != "und"


def lingue_mute(auds):
    """Lingue che nel browser non si possono ascoltare: nessuna loro traccia, commenti a parte, e' leggibile."""
    vere = [a for a in auds if not _commento(a)]
    sentite = {_lang(a) for a in vere if a.get("codec_name") in AUDIO_BROWSER}
    return [x for x in dict.fromkeys(_lang(a) for a in vere) if x not in sentite]


def video_browser(v):
    """Vero se un browser apre questo video: H.264 8 bit 4:2:0, HEVC Main e Main 10, VP8, VP9, AV1."""
    vc, prof, pf = v.get("codec_name"), v.get("profile") or "", v.get("pix_fmt") or ""
    if vc not in VIDEO_BROWSER or "422" in pf or "444" in pf or "4:2:2" in prof or "4:4:4" in prof:
        return False
    if vc == "h264":
        return _bitdepth(v) == 8 and "10" not in prof
    return vc != "hevc" or (_bitdepth(v) <= 10 and "Rext" not in prof)


def analyze_row(path, library, content, size, probe_json, error):
    r = {"path": path, "library": library, "content": content, "size": size or 0,
         "ext": Path(path).suffix.lower().lstrip("."), "error": error}
    if error or not probe_json:
        r["status"] = "Errore lettura"
        r["action"] = "Da controllare (illeggibile)"
        r["issues"] = [error or "nessun dato"]
        r["browser"] = "da gestire a mano"
        return r
    d = json.loads(probe_json)
    fmt = d.get("format", {})
    streams = d.get("streams", [])
    vids = [s for s in streams if s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")
            and s.get("codec_name") not in ("png", "bmp", "gif")]
    auds = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]
    dur = _num(fmt.get("duration"), 0) or 0
    if not dur and vids:
        dur = _num(vids[0].get("duration"), 0) or 0
    r["duration"] = dur
    r["container"] = fmt.get("format_name", "")
    issues, warns = [], []

    if not vids:
        r.update(status="Errore lettura", action="Da controllare (nessuna traccia video)", issues=["nessuna traccia video"],
                 browser="da gestire a mano")
        return r
    v = vids[0]
    vc = v.get("codec_name", "?")
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    rc = res_class(h, w)
    depth = _bitdepth(v)
    fps = _fps(v)
    transfer = v.get("color_transfer") or ""
    hdr = "HDR10" if transfer == "smpte2084" else ("HLG" if transfer == "arib-std-b67" else "")
    dv_profile = None
    for sd in v.get("side_data_list") or []:
        if "DOVI" in (sd.get("side_data_type") or "").upper():
            dv_profile = sd.get("dv_profile")
            hdr = f"Dolby Vision P{dv_profile}" + (" + HDR10" if transfer == "smpte2084" else "")
    if vc == "hevc" and (v.get("codec_tag_string") in ("dvhe", "dvh1")) and not dv_profile:
        hdr = "Dolby Vision"
        dv_profile = 5
    r.update(vcodec=vc, vfamily=CODEC_FAMILY.get(vc, "Altro"), profile=v.get("profile", ""), width=w, height=h,
             res=RES_LABEL[rc], res_class=rc, bitdepth=depth, fps=round(fps, 3), hdr=hdr)

    # ---- bitrate
    overall_kbps = (r["size"] * 8 / dur / 1000) if dur else 0
    audio_kbps = 0
    for a in auds:
        b = _num(a.get("bit_rate")) or _tag_bps(a)
        if b:
            audio_kbps += b / 1000
        else:
            ac = a.get("codec_name", "")
            if ac == "dts" and "MA" in (a.get("profile") or ""):
                audio_kbps += 3000
            elif ac.startswith("pcm"):
                audio_kbps += 768 * int(a.get("channels") or 2)
            else:
                audio_kbps += AUDIO_DEFAULT_KBPS.get(ac, 192)
    vb = _num(v.get("bit_rate")) or _tag_bps(v)
    video_kbps = vb / 1000 if vb else max(overall_kbps - audio_kbps - 20, overall_kbps * 0.3)
    if overall_kbps and video_kbps > overall_kbps:
        video_kbps = overall_kbps * 0.9
    r.update(overall_kbps=round(overall_kbps), video_kbps=round(video_kbps), audio_kbps=round(audio_kbps))

    # ---- compatibilita' video
    ext = r["ext"]
    if vc == "av1":
        issues.append("Video AV1: non decodificato dalla TV")
    elif vc == "h264":
        if depth > 8 or "10" in (r["profile"] or ""):
            issues.append("H.264 10 bit (Hi10P): non supportato dalla TV")
        elif "4:4:4" in (r["profile"] or "") or "4:2:2" in (r["profile"] or ""):
            issues.append("H.264 4:2:2/4:4:4: non supportato")
        elif (v.get("level") or 0) > 51:
            warns.append("H.264 livello > 5.1")
    elif vc == "hevc":
        if ext not in ("mkv", "mp4", "m4v", "ts", "m2ts", "mts"):
            issues.append(f"HEVC in contenitore .{ext}: la TV lo accetta solo in MKV/MP4/TS")
        if "Rext" in (r["profile"] or "") or depth > 10:
            issues.append("HEVC profilo Rext/12 bit: non supportato")
    elif vc == "vp9":
        if ext != "webm":
            warns.append("VP9 fuori da WebM: riproduzione incerta")
    elif vc in LEGACY_VIDEO:
        if rc >= 1080 and fps > 31:
            warns.append("Codec datato oltre 720p a piu' di 30 fps")
    elif vc not in ("vp8",):
        issues.append(f"Codec video {vc}: non supportato")
    if dv_profile == 5:
        issues.append("Dolby Vision profilo 5: colori errati sulla TV (niente base HDR10)")
    elif dv_profile:
        warns.append("Dolby Vision: la TV ignora il DV e usa la base HDR10")
    if hdr == "HLG":
        warns.append("HLG: supporto della TV non documentato")
    if ext in ("rmvb", "rm", "flv", "3gp"):
        warns.append(f"Contenitore .{ext} datato")

    # ---- compatibilita' audio (traccia predefinita o prima)
    default_a = next((a for a in auds if (a.get("disposition") or {}).get("default")), auds[0] if auds else None)
    a_codecs = []
    lossless = False
    for a in auds:
        ac = a.get("codec_name", "?")
        prof = a.get("profile") or ""
        label = ac
        if ac == "dts" and prof:
            label = prof
        a_codecs.append(f"{label} {a.get('channels', '?')}ch {_lang(a)}")
        if ac in ("truehd", "mlp", "flac", "alac") or ac.startswith("pcm") or (ac == "dts" and "MA" in prof):
            lossless = True
    if default_a is not None:
        ac = default_a.get("codec_name", "")
        prof = default_a.get("profile") or ""
        if ac in AUDIO_NO:
            issues.append("Audio predefinito Dolby TrueHD: non supportato dalla TV")
        elif ac == "dts" and ("HD" in prof or "X" in prof):
            warns.append("Audio DTS-HD/DTS:X: la TV legge al massimo il core DTS")
        elif ac in ("flac", "opus", "alac"):
            warns.append(f"Audio predefinito {ac.upper()}: non elencato tra i codec della TV")
        elif ac not in AUDIO_OK and not ac.startswith("pcm"):
            warns.append(f"Audio predefinito {ac}: supporto incerto")
    elif not auds:
        warns.append("Nessuna traccia audio")
    r["audio"] = ", ".join(a_codecs)
    r["audio_tracks"] = len(auds)
    r["lossless_audio"] = lossless

    # ---- sottotitoli
    s_codecs = sorted({s.get("codec_name", "?") for s in subs})
    r["subs"] = ", ".join(f"{s.get('codec_name','?')} {_lang(s)}" for s in subs)
    if any(c in SUB_IMAGE for c in s_codecs):
        warns.append("Sottotitoli immagine (PGS/VobSub): la TV non li legge, servono SRT")
    if any(c in SUB_STYLED for c in s_codecs):
        warns.append("Sottotitoli ASS/SSA: la TV perde stili e posizioni")

    r["issues"] = issues
    r["warnings"] = warns
    r["status"] = "Non compatibile" if issues else ("Con riserve" if warns else "Compatibile")

    # ---- stima risparmio (video verso HEVC 10 bit, audio invariato)
    target = estimate_target_kbps(content, rc, w, h, fps, bool(hdr))
    ratio = CODEC_RATIO.get(vc, 0.65)
    # Sorgenti gia' leggere (vicine al target): nei test il bitrate scende solo del 25-30%.
    if video_kbps and video_kbps < 1.6 * target:
        ratio = max(ratio, 0.72)
    new_kbps = min(target, video_kbps * ratio) if video_kbps else 0
    if ratio >= 1.0:  # HEVC/AV1 di origine: nessun guadagno atteso
        new_kbps = video_kbps
    new_kbps = max(new_kbps, min(video_kbps, 300))
    saving = max(0.0, (video_kbps - new_kbps) * dur * 1000 / 8) if dur else 0
    r["target_kbps"] = round(new_kbps)
    r["saving_bytes"] = int(min(saving, r["size"] * 0.95))
    # Risparmio extra se l'audio lossless diventasse E-AC-3 640 kbps.
    extra = 0
    for a in auds:
        ac = a.get("codec_name", "")
        prof = a.get("profile") or ""
        if ac in ("truehd", "mlp", "flac", "alac") or ac.startswith("pcm") or (ac == "dts" and "MA" in prof):
            b = (_num(a.get("bit_rate")) or _tag_bps(a) or AUDIO_DEFAULT_KBPS.get(ac, 3000) * 1000) / 1000
            extra += max(0, b - 640) * dur * 1000 / 8
    r["audio_saving_bytes"] = int(extra)

    frames = dur * (fps or 25)
    sp_key = 2160 if rc >= 1440 else (1080 if rc >= 1080 else (720 if rc >= 720 else 0))
    r["nvenc_hours"] = frames / SPEED_NVENC[sp_key] / 3600
    r["x265_hours"] = frames / SPEED_X265[sp_key] / 3600

    # ---- azione consigliata
    pct = r["saving_bytes"] / r["size"] if r["size"] else 0
    video_blocking = [i for i in issues if (i.startswith(("Video", "H.264", "Codec", "Dolby Vision"))
                                            or i.startswith("HEVC profilo"))]
    tags = {k.upper(): v for k, v in (fmt.get("tags") or {}).items()}
    r["optimized_tag"] = tags.get(OPT_TAG, "")
    mute = browser_audio(path, content) and any(a.get("codec_name") not in AUDIO_BROWSER for a in auds)
    why = []
    if not video_browser(v):
        why.append(f"video {r['vfamily'] if r['vfamily'] != 'Altro' else vc}" + (f" {depth} bit" if depth > 8 else ""))
    if ext not in EXT_BROWSER:
        why.append(f"contenitore .{ext}")
    if not audio_pronto(auds):
        why.append("audio " + str(default_a.get("codec_name")))
    r["browser_why"] = why
    r["browser"] = "da ricodificare" if not video_browser(v) else ("audio o contenitore" if why else "pronto")
    r["lingue_mute"] = lingue_mute(auds)
    mute = mute or bool(why) or bool(r["lingue_mute"])
    # Il video non si legge: si ricodifica anche se il file non diventa piu' leggero.
    r["video_blocked"] = bool(video_blocking) or not video_browser(v)
    if r["video_blocked"]:  # anche con l'etichetta: un remux puo' contenere ancora DivX
        action = "Ricodificare: incompatibile con " + ("la TV" if video_blocking else "il browser")
    elif dv_profile and mute:  # la base HDR10 si vede: manca solo l'audio
        action = "Solo audio/contenitore (remux)"
    elif r["optimized_tag"] and mute:  # convertito prima di questa regola: si rifa' solo l'audio
        action = "Solo audio/contenitore (remux)"
    elif r["optimized_tag"]:  # file prodotto da VideoOptimizer: non si rielabora
        action = "Lasciare: gia' ottimizzato"
    elif dv_profile:
        action = "Lasciare: Dolby Vision (da gestire a parte)"
    elif pct >= 0.25 and r["saving_bytes"] >= 150 * 1024**2:
        action = "Ricodificare: forte risparmio"
    elif pct >= 0.10 and r["saving_bytes"] >= 30 * 1024**2:
        action = "Ricodificare: risparmio medio"
    elif issues or mute:
        action = "Solo audio/contenitore (remux)"
    else:
        action = "Lasciare: gia' efficiente"
    r["action"] = action
    return r


def non_pronto(path, content, info):
    """Che cosa impedisce ancora la visione nel browser, oppure None."""
    r = analyze_row(str(path), "", content, 0, json.dumps(info), None)
    if r["browser"] != "pronto":
        return ", ".join(r.get("browser_why") or r["issues"])
    return f"lingue senza audio {', '.join(r['lingue_mute'])}" if r["lingue_mute"] else None


def load_all():
    con = sqlite3.connect(DB_PATH)
    rows = con.execute("SELECT path, library, content, size, probe, error FROM files WHERE scanned_at IS NOT NULL").fetchall()
    con.close()
    return [analyze_row(*row) for row in rows]


def load_dischi():
    """Immagini di dischi (ISO) trovate dalla scansione: (percorso, libreria, dimensione)."""
    con = sqlite3.connect(DB_PATH)
    try:
        return con.execute("SELECT path, library, size FROM dischi ORDER BY path").fetchall()
    except sqlite3.OperationalError:  # inventario di una versione precedente, non ancora riletto
        return []
    finally:
        con.close()
