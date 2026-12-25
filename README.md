# VideoOptimizer

**Italiano** · [English](README.en.md)

Converte un archivio video eterogeneo in un formato unico, **HEVC Main 10 in MKV**, sfruttando la GPU NVIDIA (NVENC) e la GPU integrata Intel (Quick Sync), **senza perdita di qualità visibile**: per ogni file cerca la compressione più alta che mantiene un punteggio **VMAF ≥ 95**.

Pensato per chi tiene i video su un NAS e li guarda su una TV in riproduzione diretta: i file prodotti sono compatibili senza transcodifica, gli originali vengono sostituiti solo dopo una verifica e finiscono nel Cestino.

![Tema chiaro e scuro](docs/screenshots/tema-chiaro-scuro.gif)

## Cosa fa

- **Analisi** di una cartella o dell'intero archivio: compatibilità con la TV, risparmio stimato, azione consigliata per ogni file.
- **Conversione da A a B** con più codifiche in parallelo (fino a 4 NVENC + 1 Quick Sync) e decodifica sulla GPU. La cartella di origine viene solo letta.
- **Qualità misurata**: 3 spezzoni per file, ricerca binaria del parametro di qualità con VMAF; se la codifica di un file già compatibile non fa risparmiare almeno il 10%, il file viene solo rimuxato in MKV.
- **Controllo completo della qualità**: ogni file ricodificato si misura dall'inizio alla fine. Se una scena scende sotto il limite il file si rifà una volta con una qualità più alta; se non basta ancora, l'originale non si sostituisce finché non hai confrontato i due file e accettato quello nuovo.
- **Data di creazione originale** conservata nei metadati del file convertito.
- **Audio degli anime per il browser**: nelle cartelle di anime e cartoni AC-3, E-AC-3 e DTS diventano AAC stereo, perché nel browser resterebbero muti.
- **Prima la compatibilità, poi il peso**: ogni file deve andare bene per la TV e per il browser. I video che uno dei due non legge (DivX, MPEG-2, WMV, H.264 a 10 bit) si ricodificano sempre, anche se il file non diventa più leggero; film e serie con audio AC-3 o DTS ricevono una traccia AAC stereo davanti all'originale. Se il file ha più lingue, ognuna riceve la sua, così nel browser si può scegliere. La colonna **Browser** e `data/browser.csv` elencano che cosa manca.
- **Lingua dei sottotitoli**: quando un file non la dichiara la scansione lo segnala, e **Lingua sottotitoli…** permette di indicarla guardando le prime righe. Il file resta com'è: la lingua si scrive nell'MKV alla conversione.
- **Verifica** dei file prodotti (leggibilità e durata) e **sostituzione degli originali**, che vanno nel Cestino.
- **Archivio**: scansione incrementale delle librerie, report HTML, lista Excel dei video a bassa risoluzione da sostituire.
- **Registro** delle conversioni (spazio risparmiato, tempi, esiti) apribile in Excel.
- **Una sola tabella per tutto il ciclo**: analisi, esito della conversione e verifica di ogni file affiancati. Clic sull'intestazione di una colonna per ordinare, clic destro per filtrare per valore, come in Excel.
- **Interfaccia in italiano e inglese**: si cambia con le bandiere in alto a destra.
- **Tema chiaro e scuro**: pulsante sole/luna in alto a destra (o Ctrl+Maiusc+L). Finché non scegli, segue il tema delle app di Windows.

## Requisiti

- Windows 10 o 11.
- Python 3.11 o successivo (`winget install Python.Python.3.13`), con `pip install -r requirements.txt`.
- FFmpeg con libvmaf, NVENC e Quick Sync, per esempio la build "full" di Gyan (`winget install Gyan.FFmpeg`). ffmpeg e ffprobe devono essere nel PATH, oppure si indica il percorso di ffprobe in `config.json`.
- Una GPU NVIDIA con NVENC HEVC 10 bit (GeForce serie 10 o successive; il parallelo a 4 codifiche è stato misurato su una serie 50). Quick Sync è facoltativo.

## Avvio

