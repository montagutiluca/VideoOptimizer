"""VideoOptimizer: interfaccia grafica (italiano e inglese, tema chiaro e scuro).

Ciclo di lavoro su una cartella, mostrato in alto nella scheda Converti come quattro passaggi:
  1. Analizza origine: legge i video con ffprobe; la tabella sotto mostra categoria e risparmio stimato;
  2. Converti: da A a B (processo separato, sopravvive alla chiusura della finestra);
  3. Verifica destinazione: controlla i file prodotti (colonna Verifica della stessa tabella);
  4. Sostituisci originali: manda gli originali nel Cestino e mette al loro posto i file convertiti;
poi la rilettura dell'origine mostra i file come gia' ottimizzati.
Le tabelle si ordinano con un clic sull'intestazione e si filtrano con il clic destro.
"""
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

VERSION = "1.6.0"
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import settings  # noqa: E402  (config.json personale, creato da config.example.json)
import i18n  # noqa: E402
from i18n import tr, tx  # noqa: E402
from percorsi import messaggio  # noqa: E402

STATE = ROOT / "stato"
STATE.mkdir(exist_ok=True)
SETTINGS = STATE / "gui_settings.json"
PY = str(Path(sys.executable).with_name("python.exe"))
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
POLL_MS = 1000


# ------------------------------------------------------------------ utilita'
def pid_alive(pid):
    if not pid:
        return False
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259  # STILL_ACTIVE


def read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def size(b):
    if b is None:
        return ""
    if -2**19 < b < 0:  # mezzo MB in meno non e' "-0 MB"
        b = 0
    return i18n.num_sep(f"{b / 2**30:.2f} GB") if b >= 2**30 else f"{b / 2**20:.0f} MB"


def dur(s):
    if s is None or s < 0:
        return "–"
    s = int(s)
    h, m = divmod(s // 60, 60)
    return f"{h} h {m:02d} min" if h else f"{m} min {s % 60:02d} s"


def pct(new, old):
    return f"{1 - new / old + 0.0:.0%}".replace("-0%", "0%") if new and old else ""


def same_path(a, b):
    try:
        return bool(a and b) and Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def start_job(name, args):
    out = open(STATE / f"{name}.out", "w", encoding="utf-8")
    # uscita in UTF-8: un nome con caratteri fuori dall'alfabeto di Windows non deve fermare il processo
    env = {**os.environ, "PYTHONIOENCODING": "utf-8:backslashreplace"}
    p = subprocess.Popen([PY, "-u", *args], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, env=env,
                         creationflags=NOWIN | subprocess.CREATE_NEW_PROCESS_GROUP)
    (STATE / f"{name}.pid").write_text(str(p.pid))
    return p.pid


def job_pid(name):
    st = read_json(STATE / f"{name}_status.json")
    for pid in (st.get("pid"), (STATE / f"{name}.pid").read_text().strip() if (STATE / f"{name}.pid").exists() else None):
        if pid and pid_alive(pid):
            return int(pid)
    return None


def kill_job(name):
    pid = job_pid(name)
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NOWIN)
    p = STATE / f"{name}_status.json"
    st = read_json(p)
    if st:  # resta in italiano nel file di stato; tx() lo traduce quando si mostra
        st.update(state="interrotto", current=None, currents=[],
                  message="Interrotto dall'utente. Riavviando riprende dai file non completati.")
        p.write_text(json.dumps(st), encoding="utf-8")


