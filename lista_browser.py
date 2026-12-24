"""Genera data/browser.csv: i file dell'archivio che nel browser non si vedono o non si sentono.

Si apre in Excel (separatore ";") e lo possono leggere altri programmi. 

Uso:  python lista_browser.py
"""
import csv
from pathlib import Path

from analyze import load_all, load_dischi

FILE = Path(__file__).resolve().parent / "data" / "browser.csv"
COLUMNS = ["Browser", "Motivo", "Azione consigliata", "Libreria", "Percorso", "Dimensione (MB)"]
ORDER = ("audio o contenitore", "da ricodificare", "da gestire a mano")


def main():
    out = []
    for r in load_all():
        if r["browser"] != "pronto":
            why = ", ".join(r.get("browser_why") or []) or "file illeggibile"
            out.append((r["browser"], why, r["action"].replace("gia'", "già"), r["library"], r["path"], r["size"]))
    for path, library, size in load_dischi():
        out.append(("da gestire a mano", "immagine di un disco", "Estrarre il video a mano", library, path, size))
    out.sort(key=lambda x: (ORDER.index(x[0]), x[3], x[4].lower()))
    with open(FILE, "w", newline="", encoding="utf-8-sig", errors="backslashreplace") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(COLUMNS)
        w.writerows((*x[:5], f"{x[5] / 2**20:.1f}".replace(".", ",")) for x in out)
    print(f"Elenco per il browser: {FILE}  ({len(out)} file)")


if __name__ == "__main__":
    main()
