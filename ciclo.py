"""Ciclo completo su una cartella: analisi dell'origine, verifica della destinazione, sostituzione.

1. analizza_origine: legge ogni video con ffprobe e decide cosa farne (stesse regole del report).
2. verifica_destinazione: dopo la conversione controlla ogni file prodotto (leggibile, stessa durata).
3. sostituisci: manda gli originali nel Cestino e mette al loro posto i file convertiti.
   Ogni file viene prima copiato accanto all'originale con un nome temporaneo, poi
   l'originale va nel Cestino e il nuovo prende il suo nome: un'interruzione lascia
   al massimo un file .vo-tmp, mai un video perso.

Lo stato vive in stato/analisi.json ed e' mostrato nella tabella della scheda "Converti".
"""
import ctypes
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path

import core
import qualita
import registro
import sottotitoli
from analyze import REGOLE, analyze_row, non_pronto
from convert import EXTRA_EXT, guess_content
from percorsi import MAX_PERCORSO, esteso, messaggio, normale, temporaneo

FILE = core.STATE_DIR / "analisi.json"


# ------------------------------------------------------------------ stato
def carica():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def attuale(d):
    """Vero se analisi o conversione sono state fatte con le regole di oggi."""
    return bool(d) and d.get("rules") == REGOLE


def salva(an):
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(an, indent=0), encoding="utf-8")
    for _ in range(10):
        try:
            os.replace(tmp, FILE)
            return
        except OSError:
            time.sleep(0.2)


def categoria(action, ext):
    if action.startswith("Ricodificare"):
        return "da ricodificare"
    if action.startswith("Da controllare"):
        return "errore lettura"
    if "ottimizzato" in action:
        return "già ottimizzato"
    if action.startswith("Solo audio") or ext != ".mkv":
        return "remux in MKV"
    return "già a posto"


# ---------------------------------------------------------------- analisi
def analizza_origine(src, recursive=True, content_mode="auto", progress=None):
    src_txt = str(Path(src).resolve())
    src = esteso(src_txt)  # i percorsi dei file possono superare 260 caratteri
    videos, _ = core.list_files(src, recursive)
    done = [0]

    def one(p):
        bytes_, mtime = 0, 0
        try:
            stt = p.stat()
            bytes_, mtime = stt.st_size, stt.st_mtime
            info, err = core.probe(p), None
        except Exception as e:  # file illeggibile o corrotto: diventa una riga di errore, l'analisi prosegue
            info, err = None, messaggio(e) or type(e).__name__
        r = analyze_row(normale(p), "", guess_content(normale(p), content_mode), bytes_,
                        json.dumps(info) if info else None, err)
        done[0] += 1
        if progress:
            progress(done[0], len(videos), p.name)
        return {"rel": str(p.relative_to(src)), "size": bytes_, "mtime": mtime,
                "codec": r.get("vcodec", ""), "res": r.get("res", ""), "kbps": r.get("video_kbps"),
                "duration": r.get("duration"), "action": r["action"].replace("gia'", "già"),
                "category": categoria(r["action"], p.suffix.lower()),
                "est_saving": r.get("saving_bytes", 0) if r["action"].startswith("Ricodificare") else 0,
                "error": err or "", "audio": r.get("audio", ""),
                "browser": r["browser"], "browser_why": ", ".join(r.get("browser_why") or []),
                "lingue_mute": r.get("lingue_mute", []), "subs_und": sottotitoli.senza_lingua(info, {})}

    with ThreadPoolExecutor(8) as ex:
        files = list(ex.map(one, videos))
    an = {"src": src_txt, "rules": REGOLE, "recursive": recursive, "scanned_at": time.time(), "files": files,
          "dst": None, "verified_at": None, "verify_ok": False, "replaced_at": None}
    salva(an)
    return an


# --------------------------------------------------------------- verifica
def verifica_destinazione(an, dst, conv_status=None, progress=None):
    dst_txt = str(Path(dst).resolve())
    dst = esteso(dst_txt)
    conv = {f["name"]: f for f in (conv_status or {}).get("files", [])}
    stessa = normale((conv_status or {}).get("dst") or "").casefold() == normale(dst_txt).casefold()
    errors = ok = 0
    for i, f in enumerate(an["files"], 1):
        if progress:
            progress(i, len(an["files"]), f["rel"])
        rel = Path(f["rel"])
        cands = [dst / rel.with_suffix(".mkv"), dst / rel]
        out = next((c for c in cands if c.is_file()), None)
        c = conv.get(f["rel"], {})
        f.update(out_rel=None, out_size=None, out_codec="", out_check="", replaced=False)
        if out is None:
            if c.get("state") == "errore":
                f["out_check"] = "errore: " + (c.get("detail") or "conversione fallita")[:200]
                errors += 1
            elif c.get("action", "").startswith("nessuna modifica") or f["category"] in ("già a posto", "già ottimizzato"):
                f["out_check"] = "nessun file nuovo (resta l'originale)"
            elif c.get("action", "").startswith("saltato"):
                f["out_check"] = "saltato (resta l'originale)"
            else:
                f["out_check"] = "non ancora convertito"
            continue
        try:
            if stessa and c.get("state") == "errore":  # per esempio il punteggio non si e' potuto salvare
                raise RuntimeError(c.get("detail") or "conversione fallita")
            info = core.probe(out)
            v = core.main_video(info)
            d_out = float(info["format"].get("duration") or 0)
            d_in = float(f.get("duration") or 0)
            if d_in and abs(d_in - d_out) > max(2.0, d_in * 0.01):
                raise RuntimeError(f"durata diversa ({d_out:.0f} s invece di {d_in:.0f} s)")
            manca = non_pronto(normale(out), "live", info)
            if manca:
                raise RuntimeError(f"ancora non adatto al browser: {manca}")
            f.update(out_rel=str(out.relative_to(dst)), out_size=out.stat().st_size, out_codec=v.get("codec_name", ""),
                     out_check="ok")
            ok += 1
        except Exception as e:
            f["out_check"] = f"errore: {messaggio(e)}"[:200]
            errors += 1
    an.update(dst=dst_txt, verified_at=time.time(), verify_ok=errors == 0 and ok > 0,
              verify_errors=errors, verify_ok_count=ok)
    salva(an)
    return an