def tail(p, n=12):
    try:
        return "\n".join(Path(p).read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return ""


class Operation:
    """Lavoro breve eseguito in un thread della finestra (analisi, verifica, sostituzione)."""

    def __init__(self):
        self.name = None
        self.text = ""
        self.frac = 0.0
        self.results = queue.Queue()

    @property
    def busy(self):
        return self.name is not None

    def run(self, name, fn, on_done):
        if self.busy:
            return False
        self.name, self.text, self.frac = name, f"{name}…", 0.0

        def progress(done, total, label):
            self.frac = done / total if total else 0
            self.text = f"{name}: {label}"

        def body():
            try:
                res, err = fn(progress), None
            except Exception as e:
                res, err = None, e
            self.results.put((on_done, res, err))
        threading.Thread(target=body, daemon=True).start()
        return True

    def poll(self):
        while not self.results.empty():
            on_done, res, err = self.results.get()
            self.name = None
            on_done(res, err)


# ------------------------------------------------------------------- stile
# Due palette con gli stessi nomi (token): i widget usano solo i nomi, mai i colori diretti.
# Contrasto del testo normale >= 4,5:1 su sfondo e riquadri in entrambi i temi.
THEMES = {
    "light": {
        "bg": "#f3f3f3", "card": "#ffffff", "border": "#d9d9d9", "text": "#1b1b1b", "muted": "#5c5c5c",
        "accent": "#0f6cbd", "accent_hover": "#115ea3", "accent_bg": "#e8f1fb", "bar": "#79b4ea",
        "success": "#0e700e", "success_bg": "#e5f3e2", "success_border": "#9ccf96",
        "danger": "#c42b1c", "danger_bg": "#fdecee", "danger_pressed": "#f9d6da",
        "warn_bg": "#fff4ce", "tile": "#ececec", "disabled": "#9a9a9a",
        "on_accent": "#ffffff", "accent_disabled": "#b9d0e8", "on_accent_disabled": "#ffffff",
        "hover": "#f4f4f4", "pressed": "#e3e3e3", "chip_hover": "#e7e7e7", "tab_hover": "#eaeaea",
        "select": "#cfe3f7", "heading": "#f7f7f7", "heading_hover": "#eeeeee",
    },
    "dark": {
        "bg": "#202020", "card": "#2b2b2b", "border": "#454545", "text": "#f3f3f3", "muted": "#b8b8b8",
        "accent": "#60cdff", "accent_hover": "#4fb6e6", "accent_bg": "#1d3646", "bar": "#2f6fa3",
        "success": "#6ccb5f", "success_bg": "#1e3a1c", "success_border": "#3f7a38",
        "danger": "#ff99a4", "danger_bg": "#43262a", "danger_pressed": "#5a3036",
        "warn_bg": "#433519", "tile": "#333333", "disabled": "#7a7a7a",
        "on_accent": "#002233", "accent_disabled": "#2b4a5e", "on_accent_disabled": "#8fa9ba",
        "hover": "#323232", "pressed": "#3a3a3a", "chip_hover": "#383838", "tab_hover": "#2a2a2a",
        "select": "#2c4c66", "heading": "#262626", "heading_hover": "#303030",
    },
}
C = dict(THEMES["light"])  # palette attiva: si aggiorna sul posto quando cambia il tema
FONT = ("Segoe UI", 10)


def system_theme():
    """Tema delle app scelto in Windows (Impostazioni > Personalizzazione > Colori)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"


def dark_titlebar(win, dark):
    """Barra del titolo scura o chiara (Windows 10 20H1+ e 11)."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def apply_theme(root, name):
    """Cambia la palette attiva, ridisegna gli stili ttk e ricolora i widget tk classici."""
    old = dict(C)
    C.clear()
    C.update(THEMES[name])
    setup_style(root)
    rev = {}
    for k, v in old.items():  # colore vecchio -> token (il primo vince: "card" prima di "on_accent")
        rev.setdefault(v.lower(), k)
    stack = [root]
    while stack:
        w = stack.pop()
        stack.extend(w.winfo_children())
        if isinstance(w, ttk.Combobox):
            try:  # elenco a discesa gia' creato
                lb = f"{w.tk.call('ttk::combobox::PopdownWindow', w)}.f.l"
                w.tk.call(lb, "configure", "-background", C["card"], "-foreground", C["text"],
                          "-selectbackground", C["select"], "-selectforeground", C["text"])
            except tk.TclError:
                pass
        if hasattr(w, "retheme"):
            w.retheme()
        if isinstance(w, ttk.Widget) or w is root:  # la finestra principale la colora gia' setup_style
            continue
        for opt in ("background", "foreground", "highlightbackground", "highlightcolor", "insertbackground"):
            try:
                tok = rev.get(str(w.cget(opt)).lower())
            except tk.TclError:
                continue
            if tok:
                w.configure({opt: C[tok]})
    for w in [root] + [x for x in root.winfo_children() if isinstance(x, tk.Toplevel)]:
        dark_titlebar(w, name == "dark")


def setup_style(root):
    """Tema chiaro coerente con Windows 11: superfici neutre, un solo colore d'accento, rosso solo per le azioni distruttive."""
    import tkinter.font as tkfont
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        tkfont.nametofont(name).configure(family="Segoe UI", size=10)
    s = ttk.Style(root)
    if s.theme_use() != "clam":
        s.theme_use("clam")
    root.configure(background=C["bg"])
    s.configure(".", background=C["bg"], foreground=C["text"], bordercolor=C["border"], lightcolor=C["bg"],
                darkcolor=C["bg"], troughcolor=C["tile"], focuscolor=C["accent"], font=FONT,
                arrowcolor=C["muted"], indicatorbackground=C["card"], indicatorforeground=C["text"],
                selectbackground=C["select"], selectforeground=C["text"], insertcolor=C["text"])
    s.configure("Card.TFrame", background=C["card"], relief="solid", borderwidth=1)
    s.configure("Card.TLabel", background=C["card"])
    s.configure("CardMuted.TLabel", background=C["card"], foreground=C["muted"])
    # il tema clam ha colori propri per la casella: senza questi la crocetta resta nera anche sul fondo scuro
    # stati del tema clam (chiari di fabbrica): passaggio del mouse, disattivato, selezione senza focus
    s.map(".", background=[("disabled", C["bg"]), ("active", C["hover"])], foreground=[("disabled", C["disabled"])],
          selectbackground=[("!focus", C["select"])], selectforeground=[("!focus", C["text"])])
    s.configure("TCheckbutton", indicatorbackground=C["card"], indicatorforeground=C["text"],
                upperbordercolor=C["muted"], lowerbordercolor=C["muted"])
    s.map("TCheckbutton", indicatorbackground=[("pressed", C["pressed"]), ("disabled", C["bg"])],
          indicatorforeground=[("disabled", C["disabled"])])
    s.configure("Card.TCheckbutton", background=C["card"])
    s.map("Card.TCheckbutton", background=[("active", C["card"])])
    s.configure("Muted.TLabel", foreground=C["muted"])
    s.configure("Section.TLabel", font=("Segoe UI", 10, "bold"))
    s.configure("CardSection.TLabel", background=C["card"], font=("Segoe UI", 10, "bold"))
    s.configure("Status.TLabel", font=("Segoe UI", 10, "bold"))
    s.configure("Tile.TFrame", background=C["tile"])
    s.configure("TileKey.TLabel", background=C["tile"], foreground=C["muted"], font=("Segoe UI", 9))
    s.configure("TileVal.TLabel", background=C["tile"], font=("Segoe UI", 14, "bold"))
    s.configure("TButton", padding=(12, 5), background=C["card"], lightcolor=C["card"], darkcolor=C["card"])
    s.map("TButton", background=[("disabled", C["bg"]), ("pressed", C["pressed"]), ("active", C["hover"])],
          foreground=[("disabled", C["disabled"])], lightcolor=[("disabled", C["bg"])], darkcolor=[("disabled", C["bg"])])
    s.configure("Primary.TButton", background=C["accent"], foreground=C["on_accent"], bordercolor=C["accent"],
                lightcolor=C["accent"], darkcolor=C["accent"], font=("Segoe UI", 10, "bold"))
    s.map("Primary.TButton", background=[("disabled", C["accent_disabled"]), ("pressed", C["accent_hover"]), ("active", C["accent_hover"])],
          foreground=[("disabled", C["on_accent_disabled"])], bordercolor=[("disabled", C["accent_disabled"])],
          lightcolor=[("disabled", C["accent_disabled"]), ("active", C["accent_hover"])],
          darkcolor=[("disabled", C["accent_disabled"]), ("active", C["accent_hover"])])
    s.configure("Danger.TButton", foreground=C["danger"], bordercolor=C["danger"])
    s.map("Danger.TButton", background=[("disabled", C["bg"]), ("pressed", C["danger_pressed"]), ("active", C["danger_bg"])],
          foreground=[("disabled", C["disabled"])], bordercolor=[("disabled", C["border"])])
    s.configure("Link.TButton", background=C["card"], foreground=C["accent"], borderwidth=0, padding=(0, 2),
                lightcolor=C["card"], darkcolor=C["card"], bordercolor=C["card"])
    s.map("Link.TButton", background=[("active", C["card"]), ("pressed", C["card"])], foreground=[("active", C["accent_hover"])])
    s.configure("Chip.Toolbutton", padding=(10, 3), background=C["bg"], bordercolor=C["border"], relief="solid", borderwidth=1)
    s.map("Chip.Toolbutton", background=[("selected", C["accent_bg"]), ("active", C["chip_hover"])],
          foreground=[("selected", C["accent"])], bordercolor=[("selected", C["accent"])])
    s.configure("TNotebook", background=C["bg"], borderwidth=0, tabmargins=(10, 8, 10, 0))
    s.configure("TNotebook.Tab", padding=(16, 6), background=C["bg"], lightcolor=C["bg"], bordercolor=C["border"])
    s.map("TNotebook.Tab", background=[("selected", C["card"]), ("active", C["tab_hover"])],
          lightcolor=[("selected", C["card"])], font=[("selected", ("Segoe UI", 10, "bold"))])
    s.configure("Treeview", background=C["card"], fieldbackground=C["card"], rowheight=26, bordercolor=C["border"],
                lightcolor=C["card"], darkcolor=C["card"])
    s.map("Treeview", background=[("selected", C["select"])], foreground=[("selected", C["text"])])
    s.configure("Treeview.Heading", background=C["heading"], foreground=C["muted"], padding=(6, 4), relief="flat",
                lightcolor=C["heading"], darkcolor=C["border"])
    s.map("Treeview.Heading", background=[("active", C["heading_hover"])])
    for w in ("TEntry", "TCombobox", "TSpinbox"):
        s.configure(w, fieldbackground=C["card"], padding=4, lightcolor=C["card"], darkcolor=C["card"],
                    arrowcolor=C["muted"], background=C["card"])
        s.map(w, bordercolor=[("focus", C["accent"])], lightcolor=[("focus", C["accent"])],
              background=[("pressed", C["pressed"]), ("active", C["hover"]), ("readonly", C["card"])],
              arrowcolor=[("disabled", C["disabled"])])
    s.map("TCombobox", fieldbackground=[("readonly", C["card"])], selectbackground=[("readonly", C["card"])],
          selectforeground=[("readonly", C["text"])])
    s.configure("Horizontal.TProgressbar", background=C["bar"], troughcolor=C["tile"], bordercolor=C["tile"],
                lightcolor=C["bar"], darkcolor=C["bar"])
    s.configure("TLabelframe", background=C["bg"])
    s.configure("TLabelframe.Label", background=C["bg"], font=("Segoe UI", 10, "bold"))
    s.configure("Theme.TButton", padding=(10, 3))
    s.configure("LinkBg.TButton", background=C["bg"], foreground=C["accent"], borderwidth=0, padding=(0, 2),
                lightcolor=C["bg"], darkcolor=C["bg"], bordercolor=C["bg"])
    s.map("LinkBg.TButton", background=[("active", C["bg"]), ("pressed", C["bg"])], foreground=[("active", C["accent_hover"])])
    # selettore della lingua: due pulsanti uniti, quello attivo evidenziato come i filtri rapidi
    s.configure("Lang.Toolbutton", padding=(8, 3), background=C["bg"], bordercolor=C["border"], relief="solid",
                borderwidth=1, font=("Segoe UI", 9, "bold"), foreground=C["muted"])
    s.map("Lang.Toolbutton", background=[("selected", C["accent_bg"]), ("active", C["chip_hover"])],
          foreground=[("selected", C["accent"])], bordercolor=[("selected", C["accent"])])
    root.option_add("*TCombobox*Listbox.background", C["card"])
    root.option_add("*TCombobox*Listbox.foreground", C["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", C["select"])
    root.option_add("*TCombobox*Listbox.selectForeground", C["text"])


def card(master, padding=(14, 10)):
    """Riquadro bianco con bordo sottile, contenuto in un frame interno con margini."""
    outer = ttk.Frame(master, style="Card.TFrame")
    inner = ttk.Frame(outer, style="Card.TFrame", padding=padding, borderwidth=0)
    inner.pack(fill="both", expand=True, padx=1, pady=1)
    return outer, inner



class Tiles(ttk.Frame):
    """Riga di riquadri con un numero grande e la sua etichetta."""

    def __init__(self, master, items):
        super().__init__(master)
        self.vals = {}
        for k, (key, label) in enumerate(items):
            f = ttk.Frame(self, style="Tile.TFrame", padding=(12, 6))
            f.grid(row=0, column=k, sticky="we", padx=(0 if k == 0 else 8, 0))
            self.columnconfigure(k, weight=1, uniform="tile")
            ttk.Label(f, text=label, style="TileKey.TLabel").pack(anchor="w")
            v = ttk.Label(f, text="–", style="TileVal.TLabel")
            v.pack(anchor="w")
            self.vals[key] = v

    def set(self, **values):
        for k, v in values.items():
            if self.vals[k]["text"] != v:
                self.vals[k]["text"] = v


# ------------------------------------------------------------------ widget
class TextBar(tk.Canvas):
    """Barra di avanzamento con la percentuale scritta sopra."""

    def __init__(self, master, height=22, background=None):
        super().__init__(master, height=height, highlightthickness=0, background=C["tile"], bd=0)
        self.frac, self.text = 0.0, ""
        self.bind("<Configure>", lambda e: self._draw())

    def retheme(self):
        self.configure(background=C["tile"])
        self._draw()

    def set(self, frac, text=None):
        frac = max(0.0, min(1.0, frac or 0.0))
        text = f"{frac:.0%}" if text is None else text
        if (frac, text) != (self.frac, self.text):
            self.frac, self.text = frac, text
            self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if self.frac > 0:
            self.create_rectangle(0, 0, int(w * self.frac), h, fill=C["bar"], width=0)
        self.create_text(w // 2, h // 2, text=self.text, font=("Segoe UI", 9, "bold"), fill=C["text"])


_UNIT = {"GB": 2**30, "MB": 2**20, "kB": 2**10, "%": 1, "kbps": 1, "fps": 1}


def sort_key(v):
    """Chiave di ordinamento che capisce numeri, dimensioni, percentuali e durate; il testo resta testo."""
    s = str(v).strip()
    m = re.fullmatch(r"(-?\d+(?:[.,]\d+)?)\s*(GB|MB|kB|%)", s)
    if m:
        return (0, float(m[1].replace(",", ".")) * _UNIT[m[2]], "")
    if re.fullmatch(r"-?\d+", s):
        return (0, int(s), "")
    m = re.fullmatch(r"(?:(\d+) h )?(\d+) min(?: (\d+) s)?", s)
    if m:
        return (0, int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3] or 0), "")
    return (1, 0, s.casefold())


class FilterPopup(tk.Toplevel):
    """Filtro di una colonna, come in Excel: ordinamento, ricerca e valori da mostrare."""

    MAX = 500

    def __init__(self, table, col, x, y):
        super().__init__(table, background=C["border"])
        self.table, self.col = table, col
        self.overrideredirect(True)
        self.transient(table.winfo_toplevel())
        box = ttk.Frame(self, padding=10)
        box.pack(padx=1, pady=1, fill="both", expand=True)
        ttk.Label(box, text=tr("Filtro: {c}", c=tr(col)), style="Section.TLabel").pack(anchor="w")
        srt = ttk.Frame(box)
        srt.pack(fill="x", pady=(6, 6))
        ttk.Button(srt, text=tr("↑ Crescente"), command=lambda: self._sort(False)).pack(side="left")
        ttk.Button(srt, text=tr("↓ Decrescente"), command=lambda: self._sort(True)).pack(side="left", padx=(6, 0))
        self.q = tk.StringVar()
        e = ttk.Entry(box, textvariable=self.q, width=42)
        e.pack(fill="x")
        e.insert(0, "")
        self.q.trace_add("write", lambda *a: self._fill())
        lf = ttk.Frame(box)
        lf.pack(fill="both", expand=True, pady=(6, 0))
        self.lb = tk.Listbox(lf, selectmode="multiple", height=9, width=46, activestyle="none", exportselection=False,
                             background=C["card"], foreground=C["text"], selectbackground=C["select"],
                             selectforeground=C["text"], highlightthickness=1, highlightbackground=C["border"],
                             highlightcolor=C["accent"], relief="flat", borderwidth=0, font=("Segoe UI", 10))
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.lb.bind("<<ListboxSelect>>", self._sync)
        self.note = ttk.Label(box, text="", style="Muted.TLabel")
        self.note.pack(anchor="w")
        btn = ttk.Frame(box)
        btn.pack(fill="x", pady=(8, 0))
        ttk.Button(btn, text=tr("Seleziona tutto"), command=lambda: self._all(True)).pack(side="left")
        ttk.Button(btn, text=tr("Nessuno"), command=lambda: self._all(False)).pack(side="left", padx=(6, 0))
        ttk.Button(btn, text=tr("Applica"), style="Primary.TButton", command=self.apply).pack(side="right")
        ttk.Button(btn, text=tr("Annulla"), command=self.destroy).pack(side="right", padx=(0, 6))

        counts = {}
        for v in table.column_values(col):
            counts[v] = counts.get(v, 0) + 1
        self.values = sorted(counts, key=sort_key)
        self.counts = counts
        excl = table.filters.get(col, set())
        self.keep = {v: v not in excl for v in self.values}
        self.shown = []
        self._fill()
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.apply())
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        pos = f"+{max(0, min(x, sw - w - 8))}+{max(0, min(y, sh - h - 8))}"
        self.geometry(pos)
        self.after(15, lambda: self.winfo_exists() and self.geometry(pos))  # a volte Windows la mette in 0,0 alla comparsa
        self.grab_set()
        self.bind("<Button-1>", self._outside)  # un clic fuori chiude, come un menu
        e.focus_set()

    def _outside(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        if w is None or not (w is self or str(w).startswith(str(self) + ".")):
            self.destroy()

    def _label(self, v):
        return f"{'✓' if self.keep[v] else '   '}  {v or tr('(vuoto)')}   ({self.counts[v]})"

    def _match(self, v):
        q = self.q.get().strip().casefold()
        return not q or q in (v or tr("(vuoto)")).casefold()

    def _fill(self):
        self.lb.delete(0, "end")
        self.shown = [v for v in self.values if self._match(v)][:self.MAX]
        for k, v in enumerate(self.shown):
            self.lb.insert("end", self._label(v))
            if self.keep[v]:
                self.lb.selection_set(k)
        n = sum(1 for v in self.values if self._match(v))
        self.note["text"] = tr("Mostrati i primi {n} valori: usa la ricerca", n=self.MAX) if n > self.MAX else ""

    def _sync(self, _e=None):
        sel = set(self.lb.curselection())
        top = self.lb.yview()[0]
        for k, v in enumerate(self.shown):
            if self.keep[v] != (k in sel):
                self.keep[v] = k in sel
                self.lb.delete(k)
                self.lb.insert(k, self._label(v))
                if self.keep[v]:
                    self.lb.selection_set(k)
        self.lb.yview_moveto(top)

    def _all(self, on):
        for v in self.shown:
            self.keep[v] = on
        self._fill()

    def _sort(self, desc):
        self.table.set_sort(self.col, desc)
        self.destroy()

    def apply(self):
        self._sync()
        excl = {v for v in self.values if not self.keep[v] or not self._match(v)}
        self.table.set_filter(self.col, excl)
        self.destroy()


class FileTable(ttk.Frame):
    """Treeview che aggiorna solo le righe cambiate (regge migliaia di righe).

    Clic sull'intestazione: ordina (crescente, decrescente, ordine originale).
    Clic destro sull'intestazione: filtro della colonna. Barra con filtri attivi e "Rimuovi filtri".
    """

    def __init__(self, master, columns, widths, anchors=None, height=12, stretch=None, bar=None):
        super().__init__(master)
        self.columns = columns
        self.sort_col, self.sort_desc = None, False
        self.filters = {}  # colonna -> insieme dei valori nascosti
        self.all_rows = []
        # barra: filtri attivi a sinistra, suggerimento a destra (dentro "bar" se il chiamante ne passa una)
        top = bar or ttk.Frame(self)
        if bar is None:
            top.pack(fill="x", pady=(0, 4))
        self.hint = ttk.Label(top, text=tr("Clic sull'intestazione: ordina · clic destro: filtra"), style="Muted.TLabel")
        self.hint.pack(side="right")
        self.b_clear = ttk.Button(top, text=tr("Rimuovi filtri"), style="Link.TButton", command=self.clear_filters)
        self.f_lbl = ttk.Label(top, text="", style="Muted.TLabel")
        self.f_shown = False
        if bar is not None:  # su una barra esterna il link sta sul fondo, non sui riquadri
            self.b_clear.configure(style="LinkBg.TButton")

        outer = ttk.Frame(self, style="Card.TFrame")
        outer.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(outer, columns=columns, show="headings", height=height)
        stretch = stretch or {columns[1]}
        self.anchors = anchors or {}
        for c, w in zip(columns, widths):
            self.tree.heading(c, text=tr(c), anchor=self.anchors.get(c, "w"), command=lambda c=c: self.cycle_sort(c))
            self.tree.column(c, width=w, minwidth=36, anchor=self.anchors.get(c, "w"), stretch=c in stretch)
        sb = ttk.Scrollbar(outer, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
        sb.pack(side="right", fill="y", pady=1, padx=(0, 1))
        self.tree.bind("<Button-3>", self._right_click)
        self.rows = {}
        self.retheme()

    def retheme(self):
        for tag, bg, fg in (("in corso", C["accent_bg"], C["text"]), ("errore", C["danger_bg"], C["danger"]),
                            ("interrotto", C["danger_bg"], C["danger"]), ("ok", C["card"], C["text"]),
                            ("completato", C["card"], C["text"]), ("ricodificare", C["card"], C["text"]),
                            ("neutro", C["card"], C["text"]), ("grigio", C["card"], C["muted"]),
                            ("già presente", C["card"], C["muted"]), ("in attesa", C["card"], C["muted"])):
            self.tree.tag_configure(tag, background=bg, foreground=fg)

    # --- ordinamento e filtri
    def column_values(self, col):
        k = self.columns.index(col)
        return [str(vals[k]) for _, vals, _ in self.all_rows]

    def cycle_sort(self, col):
        if self.sort_col != col:
            self.set_sort(col, False)
        elif not self.sort_desc:
            self.set_sort(col, True)
        else:
            self.set_sort(None, False)

    def set_sort(self, col, desc):
        self.sort_col, self.sort_desc = col, desc
        self._render()

    def set_filter(self, col, excluded):
        if excluded:
            self.filters[col] = set(excluded)
        else:
            self.filters.pop(col, None)
        self._render()

    def clear_filters(self):
        self.filters.clear()
        self._render()

    def _right_click(self, e):
        if self.tree.identify_region(e.x, e.y) != "heading":
            return
        col = self.tree.identify_column(e.x)  # "#3"
        k = int(col[1:]) - 1
        if 0 <= k < len(self.columns):
            FilterPopup(self, self.columns[k], e.x_root, e.y_root + 8)

    def _headings(self):
        for c in self.columns:
            t = tr(c)
            if c == self.sort_col:
                t += " ↓" if self.sort_desc else " ↑"
            if c in self.filters:
                t += " ▼"
            if self.tree.heading(c, "text") != t:
                self.tree.heading(c, text=t)

    def update_rows(self, rows):
        """rows: lista di (iid, valori, tag), tutte; filtri e ordinamento si applicano qui."""
        # Tk altera i caratteri Unicode non validi: l'identificativo della riga deve restare uguale a se stesso
        self.all_rows = [(iid.encode("utf-8", "backslashreplace").decode("utf-8"), vals, tag) for iid, vals, tag in rows]
        self._render()

    def _render(self):
        rows = self.all_rows
        if self.filters:
            idx = [(self.columns.index(c), ex) for c, ex in self.filters.items()]
            rows = [r for r in rows if all(str(r[1][k]) not in ex for k, ex in idx)]
        if self.sort_col:
            k = self.columns.index(self.sort_col)
            full = [r for r in rows if str(r[1][k]).strip() not in ("", "–")]
            empty = [r for r in rows if str(r[1][k]).strip() in ("", "–")]  # i vuoti restano in fondo
            full.sort(key=lambda r: sort_key(r[1][k]), reverse=self.sort_desc)
            rows = full + empty
        self._apply(rows)
        self._headings()
        if self.filters:
            self.f_lbl["text"] = tr("Filtri: {cols}", cols=", ".join(tr(c) for c in self.columns if c in self.filters)) + \
                " · " + tr("{v} di {t} righe", v=len(rows), t=len(self.all_rows))
            if not self.f_shown:
                self.f_lbl.pack(side="left")
                self.b_clear.pack(side="left", padx=(8, 0))
                self.f_shown = True
        elif self.f_shown:
            self.f_lbl.pack_forget()
            self.b_clear.pack_forget()
            self.f_shown = False

    def _apply(self, rows):
        seen = set()
        for iid, values, tag in rows:
            seen.add(iid)
            if iid not in self.rows:
                self.tree.insert("", "end", iid=iid, values=values, tags=(tag,))
            elif self.rows[iid] != (values, tag):
                self.tree.item(iid, values=values, tags=(tag,))
            self.rows[iid] = (values, tag)
        for iid in list(self.rows):
            if iid not in seen:
                self.tree.delete(iid)
                del self.rows[iid]
        order = [r[0] for r in rows]
        if list(self.tree.get_children()) != order:
            for k, iid in enumerate(order):
                self.tree.move(iid, "", k)

    def see_tag(self, tag):
        for iid in self.tree.get_children():
            if self.rows[iid][1] == tag:
                self.tree.see(iid)
                return


class WorkerBox(ttk.Frame):
    """Una coda di lavoro: titolo, barra con %, nome del file e fase."""

    def __init__(self, master):
        super().__init__(master, style="Card.TFrame", padding=(10, 6))
        self.title = ttk.Label(self, text="", style="CardSection.TLabel")
        self.title.pack(anchor="w")
        self.bar = TextBar(self, height=20)
        self.bar.pack(fill="x", pady=(4, 3))
        self.name = ttk.Label(self, text="", width=1, style="Card.TLabel")
        self.name.pack(fill="x")
        self.detail = ttk.Label(self, text="", width=1, style="CardMuted.TLabel")
        self.detail.pack(fill="x")

    def set(self, title, c):
        self.title["text"] = title
        if c:
            self.bar.set(c.get("frac", 0))
            self.name["text"] = Path(c.get("name", "")).name
            since = tr("da {t}", t=dur(time.time() - c.get("file_started", time.time())))
            self.detail["text"] = f"{tx(c.get('detail', ''))} · {since}"
        else:
            self.bar.set(0, "")
            self.name["text"] = tr("in attesa")
            self.detail["text"] = ""


class Steps(ttk.Frame):
    """I quattro passaggi del ciclo, ciascuno con il suo stato; un clic avvia il passaggio."""

    @staticmethod
    def look(state):  # stato -> (sfondo del numero, colore del numero, bordo, simbolo)
        return {
            "done": (C["success_bg"], C["success"], C["success_border"], "✓"),
            "current": (C["accent"], C["on_accent"], C["accent"], None),
            "running": (C["accent_bg"], C["accent"], C["accent"], None),
            "error": (C["danger_bg"], C["danger"], C["danger"], "!"),
            "todo": (C["tile"], C["muted"], C["border"], None),
        }[state]

    def retheme(self):
        old, self.state = self.state, [None] * len(self.cells)
        for k, st in enumerate(old):
            if st:
                self.set(k, *st)

    def __init__(self, master, names, on_click):
        super().__init__(master)
        self.cells = []
        for k, name in enumerate(names):
            box = tk.Frame(self, background=C["card"], highlightthickness=1, highlightbackground=C["border"],
                           padx=10, pady=7, cursor="hand2")
            box.grid(row=0, column=k, sticky="we", padx=(0 if k == 0 else 8, 0))
            self.columnconfigure(k, weight=1, uniform="step")
            badge = tk.Label(box, text=str(k + 1), width=2, font=("Segoe UI", 10, "bold"))
            badge.pack(side="left", padx=(0, 10))
            txt = tk.Frame(box, background=C["card"])
            txt.pack(side="left", fill="x", expand=True)
            title = tk.Label(txt, text=name, background=C["card"], foreground=C["text"], font=("Segoe UI", 10, "bold"), anchor="w")
            title.pack(fill="x")
            sub = tk.Label(txt, text="", background=C["card"], foreground=C["muted"], font=("Segoe UI", 9), anchor="w")
            sub.pack(fill="x")
            for w in (box, badge, txt, title, sub):
                w.bind("<Button-1>", lambda e, k=k: on_click(k))
            self.cells.append((box, badge, sub, k + 1))
        self.state = [None] * len(names)

    def set(self, k, state, text):
        box, badge, sub, num = self.cells[k]
        if self.state[k] != (state, text):
            bg, fg, border, sym = self.look(state)
            badge.configure(background=bg, foreground=fg, text=sym or str(num))
            box.configure(highlightbackground=border, highlightthickness=2 if state == "current" else 1)
            sub.configure(text=text)
            self.state[k] = (state, text)


# ---------------------------------------------------------- scheda converti
ESITO = {  # stato -> testo della colonna Esito; icona e testo, non solo il colore
    "in corso": "◔ In corso", "in attesa": "○ In attesa", "errore": "✕ Errore", "già presente": "= Già presente",
    "interrotto": "✕ Interrotto",
}
FILTERS = (("tutti", "Tutti"), ("ricod", "Ricodifica"), ("remux", "Remux e copie"), ("altri", "Invariati"),
           ("err", "Errori"))
# scelte salvate in italiano (chiave) e mostrate nella lingua attiva
CONTENT_CHOICES = (("auto", "Automatico (dal percorso)"), ("animation", "Animazione"), ("live", "Live action"))
EFFICIENT_CHOICES = (("remux", "Remux in MKV"), ("copy", "Copia così com'è"), ("skip", "Salta"))
BROWSER_TEXT = {"pronto": "✓ Pronto", "audio o contenitore": "→ Audio o contenitore", "da ricodificare": "✕ Da ricodificare",
                "da gestire a mano": "? A mano"}
CATEGORY_GROUP = {"da ricodificare": "ricod", "remux in MKV": "remux", "già a posto": "altri",
                  "già ottimizzato": "altri", "errore lettura": "err"}


def esito(f):
    st = f.get("state", "")
    if st != "completato":
        return tr(ESITO.get(st, st))
    a = f.get("action", "")
    if a.startswith("ricodificato"):
        return tr("✓ Ricodificato")
    if a.startswith("remux"):
        return tr("→ Solo remux")
    if a.startswith("copiato"):
        return tr("→ Copiato")
    return tr("– Invariato")


def gruppo(f):
    if f.get("state") in ("in corso", "in attesa"):
        return "attesa"
    if f.get("state") in ("errore", "interrotto"):
        return "err"
    a = f.get("action", "")
    if f.get("state") == "completato" and a.startswith("ricodificato"):
        return "ricod"
    if a.startswith(("remux", "copiato")):
        return "remux"
    return "altri"


def check_text(chk):
    """Colonna Verifica: simbolo e testo."""
    if not chk:
        return ""
    if chk in ("ok", "sostituito"):
        return "✓ " + tx(chk)
    if chk.startswith("errore"):
        return "✕ " + tx(chk)
    return "– " + tx(chk)


def label_of(choices, key):
    return tr(dict(choices).get(key, choices[0][1]))


def key_of(choices, shown):
    for k, it in choices:
        if shown in (it, tr(it)):
            return k
    return choices[0][0]


class ConvertTab(ttk.Frame):
    NAME = "convert"
    STEP_NAMES = ("Analizza origine", "Converti", "Verifica destinazione", "Sostituisci originali")
    COLS = ("#", "File", "Browser", "Analisi", "Stima", "Esito", "Encoder", "Originale", "Nuovo", "Risparmio", "Qualità", "Verifica", "Note")

    def __init__(self, master, app, settings):
        super().__init__(master, padding=(14, 12))
        self.app, self.settings = app, settings
        self.next_step = 0

        # 1. passaggi
        self.steps = Steps(self, [tr(n) for n in self.STEP_NAMES], self.run_step)
        self.steps.pack(fill="x")

        # 2. cartelle e opzioni essenziali
        outer, form = card(self)
        outer.pack(fill="x", pady=(12, 0))
        self.src = tk.StringVar(value=settings.get("src", ""))
        self.dst = tk.StringVar(value=settings.get("dst", ""))
        for r, (lbl, var) in enumerate(((tr("Origine (A)"), self.src), (tr("Destinazione (B)"), self.dst))):
            ttk.Label(form, text=lbl, style="CardMuted.TLabel").grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
            ttk.Entry(form, textvariable=var).grid(row=r, column=1, columnspan=3, sticky="we", pady=3)
            ttk.Button(form, text=tr("Sfoglia…"), command=lambda v=var: self.browse(v)).grid(row=r, column=4, padx=(8, 0), pady=3)
        form.columnconfigure(3, weight=1)

        self.recursive = tk.BooleanVar(value=settings.get("recursive", True))
        self.extras = tk.BooleanVar(value=settings.get("extras", True))
        self.controllo = tk.BooleanVar(value=settings.get("controllo", True))
        self.efficient = tk.StringVar(value=label_of(EFFICIENT_CHOICES, key_of(EFFICIENT_CHOICES, settings.get("efficient", ""))))
        self.content = tk.StringVar(value=label_of(CONTENT_CHOICES, key_of(CONTENT_CHOICES, settings.get("content", ""))))
        self.target = tk.StringVar(value=settings.get("target", "95"))
        self.minsav = tk.StringVar(value=settings.get("minsav", "10"))
        self.parallel = tk.StringVar(value=settings.get("parallel", "4"))
        self.qsv = tk.BooleanVar(value=settings.get("qsv", True))

        ttk.Label(form, text=tr("Contenuto"), style="CardMuted.TLabel").grid(row=2, column=0, sticky="w", pady=(6, 3))
        row = ttk.Frame(form, style="Card.TFrame", borderwidth=0)
        row.grid(row=2, column=1, columnspan=4, sticky="we", pady=(6, 3))
        self.b_adv = ttk.Button(row, style="Link.TButton", command=self.toggle_advanced)
        self.b_adv.pack(side="right")  # per primo: con la finestra stretta resta intero
        ttk.Combobox(row, textvariable=self.content, state="readonly", width=22,
                     values=[tr(v) for _, v in CONTENT_CHOICES]).pack(side="left")
        ttk.Label(row, text=tr("File già efficienti"), style="CardMuted.TLabel").pack(side="left", padx=(12, 6))
        ttk.Combobox(row, textvariable=self.efficient, state="readonly", width=15,
                     values=[tr(v) for _, v in EFFICIENT_CHOICES]).pack(side="left")

        self.adv = ttk.Frame(form, style="Card.TFrame", borderwidth=0)
        checks = ttk.Frame(self.adv, style="Card.TFrame", borderwidth=0)
        checks.grid(row=0, column=0, columnspan=6, sticky="w")
        for text, var in (("Includi sottocartelle", self.recursive), ("Copia sottotitoli esterni e locandine", self.extras),
                          ("Usa anche la GPU Intel (Quick Sync)", self.qsv),
                          ("Controllo completo della qualità", self.controllo)):
            ttk.Checkbutton(checks, text=tr(text), variable=var, style="Card.TCheckbutton").pack(side="left", padx=(0, 18))
        for k, (lbl, w) in enumerate((
                ("Qualità minima (VMAF)", ttk.Spinbox(self.adv, from_=90, to=99, increment=0.5, textvariable=self.target, width=6)),
                ("Risparmio minimo (%)", ttk.Spinbox(self.adv, from_=0, to=50, increment=5, textvariable=self.minsav, width=6)),
                ("Codifiche NVENC in parallelo", ttk.Spinbox(self.adv, from_=1, to=4, increment=1, textvariable=self.parallel,
                                                             width=4, state="readonly")))):
            ttk.Label(self.adv, text=tr(lbl), style="CardMuted.TLabel").grid(row=1, column=k * 2, sticky="w", pady=(8, 0),
                                                                            padx=(0 if k == 0 else 20, 8))
            w.grid(row=1, column=k * 2 + 1, sticky="w", pady=(8, 0))
        self.show_adv = bool(settings.get("advanced", False))
        self._place_advanced()

        # 3. azioni: un solo pulsante principale, la sostituzione separata e in rosso
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(12, 0))
        self.b_main = ttk.Button(bar, style="Primary.TButton", command=lambda: self.run_step(self.next_step))
        self.b_main.pack(side="left")
        self.b_stop = ttk.Button(bar, text=tr("Ferma dopo i file in corso"), command=lambda: (STATE / "convert.stop").touch())
        self.b_kill = ttk.Button(bar, text=tr("Interrompi subito"), command=self.kill)
        self.b_dst = ttk.Button(bar, text=tr("Apri destinazione"), command=self.open_dst)
        self.b_dst.pack(side="left", padx=(8, 0))
        self.b_sub = ttk.Button(bar, command=self.subtitles)  # compare se l'analisi trova sottotitoli senza lingua
        self._sub_key = None
        self.b_qual = ttk.Button(bar, command=self.quality)  # compare se ci sono file con un avviso
        self._voti_key, self._voti, self._avvisi, self._avvisi_shown = None, {}, 0, 0
        self.b_replace = ttk.Button(bar, text=tr("Sostituisci originali…"), style="Danger.TButton", command=self.replace)
        self.b_replace.pack(side="right")
        self._stop_shown = False

        # 4. stato e riepilogo
        self.state_lbl = ttk.Label(self, text="", style="Status.TLabel")
        self.state_lbl.pack(anchor="w", pady=(12, 4))
        self.overall = TextBar(self, height=22)
        self.overall.pack(fill="x")
        self.tiles = Tiles(self, (("files", tr("File|riquadro")), ("orig", tr("Originali")), ("saved", tr("Risparmiato")),
                                  ("time", tr("Tempo")), ("err", tr("Errori"))))
        self.tiles.pack(fill="x", pady=(8, 0))
        self.wframe = ttk.Frame(self)
        self.wframe.pack(fill="x", pady=(8, 0))
        self.workers = [WorkerBox(self.wframe) for _ in range(5)]
        self._shown_workers = 0

        # 5. filtri rapidi e tabella unica: analisi, conversione e verifica di ogni file
        chips = ttk.Frame(self)
        chips.pack(fill="x", pady=(10, 6))
        self.filter = tk.StringVar(value="tutti")
        self.chips = {}
        for key, label in FILTERS:
            b = ttk.Radiobutton(chips, text=tr(label), value=key, variable=self.filter, style="Chip.Toolbutton",
                                command=lambda: self.refresh())
            b.pack(side="left", padx=(0, 6))
            self.chips[key] = (b, tr(label))
        ttk.Frame(chips, width=12).pack(side="left")
        self.table = FileTable(self, self.COLS, (40, 215, 140, 115, 70, 115, 100, 75, 70, 80, 120, 85, 200),
                               {c: "e" for c in ("#", "Stima", "Originale", "Nuovo", "Risparmio")},
                               stretch={"File", "Note"}, bar=chips)
        self.table.pack(fill="both", expand=True)

    # ---------------------------------------------------------- opzioni
    def _place_advanced(self):
        if self.show_adv:
            self.adv.grid(row=3, column=0, columnspan=5, sticky="we", pady=(8, 2))
        else:
            self.adv.grid_remove()
        self.b_adv["text"] = tr("▾ Nascondi opzioni avanzate") if self.show_adv else tr("▸ Opzioni avanzate")

    def toggle_advanced(self):
        self.show_adv = not self.show_adv
        self._place_advanced()
        self.save_settings()

    # ---------------------------------------------------------- azioni
    def run_step(self, k):
        if k is None:
            return
        if self.app.op.busy or job_pid(self.NAME):
            if k != 1:
                messagebox.showinfo(tr("Attendi"), tr("C'è già un'operazione in corso."))
            return
        (self.analyze_src, self.start, self.verify_dst, self.replace)[k]()

    def quality(self):
        def salvato():
            self._voti_key = None
            self.refresh()
        QualityDialog(self, self.dst.get().strip(), salvato)

    def _refresh_quality(self, dst):
        """Rilegge i punteggi solo quando cambiano i file che li contengono."""
        import qualita
        key = (dst, read_json(STATE / f"{self.NAME}_status.json").get("done_count"), *(p.stat().st_mtime_ns if p.exists() else 0 for p in (qualita.FILE, qualita.FILE.with_name("qualita_accettati.json"))))
        if key != self._voti_key:
            try:
                self._voti, self._avvisi = qualita.carica(), len(qualita.avvisi(dst)) if dst else 0
                self._voti_key = key
            except OSError:  # si riprova al prossimo giro; la sostituzione intanto si ferma da sola
                pass
        if self._avvisi != self._avvisi_shown:
            self._avvisi_shown = self._avvisi
            if self._avvisi:
                self.b_qual["text"] = tr("Qualità da controllare… ({n})", n=self._avvisi)
                self.b_qual.pack(side="left", padx=(8, 0), after=self.b_dst)
            else:
                self.b_qual.pack_forget()

    def browse(self, var):
        d = filedialog.askdirectory(initialdir=var.get() or None)
        if d:
            var.set(os.path.normpath(d))

    def open_dst(self):
        if self.dst.get() and Path(self.dst.get()).exists():
            os.startfile(self.dst.get())

    def subtitles(self):
        import ciclo
        import sottotitoli
        an = ciclo.carica()

        def salvato():
            self._sub_key = None
            consegna_elenco()
            self.refresh()
        SubtitleDialog(self, lambda: sottotitoli.da_analisi(an), salvato)

    def _refresh_subs(self, an, ok):
        key = (an.get("src"), an.get("scanned_at")) if ok else ()
        if key == self._sub_key:
            return
        self._sub_key = key
        import sottotitoli
        tracce = sottotitoli.da_analisi(an) if ok else []
        if tracce:
            n = sum(1 for t in tracce if not t["lingua"])
            self.b_sub["text"] = tr("Lingua sottotitoli… ({n})", n=n) if n else tr("Lingua sottotitoli…")
            self.b_sub.pack(side="left", padx=(8, 0), after=self.b_dst)
        else:
            self.b_sub.pack_forget()

    def save_settings(self):
        self.settings.update(src=self.src.get(), dst=self.dst.get(), recursive=self.recursive.get(), extras=self.extras.get(),
                             controllo=self.controllo.get(),
                             efficient=dict(EFFICIENT_CHOICES)[key_of(EFFICIENT_CHOICES, self.efficient.get())],
                             content=dict(CONTENT_CHOICES)[key_of(CONTENT_CHOICES, self.content.get())],
                             target=self.target.get(), minsav=self.minsav.get(), parallel=self.parallel.get(),
                             qsv=self.qsv.get(), advanced=self.show_adv)
        SETTINGS.write_text(json.dumps(self.settings, ensure_ascii=False, indent=1), encoding="utf-8")

    def content_mode(self):
        return key_of(CONTENT_CHOICES, self.content.get())

    def analysis_ok(self, an):
        """L'analisi vale per la cartella scelta, se fatta con le regole di oggi."""
        return is_current(an) and same_path(an.get("src"), self.src.get().strip())

    def analyze_src(self):
        src = self.src.get().strip()
        if not src or not Path(src).is_dir():
            messagebox.showerror(tr("Cartella di origine"), tr("Scegli una cartella di origine esistente."))
            return
        self.save_settings()
        import ciclo
        rec, mode = self.recursive.get(), self.content_mode()
        self.app.op.run(tr("Analisi dell'origine"), lambda pr: ciclo.analizza_origine(src, rec, mode, pr), self.app.after_analysis)

    def verify_dst(self):
        import ciclo
        dst = self.dst.get().strip()
        if not dst or not Path(dst).is_dir():
            messagebox.showerror(tr("Cartella di destinazione"), tr("La cartella di destinazione non esiste ancora: prima converti."))
            return
        an = ciclo.carica()
        if not self.analysis_ok(an):
            # analisi assente o di un'altra cartella: si rilegge prima l'origine (i file sono ancora gli originali)
            if not messagebox.askyesno(tr("Analisi"), tr("Per verificare serve l'analisi dell'origine attuale. La eseguo ora insieme alla verifica?")):
                return
            src, rec, mode = self.src.get().strip(), self.recursive.get(), self.content_mode()

            def both(pr):
                a = ciclo.analizza_origine(src, rec, mode, pr)
                return ciclo.verifica_destinazione(a, dst, read_json(STATE / "convert_status.json"), pr)
            self.app.op.run(tr("Verifica della destinazione"), both, self.app.after_verify)
            return
        self.app.op.run(tr("Verifica della destinazione"),
                        lambda pr: ciclo.verifica_destinazione(an, dst, read_json(STATE / "convert_status.json"), pr),
                        self.app.after_verify)

    def replace(self):
        import ciclo
        an = ciclo.carica()
        try:
            todo, fuori = ciclo.da_sostituire(an), len(ciclo.con_avviso(an))
        except OSError as e:
            messagebox.showerror(tr("Sostituisci originali"), tx(messaggio(e)))
            return
        if not (an.get("verify_ok") and todo and self.analysis_ok(an)
                and same_path(an.get("dst"), self.dst.get().strip())):
            messagebox.showinfo(tr("Sostituisci originali"), tr("Si attiva dopo una verifica della destinazione senza errori."))
            return
        old = sum(f["size"] for f in todo)
        new = sum(f["out_size"] for f in todo)
        nas = an["src"].startswith("\\\\")
        msg = (tr("Sostituisco {n} file in\n{src}\n\n", n=len(todo), src=an["src"])
               + tr("Originali: {o} → convertiti: {c} (risparmio {s}).\n\n", o=size(old), c=size(new), s=size(old - new))
               + tr("Gli originali vanno nel Cestino")
               + (tr(" di rete del NAS (@Recycle), se è attivo nella condivisione; altrimenti vengono eliminati definitivamente.")
                  if nas else tr(" di Windows."))
               + tr("\nI file convertiti prendono il loro posto e vengono tolti dalla cartella di destinazione."))
        if fuori:
            msg += tr("\n{n} file con un avviso sulla qualità restano fuori.", n=fuori)
        if not messagebox.askyesno(tr("Sostituisci originali"), msg + tr("\n\nSostituisco i file?"), icon="warning", default="no"):
            return
        self.app.op.run(tr("Sostituzione"), lambda pr: ciclo.sostituisci(an, pr), self.app.after_replace)

    def start(self):
        src, dst = Path(self.src.get().strip()), Path(self.dst.get().strip())
        if not self.src.get().strip() or not src.is_dir():
            messagebox.showerror(tr("Cartella di origine"), tr("Scegli una cartella di origine esistente."))
            return
        if not self.dst.get().strip():
            messagebox.showerror(tr("Cartella di destinazione"), tr("Scegli la cartella di destinazione."))
            return
        s, d = src.resolve(), dst.resolve()
        if s == d or s in d.parents:
            messagebox.showerror(tr("Cartelle"), tr("La destinazione non può essere la stessa cartella dell'origine o stare al suo interno."))
            return
        try:
            target, minsav = float(self.target.get().replace(",", ".")), float(self.minsav.get().replace(",", ".")) / 100
        except ValueError:
            messagebox.showerror(tr("Opzioni"), tr("Qualità e risparmio minimo devono essere numeri."))
            return
        self.save_settings()
        args = ["convert.py", "--src", str(s), "--dst", str(d), "--target", str(target), "--min-saving", str(minsav),
                "--efficient", key_of(EFFICIENT_CHOICES, self.efficient.get()),
                "--content", self.content_mode(), "--parallel", self.parallel.get()]
        if self.qsv.get():
            args.append("--qsv")
        if not self.recursive.get():
            args.append("--no-recursive")
        if not self.extras.get():
            args.append("--no-extras")
        if self.controllo.get():
            args.append("--controllo")
        start_job(self.NAME, args)

    def kill(self):
        if job_pid(self.NAME) and messagebox.askyesno(tr("Interrompi"), tr("Interrompo subito la conversione? I file in corso verranno rifatti al prossimo avvio.")):
            kill_job(self.NAME)

    # ---------------------------------------------------------- refresh
    def _steps_state(self, st, an, running, busy):
        """Stato dei 4 passaggi e passaggio successivo per le cartelle scelte."""
        src, dst = self.src.get().strip(), self.dst.get().strip()
        a_ok = self.analysis_ok(an)
        conv_rel = (bool(st) and same_path(st.get("src"), src) and same_path(st.get("dst"), dst)
                    and (running or is_current(st)))
        conv_done = (conv_rel and not running and st.get("state") in ("completato", "fermato", "interrotto")
                     and (not a_ok or (st.get("started") or 0) >= (an.get("scanned_at") or 0) - 5))
        ver = (a_ok and an.get("verified_at") and same_path(an.get("dst"), dst) and conv_done
               and an["verified_at"] >= (st.get("finished") or 0))  # una conversione successiva va verificata
        files = an.get("files", []) if a_ok else []
        n_enc = sum(1 for f in files if f.get("category") == "da ricodificare")

        s = []
        s.append(("done", tr("{n} file, {k} da ricodificare", n=len(files), k=n_enc)) if a_ok
                 else ("todo", tr("legge i video e stima il risparmio")))
        if running and conv_rel:
            s.append(("running", tr("in corso · {d} di {t}", d=st.get("done_count", 0), t=st.get("total", 0))))
        elif conv_done:
            err = sum(1 for f in st.get("files", []) if f.get("state") == "errore")
            s.append(("error", tr("{n} errori", n=err)) if err
                     else ("done", tr("completata") if st.get("state") == "completato" else tr("fermata")))
        else:
            s.append(("todo", tr("da A a B, gli originali restano")))
        if ver:
            e = an.get("verify_errors", 0)
            s.append(("error", tr("{n} errori", n=e)) if e else ("done", tr("{n} file ok", n=an.get("verify_ok_count", 0))))
        else:
            s.append(("todo", tr("durata e leggibilità di ogni file")))
        todo = ciclo_da_sostituire(an) if ver else []
        if a_ok and an.get("replaced_at"):
            s.append(("done", tr("{n} file sostituiti", n=an.get("replaced_count", 0))))
        elif ver and an.get("verify_ok") and todo:
            s.append(("todo", tr("{n} file pronti · originali nel Cestino", n=len(todo))))
        elif ver and an.get("verify_ok") and self._avvisi:
            s.append(("todo", tr("{n} file da controllare: qualità", n=self._avvisi)))
        else:
            s.append(("todo", tr("dopo una verifica senza errori")))

        if running or busy:
            nxt = None
        elif not a_ok and not conv_done:
            nxt = 0
        elif not conv_done:
            nxt = 1
        elif not ver:
            nxt = 2
        elif an.get("verify_ok") and todo:
            nxt = 3
        else:
            nxt = 0
        return s, nxt, bool(ver and an.get("verify_ok") and todo)

    def refresh(self):
        st = read_json(STATE / f"{self.NAME}_status.json")
        running = job_pid(self.NAME) is not None
        stopping = (STATE / f"{self.NAME}.stop").exists() and running
        busy = self.app.op.busy
        if running and st.get("src"):  # mostra le cartelle del lavoro in corso
            self.src.set(st["src"])
            self.dst.set(st.get("dst", ""))
        an = read_json(STATE / "analisi.json")
        src, dst = self.src.get().strip(), self.dst.get().strip()

        self._refresh_quality(dst)
        steps, nxt, can_replace = self._steps_state(st, an, running, busy)
        for k, (state, text) in enumerate(steps):
            if k == nxt and state == "todo" and nxt != 3:
                state = "current"
            self.steps.set(k, state, text)
        self.next_step = nxt
        labels = {0: tr("Analizza origine"), 1: tr("Avvia conversione"), 2: tr("Verifica destinazione")}
        if nxt in labels:
            self.b_main.configure(text=labels[nxt], state="normal")
            if nxt == 0 and steps[0][0] == "done":
                self.b_main["text"] = tr("Analizza di nuovo")
        else:
            self.b_main.configure(text=tr("Conversione in corso…") if running else
                                  (tr("Sostituzione pronta") if nxt == 3 else self.app.op.text or tr("Attendi…")),
                                  state="disabled")
        self.b_replace["state"] = "normal" if can_replace and not running and not busy else "disabled"
        if running != self._stop_shown:
            if running:
                self.b_stop.pack(side="left", padx=(8, 0), after=self.b_main)
                self.b_kill.pack(side="left", padx=(8, 0), after=self.b_stop)
            else:
                self.b_stop.pack_forget()
                self.b_kill.pack_forget()
            self._stop_shown = running
        self.b_stop["state"] = "disabled" if stopping else "normal"

        # quali dati valgono per la cartella scelta: analisi dell'origine e conversione successiva
        a_ok = self.analysis_ok(an)
        self._refresh_subs(an, a_ok)
        use_conv = bool(st) and same_path(st.get("src"), src) and (running or is_current(st)) and (
            running or not a_ok or (st.get("started") or 0) >= (an.get("scanned_at") or 0) - 5)
        a_files = {x["rel"]: x for x in an.get("files", [])} if a_ok else {}
        c_files = {f["name"]: f for f in st.get("files", [])} if use_conv else {}
        verified = a_ok and an.get("verified_at") and same_path(an.get("dst"), dst)

        # riga di stato
        if busy:
            self.state_lbl["text"] = self.app.op.text
        elif use_conv:
            state = st.get("state", "")
            if state == "in corso" and not running:
                state = "interrotto"
            state = tr("in chiusura (finisce i file in corso)") if stopping else tx(state)
            self.state_lbl["text"] = tr("Conversione: {s}", s=state) + (f" · {tx(st['message'])}" if st.get("message") else "")
        elif a_ok:
            af = an.get("files", [])
            txt = tr("Analisi del {d}: {n} video · {s} · risparmio stimato {e}",
                     d=time.strftime("%d/%m/%Y %H:%M", time.localtime(an["scanned_at"])), n=len(af),
                     s=size(sum(x["size"] for x in af)), e=size(sum(x.get("est_saving") or 0 for x in af)))
            if an.get("replaced_at"):
                txt += " · " + tr("sostituiti {n} file", n=an.get("replaced_count", 0))
            self.state_lbl["text"] = txt
        else:
            self.state_lbl["text"] = tr("Scegli le cartelle e premi «Analizza origine».")

        # barra generale e riquadri
        files = st.get("files", []) if use_conv else []
        curs = (st.get("currents") or ([st["current"]] if st.get("current") else [])) if running else []
        tb = (st.get("total_bytes") or 0) if use_conv else 0
        sizes = {f["name"]: f["size"] for f in files}
        done_b = (st.get("done_bytes") or 0) + sum(c.get("frac", 0) * sizes.get(c.get("name"), 0) for c in curs)
        self.overall.set(self.app.op.frac if busy else (done_b / tb if tb else 0), None if (busy or tb) else "")
        if use_conv:
            saved = st.get("saved_bytes") or 0
            done_size = sum(f["size"] for f in files if f.get("out_size"))
            if running:
                # la stima e' affidabile solo dopo qualche file: all'inizio la ricerca della qualita' la falsa
                t = tr("resta {t}", t=dur(st.get("eta"))) if st.get("eta") and tb and done_b / tb >= 0.15 else tr("stima in corso…")
            elif st.get("finished") and st.get("started"):
                t = dur(st["finished"] - st["started"])
            else:
                t = "–"
            self.tiles.set(files=f"{st.get('done_count', 0)} / {st.get('total', 0)}", orig=size(tb) if tb else "–",
                           saved=size(saved) + (f"  ({pct(done_size - saved, done_size)})" if done_size and abs(saved) >= 2**19 else ""), time=t,
                           err=str(sum(1 for f in files if f.get("state") == "errore")))
        elif a_ok:
            af = an.get("files", [])
            est = sum(x.get("est_saving") or 0 for x in af)
            self.tiles.set(files=str(len(af)), orig=size(sum(x["size"] for x in af)) or "–",
                           saved=tr("≈ {s} (stima)", s=size(est)) if est else "–", time="–",
                           err=str(sum(1 for x in af if x.get("category") == "errore lettura")))
        else:
            self.tiles.set(files="–", orig="–", saved="–", time="–", err="–")

        # code di lavoro affiancate in colonna, una per lavoratore (posizione stabile)
        names = st.get("workers") or [tr("Coda {n}", n=k + 1) for k in range(st.get("parallel") or 1)]
        n = len(names) if running else 0
        if n != self._shown_workers:
            for k, w in enumerate(self.workers):
                if k < n:
                    w.grid(row=0, column=k, sticky="we", padx=(0 if k == 0 else 8, 0))
                    self.wframe.columnconfigure(k, weight=1, uniform="w")
                else:
                    w.grid_remove()
                    self.wframe.columnconfigure(k, weight=0, uniform="")
            if n == 0:  # senza code il riquadro non deve lasciare spazio vuoto
                self.wframe.configure(height=1)
            self._shown_workers = n
        by_slot = {c.get("slot", i): c for i, c in enumerate(curs)}
        for k in range(n):
            self.workers[k].set(f"{names[k]}", by_slot.get(k))

        # tabella: una riga per file, con analisi, esito della conversione e verifica
        counts = {key: 0 for key, _ in FILTERS}
        counts["attesa"] = 0
        rows = []
        flt = self.filter.get()
        voti = self._voti
        order = list(a_files) + [nm for nm in c_files if nm not in a_files]
        for i, nm in enumerate(order, 1):
            a, c = a_files.get(nm), c_files.get(nm)
            g = gruppo(c) if c else "attesa"
            if g == "attesa" and a:
                g = CATEGORY_GROUP.get(a.get("category"), "altri")
            chk = a.get("out_check", "") if a and verified else ""
            if chk.startswith("errore"):
                g = "err"
            counts[g] += 1
            counts["tutti"] += 1
            if flt != "tutti" and g != flt:
                continue
            enc = f"{c['encoder']} q{c['q']}" if c and c.get("encoder") and c.get("q") is not None else ""
            orig = (c or a or {}).get("size")
            new = (c or {}).get("out_size") or (a or {}).get("out_size") if (c or chk) else None
            if c and c.get("detail"):
                note = tx(c["detail"])
            elif a:
                note = f"{a['codec']} {a['res']} · {a['kbps']} kbps" if a.get("codec") else (a.get("error") or "")[:120]
                if a.get("lingue_mute"):
                    note += " · " + tr("audio web da aggiungere: {l}", l=", ".join(a["lingue_mute"]))
            else:
                note = ""
            nuovo = Path(c["out_path"]) if c and c.get("out_path") else Path(dst) / a["out_rel"] if chk and a.get("out_rel") else None
            voto = voti.get(f"{os.path.normcase(str(nuovo))}|{new}") if nuovo else None
            est = a.get("est_saving") if a else 0
            vals = (i, nm, tr(BROWSER_TEXT.get(a.get("browser"), "")) if a else "", tx(a.get("category", "")) if a else "", size(est) if est else "", esito(c) if c else "",
                    enc, size(orig), size(new), pct(new, orig), quality_text(voto), check_text(chk), note)
            if g == "err":
                tag = "errore"
            elif c and c.get("state") in ("in corso", "in attesa", "già presente"):
                tag = c["state"]
            elif g in ("remux", "altri"):
                tag = "grigio"
            else:
                tag = "completato" if c else "neutro"
            rows.append((nm, vals, tag))
        for key, (b, label) in self.chips.items():
            txt = f"{label}  {counts[key]}"
            if b["text"] != txt:
                b["text"] = txt
        self.table.update_rows(rows)
        if running and flt == "tutti" and not self.table.sort_col:
            self.table.see_tag("in corso")


def is_current(d):
    import ciclo
    return ciclo.attuale(d)


def ciclo_da_sostituire(an):
    import ciclo
    try:
        return ciclo.da_sostituire(an)
    except OSError:  # punteggi illeggibili: niente e' pronto finche' non si sa che cosa ha un avviso
        return []


# ----------------------------------------------------------- scheda archivio
CONFIG = ROOT / "config.json"
CONTENT_LABEL = {"animation": "Animazione", "live": "Live action"}


class PathDialog(tk.Toplevel):
    """Finestra per aggiungere o modificare un percorso dell'archivio."""

    def __init__(self, master, names, lib=None):
        super().__init__(master, background=C["bg"])
        self.title(tr("Percorso dell'archivio"))
        dark_titlebar(self, C["bg"] == THEMES["dark"]["bg"])
        self.transient(master)
        self.resizable(False, False)
        self.result = None
        lib = lib or {}
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both")
        self.name = tk.StringVar(value=lib.get("name", ""))
        self.path = tk.StringVar(value=lib.get("path", ""))
        self.content = tk.StringVar(value=tr(CONTENT_LABEL.get(lib.get("content", "live"), "Live action")))
        ttk.Label(f, text=tr("Nome della libreria:")).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Combobox(f, textvariable=self.name, values=names, width=40).grid(row=0, column=1, columnspan=2, sticky="we", padx=6)
        ttk.Label(f, text=tr("Cartella:")).grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(f, textvariable=self.path, width=60).grid(row=1, column=1, sticky="we", padx=6)
        ttk.Button(f, text=tr("Sfoglia…"), command=self.browse).grid(row=1, column=2)
        ttk.Label(f, text=tr("Contenuto:")).grid(row=2, column=0, sticky="w", pady=3)
        ttk.Combobox(f, textvariable=self.content, state="readonly", values=[tr(v) for v in CONTENT_LABEL.values()],
                     width=18).grid(row=2, column=1, sticky="w", padx=6)
        ttk.Label(f, text=tr("Il contenuto decide le stime: l'animazione si comprime molto di più."),
                  style="Muted.TLabel").grid(row=3, column=0, columnspan=3, sticky="w", pady=(2, 8))
        b = ttk.Frame(f)
        b.grid(row=4, column=0, columnspan=3, sticky="e")
        ttk.Button(b, text=tr("OK"), command=self.ok).pack(side="left", padx=4)
        ttk.Button(b, text=tr("Annulla"), command=self.destroy).pack(side="left")
        self.grab_set()

    def browse(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.path.get() or None)
        if d:
            self.path.set(os.path.normpath(d))

    def ok(self):
        if not self.name.get().strip() or not self.path.get().strip():
            messagebox.showerror(tr("Percorso"), tr("Servono nome e cartella."), parent=self)
            return
        content = {tr(v): k for k, v in CONTENT_LABEL.items()}[self.content.get()]
        self.result = {"name": self.name.get().strip(), "path": os.path.normpath(self.path.get().strip()), "content": content}
        self.destroy()


class SubtitleDialog(tk.Toplevel):
    """Lingua delle tracce di sottotitoli che non la dicono: si scelgono le righe, poi la lingua. I video non si toccano."""

    COLS = ("File", "Traccia", "Formato", "Titolo nel file", "Lingua")

    def __init__(self, master, leggi, salvato=None):
        super().__init__(master, background=C["bg"])
        import sottotitoli
        self.sub, self.leggi, self.salvato = sottotitoli, leggi, salvato
        self.cambiato = False
        self.lettura = 0         # la lettura in corso: una risposta vecchia non copre quella nuova
        self.esito = queue.Queue()
        self.title(tr("Lingua dei sottotitoli"))
        dark_titlebar(self, C["bg"] == THEMES["dark"]["bg"])
        self.transient(master.winfo_toplevel())
        self.geometry("980x620")
        self.minsize(760, 440)
        f = ttk.Frame(self, padding=(14, 12))
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=tr("Queste tracce non dicono la lingua. Scegli una o più righe (Ctrl o Maiusc, Ctrl+A per tutte) e indica quale è."),
                  wraplength=940).pack(anchor="w")
        ttk.Label(f, text=tr("I video restano come sono: la lingua arriva subito all'app e finisce nel file nuovo quando lo converti."),
                  style="Muted.TLabel", wraplength=940).pack(anchor="w", pady=(2, 8))
        top = ttk.Frame(f)
        top.pack(fill="x", pady=(0, 6))
        self.solo = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text=tr("Mostra solo quelle da indicare"), variable=self.solo, command=self.mostra).pack(side="left")
        self.conta = ttk.Label(top, text="", style="Muted.TLabel")
        self.conta.pack(side="right")

        # in basso per primi: con la finestra bassa si accorcia l'elenco, non i comandi
        giu = ttk.Frame(f)
        giu.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Label(giu, text=tr("Lingua:")).pack(side="left", padx=(0, 6))
        self.nomi = {tr(n): k for k, n in sottotitoli.LINGUE}
        self.scelta = ttk.Combobox(giu, state="readonly", values=list(self.nomi), width=16)
        self.scelta.current(0)
        self.scelta.pack(side="left")
        ttk.Button(giu, text=tr("Assegna alle righe scelte"), style="Primary.TButton",
                   command=lambda: self.assegna(self.nomi[self.scelta.get()])).pack(side="left", padx=(8, 0))
        ttk.Button(giu, text=tr("Togli la lingua"), command=lambda: self.assegna("")).pack(side="left", padx=(8, 0))
        ttk.Button(giu, text=tr("Chiudi"), command=self.chiudi).pack(side="right")
        self.anteprima = tk.Text(f, height=5, state="disabled", wrap="word", background=C["card"], foreground=C["text"], relief="flat",
                                 borderwidth=0, highlightthickness=1, highlightbackground=C["border"], font=FONT, padx=8, pady=6)
        self.anteprima.pack(side="bottom", fill="x")
        riga = ttk.Frame(f)
        riga.pack(side="bottom", fill="x", pady=(8, 4))
        ttk.Button(riga, text=tr("Leggi le prime battute"), command=self.righe).pack(side="left")
        ttk.Label(riga, text=tr("Per riconoscere la lingua della riga scelta."), style="Muted.TLabel").pack(side="left", padx=(8, 0))

        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=self.COLS, show="headings", selectmode="extended")
        for c, w in zip(self.COLS, (480, 70, 90, 170, 110)):
            self.tree.heading(c, text=tr(c))
            self.tree.column(c, width=w, stretch=c == "File")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Control-a>", lambda e: (self.tree.selection_set(self.tree.get_children()), "break")[1])
        self.bind("<Escape>", lambda e: self.chiudi())
        self.protocol("WM_DELETE_WINDOW", self.chiudi)
        self.tracce = leggi()
        self.mostra()
        self.grab_set()
        self.tree.focus_set()

    def scrivi(self, testo):
        self.anteprima.configure(state="normal")
        self.anteprima.delete("1.0", "end")
        self.anteprima.insert("end", testo)
        self.anteprima.configure(state="disabled")

    def mostra(self):
        self.tree.delete(*self.tree.get_children())
        nomi = {k: tr(n) for k, n in self.sub.LINGUE}
        for k, t in enumerate(self.tracce):
            if not (self.solo.get() and t["lingua"]):
                p = Path(t["percorso"])
                self.tree.insert("", "end", iid=str(k), values=(f"{p.parent.name}  ›  {p.name}", t["indice"] + 1, t["codec"], t["titolo"],
                                                                nomi.get(t["lingua"], t["lingua"]) or tr("non indicata")))
        n = sum(1 for t in self.tracce if not t["lingua"])
        self.conta["text"] = tr("{n} da indicare su {t}", n=n, t=len(self.tracce)) if self.tracce else tr("Tutte le tracce dicono la lingua.")

    def scelte(self):
        return [self.tracce[int(i)] for i in self.tree.selection()]

    def assegna(self, lingua):
        t = self.scelte()
        if not t:
            messagebox.showinfo(tr("Lingua dei sottotitoli"), tr("Scegli prima almeno una riga."), parent=self)
            return
        try:
            self.sub.indica(t, lingua)
        except OSError as e:
            messagebox.showerror(tr("Lingua dei sottotitoli"), messaggio(e), parent=self)
            return
        self.cambiato = True
        self.tracce = self.leggi()
        self.mostra()

    def righe(self):
        t = self.scelte()
        if len(t) != 1:
            messagebox.showinfo(tr("Lingua dei sottotitoli"), tr("Scegli una sola riga."), parent=self)
            return
        self.lettura += 1
        mia = self.lettura
        self.scrivi(tr("Leggo il file…"))

        def leggi():
            try:
                self.esito.put((mia, "\n".join(self.sub.prime_righe(t[0]["percorso"], t[0]["indice"]))))
            except Exception as e:
                self.esito.put((mia, messaggio(e)))
        threading.Thread(target=leggi, daemon=True).start()
        self.after(150, self.aspetta)

    def aspetta(self):
        if not self.winfo_exists():
            return
        try:
            mia, testo = self.esito.get_nowait()
        except queue.Empty:
            self.after(150, self.aspetta)
            return
        if mia == self.lettura:
            self.scrivi(testo or tr("Nessun testo nei primi dieci minuti, oppure sottotitoli fatti di immagini."))

    def chiudi(self):
        self.destroy()
        if self.cambiato and self.salvato:
            self.salvato()


