"""Consegna ad Anime List Manager l'elenco dei video: che cosa non va nel browser e in che lingua sono le tracce.

In config.json "cartella_app" e' la cartella dei dati dell'app (per esempio quella sul NAS): l'app legge il file
da sola. Se manca, non si scrive nulla.

Uso:  python elenco_app.py
"""
import csv
import json
import os
import sqlite3
from pathlib import Path

import analyze
import settings
import sottotitoli

NOME = "videooptimizer.csv"
COLUMNS = ["Motivo", "Percorso", "Dimensione (MB)", "Audio", "Sottotitoli", "Lingue indicate"]


def lingue(probe, tipo):
    """Lingue delle tracce, senza ripetizioni e nell'ordine del file. "und": non indicata."""
    out = []
    for s in (probe or {}).get("streams", []):
        if s.get("codec_type") == tipo:
            tag = {k.lower(): v for k, v in (s.get("tags") or {}).items()}.get("language", "und")
            out.append(tag.strip().lower() or "und")
    return ",".join(dict.fromkeys(out))


def righe():
    con = sqlite3.connect(analyze.DB_PATH)
    probe = {p: json.loads(t) for p, t in con.execute("SELECT path, probe FROM files WHERE probe IS NOT NULL")}
    con.close()
    scelte = sottotitoli.carica()
    for r in analyze.load_all():
        why = "" if r["browser"] == "pronto" else ", ".join(r.get("browser_why") or []) or "file illeggibile"
        p = probe.get(r["path"])
        if p:
            sottotitoli.completa(p, scelte)
        yield why, r["path"], r["size"], lingue(p, "audio"), lingue(p, "subtitle"), sottotitoli.indicate(p)
    for path, _library, size in analyze.load_dischi():
        yield "immagine di un disco", path, size, "", "", ""


def main(cfg=None):
    cartella = (cfg or settings.load_config()).get("cartella_app")
    if not cartella:
        return
    if not Path(cartella).is_dir():
        print(f"Elenco per l'app NON consegnato: cartella non raggiungibile ({cartella})")
        return
    file = Path(cartella) / NOME
    tmp = file.with_suffix(".tmp")
    n = 0
    try:
        with open(tmp, "w", newline="", encoding="utf-8-sig", errors="backslashreplace") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(COLUMNS)
            for why, path, size, audio, sub, mie in righe():
                w.writerow((why, path, f"{size / 2**20:.1f}".replace(".", ","), audio, sub, mie))
                n += 1
        os.replace(tmp, file)
    except OSError as e:
        print(f"Elenco per l'app NON consegnato: {e}")
        return
    print(f"Elenco per l'app: {file}  ({n} file)")


if __name__ == "__main__":
    main()