# ------------------------------------------------------------ sostituzione
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def cestina(path):
    """Manda un file nel Cestino (su un NAS QNAP finisce nel cestino di rete @Recycle, se attivo)."""
    path = esteso(path)
    corto = path
    if len(normale(path)) > MAX_PERCORSO:
        # il Cestino non accetta percorsi lunghi: il file ci va con il nome accorciato
        spazio = MAX_PERCORSO - len(normale(path.parent)) - 1 - len(path.suffix) - len("~999")
        if spazio < 8:
            raise RuntimeError("cartella con percorso troppo lungo per il Cestino: originale non toccato")
        base, n = path.stem[:spazio].rstrip(" ."), 1
        while (corto := path.with_name(f"{base}~{n}{path.suffix}")).exists():
            n += 1
        path.rename(corto)
    try:
        _cestina(corto)
    except Exception:
        if corto != path and corto.exists():
            corto.rename(path)  # non riuscito: l'originale riprende il suo nome
        raise


def _cestina(path):
    op = _SHFILEOPSTRUCTW(wFunc=3, pFrom=normale(path) + "\0",
                          fFlags=0x40 | 0x10 | 0x04 | 0x400)  # ALLOWUNDO, NOCONFIRMATION, SILENT, NOERRORUI
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or path.exists():
        raise RuntimeError(f"impossibile spostare nel Cestino (codice {rc})")


def _copia(srcf, dstf, on_bytes):
    with open(srcf, "rb") as a, open(dstf, "wb") as b:
        while True:
            buf = a.read(8 * 2**20)
            if not buf:
                break
            b.write(buf)
            on_bytes(len(buf))
    shutil.copystat(srcf, dstf)


def _pronti(an):
    """File verificati: (pronti da sostituire, con un avviso sulla qualita' non ancora accettato)."""
    ok, avviso = [], []
    files = [f for f in an.get("files", []) if f.get("out_check") == "ok" and not f.get("replaced")]
    voti = qualita.carica() if files else {}
    for f in files:
        ferma = qualita.bloccata(Path(an["dst"]) / f["out_rel"], voti, f["out_size"])
        (avviso if ferma else ok).append(f)
    return ok, avviso


def da_sostituire(an):
    return _pronti(an)[0]


def con_avviso(an):
    return _pronti(an)[1]


def sostituisci(an, progress=None):
    src, dst = esteso(an["src"]), esteso(an["dst"])
    todo = da_sostituire(an)
    total = sum(f["out_size"] for f in todo) or 1
    moved = [0]
    replaced = errors = 0
    for f in todo:
        orig, out = src / f["rel"], dst / f["out_rel"]
        target = orig.with_suffix(out.suffix)
        tmp = temporaneo(target, ".vo-tmp")
        t0 = time.time()
        try:
            if not orig.is_file() or orig.stat().st_size != f["size"]:
                raise RuntimeError("l'originale è cambiato o sparito dopo l'analisi: non toccato")
            if out.stat().st_size != f["out_size"]:
                raise RuntimeError("il file convertito è cambiato dopo la verifica: verifica di nuovo")
            if qualita.bloccata(out):
                raise RuntimeError("ha un avviso sulla qualità da controllare")
            if target != orig and target.exists():
                raise RuntimeError(f"esiste già {target.name}: non sovrascritto")

            def on_bytes(n, name=orig.name):
                moved[0] += n
                if progress:
                    progress(moved[0], total, name)
            _copia(out, tmp, on_bytes)
            if tmp.stat().st_size != out.stat().st_size:
                raise RuntimeError("copia incompleta")
            cestina(orig)
            os.replace(tmp, target)
            voto = qualita.voce(out, peso=f["out_size"]) or {}
            out.unlink()
            qualita.togli(out)
            f.update(replaced=True, out_check="sostituito", new_rel=str(target.relative_to(src)))
            replaced += 1
            registro.scrivi("sostituzione nell'archivio", orig, target, "sostituito", f["size"], f["out_size"],
                            time.time() - t0, durata=f.get("duration"), note="originale nel Cestino",
                            vmaf=voto.get("media"), scena=voto.get("peggiore"))
        except Exception as e:
            Path(tmp).unlink(missing_ok=True)
            f["out_check"] = f"errore sostituzione: {messaggio(e)}"[:200]
            errors += 1
            registro.scrivi("sostituzione nell'archivio", orig, None, "errore", f["size"], None, time.time() - t0,
                            note=messaggio(e)[:200])
        salva(an)
    # pulizia della destinazione: accessori gia' presenti nell'origine e cartelle rimaste vuote
    for p in sorted(dst.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        try:
            if p.is_file() and p.suffix.lower() in EXTRA_EXT:
                twin = src / p.relative_to(dst)
                if twin.is_file() and twin.stat().st_size == p.stat().st_size:
                    p.unlink()
            elif p.is_dir() and not any(p.iterdir()):
                p.rmdir()
        except OSError:
            pass
    an.update(replaced_at=time.time(), replace_errors=errors, replaced_count=replaced, verify_ok=False)
    salva(an)
    return an
