# VideoOptimizer: regole e decisioni di progetto

Questo documento spiega **come ragiona il programma**: formato di destinazione, controllo della qualità, regole di analisi, modello di stima, sicurezza degli originali e scelte di progetto. Le istruzioni d'uso sono nel [README](../README.it.md).

---

## 1. Obiettivo

Portare un archivio video eterogeneo (film, serie, anime accumulati negli anni, in formati misti) a un **formato unico**:
- HEVC Main 10 in contenitore MKV;
- **senza perdita di qualità visibile**, misurata con VMAF;
- con il minimo peso possibile;
- sfruttando GPU NVIDIA (NVENC/NVDEC) e, se c'è, la GPU integrata Intel (Quick Sync).

Ogni file finale deve essere riproducibile in **riproduzione diretta** da una TV, perché il NAS che lo serve non è in grado di transcodificare.

### Vincoli fissi
- **Gli originali non si toccano** finché l'utente non preme "Sostituisci originali", e solo dopo una verifica senza errori. Fino a quel momento si lavora da A (origine, solo lettura) a B (destinazione).
- **Tutti i file in uscita sono MKV.**
- Un file che la TV o il browser non leggono si converte sempre. Tra quelli compatibili si ricodifica solo se il risparmio è **almeno il 10% e almeno 30 MB** (soglia modificabile).
- Gli originali sostituiti vanno nel **Cestino**, non vengono eliminati definitivamente.

---

## 2. Dispositivo di riferimento

Le regole di compatibilità seguono il profilo predefinito di una **TV Samsung del 2016** (gruppo 16TV_PREMIUM, fonte: Samsung Developers, "2016 TV Video Specifications") servita da un **NAS con CPU ARM senza transcodifica**. Si possono adattare in `analyze.py`.

- **Niente AV1**: Samsung lo supporta dai modelli 2020. Per questo il formato di destinazione è HEVC e non AV1.
- HEVC Main e Main 10 fino al 4K livello 5.1, solo in MKV, MP4 o TS. HDR10 sì; Dolby Vision no.
- H.264 solo a 8 bit: **Hi10P (H.264 10 bit) va ricodificato**.
- VP9 solo in WebM. MPEG-2, MPEG-4 Part 2 (DivX/Xvid), VC-1 e WMV supportati.
- Audio: AAC, AC3, E-AC-3, MP3, DTS core e PCM. **TrueHD no**; FLAC e Opus non garantiti.
- Sottotitoli: SRT sì; PGS e VobSub non vengono letti, ASS perde gli stili.

---

## 3. Formato di destinazione e parametri di codifica

- **Video:** HEVC Main 10 (`p010le`) in MKV, con i metadati di colore originali.
- **NVENC** (encoder principale):
  ```
  -c:v hevc_nvenc -preset p5 -tune hq -rc vbr -cq <q> -b:v 0 -multipass fullres
  -spatial-aq 1 -temporal-aq 1 -rc-lookahead 32 -bf 4 -b_ref_mode middle -profile:v main10
  ```
  Il preset si cambia con `"nvenc_preset"` in `config.json`. p5 è stato preferito a p7: 2–2,5 volte più veloce con bitrate e VMAF entro l'1%.
- **Quick Sync** (coda aggiuntiva):
  ```
  -c:v hevc_qsv -preset veryslow -global_quality <q> -profile:v main10 -pix_fmt p010le
  ```
  A parità di VMAF produce file dal 10 al 25% più piccoli di NVENC.
