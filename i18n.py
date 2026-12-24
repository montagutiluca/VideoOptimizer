"""Lingua dell'interfaccia: italiano (testi originali nel codice) e inglese.

tr("testo italiano", n=3)  -> il testo nella lingua attiva, con i segnaposto {n} riempiti.
tx(testo)                  -> traduce i testi scritti dai processi di lavoro (stati, note, messaggi),
                              che nei file di stato restano in italiano.
"""
import re

LANG = "it"
LANGS = ("it", "en")


def set_lang(lang):
    global LANG
    LANG = lang if lang in LANGS else "it"


def tr(s, /, **kw):
    """Testo nella lingua attiva. "testo|contesto" distingue chiavi uguali in italiano (es. "File|riquadro")."""
    base = s.split("|")[0]
    t = EN.get(s, base) if LANG == "en" else base
    return t.format(**kw) if kw else t


def num_sep(text):
    """Separatore decimale della lingua: virgola in italiano, punto in inglese."""
    return text.replace(".", ",") if LANG == "it" else text


def system_lang():
    """Lingua dell'interfaccia di Windows: italiano se e' italiano, altrimenti inglese."""
    try:
        import ctypes
        return "it" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x10 else "en"
    except Exception:
        return "it"


def thousands(n):
    s = f"{n:,}"
    return s.replace(",", ".") if LANG == "it" else s