class QualityDialog(tk.Toplevel):
    """File convertiti con un avviso sulla qualita': si guardano accanto all'originale e si accettano uno alla volta."""

    COLS = ("File", "Media", "Scena peggiore", "Punto", "Motivo")

    def __init__(self, master, dst, salvato=None):
        super().__init__(master, background=C["bg"])
        import qualita
        self.qualita, self.dst, self.salvato = qualita, dst, salvato
        self.title(tr("Qualità da controllare"))
        dark_titlebar(self, C["bg"] == THEMES["dark"]["bg"])
        self.transient(master.winfo_toplevel())
        self.geometry("980x480")
        self.minsize(980, 360)
        f = ttk.Frame(self, padding=(14, 12))
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=tr("In questi file una scena è venuta peggio del limite, oppure la misura non è riuscita. Apri originale e "
                             "convertito e confrontali nel punto indicato."), wraplength=940).pack(anchor="w")
        ttk.Label(f, text=tr("Finché non accetti un file, il suo originale non viene sostituito."),
                  style="Muted.TLabel", wraplength=940).pack(anchor="w", pady=(2, 8))
        giu = ttk.Frame(f)
        giu.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(giu, text=tr("Apri originale"), command=lambda: self.apri("origine")).pack(side="left")
        ttk.Button(giu, text=tr("Apri convertito"), command=lambda: self.apri("file")).pack(side="left", padx=(8, 0))
        ttk.Button(giu, text=tr("Accetta questo file"), style="Primary.TButton", command=self.accetta).pack(side="left", padx=(8, 0))
        ttk.Button(giu, text=tr("Chiudi"), command=self.destroy).pack(side="right")
        box = ttk.Frame(f)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=self.COLS, show="headings", selectmode="browse")
        for c, w in zip(self.COLS, (430, 70, 120, 80, 230)):
            self.tree.heading(c, text=tr(c))
            self.tree.column(c, width=w, stretch=c == "File")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.bind("<Escape>", lambda e: self.destroy())
        self.mostra()
        self.grab_set()
        self.tree.focus_set()

    def mostra(self):
        try:
            self.voci = self.qualita.avvisi(self.dst)
        except OSError as e:
            self.voci = []
            messagebox.showerror(tr("Qualità da controllare"), tx(messaggio(e)), parent=self)
        self.tree.delete(*self.tree.get_children())
        for k, v in enumerate(self.voci):
            p = Path(v["file"])
            misurato = v.get("media") is not None
            self.tree.insert("", "end", iid=str(k), values=(
                f"{p.parent.name}  ›  {p.name}", i18n.num_sep(f"{v['media']:.1f}") if misurato else "–",
                i18n.num_sep(f"{v['peggiore']:.0f}") if misurato else "–", minuto(v["istante"]) if misurato else "–",
                tr("qualità sotto il limite") if misurato else tx(v.get("errore") or "non misurata")))
        if self.voci:
            self.tree.selection_set("0")
            self.tree.focus("0")

    def scelta(self):
        s = self.tree.selection()
        if s:
            return self.voci[int(s[0])]
        messagebox.showinfo(tr("Qualità da controllare"), tr("Scegli una sola riga."), parent=self)

    def apri(self, quale):
        v = self.scelta()
        if v:
            try:
                os.startfile(v.get(quale) or "")
            except OSError as e:
                messagebox.showerror(tr("Qualità da controllare"), messaggio(e), parent=self)

    def accetta(self):
        v = self.scelta()
        if v:
            try:
                self.qualita.accetta(v["file"])
            except OSError as e:
                messagebox.showerror(tr("Qualità da controllare"), messaggio(e), parent=self)
                return
            self.mostra()
            if self.salvato:
                self.salvato()


