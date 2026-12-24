"""Converte i video da una cartella A a una cartella B (A non viene mai modificata).

Per ogni video:
 - se ricodificare conviene (stesse regole del report): cerca su 3 spezzoni il CQ
   NVENC piu' alto con VMAF >= target, codifica il file intero in HEVC 10 bit MKV
   e controlla il risultato; se il risparmio resta sotto la soglia, tiene invece
   il remux dell'originale in MKV;
 - se il file e' gia' efficiente: remux in MKV (default), copia o salta.
La struttura delle sottocartelle viene riprodotta in B. I file gia' presenti in
B vengono saltati, quindi un lavoro interrotto riprende da dove era rimasto.

Uso:  python convert.py --src A --dst B [--no-recursive] [--efficient remux|copy|skip]
                        [--target 95] [--min-saving 0.10] [--content auto|animation|live]
                        [--no-extras] [--full-vmaf] [--parallel 2]

La compatibilita' con TV e browser viene prima del peso: un video che uno dei due non legge si ricodifica sempre,
anche se non diventa piu' leggero; solo tra file compatibili si guarda quanto spazio si risparmia.

Con --parallel N lavorano N file alla volta: le GeForce recenti reggono piu' sessioni NVENC
(misurato: 2 in parallelo = +35-45% di velocita' complessiva, 3 = +55-65% fino al 1080p).
"""
import argparse
import json
import os
import shutil
import threading
import time
from pathlib import Path

import core
import registro
import sottotitoli
from analyze import REGOLE, analyze_row, audio_mode, non_pronto
from percorsi import esteso, messaggio, normale, temporaneo

