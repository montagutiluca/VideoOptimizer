"""Scansione dell'archivio video con ffprobe.

Legge config.json, percorre le librerie e salva l'output di ffprobe di ogni
file in data/inventory.db (SQLite). Le esecuzioni successive sono
incrementali: un file gia' scansionato con stessa dimensione e data di
modifica non viene riletto.

Uso:  python scan_library.py [--rescan]
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import settings
from percorsi import esteso, normale

DISCHI = {".iso"}
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DB_PATH = DATA / "inventory.db"


def load_config():
    cfg = settings.load_config()
    cfg["ffprobe"] = settings.ffprobe_path(cfg)
    return cfg


def open_db():
    DATA.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.execute(
        """CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY,
            library TEXT, content TEXT, root TEXT,
            size INTEGER, mtime REAL,
            probe TEXT, error TEXT, scanned_at REAL, seen_at REAL)"""
    )
    # Le immagini di dischi non sono video: si elencano a parte, senza leggerle.
    con.execute("CREATE TABLE IF NOT EXISTS dischi (path TEXT PRIMARY KEY, library TEXT, root TEXT, size INTEGER, seen_at REAL)")
    return con


def walk(root, exts, skip_dirs):
    """Genera i file video sotto root, saltando le cartelle di sistema del NAS."""
    skip = {s.lower() for s in skip_dirs}
    for dirpath, dirnames, filenames in os.walk(esteso(root), onerror=lambda e: print(f"  ! {e}", flush=True)):
        dirnames[:] = [d for d in dirnames if d.lower() not in skip and not d.startswith(".@")]
        for name in filenames:
            if Path(name).suffix.lower() in exts:
                yield normale(os.path.join(dirpath, name))


def probe(ffprobe, path):
    cmd = [ffprobe, "-v", "error", "-hide_banner", "-print_format", "json",
           "-show_format", "-show_streams", str(esteso(path))]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=180,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return None, "timeout ffprobe"
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0 or not out.strip():
        return None, (r.stderr.decode("utf-8", "replace").strip() or f"exit {r.returncode}")[:500]
    try:
        data = json.loads(out)
    except json.JSONDecodeError as e:
        return None, f"json: {e}"
    return json.dumps(data, ensure_ascii=False), None


def main():
    rescan = "--rescan" in sys.argv
    cfg = load_config()
    exts = {e.lower() for e in cfg["video_extensions"]}
    con = open_db()
    lock = threading.Lock()
    run_started = time.time()

    known = {row[0]: (row[1], row[2], row[3])
             for row in con.execute("SELECT path, size, mtime, error FROM files")}

    todo = []
    total_found = 0
    reached = []   # radici lette davvero: solo li' un file mancante e' un file sparito
    for lib in cfg["libraries"]:
        root = lib["path"]
        print(f"Elenco file in {root} ...", flush=True)
        if not os.path.isdir(root):
            print("  ! cartella non raggiungibile, saltata (i suoi dati restano nell'inventario)", flush=True)
            continue
        reached.append(root)
        n = 0
        for p in walk(root, exts | DISCHI, cfg["skip_dirs"]):
            disco = Path(p).suffix.lower() not in exts
            n += not disco
            try:
                st = os.stat(esteso(p))
            except OSError as e:
                print(f"  ! {p}: {e}", flush=True)
                continue
            if disco:
                con.execute("INSERT OR REPLACE INTO dischi VALUES(?,?,?,?,?)", (p, lib["name"], root, st.st_size, run_started))
                continue
            prev = known.get(p)
            con.execute(
                "INSERT INTO files(path, library, content, root, size, mtime, seen_at) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET library=excluded.library, content=excluded.content, "
                "root=excluded.root, seen_at=excluded.seen_at",
                (p, lib["name"], lib["content"], root, st.st_size, st.st_mtime, run_started),
            )
            if rescan or prev is None or prev[0] != st.st_size or abs((prev[1] or 0) - st.st_mtime) > 1 or prev[2]:
                todo.append((p, st.st_size, st.st_mtime))
        con.commit()
        total_found += n
        print(f"  {n} file video", flush=True)

    # File spariti da una cartella letta, o di percorsi tolti dalla configurazione: fuori dall'inventario.
    # Le cartelle non raggiungibili (NAS spento) non perdono i loro dati.
    configured = [lib["path"] for lib in cfg["libraries"]]
    gone = 0
    for root in reached:
        gone += con.execute("DELETE FROM files WHERE root=? AND (seen_at IS NULL OR seen_at < ?)",
                            (root, run_started)).rowcount
        con.execute("DELETE FROM dischi WHERE root=? AND seen_at < ?", (root, run_started))
    q = ",".join("?" * len(configured)) or "''"
    gone += con.execute(f"DELETE FROM files WHERE root NOT IN ({q})", configured).rowcount
    con.execute(f"DELETE FROM dischi WHERE root NOT IN ({q})", configured)
    con.commit()
    print(f"\nTotale: {total_found} file, da analizzare: {len(todo)}, rimossi dall'inventario: {gone}", flush=True)

    done = 0
    errors = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=cfg.get("workers", 8)) as pool:
        futs = {pool.submit(probe, cfg["ffprobe"], p): (p, size, mtime) for p, size, mtime in todo}
        for fut in as_completed(futs):
            p, size, mtime = futs[fut]
            data, err = fut.result()
            with lock:
                con.execute(
                    "UPDATE files SET size=?, mtime=?, probe=?, error=?, scanned_at=? WHERE path=?",
                    (size, mtime, data, err, time.time(), p),
                )
                done += 1
                errors += bool(err)
                if done % 100 == 0 or done == len(todo):
                    con.commit()
                    rate = done / max(time.time() - t0, 0.001)
                    eta = (len(todo) - done) / max(rate, 0.001)
                    print(f"  {done}/{len(todo)}  ({rate:.1f} file/s, errori {errors}, ETA {eta/60:.1f} min)", flush=True)
    con.commit()
    con.close()
    print(f"\nScansione completata in {(time.time()-run_started)/60:.1f} min. Errori: {errors}", flush=True)


if __name__ == "__main__":
    main()
