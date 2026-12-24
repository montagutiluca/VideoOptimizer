"""Registro delle conversioni: registro_conversioni.csv nella cartella del progetto.

Una riga per ogni file elaborato (conversione, remux, errore) e per ogni originale
sostituito nell'archivio. CSV con separatore ";" e decimali con la virgola: si apre
direttamente in Excel. La scheda "Registro" dell'interfaccia lo legge e ne fa i totali.
"""
import csv
import os
import shutil
import threading
import time
from pathlib import Path

from percorsi import normale

FILE = Path(__file__).resolve().parent / "registro_conversioni.csv"
COLUMNS = ["Data e ora", "Operazione", "File di origine", "File risultante", "Esito", "Encoder", "Qualità (q)",
           "Originale (MB)", "Nuovo (MB)", "Risparmiato (MB)", "Tempo impiegato (s)", "Durata video (s)", "Note", "VMAF medio", "Scena peggiore"]
_lock = threading.Lock()


def _mb(b):
    return f"{b / 2**20:.1f}".replace(".", ",") if b is not None else ""


def _num(x):
    return f"{x:.0f}" if x is not None else ""


def _voto(x):
    return f"{x:.1f}".replace(".", ",") if isinstance(x, (int, float)) else ""


def _aggiorna_colonne():
    """Porta un registro di una versione precedente alle colonne di oggi, dopo averne fatto una copia."""
    try:
        try:
            FILE.read_text(encoding="utf-8-sig")
            codifica = "utf-8-sig"
        except UnicodeDecodeError:  # risalvato da Excel come CSV semplice
            codifica = "cp1252"
        with open(FILE, encoding=codifica, errors="replace", newline="") as f:
            r = csv.reader(f, delimiter=";")
            if len(next(r, COLUMNS)) >= len(COLUMNS) and codifica == "utf-8-sig":
                return
            righe = [x + [""] * (len(COLUMNS) - len(x)) for x in r]
        copia = FILE.parent / "data" / "registro_prima_1.6.csv"
        copia.parent.mkdir(exist_ok=True)
        if not copia.exists():
            shutil.copy2(FILE, copia)
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f, delimiter=";").writerows([COLUMNS, *righe])
        os.replace(tmp, FILE)
    except (OSError, csv.Error):  # aperto in Excel: la riga si aggiunge comunque e le colonne si aggiornano la prossima volta
        FILE.with_suffix(".tmp").unlink(missing_ok=True)


def scrivi(operazione, origine, risultante, esito, orig_bytes=None, new_bytes=None, secs=None,
           encoder="", q="", durata=None, note="", quando=None, vmaf=None, scena=None):
    saved = (orig_bytes - new_bytes) if orig_bytes and new_bytes else None
    row = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(quando or time.time())), operazione, normale(origine),
           normale(risultante or ""), esito, encoder, q, _mb(orig_bytes), _mb(new_bytes), _mb(saved), _num(secs),
           _num(durata), note, _voto(vmaf), _voto(scena)]
    with _lock:
        new = not FILE.exists()
        if not new:
            _aggiorna_colonne()
        for attempt in range(10):  # Excel puo' tenere il file aperto: si riprova per qualche secondo
            try:
                with open(FILE, "a", newline="", encoding="utf-8-sig" if new else "utf-8",
                          errors="backslashreplace") as f:
                    w = csv.writer(f, delimiter=";")
                    if new:
                        w.writerow(COLUMNS)
                    w.writerow(row)
                return True
            except PermissionError:
                time.sleep(1)
    return False


def leggi():
    if not FILE.exists():
        return []
    with open(FILE, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def num(s):
    try:
        return float((s or "").replace(",", "."))
    except ValueError:
        return 0.0