# ----------------------------------------------------------------- interfaccia
EN = {
    # schede e intestazione
    "Converti": "Convert", "Registro": "Log", "Archivio": "Archive",
    "☀  Tema chiaro": "☀  Light theme", "☾  Tema scuro": "☾  Dark theme",
    "Lingua dell'interfaccia": "Interface language",
    # passaggi
    "Analizza origine": "Analyze source", "Verifica destinazione": "Verify destination",
    "Sostituisci originali": "Replace originals",
    "{n} file, {k} da ricodificare": "{n} files, {k} to re-encode",
    "legge i video e stima il risparmio": "reads the videos and estimates the saving",
    "in corso · {d} di {t}": "running · {d} of {t}",
    "{n} errori": "{n} errors", "completata": "completed", "fermata": "stopped",
    "da A a B, gli originali restano": "from A to B, originals stay",
    "{n} file ok": "{n} files ok", "durata e leggibilità di ogni file": "duration and readability of every file",
    "{n} file sostituiti": "{n} files replaced",
    "{n} file pronti · originali nel Cestino": "{n} files ready · originals to the Recycle Bin",
    "dopo una verifica senza errori": "after an error-free verification",
    # cartelle e opzioni
    "Origine (A)": "Source (A)", "Destinazione (B)": "Destination (B)", "Sfoglia…": "Browse…",
    "Contenuto": "Content", "File già efficienti": "Already efficient files",
    "Automatico (dal percorso)": "Automatic (from path)", "Animazione": "Animation", "Live action": "Live action",
    "Remux in MKV": "Remux to MKV", "Copia così com'è": "Copy as is", "Salta": "Skip",
    "▾ Nascondi opzioni avanzate": "▾ Hide advanced options", "▸ Opzioni avanzate": "▸ Advanced options",
    "Includi sottocartelle": "Include subfolders", "Copia sottotitoli esterni e locandine": "Copy external subtitles and posters",
    "Usa anche la GPU Intel (Quick Sync)": "Also use the Intel GPU (Quick Sync)",
    "Controllo completo della qualità": "Full quality check",
    "Qualità": "Quality", "Qualità da controllare": "Quality to review", "Qualità da controllare… ({n})": "Quality to review… ({n})",
    "Media": "Average", "Scena peggiore": "Worst scene", "Punto": "Position", "Motivo": "Reason",
    "qualità sotto il limite": "quality below the limit",
    "Apri originale": "Open original", "Apri convertito": "Open converted", "Accetta questo file": "Accept this file",
    "In questi file una scena è venuta peggio del limite, oppure la misura non è riuscita. Apri originale e convertito e confrontali nel punto indicato.":
        "In these files a scene came out worse than the limit, or the measurement failed. Open original and converted and compare them at the position shown.",
    "Finché non accetti un file, il suo originale non viene sostituito.": "Until you accept a file, its original is not replaced.",
    "{n} file da controllare: qualità": "{n} files to review: quality",
    "\n{n} file con un avviso sulla qualità restano fuori.": "\n{n} files with a quality warning are left out.",
    "Qualità minima (VMAF)": "Minimum quality (VMAF)", "Risparmio minimo (%)": "Minimum saving (%)",
    "Codifiche NVENC in parallelo": "Parallel NVENC encodes",
    "✓ Pronto": "✓ Ready", "→ Audio o contenitore": "→ Audio or container", "✕ Da ricodificare": "✕ To re-encode",
    "Lingua sottotitoli…": "Subtitle language…",
    "Lingua sottotitoli… ({n})": "Subtitle language… ({n})",
    "Lingua dei sottotitoli": "Subtitle language",
    "Traccia": "Track",
    "Formato": "Format",
    "Titolo nel file": "Title in the file",
    "Lingua": "Language",
    "Lingua:": "Language:",
    "non indicata": "not set",
    "Chiudi": "Close",
    "Queste tracce non dicono la lingua. Scegli una o più righe (Ctrl o Maiusc, Ctrl+A per tutte) e indica quale è.": "These tracks do not state their language. Pick one or more rows (Ctrl or Shift, Ctrl+A for all) and set it.",
    "I video restano come sono: la lingua arriva subito all'app e finisce nel file nuovo quando lo converti.": "The videos stay as they are: the language reaches the app right away and goes into the new file when you convert.",
    "Mostra solo quelle da indicare": "Show only those to set",
    "Assegna alle righe scelte": "Apply to the selected rows",
    "Togli la lingua": "Clear the language",
    "Leggi le prime battute": "Read the first lines",
    "Per riconoscere la lingua della riga scelta.": "To recognise the language of the selected row.",
    "{n} da indicare su {t}": "{n} to set out of {t}",
    "Tutte le tracce dicono la lingua.": "Every track states its language.",
    "Scegli prima almeno una riga.": "Select at least one row first.",
    "Scegli una sola riga.": "Select a single row.",
    "Leggo il file…": "Reading the file…",
    "Nessun testo nei primi dieci minuti, oppure sottotitoli fatti di immagini.": "No text in the first ten minutes, or image-based subtitles.",
    "audio web da aggiungere: {l}": "web audio to add: {l}",
    "Italiano": "Italian",
    "Inglese": "English",
    "Giapponese": "Japanese",
    "Cinese": "Chinese",
    "Coreano": "Korean",
    "Francese": "French",
    "Tedesco": "German",
    "Spagnolo": "Spanish",
    "? A mano": "? By hand", "Browser": "Browser", "Apri elenco browser (Excel)": "Open browser list (Excel)",
    "L'elenco si crea con «Aggiorna scansione e report».": "The list is created by “Update scan and report”.",
    # azioni
    "Ferma dopo i file in corso": "Stop after current files", "Interrompi subito": "Stop now",
    "Apri destinazione": "Open destination", "Sostituisci originali…": "Replace originals…",
    "Avvia conversione": "Start conversion", "Analizza di nuovo": "Analyze again",
    "Conversione in corso…": "Converting…", "Sostituzione pronta": "Ready to replace", "Attendi…": "Please wait…",
    # stato e riepilogo
    "File|riquadro": "Files", "Originali": "Originals", "Risparmiato": "Saved", "Tempo": "Time", "Errori": "Errors",
    "Coda {n}": "Queue {n}", "in attesa": "waiting", "da {t}": "for {t}",
    "Scegli le cartelle e premi «Analizza origine».": "Choose the folders and press “Analyze source”.",
    "Conversione: {s}": "Conversion: {s}", "in chiusura (finisce i file in corso)": "closing (finishing current files)",
    "resta {t}": "{t} left", "stima in corso…": "estimating…", "≈ {s} (stima)": "≈ {s} (estimate)",
    "Analisi del {d}: {n} video · {s} · risparmio stimato {e}": "Analysis of {d}: {n} videos · {s} · estimated saving {e}",
    "verifica: {ok} ok, {err} errori": "verification: {ok} ok, {err} errors",
    "sostituiti {n} file": "{n} files replaced",
    # filtri rapidi e tabella
    "Tutti": "All", "Ricodifica": "Re-encode", "Remux e copie": "Remux & copies", "Invariati": "Unchanged",
    "#": "#", "Analisi": "Analysis", "Stima": "Estimate", "Esito": "Result", "Encoder": "Encoder",
    "Originale": "Original", "Nuovo": "New", "Risparmio": "Saving", "Verifica": "Check", "Note": "Notes",
    "◔ In corso": "◔ Running", "○ In attesa": "○ Waiting", "✕ Errore": "✕ Error", "= Già presente": "= Already there",
    "✕ Interrotto": "✕ Interrupted", "✓ Ricodificato": "✓ Re-encoded", "→ Solo remux": "→ Remux only",
    "→ Copiato": "→ Copied", "– Invariato": "– Unchanged",
    "Clic sull'intestazione: ordina · clic destro: filtra": "Click a header: sort · right-click: filter",
    "Filtri: {cols}": "Filters: {cols}", "Rimuovi filtri": "Clear filters",
    "{v} di {t} righe": "{v} of {t} rows",
    # finestra del filtro
    "Filtro: {c}": "Filter: {c}", "↑ Crescente": "↑ Ascending", "↓ Decrescente": "↓ Descending",
    "Cerca…": "Search…", "Seleziona tutto": "Select all", "Nessuno": "None", "Applica": "Apply", "Annulla": "Cancel",
    "(vuoto)": "(empty)", "Mostrati i primi {n} valori: usa la ricerca": "First {n} values shown: use search",
    # messaggi
    "Attendi": "Please wait", "C'è già un'operazione in corso.": "Another operation is already running.",
    "Cartella di origine": "Source folder", "Scegli una cartella di origine esistente.": "Choose an existing source folder.",
    "Analisi dell'origine": "Source analysis",
    "Cartella di destinazione": "Destination folder",
    "La cartella di destinazione non esiste ancora: prima converti.": "The destination folder does not exist yet: convert first.",
    "Per verificare serve l'analisi dell'origine attuale. La eseguo ora insieme alla verifica?":
        "Verification needs an analysis of the current source. Run it now together with the verification?",
    "Verifica della destinazione": "Destination check",
    "Si attiva dopo una verifica della destinazione senza errori.": "Available after an error-free destination check.",
    "Sostituisco {n} file in\n{src}\n\n": "Replacing {n} files in\n{src}\n\n",
    "Originali: {o} → convertiti: {c} (risparmio {s}).\n\n": "Originals: {o} → converted: {c} (saving {s}).\n\n",
    "Gli originali vanno nel Cestino": "The originals go to the",
    " di rete del NAS (@Recycle), se è attivo nella condivisione; altrimenti vengono eliminati definitivamente.":
        " NAS network Recycle Bin (@Recycle) if enabled on the share; otherwise they are deleted permanently.",
    " di Windows.": " Windows Recycle Bin.",
    "\nI file convertiti prendono il loro posto e vengono tolti dalla cartella di destinazione.":
        "\nThe converted files take their place and are removed from the destination folder.",
    "\n\nSostituisco i file?": "\n\nReplace the files?",
    "Sostituzione": "Replacement",
    "Scegli la cartella di destinazione.": "Choose the destination folder.",
    "Cartelle": "Folders",
    "La destinazione non può essere la stessa cartella dell'origine o stare al suo interno.":
        "The destination cannot be the source folder or be inside it.",
    "Opzioni": "Options", "Qualità e risparmio minimo devono essere numeri.": "Quality and minimum saving must be numbers.",
    "Interrompi": "Stop", "Interrompo subito la conversione? I file in corso verranno rifatti al prossimo avvio.":
        "Stop the conversion now? Files in progress will be redone on the next start.",
    "Analisi non riuscita:\n{e}": "Analysis failed:\n{e}", "Verifica non riuscita:\n{e}": "Verification failed:\n{e}",
    "{n} file con errori: la sostituzione degli originali resta disattivata finché non vengono risolti (vedi la colonna Verifica).":
        "{n} files with errors: replacing the originals stays disabled until they are fixed (see the Check column).",
    "Sostituzione interrotta:\n{e}": "Replacement interrupted:\n{e}", "Sostituiti {n} file.": "{n} files replaced.",
    "\n{n} file non sostituiti: vedi la colonna Verifica.": "\n{n} files not replaced: see the Check column.",
    "file sostituiti in {p}": "files replaced in {p}",
    "\nLa cartella fa parte dell'archivio: scansione e report HTML si aggiornano da soli.":
        "\nThe folder is part of the archive: scan and HTML report update by themselves.",
    "\n\nOra rileggo la cartella di origine per controllare il risultato.":
        "\n\nNow re-reading the source folder to check the result.",
    "Operazione in corso": "Operation running",
    "È in corso: {n}. Chiudendo si interrompe. Chiudo?": "Running: {n}. Closing stops it. Close?",
    "Interrotto dall'utente. Riavviando riprende dai file non completati.":
        "Stopped by the user. Restarting resumes from unfinished files.",
    # archivio
    "Percorso dell'archivio": "Archive folder", "Nome della libreria:": "Library name:", "Cartella:": "Folder:",
    "Contenuto:": "Content:", "Il contenuto decide le stime: l'animazione si comprime molto di più.":
        "Content drives the estimates: animation compresses much more.",
    "OK": "OK", "Percorso": "Folder", "Servono nome e cartella.": "Name and folder are required.",
    "Percorsi dell'archivio": "Archive folders",
    "Percorsi letti dalla scansione. Ogni modifica ai percorsi, o la sostituzione di file convertiti "
    "dentro l'archivio, aggiorna da sola scansione, report HTML e lista SD.":
        "Folders read by the scan. Any change to the folders, or replacing converted files inside the archive, "
        "updates the scan, HTML report and SD list by itself.",
    "Libreria": "Library", "Stato": "Status", "File in inventario": "Files in inventory", "Dimensione": "Size",
    "Aggiungi percorso…": "Add folder…", "Modifica…": "Edit…", "Rimuovi": "Remove",
    "↻ Aggiorna scansione e report": "↻ Update scan and report", "richiesto": "requested",
    "Apri report archivio": "Open archive report", "Apri lista SD (Excel)": "Open SD list (Excel)",
    "Apri cartella del progetto": "Open project folder",
    "Questo percorso è già nell'archivio.": "This folder is already in the archive.",
    "Si sovrappone a «{p}»: i file verrebbero contati due volte.": "It overlaps “{p}”: files would be counted twice.",
    "{p} ora non è raggiungibile. Lo aggiungo comunque?": "{p} is not reachable now. Add it anyway?",
    "aggiunto {p}": "added {p}", "modificato {p}": "changed {p}", "rimosso {p}": "removed {p}",
    "Rimuovi percorso": "Remove folder",
    "Tolgo dall'archivio\n{p}?\n\nI file non vengono toccati: escono solo dall'inventario, dal report e dalla lista SD.":
        "Remove from the archive\n{p}?\n\nThe files are not touched: they only leave the inventory, the report and the SD list.",
    "verifica…": "checking…", "raggiungibile": "reachable", "non raggiungibile": "not reachable",
    "Report HTML aggiornato il {d}": "HTML report updated on {d}", "Report HTML non ancora creato": "HTML report not created yet",
    " · aggiornamento in corso ({r})": " · update running ({r})",
    " · i percorsi sono cambiati dopo l'ultimo report": " · folders changed after the last report",
    " · in coda un nuovo aggiornamento ({r})": " · new update queued ({r})",
    "Nessun aggiornamento eseguito da questa finestra.": "No update run from this window.",
    # registro
    "Apri in Excel": "Open in Excel", "File convertiti": "Converted files", "Spazio risparmiato": "Space saved",
    "Liberato nell'archivio": "Freed in the archive", "Tempo di conversione": "Conversion time",
    "Data e ora": "Date and time", "Operazione": "Operation",
    "Il registro si crea con la prima conversione.": "The log is created by the first conversion.",
    "{f} · {n} righe dal {d}. Il tempo è quello di lavoro di ogni file: con più code in parallelo la durata reale è minore.":
        "{f} · {n} rows since {d}. Time is the work time of each file: with parallel queues the real duration is shorter.",
    "Nessuna conversione registrata: il registro si crea con la prima conversione.":
        "No conversion logged: the log is created by the first conversion.",
    # risorse
    "nvidia-smi non disponibile": "nvidia-smi not available",
}

