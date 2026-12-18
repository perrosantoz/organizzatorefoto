"""Fasi 0-1: inventario dei file, hash e metadati (EXIF + JSON di Takeout + data nel nome file)."""
import glob
import hashlib
import json
import os
import random
import re
import subprocess
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import imagehash
import pandas as pd
from PIL import Image, ImageOps
from tqdm import tqdm

from .catalogo import COLONNE, percorso_catalogo, salva
from .config import tipo_file

# Data nel nome: 20230714, 2023-07-14, 20230714_153022, IMG-20230714-WA0003 ...
RE_NOME_DATA = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"(?:[-_. T]?([01]\d|2[0-3])([0-5]\d)([0-5]\d))?(?!\d)"
)
RE_COPIA = re.compile(r"^(.*)\((\d+)\)(\.[^.]+)$")  # "foto(1).jpg": schema dei duplicati di Takeout


def elenca_immagini(src):
    """Percorre ricorsivamente la cartella e restituisce i percorsi delle immagini, in ordine."""
    trovati = []
    for radice, _cartelle, nomi in os.walk(src):
        for n in nomi:
            if tipo_file(n):
                trovati.append(os.path.join(radice, n))
    return sorted(trovati)


def hash_one(path):
    """Calcola SHA-256 (identità esatta), hash percettivo (somiglianza visiva) e dimensioni."""
    out = {"path": path, "sha256": "", "phash": "", "width": 0, "height": 0, "errore": ""}
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blocco in iter(lambda: f.read(1 << 20), b""):  # legge a blocchi da 1 MB
                h.update(blocco)
        out["sha256"] = h.hexdigest()
        if tipo_file(path) != "foto":   # video e GIF: solo l'hash esatto, niente hash percettivo
            return out
        with Image.open(path) as img:
            out["width"], out["height"] = img.size
            img.draft("RGB", (256, 256))  # i JPEG si decodificano già ridotti: molto più veloce
            img = ImageOps.exif_transpose(img).convert("RGB")
            out["phash"] = str(imagehash.phash(img))  # 64 bit in esadecimale
    except Exception as e:
        out["errore"] = str(e)[:100]
    return out


def leggi_exif(paths):
    """Chiama exiftool su un blocco di file; restituisce {percorso: tag}."""
    # -api QuickTimeUTC: le date dei video (salvate in UTC) vengono convertite in ora locale
    cmd = ["exiftool", "-json", "-n", "-charset", "filename=utf8", "-api", "QuickTimeUTC",
           "-DateTimeOriginal", "-CreateDate", "-MediaCreateDate", "-Make", "-Model",
           "-GPSLatitude", "-GPSLongitude", "-GPSCoordinates", *paths]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    try:
        dati = json.loads(r.stdout or "[]")
    except json.JSONDecodeError:
        dati = []
    return {d["SourceFile"]: d for d in dati}