- **x265** (`medium`, `-tune animation` per gli anime) è supportato dal motore ma non usato: circa la metà più lento.
- **Intervalli di ricerca della qualità:** NVENC 18–36, QSV 12–30, x265 12–30.
- **Pipeline su GPU:** decodifica `-hwaccel cuda -hwaccel_output_format cuda`, conversione con `scale_cuda=format=p010le`, deinterlacciamento `bwdif_cuda`. Per H.264 10 bit, DivX e Xvid (NVDEC ne rovina alcuni, con GMC o certi B-frame), 4:2:2 o in caso di errore il file viene rifatto con la decodifica sulla CPU.
- **Deinterlacciamento:** `bwdif` quando `field_order` è tt, bb, tb o bt.
- **Timestamp:** AVI, MPG, VOB, TS e M2TS ricevono `-fflags +genpts`.
- **Audio originale:** si copiano AAC, AC3, E-AC-3, MP3, MP2, DTS e Vorbis; gli altri diventano E-AC-3 640k (più di 2 canali) o AAC 256k.
- **Sottotitoli:** `mov_text` diventa SRT, gli altri si copiano; allegati, capitoli e metadati restano. Se la lingua manca ed è stata indicata con «Lingua sottotitoli…» (`sottotitoli.py`, scelte in `data/lingue_sottotitoli.json`, legate a dimensione e durata del file), si scrive nell'MKV.
- **Etichetta:** ogni MKV prodotto porta il tag `VIDEOOPTIMIZER=<encoder q / remux> <data>`. Alla rilettura il file risulta "già ottimizzato" e non viene più rielaborato.
- **Data di creazione originale:** resta nei metadati del file nuovo (`creation_time`). Se l'originale non la contiene, o è fasulla (1970, 2036), si usa la più vecchia tra creazione e modifica del file su disco.
- **Scrittura sicura:** il file si scrive come `.part.mkv` e si rinomina a fine lavoro; poi si controlla che sia leggibile e che la durata coincida con l'originale (scarto massimo 2 s o 1%).

---

## 4. Controllo della qualità (VMAF)

- **Obiettivo:** VMAF medio ≥ **95** e nessuno spezzone sotto **93**.
- **Spezzoni:** 3 da 30 secondi al 20%, 50% e 80% della durata, estratti senza perdita (FFV1).
- **Ricerca:** binaria sul parametro di qualità; vince il valore più compresso che rispetta l'obiettivo.
- **Allineamento:** in VMAF entrambe le tracce passano per `settb=AVTB,setpts=N/25/TB`. Senza, i timestamp al millisecondo dei MKV disallineano libvmaf e il punteggio crolla.

### Controllo completo del file (`qualita.py`)
Tre spezzoni non dicono tutto: una scena difficile altrove può uscire rovinata anche con una media di 95. Con "Controllo completo della qualità" (attivo in partenza) ogni file ricodificato si misura per intero, su 1 fotogramma ogni 5.

- **Limiti:** media ≥ **94** e scena peggiore ≥ **85**. Una scena è una finestra di 2 secondi, quindi un singolo fotogramma non conta. Il limite 85 è stato scelto confrontando a occhio le immagini di scene vere: a 82–84 si perde un po' di grana e di dettaglio fine, a 77 la perdita si nota.
- **Se non basta** si cerca una qualità più alta sulle tre scene peggiori (10 secondi l'una, con 1 punto di margine) e si rifà il file, **una volta sola**.
- **Se nemmeno così basta:** un file già compatibile non si ricodifica e fa solo il remux; di uno incompatibile si tiene la versione migliore, con un avviso.
- **Avvisi:** colonna Qualità e pulsante "Qualità da controllare…". L'originale di un file con avviso non si sostituisce finché l'utente non accetta quel file. L'accettazione vale per percorso e dimensione: un file rifatto va controllato di nuovo.
- **Fotogrammi diversi:** se i due file non hanno lo stesso numero di fotogrammi (tipico dei vecchi DivX) il confronto si ripete per tempo invece che per numero. Se il punteggio resta basso il file risulta "non misurato", non "rovinato".
- **Punteggi illeggibili:** se il file dei punteggi c'è ma non si legge, la sostituzione si ferma: senza saperlo si perderebbero gli avvisi.
- **HDR:** il punteggio si registra ma non decide, perché è meno attendibile.
- **File già in destinazione senza punteggio:** si misurano senza rifarli; i remux no, perché le immagini sono quelle di prima.
- **Risparmio stimato:** se gli spezzoni dicono già che il risparmio non arriva alla soglia (con 5 punti di tolleranza) la codifica completa si salta.
- **Tempi:** si misurano circa 36 secondi di video in 720p al secondo, tanti con una misura sola quanti con due o tre insieme; per questo sono al massimo 2 alla volta. Su 8 file di prova il controllo ha allungato il lavoro del 29%, compreso un file rifatto.

I punteggi stanno in `data/qualita.json`, le accettazioni in `data/qualita_accettati.json`, perché interfaccia e conversione sono due processi distinti.

### Quando la codifica di prova viene scartata
Un solo valore di qualità vale per tutto il file. Se uno spezzone contiene una scena molto difficile (buio con grana o pioggia, molto movimento), per tenerlo a VMAF 95 serve una qualità alta anche nelle scene facili, e il file può risultare **più grande dell'originale**. In quel caso la codifica viene scartata e si fa solo il remux: la colonna Note riporta "codifica di prova −22% (più grande dell'originale): scartata". Un file più grande dell'originale si tiene solo se l'originale non è compatibile con la TV o con il browser.