ENC_LABEL = {"nvenc": "NVENC", "qsv": "Quick Sync", "x265": "x265"}
EXTRA_EXT = {".srt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".nfo", ".jpg", ".jpeg", ".png", ".txt"}
ANIME_HINTS = ("cartoni", "anime", "animazione", "cartoon", "manga")


def guess_content(path, mode):
    if mode != "auto":
        return mode
    low = str(path).lower()
    return "animation" if any(h in low for h in ANIME_HINTS) else "live"


def da_tenere(new, old, min_saving, video_blocked):
    """La codifica si tiene se fa risparmiare abbastanza, oppure se l'originale non si puo' leggere."""
    return video_blocked or new <= old * (1 - min_saving)


def gia_valido(out, content):
    """Un file gia' in destinazione si tiene solo se si legge e va bene per TV e browser; altrimenti si rifa'."""
    try:
        return non_pronto(normale(out), content, core.probe(out)) is None
    except Exception:
        return False


def human(b):
    return f"{b / 2**30:.2f} GB".replace(".", ",") if b >= 2**30 else f"{b / 2**20:.0f} MB"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--no-recursive", action="store_true")
    ap.add_argument("--efficient", choices=["remux", "copy", "skip"], default="remux")
    ap.add_argument("--target", type=float, default=95.0)
    ap.add_argument("--min-saving", type=float, default=0.10)
    ap.add_argument("--content", choices=["auto", "animation", "live"], default="auto")
    ap.add_argument("--no-extras", action="store_true")
    ap.add_argument("--full-vmaf", action="store_true")
    ap.add_argument("--parallel", type=int, default=4, help="codifiche NVENC contemporanee (1-4)")
    ap.add_argument("--qsv", action="store_true", help="aggiunge un lavoratore su Quick Sync (GPU Intel)")
    a = ap.parse_args()

    src, dst = Path(a.src).resolve(), Path(a.dst).resolve()
    st = core.Status("convert")
    st.stop_flag.unlink(missing_ok=True)
    logdir = core.STATE_DIR / "log_conversione"
    logdir.mkdir(exist_ok=True)
    if dst == src or src in dst.parents:
        st.set(force=True, job="convert", state="errore", message="La cartella di destinazione non può essere dentro quella di origine.")
        return
    src_txt, dst_txt = str(src), str(dst)  # forma normale per lo stato e l'interfaccia
    src, dst = esteso(src), esteso(dst)    # i percorsi dei file possono superare 260 caratteri
    dst.mkdir(parents=True, exist_ok=True)
    for stray in dst.rglob("*.part.mkv"):
        stray.unlink(missing_ok=True)

    # ---- elenco file
    st.set(force=True, job="convert", state="in corso", src=src_txt, dst=dst_txt, started=time.time(), rules=REGOLE,
           message="Elenco dei file...", files=[], current=None, options=vars(a))
    videos, extras = core.list_files(src, not a.no_recursive, EXTRA_EXT)
    files = []
    for p in videos:
        f = {"name": str(p.relative_to(src)), "state": "in attesa", "size": 0, "out_size": None, "action": "", "detail": ""}
        try:
            f["size"] = p.stat().st_size
        except OSError:  # illeggibile ora: l'errore comparira' sulla sua riga quando arriva il suo turno
            pass
        files.append(f)
    total_bytes = sum(f["size"] for f in files)
    st.set(force=True, files=files, total=len(files), done_count=0, total_bytes=total_bytes, done_bytes=0,
           saved_bytes=0, message=f"{len(files)} video da elaborare ({human(total_bytes)})")

    if not a.no_extras:
        for p in extras:
            out = dst / p.relative_to(src)
            if not out.exists():
                try:  # un accessorio illeggibile non deve fermare la conversione dei video
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, out)
                except OSError as e:
                    print(f"accessorio non copiato: {normale(p)}: {messaggio(e)}", flush=True)

    t0 = time.time()
    lock = threading.Lock()
    tot = {"done_bytes": 0, "saved": 0, "done_count": 0}
    currents = {}          # slot del worker -> file in lavorazione
    next_idx = iter(range(len(videos)))

    def abort():
        return False

    def publish(force=False):
        elapsed = time.time() - t0
        rate = tot["done_bytes"] / elapsed if elapsed > 5 and tot["done_bytes"] else None
        eta = (total_bytes - tot["done_bytes"]) / rate if rate else None
        cur_list = [currents[k] for k in sorted(currents)]
        try:  # un altro worker puo' modificare una riga mentre la si serializza: si riprova al giro dopo
            st.set(force=force, currents=cur_list, current=cur_list[0] if cur_list else None, files=files,
                   done_bytes=tot["done_bytes"], saved_bytes=tot["saved"], done_count=tot["done_count"], eta=eta)
        except RuntimeError:
            pass

    def worker(slot):
        while True:
            if st.stop_requested():
                return
            with lock:
                i = next(next_idx, None)
            if i is None:
                return
            process(slot, i)
            f = files[i]
            if f.get("log_op"):
                registro.scrivi(f["log_op"], src / f["name"], f.get("out_path"), f["state"], f["size"], f.get("out_size"),
                                f.get("secs"), f.get("encoder", ""), f.get("q", ""), f.get("duration"),
                                f.get("detail", "") if f["state"] == "errore" else "")
            with lock:
                currents.pop(slot, None)
                tot["done_bytes"] += f["size"]
                tot["done_count"] += 1
                if f.get("out_size"):
                    tot["saved"] += f["size"] - f["out_size"]
                publish(force=True)

    def controlla(out, info, content):
        """Durata e leggibilita', e che il risultato si veda e si senta anche nel browser."""
        nuovo = core.verify_output(out, info)
        manca = non_pronto(normale(out), content, nuovo)
        if manca:
            out.unlink()
            raise RuntimeError(f"ancora non adatto al browser: {manca}")

    def process(slot, i):
        p = videos[i]
        f = files[i]
        out = (dst / p.relative_to(src)).with_suffix(".mkv")
        log = logdir / (p.stem[:80] + ".log")
        file_t0 = time.time()

        def cur(detail, frac):
            with lock:
                currents[slot] = {"name": f["name"], "detail": detail, "frac": round(frac, 3), "file_started": file_t0,
                                  "slot": slot, "enc": ENC_LABEL[slot_enc[slot]]}
                publish()

        if out.exists() and gia_valido(out, guess_content(normale(p), a.content)):
            f.update(state="già presente", out_size=out.stat().st_size, action="saltato")
        else:
            f["state"] = "in corso"
            try:
                out.parent.mkdir(parents=True, exist_ok=True)
                cur("analisi", 0.01)
                info = sottotitoli.completa(core.probe(p))
                v = core.main_video(info)
                dur = float(info["format"].get("duration") or 0)
                fps = core.parse_fps(v)
                deint = core.deint_filter(v)
                content = guess_content(normale(p), a.content)
                r = analyze_row(normale(p), "", content, p.stat().st_size, json.dumps(info), None)
                f["detail"] = f"{r.get('vcodec')} {r.get('res')} · {r.get('video_kbps')} kbps"
                encoded = False
                audio = audio_mode(normale(p), content)
                blocked = r.get("video_blocked", False)
                da_sistemare = r["action"].startswith("Solo audio")
                if r["action"].startswith("Lasciare") and p.suffix.lower() == ".mkv":
                    # gia' MKV ed efficiente (o gia' prodotto da VideoOptimizer): nessun file in uscita
                    f.update(action="nessuna modifica (già a posto)", state="completato", out_size=None)
                    f["detail"] += " · " + r["action"].replace("Lasciare: ", "").replace("gia'", "già")
                    return
                if r["action"].startswith("Ricodificare"):
                    clipdir = core.STATE_DIR / "clip_conversione" / f"w{slot}"
                    shutil.rmtree(clipdir, ignore_errors=True)
                    cur("estrazione spezzoni", 0.03)
                    refs = core.make_clips(p, v["index"], dur, deint, clipdir, log, abort)
                    tries = [0]

                    def on_try(q):
                        tries[0] += 1
                        cur(f"ricerca qualità {ENC_LABEL[slot_enc[slot]]}: prova q {q}", 0.03 + 0.17 * min(1, tries[0] / 5))
                    enc = slot_enc[slot]
                    anime = content == "animation"
                    q, _ = core.search(enc, refs, anime, clipdir, log, {}, a.target, fps, abort, on_try)
                    shutil.rmtree(clipdir, ignore_errors=True)
                    label = ENC_LABEL[enc]

                    def prog(frac, enc_fps):
                        cur(f"codifica {label} q {q} · {enc_fps:.0f} fps", 0.2 + 0.75 * frac)
                    core.full_encode(p, out, info, q, deint, log, prog, abort, enc=enc, anime=anime,
                                     audio=audio)
                    controlla(out, info, content)
                    new = out.stat().st_size
                    if da_tenere(new, p.stat().st_size, a.min_saving, blocked):
                        encoded = True
                        f.update(action=f"ricodificato {label} (q {q})", log_op="ricodifica", encoder=label, q=q)
                        if a.full_vmaf:
                            cur("VMAF sul file intero", 0.97)
                            vm = core.vmaf(out, p, logdir, f"full_vmaf_w{slot}.json", pre_ref=deint, subsample=5,
                                           ref_stream=v["index"])
                            f["vmaf"] = vm.get("mean")
                    else:
                        out.unlink()
                        trial = 1 - new / p.stat().st_size
                        f["trial_saving"] = round(trial, 3)
                        why = "più grande dell'originale" if trial < 0 else f"sotto la soglia del {a.min_saving:.0%}"
                        f["detail"] += f" · codifica di prova {trial:+.0%} ({why}): scartata"
                if not encoded:
                    if a.efficient == "skip" and not da_sistemare:
                        f.update(action="saltato (già efficiente)")
                    elif a.efficient == "copy" and not da_sistemare:
                        out = dst / p.relative_to(src)
                        shutil.copy2(p, out)
                        f.update(action="copiato", log_op="copia")
                    else:
                        cur("remux in MKV", 0.5)
                        core.remux(p, out, info, log, lambda fr, _: cur("remux in MKV", fr), abort, audio)
                        controlla(out, info, content)
                        f.update(action="remux in MKV", log_op="remux")
                f["out_size"] = out.stat().st_size if out.exists() else None
                f["out_path"] = normale(out) if out.exists() else None
                f["state"] = "completato"
            except Exception as e:
                f.update(state="errore", detail=messaggio(e)[-300:], log_op=f.get("log_op") or "conversione")
                temporaneo(out, ".part.mkv").unlink(missing_ok=True)
            f["secs"] = round(time.time() - file_t0)
            f["duration"] = locals().get("dur")

    n = max(1, min(a.parallel, 4))
    slot_enc = {k: "nvenc" for k in range(n)}
    if a.qsv:  # un lavoratore in piu' sul Quick Sync della CPU Intel, altrimenti inutilizzato
        slot_enc[n] = "qsv"
    st.set(force=True, parallel=len(slot_enc), workers=[ENC_LABEL[slot_enc[k]] for k in sorted(slot_enc)])
    threads = [threading.Thread(target=worker, args=(k,)) for k in slot_enc]
    for th in threads:
        th.start()
        time.sleep(2)  # avvii sfalsati: le fasi pesanti dei vari file non coincidono
    for th in threads:
        th.join()

    if st.stop_requested() and tot["done_count"] < len(files):
        st.set(force=True, state="fermato", current=None, currents=[], finished=time.time(),
               message="Fermato su richiesta. Riavviando riprende dai file non completati.")
        return
    errors = sum(1 for f in files if f["state"] == "errore")
    st.set(force=True, state="completato", current=None, currents=[], finished=time.time(),
           message=f"Finito in {(time.time() - t0) / 60:.0f} min · risparmiati {human(tot['saved'])} · errori: {errors}")


if __name__ == "__main__":
    main()