def parse_exif_dt(s):
    """'2023:07:14 15:30:22' -> '2023-07-14T15:30:22' (stringa vuota se non valida)."""
    if not isinstance(s, str):
        return ""
    try:
        d = datetime.strptime(s[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return ""
    if d.year < 1990:
        return ""
    if re.fullmatch(r"[+-]\d{2}:\d{2}", s[19:25]):  # data con fuso (i video la salvano in UTC): converte in ora locale
        d = datetime.strptime(s[:25], "%Y:%m:%d %H:%M:%S%z").astimezone().replace(tzinfo=None)
    return d.isoformat()


def trova_sidecar(p):
    """Cerca il JSON di Takeout associato alla foto (gestisce i nomi più comuni)."""
    nome = p.name
    candidati = [p.with_name(nome + ".json"), p.with_name(nome + ".supplemental-metadata.json")]
    m = RE_COPIA.match(nome)
    if m:  # "foto(1).jpg" ha il JSON "foto.jpg(1).json"
        base, n, ext = m.groups()
        candidati.append(p.with_name(f"{base}{ext}({n}).json"))
        candidati.append(p.with_name(f"{base}{ext}.supplemental-metadata({n}).json"))
    for c in candidati:
        if c.exists():
            return c
    if len(nome) > 40:  # Takeout tronca i nomi lunghi: cerca per prefisso, solo se il risultato è unico
        trovati = glob.glob(os.path.join(glob.escape(str(p.parent)), glob.escape(nome[:40]) + "*.json"))
        if len(trovati) == 1:
            return Path(trovati[0])
    return None


def dati_json(p):
    """Restituisce (data ISO, lat, lon) dal JSON di Takeout; stringhe vuote se mancano."""
    c = trova_sidecar(p)
    if c is None:
        return "", "", ""
    try:
        d = json.loads(c.read_text(encoding="utf-8"))
    except Exception:
        return "", "", ""
    dt = ""
    ts = (d.get("photoTakenTime") or {}).get("timestamp")
    if ts:
        try:
            dt = datetime.fromtimestamp(int(ts)).isoformat()  # il JSON è in UTC: converte in ora locale
        except (ValueError, OSError):
            pass
    lat = lon = ""
    for chiave in ("geoData", "geoDataExif"):
        g = d.get(chiave) or {}
        if g.get("latitude") or g.get("longitude"):  # (0, 0) significa "nessun dato"
            lat, lon = g["latitude"], g["longitude"]
            break
    return dt, lat, lon


def data_da_nome(nome):
    """Estrae una data dal nome file; restituisce 'AAAA-MM-GG' oppure 'AAAA-MM-GGTHH:MM:SS'."""
    m = RE_NOME_DATA.search(nome)
    if not m:
        return ""
    a, me, g, hh, mi, ss = m.groups()
    try:
        if hh:
            return datetime(int(a), int(me), int(g), int(hh), int(mi), int(ss)).isoformat()
        datetime(int(a), int(me), int(g))  # controlla che il giorno esista (niente 31 febbraio)
        return f"{a}-{me}-{g}"
    except ValueError:
        return ""


def esegui(src, work, limite=0, force=False, processi=None):
    work = Path(work).expanduser()
    work.mkdir(parents=True, exist_ok=True)
    if percorso_catalogo(work).exists() and not force:
        raise SystemExit("Esiste già un catalogo in questa cartella di lavoro: usa --force per ricominciare da zero.")
    file = elenca_immagini(Path(src).expanduser().resolve())
    print(f"Trovati {len(file)} file (foto, video, GIF)")
    if not file:
        raise SystemExit("Nessun file trovato: controlla il percorso --src.")
    if limite and limite < len(file):
        random.seed(42)  # seme fisso: stesso campione a ogni esecuzione
        file = sorted(random.sample(file, limite))

    with ProcessPoolExecutor(processi) as ex:  # un processo per core
        hashes = list(tqdm(ex.map(hash_one, file, chunksize=16), total=len(file), desc="hash"))

    exif = {}
    for i in tqdm(range(0, len(file), 200), desc="exif"):  # exiftool a blocchi da 200 file
        exif.update(leggi_exif(file[i:i + 200]))

    righe = []
    for h in tqdm(hashes, desc="metadati"):
        p = Path(h["path"])
        e = exif.get(h["path"], {})
        riga = {c: "" for c in COLONNE}
        riga.update(h)
        exif_dt = (parse_exif_dt(e.get("DateTimeOriginal")) or parse_exif_dt(e.get("CreateDate"))
                   or parse_exif_dt(e.get("MediaCreateDate")))
        json_dt, jlat, jlon = dati_json(p)
        glat, glon = e.get("GPSLatitude"), e.get("GPSLongitude")
        if not isinstance(glat, (int, float)) and isinstance(e.get("GPSCoordinates"), str):  # video: "lat lon alt"
            try:
                glat, glon = (float(x) for x in e["GPSCoordinates"].split()[:2])
            except ValueError:
                pass
        if isinstance(glat, (int, float)) and isinstance(glon, (int, float)) and (glat or glon):
            lat, lon = glat, glon
        else:
            lat, lon = jlat, jlon
        riga.update(
            name=p.name, ext=p.suffix.lower(), tipo=tipo_file(p.name), size=os.path.getsize(p),
            make=str(e.get("Make", "")).strip(), model=str(e.get("Model", "")).strip(),
            exif_dt=exif_dt, json_dt=json_dt, nome_dt=data_da_nome(p.name),
            mtime_dt=datetime.fromtimestamp(os.path.getmtime(p)).isoformat(),
            lat=lat, lon=lon,
        )
        # Cascata delle fonti: EXIF > JSON > nome file (la data di modifica NON viene usata per ordinare)
        for fonte, v in (("exif", exif_dt), ("json", json_dt), ("nome", riga["nome_dt"])):
            if v:
                riga["date"], riga["date_source"] = v, fonte
                break
        righe.append(riga)

    df = pd.DataFrame(righe, columns=COLONNE).fillna("").astype(str)
    salva(df, work)
    con = (df["date_source"].isin(["exif", "json"])).sum()
    print(f"Catalogo salvato: {len(df)} file ({(df.tipo == 'video').sum()} video, {(df.tipo == 'gif').sum()} GIF), {con} con data EXIF/JSON, {(df['errore'] != '').sum()} illeggibili")
