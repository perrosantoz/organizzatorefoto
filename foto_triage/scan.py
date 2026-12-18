"""Fasi 0-1: inventario dei file, hash e metadati (EXIF + JSON di Takeout + data nel nome file)."""
import glob
import hashlib
import json
import os
import random
import re
import subprocess
from concurrent.futures import TimeoutError as FuturesTimeout, as_completed
from datetime import datetime
from pathlib import Path

import imagehash
import pandas as pd
from PIL import Image, ImageOps
from pebble import ProcessPool
from tqdm import tqdm

from .catalogo import COLONNE, percorso_catalogo, salva
from .config import tipo_file

# Data nel nome: 20230714, 2023-07-14, 20230714_153022, IMG-20230714-WA0003 ...
RE_NOME_DATA = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"(?:[-_. T]?([01]\d|2[0-3])([0-5]\d)([0-5]\d))?(?!\d)"
)
RE_COPIA = re.compile(r"^(.*)\((\d+)\)(\.[^.]+)$")  # "foto(1).jpg": schema dei duplicati di Takeout
TIMEOUT_FILE_S = int(os.environ.get("FOTO_TIMEOUT", "180"))  # oltre questo tempo un file è considerato bloccato (disco danneggiato, file corrotto)


def elenca_immagini(src):
    """Percorre ricorsivamente la cartella e restituisce i percorsi delle immagini, in ordine."""
    trovati = []
    for radice, _cartelle, nomi in os.walk(src):
        for n in nomi:
            if tipo_file(n):
                trovati.append(os.path.join(radice, n))
    return sorted(trovati)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blocco in iter(lambda: f.read(1 << 20), b""):  # legge a blocchi da 1 MB
            h.update(blocco)
    return h.hexdigest()


def hash_one(path):
    """Calcola SHA-256 (identità esatta), hash percettivo (somiglianza visiva) e dimensioni.
    I video NON vengono letti qui: l'hash esatto si calcola dopo, solo se due video hanno la stessa dimensione."""
    out = {"path": path, "sha256": "", "phash": "", "width": 0, "height": 0, "errore": ""}
    try:
        if tipo_file(path) == "video":
            return out
        out["sha256"] = sha256_file(path)
        if tipo_file(path) != "foto":   # GIF: solo l'hash esatto, niente hash percettivo
            return out
        with Image.open(path) as img:
            out["width"], out["height"] = img.size
            img.draft("RGB", (256, 256))  # i JPEG si decodificano già ridotti: molto più veloce
            img = ImageOps.exif_transpose(img).convert("RGB")
            out["phash"] = str(imagehash.phash(img))  # 64 bit in esadecimale
    except Exception as e:
        out["errore"] = str(e)[:100]
    return out


def leggi_exif(paths, timeout=None):
    """Chiama exiftool su un blocco di file; restituisce {percorso: tag}. Solleva TimeoutExpired se si blocca."""
    # -api QuickTimeUTC: le date dei video (salvate in UTC) vengono convertite in ora locale
    cmd = ["exiftool", "-json", "-n", "-charset", "filename=utf8", "-api", "QuickTimeUTC",
           "-DateTimeOriginal", "-CreateDate", "-MediaCreateDate", "-Make", "-Model",
           "-GPSLatitude", "-GPSLongitude", "-GPSCoordinates", *paths]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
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


def chiave_file(path):
    """Dimensione e data di modifica: se cambiano, l'hash salvato in cache non vale più."""
    st = os.stat(path)
    return f"{st.st_size}:{int(st.st_mtime)}"