# ------------------------------------------------- testi dei processi di lavoro
VALUES = {  # valori esatti
    "da ricodificare": "to re-encode", "remux in MKV": "remux to MKV", "già a posto": "already fine",
    "già ottimizzato": "already optimized", "errore lettura": "read error",
    "ok": "ok", "sostituito": "replaced", "nessun file nuovo (resta l'originale)": "no new file (original kept)",
    "saltato (resta l'originale)": "skipped (original kept)", "non ancora convertito": "not converted yet",
    "in corso": "running", "in attesa": "waiting", "completato": "completed", "fermato": "stopped",
    "interrotto": "interrupted", "errore": "error", "già presente": "already there",
    "ricodifica": "re-encode", "remux": "remux", "copia": "copy", "conversione": "conversion",
    "sostituzione nell'archivio": "replaced in archive",
    "analisi": "analysis", "estrazione spezzoni": "extracting clips", "controllo qualità": "quality check",
    "sotto il limite": "below the limit", "non misurata": "not measured",
    "misura non riuscita": "measurement failed", "fotogrammi diversi dall'originale": "frames differ from the original",
    "Elenco dei file...": "Listing files...",
    "Fermato su richiesta. Riavviando riprende dai file non completati.":
        "Stopped on request. Restarting resumes from unfinished files.",
    "Interrotto dall'utente. Riavviando riprende dai file non completati.":
        "Stopped by the user. Restarting resumes from unfinished files.",
    "La cartella di destinazione non può essere dentro quella di origine.":
        "The destination folder cannot be inside the source folder.",
}
PATTERNS = [(re.compile(a), b) for a, b in (  # frammenti dentro testi composti
    (r"codifica di prova ([+-]?\d+%) \(più grande dell'originale\): scartata", r"test encode \1 (larger than the original): discarded"),
    (r"codifica di prova ([+-]?\d+%) \(sotto la soglia del (\d+%)\): scartata", r"test encode \1 (below the \2 threshold): discarded"),
    (r"ricerca qualità (.+?): prova q (\d+)", r"quality search \1: trying q \2"),
    (r"^codifica (.+?) q (\d+)", r"encoding \1 q \2"),
    (r"^ricodifica: scena difficile a (\d+:\d\d)", r"re-encoding: difficult scene at \1"),
    (r"rifatto per una scena difficile a (\d+:\d\d)", r"redone for a difficult scene at \1"),
    (r"qualità sotto il limite a (\d+:\d\d)", r"quality below the limit at \1"),
    (r"scena rovinata a (\d+:\d\d): codifica scartata", r"damaged scene at \1: encode discarded"),
    (r"risparmio stimato sotto la soglia: non codificato", "estimated saving below the threshold: not encoded"),
    (r"qualità non misurata", "quality not measured"),
    (r"il file convertito è cambiato dopo la verifica: verifica di nuovo", "the converted file changed after the verification: verify again"),
    (r"ha un avviso sulla qualità da controllare", "it has a quality warning to review"),
    (r"punteggi della qualità illeggibili: ", "quality scores unreadable: "),
    (r"misura non riuscita", "measurement failed"),
    (r"fotogrammi diversi dall'originale", "frames differ from the original"),
    (r"^(\d+) video da elaborare", r"\1 videos to process"),
    (r"^Finito in (\d+) min · risparmiati (.+?) · errori: (\d+)", r"Finished in \1 min · saved \2 · errors: \3"),
    (r"ancora non adatto al browser: ", "still not suitable for the browser: "),
    (r"lingue senza audio ", "languages without audio: "),
    (r"^errore sostituzione: ", "replace error: "),
    (r"^errore: ", "error: "),
    (r"durata diversa \((\d+) s invece di (\d+) s\)", r"different duration (\1 s instead of \2 s)"),
    (r"conversione fallita", "conversion failed"),
    (r"remux in MKV", "remux to MKV"),
    (r"già efficiente", "already efficient"),
    (r"già ottimizzato", "already optimized"),
    (r"Dolby Vision \(da gestire a parte\)", "Dolby Vision (handle separately)"),
)]


def tx(text):
    if LANG != "en" or not text or not isinstance(text, str):
        return text
    if text in VALUES:
        return VALUES[text]
    for rx, rep in PATTERNS:
        text = rx.sub(rep, text)
    return text