```powershell
git clone https://github.com/montagutiluca/VideoOptimizer.git
cd VideoOptimizer
pip install -r requirements.txt
pythonw VideoOptimizer.pyw
```

Al primo avvio viene creato `config.json` a partire da `config.example.json`. I percorsi dell'archivio si aggiungono dalla scheda **Archivio**: `config.json` resta solo sul tuo PC e non va nel repository.

## Il ciclo su una cartella

In alto nella scheda **Converti** i quattro passaggi mostrano dove sei; il pulsante blu propone sempre il passo successivo.

1. **Analizza origine**: legge ogni video con ffprobe e lo elenca nella tabella sotto (da ricodificare, remux, già a posto, già ottimizzato, errore) con il risparmio stimato.
2. **Converti**: da A a B, con una colonna di avanzamento per ogni coda. Si può chiudere la finestra: la conversione continua e riaprendo la si ritrova.
3. **Verifica destinazione**: ogni file prodotto deve essere leggibile e durare quanto l'originale.
4. **Sostituisci originali…** (in rosso, con conferma): ogni file convertito prende il posto del suo originale, che va nel Cestino (su un NAS QNAP nel cestino di rete `@Recycle`, se attivo). Prima controlla che l'originale non sia cambiato.

Dopo la sostituzione l'origine viene riletta: i file convertiti portano l'etichetta `VIDEOOPTIMIZER` e non verranno più rielaborati.

| Conversione in corso | Filtro di colonna |
|---|---|
| ![Conversione in corso](docs/screenshots/converti-in-corso.png) | ![Filtro di colonna](docs/screenshots/filtro-colonna.png) |

| Pronta la sostituzione (tema chiaro) | Pronta la sostituzione (tema scuro) |
|---|---|
| ![Tema chiaro](docs/screenshots/tema-chiaro.png) | ![Tema scuro](docs/screenshots/tema-scuro.png) |

| Registro | Archivio |
|---|---|
| ![Registro](docs/screenshots/registro.png) | ![Archivio](docs/screenshots/archivio.png) |

Il report HTML dell'archivio:

![Report dell'archivio](docs/screenshots/report.png)

## Prestazioni misurate

Con 4 codifiche NVENC p5 in parallelo e decodifica sulla GPU: circa 1.300 fps in 720p, 660 fps in 1080p e 175 fps in 4K. Su un campione di 30 file reali il risparmio è stato di circa il 50% sui file da ricodificare, con VMAF medio 95,0 sul file intero.

## File

| File | Ruolo |
|---|---|
| `VideoOptimizer.pyw` | Interfaccia grafica |
| `i18n.py` | Testi dell'interfaccia in inglese (l'italiano è nel codice) |
| `core.py` | Motore: ffmpeg, VMAF, ricerca della qualità, codifica, remux |
| `qualita.py` | Controllo completo: misura, scena peggiore, ricodifica, avvisi |
| `convert.py` | Conversione da A a B in parallelo (processo separato) |
| `ciclo.py` | Analisi dell'origine, verifica, sostituzione degli originali |
| `percorsi.py` | Percorsi oltre 260 caratteri e nomi di file particolari |
| `lista_browser.py` | Elenco dei file non adatti al browser (`data/browser.csv`) |
| `elenco_app.py` | Consegna ad [Anime List Manager](https://github.com/montagutiluca/AnimeListManager) i problemi nel browser e le lingue delle tracce: in `config.json` si indica la cartella dei dati dell'app in `cartella_app` |
| `tests/` | Test: `python -m unittest discover tests` |
| `registro.py` | Registro delle conversioni (`registro_conversioni.csv`) |
| `analyze.py` | Regole di compatibilità, modello di stima, azioni |
| `scan_library.py`, `build_report.py`, `make_sd_list.py`, `aggiorna_archivio.py` | Scansione dell'archivio, report HTML, lista SD |
| `settings.py`, `config.example.json` | Configurazione |
| `docs/PROGETTO.md` | Regole e decisioni di progetto |
| `docs/test_2026-12/` | Dati (anonimi) dei test di calibrazione |

## Licenza

[MIT](LICENSE)