def calcola_hash(file, work, processi=None):
    """Hash di tutti i file in parallelo, con:
    - cache su disco (hash_cache.jsonl): se si interrompe, al riavvio riparte da dove era;
    - timeout per file: un file bloccato viene saltato (finisce in Dubbi) invece di fermare tutto;
    - barra di avanzamento che non si ferma per un singolo file lento."""
    cache_file = work / "hash_cache.jsonl"
    cache = {}
    if cache_file.exists():
        for riga in cache_file.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(riga)
                cache[(d["path"], d["chiave"])] = d
            except (json.JSONDecodeError, KeyError):
                pass
    risultati, da_fare = {}, []
    for p in file:
        try:
            k = chiave_file(p)
        except OSError as e:
            risultati[p] = {"path": p, "sha256": "", "phash": "", "width": 0, "height": 0, "errore": str(e)[:100]}
            continue
        if (p, k) in cache:
            risultati[p] = {c: cache[(p, k)][c] for c in ("path", "sha256", "phash", "width", "height", "errore")}
        else:
            da_fare.append((p, k))
    if len(file) - len(da_fare):
        print(f"Hash già calcolati (cache): {len(file) - len(da_fare)}")

    problematici = []
    with open(cache_file, "a", encoding="utf-8") as out, ProcessPool(max_workers=processi or os.cpu_count()) as pool:
        futuri = {pool.schedule(hash_one, args=(p,), timeout=TIMEOUT_FILE_S): (p, k) for p, k in da_fare}
        for fut in tqdm(as_completed(futuri), total=len(futuri), desc="hash"):  # in ordine di completamento
            p, k = futuri[fut]
            try:
                r = fut.result()
            except FuturesTimeout:
                r = {"path": p, "sha256": "", "phash": "", "width": 0, "height": 0,
                     "errore": f"bloccato oltre {TIMEOUT_FILE_S} s (file danneggiato o disco lento)"}
                problematici.append(p)
            except Exception as e:  # il processo è morto (es. memoria esaurita su un'immagine enorme)
                r = {"path": p, "sha256": "", "phash": "", "width": 0, "height": 0, "errore": str(e)[:100]}
                problematici.append(p)
            risultati[p] = r
            if p not in problematici:  # i file bloccati non vanno in cache: al prossimo giro si riprovano
                out.write(json.dumps({**r, "chiave": k}) + "\n")
                out.flush()

    # Video: hash esatto solo quando due o più video hanno la stessa dimensione (possibili copie identiche)
    per_dim = {}
    for p in file:
        if tipo_file(p) == "video" and not risultati[p]["errore"] and not risultati[p]["sha256"]:
            per_dim.setdefault(os.path.getsize(p), []).append(p)
    gemelli = [p for gruppo in per_dim.values() if len(gruppo) > 1 for p in gruppo]
    for p in tqdm(gemelli, desc="video con stessa dimensione"):
        try:
            risultati[p]["sha256"] = sha256_file(p)
        except OSError as e:
            risultati[p]["errore"] = str(e)[:100]

    if problematici:
        elenco = work / "file_problematici.txt"
        elenco.write_text("\n".join(problematici), encoding="utf-8")
        print(f"ATTENZIONE: {len(problematici)} file bloccati o illeggibili (andranno in Dubbi). Elenco: {elenco}")
    return [risultati[p] for p in file]


def leggi_tutti_exif(file):
    """exiftool a blocchi da 200 file, con tempo massimo: se un blocco si blocca, rilegge i file uno per uno."""
    exif, bloccati = {}, []
    for i in tqdm(range(0, len(file), 200), desc="exif"):
        blocco = file[i:i + 200]
        try:
            exif.update(leggi_exif(blocco, timeout=max(120, 3 * len(blocco))))
        except subprocess.TimeoutExpired:
            for p in tqdm(blocco, desc="exif file per file", leave=False):
                try:
                    exif.update(leggi_exif([p], timeout=TIMEOUT_FILE_S))
                except subprocess.TimeoutExpired:
                    bloccati.append(p)
    if bloccati:
        print(f"ATTENZIONE: exiftool bloccato su {len(bloccati)} file (andranno in Dubbi): {bloccati[:5]}")
    return exif, set(bloccati)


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

    hashes = calcola_hash(file, work, processi)

    exif, bloccati = leggi_tutti_exif([h["path"] for h in hashes if not h["errore"]])
    for h in hashes:
        if h["path"] in bloccati:
            h["errore"] = "metadati illeggibili (exiftool bloccato)"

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