def minuto(sec):
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def quality_text(v):
    """Colonna Qualita': media e scena peggiore, con un segno se c'e' un avviso non accettato."""
    if not v:
        return ""
    segno = "" if v.get("stato") == "ok" else "✓ " if v.get("accettato") else "⚠ "
    if v.get("media") is None:
        return segno + tx("non misurata")
    return f"{segno}{i18n.num_sep(format(v['media'], '.1f'))} · min {v['peggiore']:.0f}"


def consegna_elenco():
    """L'app riceve subito le lingue indicate, senza rifare la scansione."""
    def corpo():
        import contextlib
        import io
        import elenco_app
        with contextlib.redirect_stdout(io.StringIO()):
            elenco_app.main()
    threading.Thread(target=corpo, daemon=True).start()


class ArchiveTab(ttk.Frame):
    NAME = "archivio"

    def __init__(self, master, app):
        super().__init__(master, padding=(14, 12))
        self.app = app
        self.pending = None      # motivo di un aggiornamento da avviare appena possibile
        self.info = {}           # percorso -> (raggiungibile, n file, byte), calcolato in background
        self._info_busy = False
        self._info_at = 0
        ttk.Label(self, text=tr("Percorsi dell'archivio"), style="Section.TLabel").pack(anchor="w")
        ttk.Label(self, text=tr("Percorsi letti dalla scansione. Ogni modifica ai percorsi, o la sostituzione di file convertiti "
                                "dentro l'archivio, aggiorna da sola scansione, report HTML e lista SD."),
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 8))
        box = ttk.Frame(self)
        box.pack(fill="x")
        cols = ("Libreria", "Percorso", "Contenuto", "Stato", "File in inventario", "Dimensione")
        self.paths = ttk.Treeview(box, columns=cols, show="headings", height=6, selectmode="browse")
        for c, w in zip(cols, (150, 420, 100, 130, 130, 100)):
            self.paths.heading(c, text=tr(c))
            self.paths.column(c, width=w, stretch=c == "Percorso", anchor="e" if c in cols[4:] else "w")
        self.paths.pack(side="left", fill="both", expand=True)
        self.paths.bind("<Double-1>", lambda e: self.edit_path())
        pb = ttk.Frame(box)
        pb.pack(side="left", fill="y", padx=(8, 0))
        ttk.Button(pb, text=tr("Aggiungi percorso…"), command=self.add_path).pack(fill="x")
        ttk.Button(pb, text=tr("Modifica…"), command=self.edit_path).pack(fill="x", pady=4)
        ttk.Button(pb, text=tr("Rimuovi"), command=self.remove_path).pack(fill="x")

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(8, 0))
        self.b_scan = ttk.Button(bar, text=tr("↻ Aggiorna scansione e report"), command=lambda: self.request_update(tr("richiesto")))
        self.b_scan.pack(side="left")
        ttk.Button(bar, text=tr("Apri report archivio"), command=lambda: os.startfile(ROOT / "report.html")).pack(side="left", padx=6)
        ttk.Button(bar, text=tr("Apri lista SD (Excel)"), command=lambda: os.startfile(ROOT / "data" / "lista_SD.xlsx")).pack(side="left")
        ttk.Button(bar, text=tr("Apri elenco browser (Excel)"), command=self.open_browser_list).pack(side="left", padx=6)
        self.b_sub = ttk.Button(bar, text=tr("Lingua sottotitoli…"), command=self.subtitles)
        self.b_sub.pack(side="left")
        self.n_sub = 0
        ttk.Button(bar, text=tr("Apri cartella del progetto"), command=lambda: os.startfile(ROOT)).pack(side="right")
        self.report_lbl = ttk.Label(self, text="", style="Muted.TLabel")
        self.report_lbl.pack(anchor="w", pady=(6, 0))
        self.log = tk.Text(self, height=14, font=("Consolas", 9), state="disabled", background=C["card"],
                           foreground=C["text"], insertbackground=C["text"], relief="flat", borderwidth=0,
                           highlightthickness=1, highlightbackground=C["border"], highlightcolor=C["border"],
                           padx=8, pady=6)
        self.log.pack(fill="both", expand=True, pady=(6, 0))

    def subtitles(self):
        import sottotitoli

        def salvato():
            self._info_at = 0
            consegna_elenco()
        SubtitleDialog(self, sottotitoli.da_inventario, salvato)

    def open_browser_list(self):
        f = ROOT / "data" / "browser.csv"
        if f.exists():
            os.startfile(f)
        else:
            messagebox.showinfo(tr("Apri elenco browser (Excel)"), tr("L'elenco si crea con «Aggiorna scansione e report»."))

    # --- configurazione
    @staticmethod
    def load_cfg():
        return settings.load_config()

    def save_libs(self, libs, reason):
        cfg = self.load_cfg()
        cfg["libraries"] = libs
        settings.save_config(cfg)
        self._info_at = 0
        self.request_update(reason)

    def check_path(self, new, libs, skip=None):
        p = Path(new["path"])
        for k, lib in enumerate(libs):
            if k == skip:
                continue
            q = Path(lib["path"])
            if same_path(p, q):
                return tr("Questo percorso è già nell'archivio.")
            try:
                if q.resolve() in p.resolve().parents or p.resolve() in q.resolve().parents:
                    return tr("Si sovrappone a «{p}»: i file verrebbero contati due volte.", p=lib["path"])
            except OSError:
                pass
        if not p.is_dir() and not messagebox.askyesno(tr("Percorso"), tr("{p} ora non è raggiungibile. Lo aggiungo comunque?", p=p)):
            return ""
        return None

    def add_path(self):
        libs = self.load_cfg()["libraries"]
        d = PathDialog(self, sorted({lib["name"] for lib in libs}))
        self.wait_window(d)
        if d.result:
            err = self.check_path(d.result, libs)
            if err:
                messagebox.showerror(tr("Percorso"), err)
            elif err is None:
                self.save_libs(libs + [d.result], tr("aggiunto {p}", p=d.result["path"]))

    def selected(self):
        sel = self.paths.selection()
        return int(sel[0]) if sel else None

    def edit_path(self):
        k = self.selected()
        if k is None:
            return
        libs = self.load_cfg()["libraries"]
        d = PathDialog(self, sorted({lib["name"] for lib in libs}), libs[k])
        self.wait_window(d)
        if d.result and d.result != libs[k]:
            err = self.check_path(d.result, libs, skip=k)
            if err:
                messagebox.showerror(tr("Percorso"), err)
            elif err is None:
                libs[k] = d.result
                self.save_libs(libs, tr("modificato {p}", p=d.result["path"]))

    def remove_path(self):
        k = self.selected()
        if k is None:
            return
        libs = self.load_cfg()["libraries"]
        if messagebox.askyesno(tr("Rimuovi percorso"), tr("Tolgo dall'archivio\n{p}?\n\nI file non vengono toccati: escono solo "
                                                          "dall'inventario, dal report e dalla lista SD.", p=libs[k]["path"])):
            removed = libs.pop(k)
            self.save_libs(libs, tr("rimosso {p}", p=removed["path"]))

    # --- aggiornamento
    def request_update(self, reason):
        """Avvia scansione + report + lista SD; se e' gia' in corso lo riavvia appena finisce."""
        if job_pid(self.NAME):
            self.pending = reason
            return
        self.pending = None
        p = start_job(self.NAME, ["aggiorna_archivio.py"])
        (STATE / "archivio_status.json").write_text(json.dumps({"pid": p, "reason": reason, "started": time.time()}),
                                                    encoding="utf-8")

    def covers(self, path):
        """Vero se path sta dentro uno dei percorsi dell'archivio."""
        for lib in self.load_cfg()["libraries"]:
            q = Path(lib["path"])
            try:
                if same_path(q, path) or q.resolve() in Path(path).resolve().parents:
                    return True
            except OSError:
                pass
        return False

    def _collect_info(self, libs):
        import sqlite3
        info = {}
        try:
            con = sqlite3.connect(ROOT / "data" / "inventory.db")
            counts = {r[0]: (r[1], r[2] or 0) for r in con.execute("SELECT root, COUNT(*), SUM(size) FROM files GROUP BY root")}
            con.close()
        except Exception:
            counts = {}
        for lib in libs:
            n, b = counts.get(lib["path"], (0, 0))
            info[lib["path"]] = (os.path.isdir(lib["path"]), n, b)
        self.info = info
        try:
            import sottotitoli
            self.n_sub = sum(1 for t in sottotitoli.da_inventario() if not t["lingua"])
        except Exception:
            self.n_sub = 0
        self._info_busy = False

    def refresh(self):
        running = job_pid(self.NAME) is not None
        if self.pending and not running:
            self.request_update(self.pending)
            running = True
        self.b_scan["state"] = "disabled" if running else "normal"
        self.b_sub["text"] = tr("Lingua sottotitoli… ({n})", n=self.n_sub) if self.n_sub else tr("Lingua sottotitoli…")
        libs = self.load_cfg()["libraries"]
        if not self._info_busy and time.time() - self._info_at > (5 if running else 60):
            self._info_busy, self._info_at = True, time.time()
            threading.Thread(target=self._collect_info, args=(libs,), daemon=True).start()
        sel = self.paths.selection()
        want = []
        for k, lib in enumerate(libs):
            ok, n, b = self.info.get(lib["path"], (None, None, None))
            stato = tr("verifica…") if ok is None else (tr("raggiungibile") if ok else tr("non raggiungibile"))
            want.append((str(k), (lib["name"], lib["path"], tr(CONTENT_LABEL.get(lib.get("content"), lib.get("content") or "")),
                                  stato, "" if n is None else i18n.thousands(n), size(b) if b else "")))
        have = self.paths.get_children()
        if list(have) != [w[0] for w in want]:
            self.paths.delete(*have)
            for iid, vals in want:
                self.paths.insert("", "end", iid=iid, values=vals)
            if sel and sel[0] in self.paths.get_children():
                self.paths.selection_set(sel)
        else:
            for iid, vals in want:
                if tuple(self.paths.item(iid, "values")) != tuple(str(v) for v in vals):
                    self.paths.item(iid, values=vals)

        rep = ROOT / "report.html"
        st = read_json(STATE / "archivio_status.json")
        txt = tr("Report HTML aggiornato il {d}", d=time.strftime("%d/%m/%Y %H:%M", time.localtime(rep.stat().st_mtime))) \
            if rep.exists() else tr("Report HTML non ancora creato")
        if running:
            txt += tr(" · aggiornamento in corso ({r})", r=st.get("reason", ""))
        elif CONFIG.exists() and CONFIG.stat().st_mtime > (rep.stat().st_mtime if rep.exists() else 0):
            txt += tr(" · i percorsi sono cambiati dopo l'ultimo report")
        if self.pending:
            txt += tr(" · in coda un nuovo aggiornamento ({r})", r=self.pending)
        self.report_lbl["text"] = txt
        text = tail(STATE / "archivio.out", 25)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("end", text or tr("Nessun aggiornamento eseguito da questa finestra."))
        self.log.configure(state="disabled")


