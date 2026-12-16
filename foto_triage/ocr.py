"""Conta le parole leggibili in un'immagine (modulo leggero: gira in processi separati)."""
import os
import re

os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # un solo thread per ogni istanza di Tesseract

import pytesseract
from PIL import Image, ImageOps


def conta_parole(path):
    try:
        with Image.open(path) as img:
            img.draft("RGB", (1600, 1600))
            img = ImageOps.exif_transpose(img).convert("L")  # scala di grigi: più veloce per l'OCR
            img.thumbnail((1400, 1400))
            testo = pytesseract.image_to_string(img, lang="ita+eng", timeout=20)
        return len(re.findall(r"[A-Za-zÀ-ÿ]{3,}", testo))   # parole di almeno 3 lettere
    except Exception:
        return 0
