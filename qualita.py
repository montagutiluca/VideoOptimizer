"""Controllo completo della qualita' di un file ricodificato.

La ricerca della qualita' guarda solo tre spezzoni: una scena difficile altrove puo' uscire rovinata.
Qui si misura il file intero e si giudicano la media e la scena peggiore (due secondi consecutivi). Se non basta si
rifa' il file una sola volta con una qualita' cercata proprio sulle scene peggiori.
I punteggi stanno in data/qualita.json, legati a percorso e dimensione del file prodotto: un file rifatto non eredita
ne' l'avviso ne' l'accettazione. Le accettazioni stanno in un file a parte, perche' le scrive l'interfaccia
mentre la conversione, che e' un altro processo, puo' stare scrivendo i punteggi.
"""
import json
import math
import os
import threading
import time
from collections import namedtuple
from pathlib import Path

import core
from core import SCENA_SEC, scene
from percorsi import esteso, normale

FILE = Path(__file__).resolve().parent / "data" / "qualita.json"
MEDIA_MIN = 94.0     # gli spezzoni puntano a 95 e sovrastimano un po' il file intero
SCENA_MIN = 85.0
PASSO = 5            # si misura un fotogramma ogni 5
MARGINE_SCENA = 1.0  # sulle scene estratte si chiede qualcosa in piu' del limite
VMAF_PER_Q = 0.5     # quanto cambia almeno la media con un punto di q (misurato: 0,5-0,75)
OK, SOTTO, IGNOTA = "ok", "sotto il limite", "non misurata"

_misure = threading.Semaphore(2)  # di piu' non accelera: satura CPU e rete
_lock = threading.Lock()

Esito = namedtuple("Esito", "tenere q misura stato tentativi motivo file")


# ----------------------------------------------------------------- misura
def peggiori(punteggi, durata, n=3, lunghezza=10):
    """Inizio (in secondi) delle n scene peggiori, senza sovrapposizioni e dentro il video."""
    ultimo = max(0.0, durata - lunghezza)
    out = []
    for t, _ in sorted(punteggi, key=lambda x: x[1]):
        inizio = max(0.0, min(t + SCENA_SEC / 2 - lunghezza / 2, ultimo))
        if all(abs(inizio - a) >= lunghezza for a in out):
            out.append(inizio)
            if len(out) == n:
                break
    return out


def buona(m):
    return "errore" not in m and m["media"] >= MEDIA_MIN and m["peggiore"] >= SCENA_MIN


def misura(out, src, info, deint, cartella, nome, abort=None):
    """Confronta il file prodotto con l'originale: media, scena peggiore e suo istante, oppure {"errore": ...}."""
    v = core.main_video(info)
    fps = core.parse_fps(v)

    def prova(per_tempo):
        r = core.vmaf(out, src, cartella, f"{nome}.json", pre_ref=deint, subsample=PASSO, ref_stream=v["index"],
                      abort=abort, threads=10, conta=True, per_tempo=per_tempo)
        if "error" in r or not r["frames"]:
            return r, {"errore": "misura non riuscita"}
        s = scene(r["frames"], fps, PASSO)
        t, p = min(s, key=lambda x: x[1])
        return r, {"media": r["mean"], "peggiore": round(p, 1), "istante": round(t, 1), "scene": s}

    with _misure:
        r, m = prova(None)
        if "errore" in m:
            return m
        nuovi, vecchi = r["contati"]
        if nuovi == vecchi or buona(m):
            return m
        # Fotogrammi mancanti (tipico dei vecchi DivX): per numero il confronto scivola, si riallinea per tempo.
        # Uno o due possono mancare in fondo, senza che c'entri il punteggio: allora vale il migliore dei due confronti.
        prima = m
        _, m = prova(fps)
        if abs(nuovi - vecchi) <= 2:
            return prima if "errore" in m or m["peggiore"] < prima["peggiore"] else m
    return m if buona(m) else {"errore": "fotogrammi diversi dall'originale"}


# --------------------------------------------------------------- decisione
def conviene(kbps_prova, r, durata, min_saving):
    """Falso solo se gli spezzoni dicono chiaramente che il risparmio non basta: nel dubbio si codifica."""
    vecchio, peso = r.get("video_kbps"), r.get("size")
    if not (vecchio and peso and durata and kbps_prova):
        return True
    return (vecchio - kbps_prova) * durata * 125 / peso >= min_saving - 0.05


def massimo(m, q, minimo):
    """La q piu' alta da provare per rifare il file, mai sotto il minimo dell'encoder."""
    return max(minimo, q - max(1, math.ceil((MEDIA_MIN + 0.5 - m["media"]) / VMAF_PER_Q) if m["media"] < MEDIA_MIN else 1))


