# foto-triage

Riordina in locale decine di migliaia di foto, video e GIF esportati da Google (Takeout): separa meme, screenshot e chat,
elimina i duplicati sicuri, protegge le sequenze/raffiche e organizza il resto in `Anno/Luogo`.
Include una dashboard con le metriche di precisione.

> **Stato: v0.1.** Le fasi di scansione, duplicati, cartelle e report sono state provate su immagini di test;
> la classificazione CLIP/OCR non ancora su foto reali. Prova sempre prima su un campione (`--limit 500`).
> Il contesto completo del progetto (decisioni prese, prossimi passi) è in [CONTEXT.md](CONTEXT.md).

## Come funziona

```
Takeout ──► scan ──► dedup ──► classify ──► plan ──► apply ──► (finalize)
            hash     sequenze   CLIP+OCR    luoghi   copia      togli metadati
            EXIF     duplicati  confidence  cartelle SSD        e rinomina
            JSON     date ered.
```

Tutto gira sul tuo computer (nessuna foto esce). I modelli sono CLIP (zero-shot: non serve addestrarlo)
e Tesseract per l'OCR. Funziona su CPU, e usa la GPU NVIDIA da sola se la trova.

## Cartelle prodotte sull'SSD

```
SSD/
├─ Foto/
│   ├─ 2023/Roma/               foto e video con data e GPS
│   ├─ 2023/Roma/Ereditate/     versioni modificate che hanno ereditato data/luogo da un originale
│   ├─ 2023/Senza_luogo/        con data ma senza GPS
│   ├─ 2023/Dubbi/              dubbi con data (confidenza bassa, copie ambigue), da ricontrollare
│   └─ Senza_data/Persone|Paesaggi|Citta|Cibo|Animali|Altro/
├─ Da_gestire/
│   ├─ Meme/  Screenshot/  Chat/  Documenti/  Scaricate/
│   ├─ GIF/                     GIF senza data affidabile (di solito meme da WhatsApp)
│   └─ Dubbi/                   dubbi senza data e file illeggibili
├─ Video_senza_data/            video senza nessuna data
└─ Da_cestinare/
    ├─ identico/                stessi byte di un altro file
    └─ copia_senza_metadati/    copia ridimensionata di un originale con metadati (match unico)
```

## Da dove viene la data

