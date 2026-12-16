# Contesto del progetto foto-triage

Serve a riprendere il lavoro in una nuova chat: incolla questo file e scrivi "leggi CONTEXT.md e continua da dove eravamo".

## Obiettivo
Ordinare in locale decine di migliaia di foto esportate da Google Drive/Foto (Takeout) su un SSD fisico:
separare meme, screenshot, chat, documenti; eliminare i duplicati sicuri; proteggere le sequenze/raffiche;
organizzare le foto da tenere in `Anno/Luogo`; metriche di precisione/confidence in una dashboard locale.
Come ultimo passo, opzionale: togliere i metadati e rinominare i file con la data.

## Decisioni prese
- Programma personalizzato in Python (no Immich), tutto in locale. Classificazione zero-shot con CLIP (open_clip) + OCR Tesseract + euristiche (nome file, metadati, proporzioni).
- Macchina: Linux sul PC con Ryzen AI 9, solo CPU. Alternativa: Windows con GPU NVIDIA 6-8 GB (CUDA 13). Il portatile MSI del 2018 (Debian, vecchio) è escluso. Il codice sceglie da solo GPU o CPU.
- Le foto da tenere vanno in `Foto/Anno/Luogo/` (la categoria soggetto resta solo nel CSV). Quelle senza data in `Foto/Senza_data/<categoria>/`.
- Da gestire a mano: `Da_gestire/` con Meme, Screenshot, Chat, Documenti, Scaricate, Dubbi.
- Duplicati: identici byte per byte e copie senza metadati con un unico originale simile -> `Da_cestinare/`. Mai cancellare. Con più candidati simili (raffiche) -> `Dubbi/`.
- Sequenze: stessa fotocamera, scatti a <= 10 s -> `seq_id`; mai cestinate se non identiche byte per byte. Metrica di controllo: integrità sequenze = 100%.
- Versioni modificate ma riconoscibili: si tengono, ereditano data e luogo, in `Anno/Luogo/Ereditate/`.
- Data in cascata: EXIF > JSON Takeout > nome file > ereditata da una foto quasi identica. La data di modifica del file NON si usa.
- Foto senza metadati: classificate comunque; soglie di confidenza tarate separatamente dai casi con metadati.
- Metadati: rimossi solo alla fine, con `--yes`, mantenendo orientamento e profilo colore; rinomina `AAAA-MM-GG_HHMMSS_nomeoriginale`. Nota: il risparmio di spazio è <2% (EXIF = 10-50 KB per foto).
- `apply` copia per default (`--move` sposta). I video non sono toccati. Il riconoscimento delle singole persone non è incluso.

## Stato
v0.1. Le fasi scan, dedup, plan, apply, report e finalize sono state provate su immagini sintetiche.
La classificazione (CLIP + OCR) NON è ancora stata eseguita su foto reali.

## Prossimi passi
1. Installare le dipendenze (README), provare `python -m foto_triage analizza --src <Takeout> --limit 500`.
2. Correggere gli errori che compaiono (probabili: exiftool, Tesseract, nomi dei JSON di Takeout).
3. Dashboard: etichettare ~300 foto, leggere precisione/recall, scegliere `CONF_MIN` in `config.py`, poi `soglie`.
4. Tarare i pesi euristici in `classify.fattori` e le soglie degli hash (`DUP_MAX`, `MOD_MAX`, `MARGIN`).
5. Eseguire su tutto l'archivio (`--force`), `apply`, `report`, eventuale `finalize`.

## Preferenze dell'utente
Risposte in italiano; per codice e comandi da terminale spiegare ogni istruzione e ogni elemento delle righe (non per traduzioni, email e testi); contraddirmi se dico qualcosa di sbagliato; frasi concise sugli argomenti accademici.