# ----------------------------------------------------------- scheda registro
class LogTab(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=(14, 12))
        import registro
        self.reg = registro
        top = ttk.Frame(self)
        top.pack(fill="x")
        self.sub = ttk.Label(top, text="", style="Muted.TLabel")
        self.sub.pack(side="left", anchor="w")
        ttk.Button(top, text=tr("Apri in Excel"), command=self.open_file).pack(side="right")
        self.tile_row = Tiles(self, (("conv", tr("File convertiti")), ("saved", tr("Spazio risparmiato")),
                                     ("freed", tr("Liberato nell'archivio")), ("time", tr("Tempo di conversione")),
                                     ("err", tr("Errori"))))
        self.tile_row.pack(fill="x", pady=(8, 10))
        self.tiles = self.tile_row.vals
        cols = ("Data e ora", "File", "Operazione", "Esito", "Encoder", "Originale", "Nuovo", "Risparmio", "Tempo")
        self.table = FileTable(self, cols, (140, 380, 180, 95, 110, 90, 90, 90, 90),
                               {c: "e" for c in ("Originale", "Nuovo", "Risparmio", "Tempo")}, height=20)
        self.table.pack(fill="both", expand=True)
        self._mtime = -1  # forza il primo disegno anche quando il registro non esiste ancora

    def open_file(self):
        if self.reg.FILE.exists():
            os.startfile(self.reg.FILE)
        else:
            messagebox.showinfo(tr("Registro"), tr("Il registro si crea con la prima conversione."))

    def refresh(self):
        f = self.reg.FILE
        mt = f.stat().st_mtime if f.exists() else None
        if mt == self._mtime:
            return
        self._mtime = mt
        rows = self.reg.leggi()
        num = self.reg.num
        conv = [r for r in rows if r["Operazione"] != "sostituzione nell'archivio" and r["Esito"] == "completato"]
        repl = [r for r in rows if r["Operazione"] == "sostituzione nell'archivio" and r["Esito"] == "sostituito"]
        saved = sum(num(r["Risparmiato (MB)"]) for r in conv) * 2**20
        freed = sum(num(r["Risparmiato (MB)"]) for r in repl) * 2**20
        secs = sum(num(r["Tempo impiegato (s)"]) for r in rows if r["Operazione"] != "sostituzione nell'archivio")
        orig = sum(num(r["Originale (MB)"]) for r in conv) * 2**20
        self.tiles["conv"]["text"] = i18n.thousands(len(conv))
        self.tiles["saved"]["text"] = f"{size(saved)}" + (f" ({saved / orig:.0%})" if orig else "")
        self.tiles["freed"]["text"] = size(freed) or "0 MB"
        self.tiles["time"]["text"] = dur(secs) if secs else "–"
        self.tiles["err"]["text"] = str(sum(1 for r in rows if r["Esito"] == "errore"))
        first = rows[0]["Data e ora"][:10] if rows else ""
        self.sub["text"] = tr("{f} · {n} righe dal {d}. Il tempo è quello di lavoro di ogni file: con più code in parallelo "
                              "la durata reale è minore.", f=f.name, n=len(rows), d=first) if rows else \
            tr("Nessuna conversione registrata: il registro si crea con la prima conversione.")
        out = []
        for i, r in enumerate(reversed(rows)):
            o, n = num(r["Originale (MB)"]) * 2**20, num(r["Nuovo (MB)"]) * 2**20
            tag = "errore" if r["Esito"] == "errore" else ("ok" if r["Operazione"] == "sostituzione nell'archivio" else "neutro")
            out.append((str(i), (r["Data e ora"], Path(r["File di origine"]).name, tx(r["Operazione"]), tx(r["Esito"]),
                                 r["Encoder"], size(o) if o else "", size(n) if n else "", pct(n, o),
                                 dur(num(r["Tempo impiegato (s)"]))), tag))
        self.table.update_rows(out)


