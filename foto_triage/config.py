"""Impostazioni centrali: modifica qui categorie, soglie e nomi delle cartelle."""

# Estensioni considerate immagini (i video vengono ignorati)
IMG_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".bmp", ".tif", ".tiff"}

# Cartelle di destinazione sull'SSD
D_FOTO = "Foto"
D_GESTIRE = "Da_gestire"
D_CESTINARE = "Da_cestinare"
HOME_CC = "IT"  # codice paese "di casa": all'estero il luogo diventa Città_CC

# Categorie: chiave -> (nome cartella, prompt per CLIP). I prompt sono in inglese perché CLIP funziona meglio così.
KEEP = {  # foto da tenere: finiscono in Foto/Anno/Luogo (o Foto/Senza_data/<Cartella>)
    "persone": ("Persone", ["a photo of a person", "a selfie", "a group photo of friends or family"]),
    "paesaggi": ("Paesaggi", ["a landscape photo of mountains, sea, lake or countryside", "a scenic view of nature"]),
    "citta": ("Citta", ["a photo of a city street, a building or a monument", "a tourist photo of a town or landmark"]),
    "cibo": ("Cibo", ["a photo of food on a plate", "a photo of a meal or a drink on a table"]),
    "animali": ("Animali", ["a photo of an animal", "a photo of a pet dog or cat"]),
    "altro": ("Altro", ["a photo of an object, a room or a vehicle"]),
}
MANAGE = {  # da gestire a mano: finiscono in Da_gestire/<Cartella>
    "meme": ("Meme", ["a meme: a funny image with large caption text", "an internet joke image with text overlay"]),
    "screenshot": ("Screenshot", ["a screenshot of a smartphone or computer screen", "a screenshot of an app interface or a website"]),
    "chat": ("Chat", ["a screenshot of a messaging chat with message bubbles", "a group chat conversation screenshot"]),
    "documenti": ("Documenti", ["a photo of a paper document, receipt, form or whiteboard", "a scanned page with printed text"]),
    "scaricate": ("Scaricate", ["a stock photo or wallpaper downloaded from the internet", "a graphic, poster or illustration"]),
}
ALL = {**KEEP, **MANAGE}   # unione dei due dizionari
CATS = list(ALL)           # ordine fisso delle categorie (usato dalle matrici)

# Sequenze e duplicati
SEQ_GAP_S = 10   # secondi massimi tra due scatti della stessa sequenza
DUP_MAX = 4      # distanza di hash percettivo: <= è una copia identica
MOD_MAX = 12     # <= è una versione modificata riconoscibile
MARGIN = 6       # scarto minimo fra miglior candidato e secondo, altrimenti ambiguo

# Classificazione
CONF_MIN = 0.45    # sotto questa confidenza -> Dubbi
MARGIN_MIN = 0.10  # sotto questo scarto fra 1ª e 2ª categoria -> Dubbi
OCR_WORDS_SOME = 8   # parole lette che indicano "c'è del testo"
OCR_WORDS_MANY = 25  # parole lette che indicano "molto testo"