---

## 5. Regole di analisi (`analyze.py`)

### Classi di risoluzione
| Classe | Condizione |
|---|---|
| 4K | larghezza ≥ 3200 o altezza ≥ 1800 |
| 1440p | larghezza ≥ 2200 o altezza ≥ 1300 |
| 1080p | larghezza ≥ 1700 o altezza ≥ 900 |
| 720p | larghezza ≥ 1100 o altezza ≥ 650 |
| SD | il resto |

### Compatibilità
- **Bloccanti:** AV1; H.264 a 10 bit, 4:2:2 o 4:4:4; HEVC fuori da MKV/MP4/M4V/TS/M2TS/MTS; HEVC Rext o 12 bit; codec non supportati; Dolby Vision profilo 5.
- **Avvisi:** H.264 oltre il livello 5.1; VP9 fuori da WebM; codec datati oltre il 720p a più di 30 fps; Dolby Vision con base HDR10; HLG; contenitori datati; DTS-HD, FLAC, Opus, ALAC o audio assente; sottotitoli a immagine o ASS.
- **Audio predefinito TrueHD:** problema risolto convertendo l'audio.

### Stima del risparmio
Modello calibrato su 30 file reali (NVENC HEVC 10 bit, VMAF ≥ 95).

1. **Bitrate obiettivo** (kbps) = bpp × larghezza × altezza × fps effettivi / 1000. Oltre 30 fps: 30 × (fps/30)^0,6. HDR: +15%.

   | bpp | 4K | 1440p | 1080p | 720p | SD |
   |---|---|---|---|---|---|
   | Animazione | 0,020 | 0,024 | 0,027 | 0,027 | 0,054 |
   | Live action | 0,024 | 0,032 | 0,038 | 0,045 | 0,080 |

