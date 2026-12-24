"""Lingua dei sottotitoli indicata a mano, per le tracce che non la dicono.

I file dell'archivio non si toccano: la scelta sta in data/lingue_sottotitoli.json, arriva ad Anime List Manager
con l'elenco (elenco_app.py) e finisce dentro il file nuovo quando il video viene convertito.
Un file si riconosce da dimensione e durata: se cambia nome o cartella la scelta resta.
"""
import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path

import analyze
import settings
from percorsi import esteso

FILE = Path(__file__).resolve().parent / "data" / "lingue_sottotitoli.json"
LINGUE = (("ita", "Italiano"), ("eng", "Inglese"), ("jpn", "Giapponese"), ("chi", "Cinese"), ("kor", "Coreano"),
          ("fre", "Francese"), ("ger", "Tedesco"), ("spa", "Spagnolo"))
IGNOTA = ("", "und", "unknown")


def carica():
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def chiave(info):
    fmt = (info or {}).get("format") or {}
    return f"{fmt.get('size')}:{fmt.get('duration')}"


def _tracce(info):
    return [s for s in (info or {}).get("streams", []) if s.get("codec_type") == "subtitle"]


def _lingua(s):
    return {k.lower(): v for k, v in (s.get("tags") or {}).items()}.get("language", "").strip().lower()


def senza_lingua(info, scelte=None):
    """Tracce che non dicono la lingua, con quella eventualmente indicata. "indice" conta i soli sottotitoli."""
    mie = (carica() if scelte is None else scelte).get(chiave(info), {})
    return [{"chiave": chiave(info), "indice": i, "codec": s.get("codec_name", ""),
             "titolo": (s.get("tags") or {}).get("title", ""), "lingua": mie.get(str(i), "")}
            for i, s in enumerate(_tracce(info)) if _lingua(s) in IGNOTA]


def completa(info, scelte=None):
    """Scrive nelle tracce la lingua indicata: vale per l'elenco dell'app e per la conversione."""
    mie = (carica() if scelte is None else scelte).get(chiave(info), {})
    for i, s in enumerate(_tracce(info)):
        if _lingua(s) in IGNOTA and mie.get(str(i)):
            s["tags"] = {**{k: v for k, v in (s.get("tags") or {}).items() if k.lower() != "language"}, "language": mie[str(i)]}
            s["lingua_indicata"] = True
    return info


def indicate(info):
    """Per l'app, dopo completa(): "1:ita,3:eng"."""
    return ",".join(f"{i}:{s['tags']['language']}" for i, s in enumerate(_tracce(info)) if s.get("lingua_indicata"))


def indica(tracce, lingua):
    """Salva la lingua delle tracce date; vuota: si torna a "non indicata"."""
    d = carica()
    for t in tracce:
        mie = d.setdefault(t["chiave"], {})
        if lingua:
            mie[str(t["indice"])] = lingua
        else:
            mie.pop(str(t["indice"]), None)
        if not mie:
            del d[t["chiave"]]
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=0, sort_keys=True), encoding="utf-8")
    os.replace(tmp, FILE)


def da_inventario():
    """Tutte le tracce senza lingua dell'archivio, anche quelle a cui e' gia' stata indicata."""
    if not Path(analyze.DB_PATH).exists():
        return []
    con = sqlite3.connect(analyze.DB_PATH)
    try:
        righe = con.execute("SELECT path, probe FROM files WHERE probe IS NOT NULL AND probe LIKE '%\"subtitle\"%' ORDER BY path").fetchall()
    except sqlite3.OperationalError:  # inventario ancora vuoto
        righe = []
    con.close()
    scelte = carica()
    return [{"percorso": p, **t} for p, testo in righe for t in senza_lingua(json.loads(testo), scelte)]


def da_analisi(an):
    """Le stesse, per la cartella analizzata nella scheda Converti."""
    scelte = carica()
    return [{"percorso": os.path.join(an["src"], f["rel"]), **t, "lingua": scelte.get(t["chiave"], {}).get(str(t["indice"]), "")}
            for f in (an or {}).get("files", []) for t in f.get("subs_und", [])]


def prime_righe(path, indice, n=6):
    """Le prime battute della traccia, per riconoscerne la lingua. Vuoto: nessun testo nei primi minuti, o sottotitoli a immagini."""
    r = subprocess.run([settings.ffmpeg_path(), "-v", "error", "-t", "600", "-i", str(esteso(path)), "-map", f"0:s:{indice}", "-f", "srt", "-"],
                       capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    testo = re.sub(r"<[^>]*>|\{[^}]*\}", "", r.stdout.decode("utf-8", "replace"))
    righe = [x.strip() for x in testo.splitlines()]
    return [x for x in righe if x and not x.isdigit() and "-->" not in x][:n]