In ordine: **EXIF** della foto → **JSON di Takeout** → **data scritta nel nome file**. La data di modifica del file non viene mai usata (spesso è la data dell'export).

Formati di nome riconosciuti, tra gli altri:

| Esempio | Data |
|---|---|
| `IMG_20230714_153022.jpg`, `PXL_20230714_153022123.jpg`, `VID_20230714_153022.mp4` | 14/07/2023 15:30:22 |
| `IMG-20230714-WA0003.jpg` (WhatsApp) | 14/07/2023 |
| `WhatsApp Image 2023-07-14 at 15.30.22.jpeg`, `Schermata 2023-07-14 alle 15.30.22.png` | 14/07/2023 15:30:22 |
| `Screenshot_2023-07-14-15-30-22-123_...jpg`, `Screenshot from 2023-07-14 15-30-22.png` | 14/07/2023 15:30:22 |
| `14-07-2023.jpg`, `foto 14.07.2023.jpg` (giorno-mese-anno) | 14/07/2023 |
| `FB_IMG_1689341422123.jpg`, `received_1689341422.jpeg` (timestamp) | 14/07/2023 |

Date impossibili (31 febbraio) o nel futuro vengono scartate. Per far vincere sempre il nome file sui metadati, in `foto_triage/config.py` metti `DATA_DAL_NOME_PRIMA = True`. Attenzione: per WhatsApp il nome contiene la data di **ricezione**, non di scatto. La protezione delle sequenze e dei duplicati usa comunque i metadati, qualunque sia l'impostazione.

## Video e GIF

Non vengono classificati per contenuto (CLIP lavora solo sulle foto): si ordinano con i metadati.

| File | Con data | Senza data |
|---|---|---|
| Video | `Foto/Anno/Luogo/`, accanto alle foto dello stesso evento (con `VIDEO_INSIEME_ALLE_FOTO = False` vanno in `Video/Anno/Luogo/`) | `Video_senza_data/` |
| GIF | `Foto/Anno/Luogo/` solo se la data viene da EXIF o JSON di Takeout (es. animazioni create da Google Foto) | `Da_gestire/GIF/` |

- La data dei video viene da EXIF/QuickTime (convertita da UTC all'ora locale), dal JSON di Takeout o dal nome file (`VID-20230714-WA0003.mp4`); il luogo dalle coordinate GPS del video, se ci sono.
- Duplicati: per video e GIF vale solo il controllo esatto (stessi byte).
- `finalize` rinomina anche video e GIF con la data, ma non ne toglie i metadati (pesano pochi KB su file da decine di MB).

## Principi di sicurezza

1. **Nel dubbio si tiene.** Un file con propri metadati (EXIF/JSON) è cestinabile solo se è identico byte per byte a un altro.
2. **Le sequenze sono protette.** Foto della stessa fotocamera a meno di 10 secondi l'una dall'altra ricevono un `seq_id`;
   nessuna somiglianza visiva può cancellarle. Il report mostra una verifica (integrità sequenze = 100%).
3. **Mai cancellare.** Lo script copia (di default) e sposta nelle cartelle; lo svuotamento di `Da_cestinare` lo fai tu.
4. **Ogni decisione è tracciata** in `catalog.csv` (`status`, `motivo`, `riferimento`).
5. I metadati si tolgono solo nell'ultimo passo, con conferma esplicita.

## Comando unico (consigliato)

```bash
./riordina.sh ~/Takeout /media/$USER/SSD_Foto --prova
```

```bash
./riordina.sh ~/Takeout /media/$USER/SSD_Foto
```

- `./riordina.sh`: lo script nella cartella del progetto. La prima volta installa da solo exiftool, Tesseract (chiede la password) e l'ambiente Python in `~/foto-env`, con torch e torchvision abbinati.
- primo argomento: la cartella del batch di foto esportate; secondo: la cartella di destinazione sull'SSD.
- `--prova`: analizza solo 500 foto e non copia nulla, per controllare i risultati nel report.
- senza opzioni: analizza tutto il batch, lo copia riorganizzato sull'SSD (gli originali restano) e salva il report in `~/Downloads/foto-triage-report/<batch>/report.html`.
- `--ricomincia`: rifà l'analisi del batch da zero (gli embedding CLIP già calcolati restano in cache).
- Se si interrompe, rilanciando lo stesso comando riparte dalla copia senza duplicare i file.
- Ogni batch ha la sua cartella di lavoro `~/foto_work/<nome cartella>`, quindi conviene dare a ogni export un nome diverso (es. `Takeout_2026-12`).

Le sezioni seguenti descrivono i singoli passi, utili per tarare soglie e categorie.

## Installazione manuale (Debian/Ubuntu)

```bash
git clone https://github.com/perrosantoz/organizzatorefoto.git
cd organizzatorefoto
sudo apt update
sudo apt install -y libimage-exiftool-perl tesseract-ocr tesseract-ocr-ita tesseract-ocr-eng python3-venv python3-pip
python3 -m venv ~/foto-env
source ~/foto-env/bin/activate
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
```

- `git clone ...`: scarica il repository; `cd organizzatorefoto` entra nella cartella.
- `sudo apt update`: aggiorna l'elenco dei pacchetti (`sudo` = permessi di amministratore).
- `sudo apt install -y ...`: installa exiftool (metadati), Tesseract con lingue italiano e inglese (OCR) e gli strumenti per gli ambienti Python; `-y` accetta le conferme.
- `python3 -m venv ~/foto-env`: crea un ambiente Python isolato in `~/foto-env`.
- `source ~/foto-env/bin/activate`: lo attiva (da rifare a ogni nuovo terminale).
- `pip install torch torchvision --index-url ...cpu`: installa PyTorch e torchvision **insieme**, nella versione solo CPU, dall'indirizzo indicato in `--index-url`. Vanno installati nello stesso comando: se le versioni non combaciano compare l'errore `operator torchvision::nms does not exist`. Con una GPU NVIDIA usa invece le istruzioni su pytorch.org.
- `pip install -r requirements.txt`: installa le altre librerie elencate nel file.

Requisiti: Python 3.10+ e pandas 2+. Tutti i comandi vanno lanciati dalla cartella `organizzatorefoto`.

## Uso

Sostituisci i percorsi con i tuoi. `--work` è la cartella dove vengono salvati catalogo e cache (default `~/foto_work`).

**1. Prova su un campione casuale di 500 foto**

```bash
python -m foto_triage analizza --src ~/Takeout --work ~/foto_work --limit 500
```

- `python -m foto_triage`: avvia il pacchetto come programma.
- `analizza`: esegue di seguito scan, dedup, classify e plan.
- `--src`: cartella con le foto esportate (le sottocartelle sono incluse; i file `.json` di Takeout devono restare accanto alle foto).
- `--work`: cartella di lavoro.
- `--limit 500`: elabora solo 500 foto scelte a caso (stesso campione a ogni esecuzione).

La prima volta il modello CLIP (~600 MB) viene scaricato automaticamente.

**2. Apri la dashboard, etichetta circa 300 foto e leggi le metriche**

```bash
streamlit run dashboard.py
```

- `streamlit run dashboard.py`: avvia la dashboard locale nel browser (di solito su `http://localhost:8501`).
- Nella scheda *Etichetta campione* indichi la categoria giusta di alcune foto. La scheda *Valutazione* calcola precisione, recall e propone la soglia di confidenza.

**3. Aggiorna le soglie in `foto_triage/config.py` (`CONF_MIN`) e riapplicale senza ricalcolare**

```bash
python -m foto_triage soglie --work ~/foto_work
```

- `soglie`: rilegge `conf` e `margin` già salvati e rimette in `Dubbi` solo le foto sotto soglia.

**4. Su tutto l'archivio**

```bash
python -m foto_triage analizza --src ~/Takeout --work ~/foto_work --force
```

```bash
python -m foto_triage apply --work ~/foto_work --dst /media/$USER/SSD_Foto
```

```bash
python -m foto_triage report --work ~/foto_work
```

- `--force`: riparte da zero ignorando il catalogo del test (gli embedding CLIP già calcolati restano in cache).
- `apply`: copia i file nelle cartelle sull'SSD (`--dst`). Opzioni: `--move` sposta invece di copiare; `--salta-cestino` non copia i file da cestinare. Se si interrompe, rilanciato riprende da dove era.
- `report`: salva grafici PNG e `report.html` in `~/Downloads/foto-triage-report` (cambia con `--out`).

**5. (Opzionale, irreversibile sull'SSD) togli i metadati e rinomina con la data**

```bash
python -m foto_triage finalize --work ~/foto_work --dst /media/$USER/SSD_Foto --yes
```

- Rimuove i metadati con exiftool mantenendo orientamento e profilo colore; poi rinomina i file di `Foto/` in `AAAA-MM-GG_HHMMSS_nomeoriginale.jpg`.
- Senza `--yes` non fa nulla. Se hai usato `apply --move`, non hai più gli originali: fai prima una prova su una copia.
- Opzioni: `--no-strip` (solo rinomina), `--no-rename` (solo metadati).

I singoli passi si possono lanciare anche separatamente: `scan`, `dedup`, `classify`, `plan` (vedi `python -m foto_triage --help`).

## Parametri da tarare (`foto_triage/config.py`)

| Parametro | Default | Significato |
|---|---|---|
| `SEQ_GAP_S` | 10 | secondi massimi tra due foto della stessa sequenza |
| `DUP_MAX` | 4 | distanza massima (hash percettivo) per considerare una copia identica |
| `MOD_MAX` | 12 | distanza massima per considerare una versione modificata |
| `MARGIN` | 6 | scarto minimo tra il miglior candidato e il secondo (altrimenti `Dubbi`) |
| `CONF_MIN`, `MARGIN_MIN` | 0.45, 0.10 | sotto queste soglie la foto va in `Dubbi` |
| `DATA_DAL_NOME_PRIMA` | False | True: la data nel nome file ha la precedenza su EXIF e JSON |
| `VIDEO_INSIEME_ALLE_FOTO` | True | video nelle cartelle `Foto/Anno/Luogo` (False: cartella `Video/` separata) |
| `HOME_CC` | IT | paese "di casa": all'estero la cartella luogo diventa `Città_CC` |

## Metriche

- **Dubbi %**: quanto lavoro manuale resta.
- **Precisione e recall per categoria** e **curva copertura/precisione**, separate per foto con e senza metadati (dalle etichette manuali).
- **Integrità sequenze**: devono restare tutti i fotogrammi distinti di ogni sequenza (obiettivo 100%).
- **Fonte della data**: quante date vengono da EXIF, JSON, nome file o ereditate.

## Struttura del codice

```
organizzatorefoto/
├─ README.md / CONTEXT.md / requirements.txt
├─ dashboard.py              interfaccia grafica locale (Streamlit)
└─ foto_triage/
   ├─ __main__.py            comandi da terminale
   ├─ config.py              categorie, soglie, nomi cartelle
   ├─ catalogo.py            lettura/scrittura del CSV
   ├─ scan.py                inventario, hash, metadati
   ├─ dedup.py               sequenze, duplicati, date ereditate
   ├─ ocr.py                 conteggio parole con Tesseract
   ├─ classify.py            classificazione con CLIP
   ├─ plan.py                luoghi, cartelle di destinazione, copia
   ├─ valutazione.py         etichette manuali e precisione
   ├─ metrics.py             grafici e report
   └─ finalize.py            rimozione metadati e rinomina
```

## Limiti noti

- Il riconoscimento delle singole persone non è incluso. Video e GIF non vengono classificati per contenuto.
- Takeout ha casi particolari nei nomi dei JSON: quelli più comuni sono gestiti, non tutti.
- Il luogo è la città più vicina (offline, database GeoNames), non l'indirizzo; i nomi possono essere in inglese (es. `Rome`).
- La rimozione metadati non riguarda HEIC/HEIF.
- I pesi euristici in `classify.py` (funzione `fattori`) sono ragionevoli ma da tarare sul tuo archivio.

## Problemi frequenti

**`RuntimeError: operator torchvision::nms does not exist`**: torch e torchvision hanno versioni diverse. Reinstallali insieme dall'indice CPU:

```bash
pip install --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cpu
```

**La barra `hash` sembra ferma / il disco è lento**: su un disco esterno USB la prima scansione può richiedere ore. Puoi interrompere con Ctrl+C e rilanciare lo stesso comando: gli hash già calcolati sono salvati in `~/foto_work/<batch>/hash_cache.jsonl` e non vengono ricalcolati. I video non vengono letti per intero (solo quelli con dimensione identica a un altro video, per trovare le copie).

**Il disco si blocca tutto (settori danneggiati)**: se per 60 s nessun file viene completato, lo script mostra quali file sta leggendo. Premendo Ctrl+C in quel momento, quei file vengono scritti in `~/foto_work/<batch>/sospetti.txt` e saltati al prossimo avvio (cancella il file per riprovarli). Verifica il disco con `sudo dmesg | grep -i "i/o error"`: se compaiono errori, copia prima i dati su un disco sano.

**Processi in parallelo**: di default al massimo 8 (`FOTO_PROCESSI=4 ./riordina.sh ...` per cambiarli; su un disco meccanico esterno meno processi possono essere più veloci).

**File danneggiati o che bloccano la lettura**: dopo 180 secondi un file viene saltato (si cambia con `FOTO_TIMEOUT=300 ./riordina.sh ...`). L'elenco è in `~/foto_work/<batch>/file_problematici.txt`; quei file non vengono copiati e restano nella cartella originale (`non_copiati.txt`).