# --------------------------------------------------------- monitor risorse
class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]


class _MEMSTATUS(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + \
               [(n, ctypes.c_ulonglong) for n in ("tp", "ap", "tpf", "apf", "tv", "av", "aev")]


class SysMonitor:
    """CPU e RAM dalle API di Windows; GPU NVIDIA da un nvidia-smi sempre aperto (una riga ogni 2 s)."""

    FIELDS = "utilization.gpu,utilization.encoder,utilization.decoder,memory.used,memory.total,temperature.gpu,power.draw,name"

    def __init__(self, interval_ms=2000):
        self.interval_ms = interval_ms
        self._prev = self._times()
        self.gpu = None
        self._proc = None
        threading.Thread(target=self._gpu_loop, daemon=True).start()

    @staticmethod
    def _times():
        idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        f = lambda t: (t.hi << 32) | t.lo
        return f(idle), f(kern), f(user)

    def cpu_percent(self):
        cur = self._times()
        di, dk, du = (c - p for c, p in zip(cur, self._prev))
        self._prev = cur
        total = dk + du  # il tempo kernel include quello idle
        return max(0.0, min(100.0, 100.0 * (total - di) / total)) if total else 0.0

    @staticmethod
    def ram_percent():
        m = _MEMSTATUS()
        m.dwLength = ctypes.sizeof(m)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.dwMemoryLoad

    def _gpu_loop(self):
        while True:
            try:
                self._proc = subprocess.Popen(
                    ["nvidia-smi", f"--query-gpu={self.FIELDS}", "--format=csv,noheader,nounits", f"-lms={self.interval_ms}"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, creationflags=NOWIN)
                for line in self._proc.stdout:
                    p = [x.strip() for x in line.split(",")]
                    if len(p) >= 8:
                        num = lambda s: float(s) if s.replace(".", "", 1).isdigit() else None
                        self.gpu = {"util": num(p[0]), "enc": num(p[1]), "dec": num(p[2]), "mem": num(p[3]),
                                    "mem_tot": num(p[4]), "temp": num(p[5]), "power": num(p[6]), "name": p[7]}
            except OSError:
                self.gpu = {"error": tr("nvidia-smi non disponibile")}
                return
            time.sleep(5)  # nvidia-smi terminato: si riavvia

    def close(self):
        if self._proc:
            self._proc.kill()


class ResourceBar(ttk.Frame):
    """Barra in fondo alla finestra con l'uso di CPU, RAM e GPU."""

    def __init__(self, master, monitor):
        super().__init__(master, padding=(14, 6))
        self.mon = monitor
        self.meters = {}
        for key, label in (("cpu", "CPU"), ("ram", "RAM"), ("gpu", "GPU"), ("enc", "NVENC"), ("dec", "NVDEC")):
            f = ttk.Frame(self)
            f.pack(side="left", padx=(0, 18))
            ttk.Label(f, text=label, style="Muted.TLabel").pack(side="left")
            bar = ttk.Progressbar(f, length=90, maximum=100)
            bar.pack(side="left", padx=6)
            val = ttk.Label(f, text="–", width=5)
            val.pack(side="left")
            self.meters[key] = (bar, val)
        self.extra = ttk.Label(self, text="", style="Muted.TLabel")
        self.extra.pack(side="left")

    def update_values(self):
        vals = {"cpu": self.mon.cpu_percent(), "ram": self.mon.ram_percent()}
        g = self.mon.gpu or {}
        vals.update(gpu=g.get("util"), enc=g.get("enc"), dec=g.get("dec"))
        for k, (bar, lbl) in self.meters.items():
            v = vals.get(k)
            bar["value"] = v or 0
            lbl["text"] = f"{v:.0f}%" if v is not None else "–"
        if g.get("error"):
            self.extra["text"] = g["error"]
        elif g:
            mem = f"VRAM {g['mem'] / 1024:.1f}/{g['mem_tot'] / 1024:.0f} GB" if g.get("mem") and g.get("mem_tot") else ""
            parts = [mem, f"{g['temp']:.0f} °C" if g.get("temp") else "", f"{g['power']:.0f} W" if g.get("power") else ""]
            self.extra["text"] = i18n.num_sep(" · ".join(p for p in parts if p))


# ------------------------------------------------------------------ bandiere
def flag_image(kind, h):
    """Bandiera disegnata pixel per pixel (nessun file esterno), con bordo sottile per i bianchi su fondo chiaro."""
    if kind == "it":
        w = round(h * 1.5)
        cols = ["#009246"] * (w // 3) + ["#ffffff"] * (w - 2 * (w // 3)) + ["#ce2b37"] * (w // 3)
        rows = [cols[:] for _ in range(h)]
    else:  # Union Jack in unita' 60x30, sovracampionata 4x4
        w = h * 2
        blue, red, white = (1, 33, 105), (200, 16, 46), (255, 255, 255)
        r5 = 5 ** 0.5

        def at(x, y):
            d1 = (x - 2 * y) / r5          # diagonale alto-sinistra -> basso-destra
            d2 = (x + 2 * y - 60) / r5     # diagonale basso-sinistra -> alto-destra
            c = blue
            if abs(d1) < 3 or abs(d2) < 3:
                c = white
            left = x < 30  # rosso spostato in senso antiorario (controcambiato)
            if (left and -2 < d1 < 0) or (not left and 0 < d1 < 2) or (left and 0 < d2 < 2) or (not left and -2 < d2 < 0):
                c = red
            if abs(x - 30) < 5 or abs(y - 15) < 5:
                c = white
            if abs(x - 30) < 3 or abs(y - 15) < 3:
                c = red
            return c
        rows = []
        for py in range(h):
            row = []
            for px in range(w):
                acc = [0, 0, 0]
                for sy in range(4):
                    for sx in range(4):
                        c = at((px + (sx + .5) / 4) * 60 / w, (py + (sy + .5) / 4) * 30 / h)
                        acc = [a + b for a, b in zip(acc, c)]
                row.append("#%02x%02x%02x" % tuple(round(a / 16) for a in acc))
            rows.append(row)
    edge = "#8a8a8a"
    for y in range(h):
        for x in range(w):
            if x in (0, w - 1) or y in (0, h - 1):
                rows[y][x] = edge
    img = tk.PhotoImage(width=w, height=h)
    img.put(" ".join("{" + " ".join(r) + "}" for r in rows))
    return img


# ------------------------------------------------------------------- main
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.geometry("1280x820")
        self.minsize(1000, 620)
        settings = read_json(SETTINGS)
        i18n.set_lang(settings.get("lang") or i18n.system_lang())
        # tema: segue Windows finche' l'utente non sceglie; la scelta resta salvata
        self.theme = settings.get("theme") or system_theme()
        setup_style(self)
        self.op = Operation()
        self.monitor = SysMonitor(2000)
        scale = self.winfo_fpixels("1i") / 96
        self.flags = {k: flag_image(k, max(12, round(13 * scale))) for k in i18n.LANGS}
        self.bind_all("<Control-Shift-L>", lambda e: self.toggle_theme())
        self.build(settings)
        if "--tab" in sys.argv:  # es. --tab 1 apre direttamente "Registro"
            self.nb.select(int(sys.argv[sys.argv.index("--tab") + 1]))
        self.after(100, self.tick)
        self.after(500, self.tick_resources)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def build(self, settings):
        """Crea schede e comandi nella lingua attiva (si richiama quando cambia la lingua)."""
        self.title(f"VideoOptimizer {VERSION}")
        self.resbar = ResourceBar(self, self.monitor)
        self.resbar.pack(side="bottom", fill="x")
        ttk.Separator(self).pack(side="bottom", fill="x")
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=6, pady=(6, 0))
        self.convert = ConvertTab(self.nb, self, settings)
        self.log = LogTab(self.nb)
        self.archive = ArchiveTab(self.nb, self)
        self.tabs = [self.convert, self.log, self.archive]
        for t, name in zip(self.tabs, ("Converti", "Registro", "Archivio")):
            self.nb.add(t, text=tr(name))

        # angolo libero a destra delle schede: lingua (bandiere) e tema
        top = ttk.Frame(self)
        top.place(relx=1.0, x=-14, y=10, anchor="ne")
        self.lang = tk.StringVar(value=i18n.LANG)
        seg = ttk.Frame(top)
        seg.pack(side="left", padx=(0, 10))
        for k, text in (("it", "IT"), ("en", "EN")):
            ttk.Radiobutton(seg, text=text, image=self.flags[k], compound="left", value=k, variable=self.lang,
                            style="Lang.Toolbutton", command=lambda: self.set_lang(self.lang.get())).pack(side="left")
        self.b_theme = ttk.Button(top, style="Theme.TButton", command=self.toggle_theme, takefocus=True)
        self.b_theme.pack(side="left")
        self.topbar = top
        top.lift()
        self.set_theme(self.theme, save=False)

    # --- lingua
    def set_lang(self, lang):
        if lang == i18n.LANG:
            return
        tab = self.nb.index(self.nb.select())
        pending = self.archive.pending
        self.convert.save_settings()  # tiene cartelle e opzioni scritte ma non ancora usate
        self.convert.settings["lang"] = lang
        self.convert.save_settings()
        i18n.set_lang(lang)
        settings = self.convert.settings
        for w in self.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self.build(settings)
        self.archive.pending = pending
        self.nb.select(tab)

    # --- tema chiaro / scuro
    def set_theme(self, name, save=True):
        self.theme = name
        apply_theme(self, name)
        # l'icona mostra il tema a cui si passa, il testo lo dice: mai solo un simbolo
        self.b_theme.configure(text=tr("☀  Tema chiaro") if name == "dark" else tr("☾  Tema scuro"))
        if save:
            self.convert.settings["theme"] = name
            self.convert.save_settings()

    def toggle_theme(self):
        self.set_theme("light" if self.theme == "dark" else "dark")

    # --- esiti delle operazioni in thread: tutto resta nella scheda Converti
    def after_analysis(self, an, err):
        if err:
            messagebox.showerror(tr("Analisi"), tr("Analisi non riuscita:\n{e}", e=messaggio(err, percorso=True)))
            return
        self.nb.select(self.convert)

    def after_verify(self, an, err):
        if err:
            messagebox.showerror(tr("Verifica"), tr("Verifica non riuscita:\n{e}", e=messaggio(err, percorso=True)))
            return
        self.nb.select(self.convert)
        if an.get("verify_errors"):
            messagebox.showwarning(tr("Verifica"), tr("{n} file con errori: la sostituzione degli originali resta disattivata "
                                                      "finché non vengono risolti (vedi la colonna Verifica).", n=an["verify_errors"]))

    def after_replace(self, an, err):
        if err:
            messagebox.showerror(tr("Sostituzione"), tr("Sostituzione interrotta:\n{e}", e=messaggio(err, percorso=True)))
            return
        msg = tr("Sostituiti {n} file.", n=an.get("replaced_count", 0))
        if an.get("replace_errors"):
            msg += tr("\n{n} file non sostituiti: vedi la colonna Verifica.", n=an["replace_errors"])
        if an.get("replaced_count") and self.archive.covers(an["src"]):
            self.archive.request_update(tr("file sostituiti in {p}", p=an["src"]))
            msg += tr("\nLa cartella fa parte dell'archivio: scansione e report HTML si aggiornano da soli.")
        messagebox.showinfo(tr("Sostituzione"), msg + tr("\n\nOra rileggo la cartella di origine per controllare il risultato."))
        self.convert.analyze_src()

    def tick_resources(self):
        try:
            self.resbar.update_values()
        except Exception as e:
            print("risorse:", e)
        self.after(2000, self.tick_resources)

    def on_close(self):
        if self.op.busy and not messagebox.askyesno(tr("Operazione in corso"), tr("È in corso: {n}. Chiudendo si interrompe. Chiudo?", n=self.op.name)):
            return
        self.monitor.close()  # la conversione continua: si chiude solo la finestra
        self.destroy()

    def tick(self):
        self.op.poll()
        for t in self.tabs:
            try:
                t.refresh()
            except Exception as e:  # una lettura a meta' non deve bloccare la finestra
                print("refresh:", e)
        self.after(POLL_MS, self.tick)


if __name__ == "__main__":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # testo nitido sugli schermi ad alta risoluzione
    except Exception:
        pass
    App().mainloop()
