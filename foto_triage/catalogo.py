"""Lettura/scrittura del catalogo CSV e piccole utilità condivise."""
from pathlib import Path

import pandas as pd
from PIL import Image, ImageOps

try:  # permette a Pillow di aprire i file HEIC/HEIF (foto iPhone)
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

# Colonne del catalogo (una riga per foto)
COLONNE = [
    "path", "name", "ext", "tipo",      # tipo: foto | video | gif
    "size", "sha256", "phash", "width", "height", "errore",
    "make", "model", "exif_dt", "json_dt", "nome_dt", "mtime_dt",
    "lat", "lon", "date", "date_source",       # date_source: exif | json | nome | duplicato | (vuoto)
    "luogo", "seq_id", "status", "motivo", "riferimento",  # status: keep | cestina | dubbi
    "categoria", "cat_clip", "conf", "margin", "ocr_words",
    "dest_dir", "dest",
]


def percorso_catalogo(work):
    return Path(work).expanduser() / "catalog.csv"


def carica(work):
    # dtype=str e keep_default_na=False: tutto resta testo e le celle vuote restano "" (niente NaN)
    df = pd.read_csv(percorso_catalogo(work), dtype=str, keep_default_na=False)
    for c in COLONNE:          # cataloghi creati con versioni precedenti: aggiunge le colonne mancanti
        if c not in df.columns:
            df[c] = "foto" if c == "tipo" else ""
    return df


def salva(df, work):
    df.to_csv(percorso_catalogo(work), index=False)


def numero(serie):
    """Converte una colonna di testo in numeri (i valori non numerici diventano NaN)."""
    return pd.to_numeric(serie, errors="coerce")


def imposta(df, righe, **campi):
    """Assegna valori fissi alle righe indicate (maschera booleana, indice singolo o lista di indici)."""
    for colonna, valore in campi.items():
        df.loc[righe, colonna] = valore


def anteprima(path, lato=700):
    """Apre un'immagine, la ruota secondo l'EXIF e la riduce per mostrarla nella dashboard."""
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((lato, lato))
        return img