2. **Rapporto minimo nuovo/vecchio per codec di origine:** MPEG-1/2 0,25 · MPEG-4/DivX/WMV3/VC-1/VP9 0,60 · WMV2/H.263/FLV1 0,55 · RV40 0,65 · VP8 0,70 · H.264 0,78 · **HEVC/AV1 1,0** (nessun risparmio con NVENC) · altri 0,65.
3. **Sorgenti già leggere** (sotto 1,6 volte l'obiettivo): rapporto non inferiore a 0,72.
4. **Nuovo bitrate** = il minore tra obiettivo e bitrate × rapporto, mai sotto il minore tra 300 kbps e il bitrate originale.
5. **Risparmio** = (vecchio − nuovo) × durata, al massimo il 95% del file; audio invariato.
6. **Validazione:** sul campione stimati 10,2 GB risparmiati contro 10,1 GB reali, errore medio del 7% per file.

### Azione consigliata (prima condizione vera)
La compatibilità si controlla sempre per prima, anche nei file già elaborati; il peso conta solo tra file compatibili.

1. Video che la TV o il browser non leggono → **Ricodificare, incompatibile**, anche senza risparmio e anche con il tag.
2. Dolby Vision → **remux** se manca solo l'audio, altrimenti **Lasciare** (da gestire a parte).
3. Tag `VIDEOOPTIMIZER` → **remux** se audio o contenitore non vanno bene, altrimenti **Lasciare, già ottimizzato**.
4. Risparmio ≥ 25% e ≥ 150 MB → **Ricodificare, forte risparmio**; l'audio si sistema nello stesso passaggio.
5. Risparmio ≥ 10% e ≥ 30 MB → **Ricodificare, risparmio medio**.
6. Audio o contenitore non adatti → **Remux**.
7. Altrimenti → **Lasciare, già efficiente**.

### Compatibilità con il browser
Vale sempre, insieme a quella con la TV: non c'è un profilo da scegliere.

- **Il browser apre** H.264 a 8 bit 4:2:0, HEVC Main e Main 10, VP8, VP9 e AV1 in MKV, MP4 o WebM; sente AAC e MP3.
- **La compatibilità viene prima del peso:** un video che la TV o il browser non leggono si ricodifica sempre, anche se il risultato è più grande e anche se ha già l'etichetta `VIDEOOPTIMIZER` (un remux può contenere ancora DivX).
- **Audio di film e serie:** AAC stereo 192k come prima traccia e originale dietro. Il browser suona la prima traccia che conosce; la predefinita resta l'originale, per la TV.
- **Più lingue:** ogni lingua senza una traccia che il browser sente (commenti esclusi) riceve il suo AAC stereo, titolo «Stereo (browser)», subito dopo la traccia già ascoltabile. Un file così resta «pronto», ma viene rifatto senza ricodificare il video.
- **Lingua:** se la prima traccia che il browser conosce non è nella lingua di quella predefinita, l'audio è da sistemare.
- **Verifica:** un risultato che nel browser non si vede o non si sente è un errore, quindi non può sostituire l'originale.
- **File già in destinazione:** si salta solo se va bene per entrambi, altrimenti si rifà.
- **ISO:** non si convertono; finiscono in `data/browser.csv` come "da gestire a mano".

### Tipo di contenuto
Nell'archivio lo decide la libreria. Nella conversione, in automatico, un file è animazione se il percorso contiene `cartoni`, `anime`, `animazione`, `cartoon` o `manga`.

---

## 6. Conversione (`convert.py`, `core.py`)

- File già presenti in B: saltati (un lavoro interrotto riprende da dove era rimasto).
- File "Lasciare" già in MKV: nessuna uscita.
- File da ricodificare: spezzoni, ricerca della qualità con l'encoder della coda, codifica completa, verifica. Sotto soglia → scartata (vedi §4).
- Altri: remux in MKV (oppure copia o salta, a scelta).
- Accessori (`.srt .ass .ssa .sub .idx .sup .nfo .jpg .png .txt`) copiati in B se l'opzione è attiva.
- **Code in parallelo:** predefinite 4 NVENC + 1 Quick Sync, avviate a 2 secondi l'una dall'altra. Con un solo file NVENC lavora a circa il 50%; con 4 codifiche e decodifica su GPU la CPU scende dal 90–99% al 15–25%.
- La conversione gira in un **processo separato**: chiudere la finestra non la ferma.

### Prestazioni misurate (4 code p5, pipeline su GPU, GeForce serie 50)
| 720p | 1080p | 4K |
|---|---|---|
| ~1.300 fps | ~660 fps | ~175 fps |

---

## 7. Sostituzione degli originali (`ciclo.py`)

Attiva solo dopo una verifica senza errori, senza lavori in corso e con le stesse cartelle verificate. Per ogni file:
- se l'originale non c'è più o la sua dimensione è cambiata, si salta;
- se esiste già un altro file con il nome di destinazione, si salta;
- il nuovo file viene copiato accanto all'originale come `<nome>.vo-tmp` e controllato;
- l'originale va nel **Cestino** (`SHFileOperationW` con `FOF_ALLOWUNDO`; su un NAS QNAP nel cestino di rete `@Recycle`, se attivo);
- il file temporaneo prende il nome definitivo e la copia in B viene eliminata.

**Percorsi lunghi e nomi particolari (`percorsi.py`).** Windows rifiuta i percorsi oltre 259 caratteri se non sono in forma estesa (`\\?\…`). Il programma lavora sui file in forma estesa e mostra o salva sempre quella normale. Il Cestino non accetta percorsi lunghi: in quel caso l'originale ci va con il nome accorciato (`nome~1.mp4`); se non riesce, riprende il suo nome. Un file illeggibile diventa una riga "errore lettura" e non ferma l'analisi.

Dopo la sostituzione l'origine viene riletta: i file risultano "già ottimizzati". Se la cartella fa parte dell'archivio, scansione e report si aggiornano da soli.

---

## 8. Archivio, report e registro

- **`scan_library.py`** è incrementale (rilegge solo i file nuovi o cambiati) e salva l'output di ffprobe in `data/inventory.db`. Una cartella non raggiungibile conserva i suoi dati.
- **`build_report.py`** genera `report.html` e `data/inventario.csv`.
- **`make_sd_list.py`** genera `data/lista_SD.xlsx` con i video sotto il 720p da sostituire con versioni migliori.
- **`registro_conversioni.csv`** (separatore `;`, virgola decimale, si apre in Excel) riceve una riga per ogni file convertito, rimuxato, copiato, in errore o sostituito. Le ultime due colonne sono "VMAF medio" e "Scena peggiore"; un registro delle versioni precedenti si aggiorna da solo, dopo una copia in `data/registro_prima_1.6.csv`.

---

## 9. Interfaccia (`VideoOptimizer.pyw`, Tkinter)

- **Converti:** i quattro passaggi del ciclo in alto, ciascuno con il suo stato (un clic lo avvia); cartelle e opzioni essenziali, con le opzioni avanzate richiudibili; **un solo pulsante principale**, che propone il passaggio successivo; "Sostituisci originali…" separato, in rosso, con conferma; riquadri di riepilogo; una colonna per coda di codifica; **una sola tabella** per l'intero ciclo: per ogni file categoria e risparmio stimato dall'analisi, esito, encoder e risparmio reale della conversione, esito della verifica. Esito e verifica sono scritti con simbolo e testo, non solo con il colore. Filtri rapidi per gruppo; clic sull'intestazione per ordinare (crescente, decrescente, ordine originale), clic destro per il filtro della colonna con ricerca e scelta dei valori, come in Excel. Prima della conversione i riquadri mostrano i totali dell'analisi.
- **Registro:** totali e storico delle conversioni, nella stessa tabella ordinabile e filtrabile.
- **Archivio:** percorsi (aggiungi, modifica, rimuovi), scansione, report, lista SD.
- **Barra delle risorse:** CPU, RAM, GPU, NVENC, NVDEC, VRAM, temperatura e consumo, ogni 2 secondi.
- **Tema chiaro e scuro:** pulsante "☾ Tema scuro" / "☀ Tema chiaro" in alto a destra, sulla riga delle schede (anche Ctrl+Maiusc+L). Al primo avvio segue il tema delle app di Windows; la scelta resta salvata in `stato/gui_settings.json`. Le due palette hanno gli stessi nomi di colore (token) e il testo ha un contrasto di almeno 4,5:1 in entrambe; anche la barra del titolo diventa scura.
- **Italiano e inglese:** selettore con le bandiere accanto al pulsante del tema. Al primo avvio segue la lingua di Windows; la scelta resta in `stato/gui_settings.json` (`lang`) e l'interfaccia si ricrea subito nella nuova lingua. I testi sono in `i18n.py`: nel codice restano in italiano e `tr()` li traduce; i testi scritti dai processi di lavoro (stati, note, messaggi) restano in italiano nei file di stato e `tx()` li traduce quando vengono mostrati.

---

## 10. Decisioni scartate

| Opzione | Motivo |
|---|---|
| AV1 come formato finale | La TV di riferimento non lo decodifica e il NAS non transcodifica |
| Tdarr, Unmanic, HandBrake con cartelle sorvegliate | Serviva controllo su qualità (VMAF), sicurezza degli originali e regole della TV |
| Preset NVENC p7 | Qualità uguale a p5 entro l'1% ma 2–2,5 volte più lento |
| NVDEC con una sola codifica | Nessun guadagno: il limite era NVENC. Utile solo con le code in parallelo |
| Upscaling del live action SD | La TV lo fa già bene; i file crescerebbero del 60–120% (vedi [upscaling.md](upscaling.md)) |
| Eliminazione definitiva degli originali | Si usa il Cestino |

---

## 11. Idee per le versioni successive

1. **Sorgenti HEVC:** NVENC non guadagna, Quick Sync e x265 arrivano a circa −40%. Si potrebbero instradare alla coda Quick Sync con una regola dedicata.
2. **Quick Sync come encoder principale** dove conta la dimensione: file più piccoli del 10–25%.
3. **Riconoscimento degli anime** nelle cartelle senza parole chiave nel percorso.
4. **Upscaling degli anime SD** con Real-CUGAN o Real-ESRGAN animevideov3.
5. **Nomi in conflitto** (`X.avi` e `X.mp4` nella stessa cartella): aggiungere un suffisso.
6. **Analisi, verifica e sostituzione in un processo separato**, come la conversione.