def codifica_controllata(codifica, misura, cerca, scarta, q, bloccato, hdr):
    """Codifica, misura e, se una scena e' rovinata, rifa' il file una sola volta.

    codifica(q) -> file; misura(file) -> punteggi; cerca(punteggi, q) -> (q nuova, basta?);
    scarta(file) -> vero se il risparmio non basta. bloccato: l'originale non si legge, qualcosa va tenuto comunque.
    """
    f = codifica(q)
    if scarta(f):
        return Esito(False, q, None, "", 1, "risparmio", f)
    m = misura(f)
    if "errore" in m:
        return Esito(True, q, m, IGNOTA, 1, m["errore"], f)
    if hdr or buona(m):  # con l'HDR il punteggio e' meno attendibile: si registra e basta
        return Esito(True, q, m, OK, 1, "", f)
    try:
        q2, basta = cerca(m, q)
        if q2 >= q or (not basta and not bloccato):
            return Esito(bloccato, q, m, SOTTO, 1, "qualità", f)
        f2 = codifica(q2)
        if scarta(f2):
            return Esito(False, q2, None, "", 2, "risparmio", f2)
        m2 = misura(f2)
    except Exception as e:  # la seconda prova non e' riuscita: la prima resta valida, con il suo avviso
        print(f"seconda codifica non riuscita: {e}", flush=True)
        return Esito(bloccato, q, m, SOTTO, 1, "qualità", f)
    if "errore" in m2:
        return Esito(True, q2, m2, IGNOTA, 2, m2["errore"], f2)
    if buona(m2):
        return Esito(True, q2, m2, OK, 2, "", f2)
    if not bloccato:
        return Esito(False, q2, m2, SOTTO, 2, "qualità", f2)
    if (m2["peggiore"], m2["media"]) >= (m["peggiore"], m["media"]):
        return Esito(True, q2, m2, SOTTO, 2, "qualità", f2)
    return Esito(True, q, m, SOTTO, 2, "qualità", f)


# ---------------------------------------------------------------- archivio
def _accettati():
    return FILE.with_name("qualita_accettati.json")


def _leggi(p):
    """Contenuto dell'archivio. Se c'e' ma non si legge e' un errore: trattarlo come vuoto farebbe sparire gli avvisi."""
    for k in range(8):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
            break
        except FileNotFoundError:
            return {}
        except ValueError:
            break
        except OSError:  # l'altro processo lo sta sostituendo
            time.sleep(0.05)
    raise OSError(f"punteggi della qualità illeggibili: data/{p.name}")


def _scrivi(p, d):
    p.parent.mkdir(exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, indent=0, sort_keys=True), encoding="utf-8")
    for k in range(10):  # l'altro processo puo' stare leggendo
        try:
            os.replace(tmp, p)
            return
        except OSError:
            if k == 9:
                raise
            time.sleep(0.05 * (k + 1))


def _percorso(out):
    return os.path.normcase(normale(out)) + "|"


def chiave(out, peso=None):
    """peso: dimensione gia' nota, per non rileggere il file."""
    try:
        return f"{_percorso(out)}{esteso(out).stat().st_size if peso is None else peso}"
    except OSError:
        return None


def carica():
    """Tutti i punteggi: {chiave: voce}, con "accettato" dove l'utente ha detto di si'."""
    d, a = _leggi(FILE), _leggi(_accettati())
    return {k: {**v, "accettato": k in a} for k, v in d.items() if isinstance(v, dict)}


def _senza(d, out):
    pre = _percorso(out)
    return {k: v for k, v in d.items() if not k.startswith(pre)}


def salva(out, m, stato, peso=None, origine=None):
    k = chiave(out, peso)
    if not k:
        return
    with _lock:
        d = _senza(_leggi(FILE), out)
        d[k] = {"stato": stato, "file": normale(out), "origine": normale(origine) if origine else "", **{x: m[x] for x in ("media", "peggiore", "istante", "errore") if x in (m or {})}}
        _scrivi(FILE, d)


def voce(out, tutte=None, peso=None):
    k = chiave(out, peso)
    return (carica() if tutte is None else tutte).get(k) if k else None


def bloccata(out, tutte=None, peso=None):
    """Vero se il file ha un avviso che l'utente non ha ancora accettato."""
    v = voce(out, tutte, peso)
    return bool(v) and v.get("stato") != OK and not v.get("accettato")


def avvisi(cartella):
    """Voci non ancora accettate dei file che stanno nella cartella, in ordine di nome."""
    pre = os.path.normcase(normale(Path(cartella).resolve())).rstrip("\\/") + os.sep
    v = [x for k, x in carica().items() if k.startswith(pre) and x.get("stato") != OK and not x["accettato"] and k == chiave(x.get("file", ""))]
    return sorted(v, key=lambda x: x["file"].casefold())


def accetta(out):
    k = chiave(out)
    if k:
        with _lock:
            _scrivi(_accettati(), {**_senza(_leggi(_accettati()), out), k: time.strftime("%Y-%m-%d %H:%M")})


def togli(out):
    with _lock:
        for p in (FILE, _accettati()):
            d = _leggi(p)
            if d and len(n := _senza(d, out)) != len(d):
                _scrivi(p, n)
