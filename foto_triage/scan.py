"""Fasi 0-1: inventario dei file, hash e metadati (EXIF + JSON di Takeout + data nel nome file)."""
import glob
import hashlib
import json
import os
import random
import re
import subprocess
import time
from concurrent.futures import FIRST_COMPLETED, TimeoutError as FuturesTimeout, wait
from datetime import datetime
from pathlib import Path

import imagehash
import pandas as pd
from PIL import Image, ImageOps
from pebble import ProcessPool
from tqdm import tqdm

from .catalogo import COLONNE, percorso_catalogo, salva
from .config import DATA_DAL_NOME_PRIMA, tipo_file

# Data nel nome: 20230714, 2023-07-14, 20230714_153022, IMG-20230714-WA0003 ...
# Ora opzionale dopo la data: 153022, 15.30.22, 15-30-22, 15_30_22, "at 15.30.22", "alle 15.30.22", con o senza millisecondi
_ORA = (r"(?:(?:[-_. T]|\s+(?:at|alle|um|a las)\s+)?"
        r"([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d)(?:\d{1,3}|[._]\d{1,3})?)?(?!\d)")
# Anno-mese-giorno: 20230714, 2023-07-14, 2023_07_14, IMG_20230714_153022, PXL_20230714_153022123
RE_NOME_AMG = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])" + _ORA)
# Giorno-mese-anno, separatori obbligatori: 14-07-2023, 14.07.2023, 14_07_2023 (formato italiano)
RE_NOME_GMA = re.compile(r"(?<!\d)(0?[1-9]|[12]\d|3[01])[-_. ](0?[1-9]|1[0-2])[-_. ]((?:19|20)\d{2})" + _ORA)
# Timestamp Unix (secondi o millisecondi): FB_IMG_1689341422123.jpg, received_1689341422.jpeg, 1689341422123.jpg
RE_NOME_EPOCH = re.compile(r"^(?:fb_img_|received_|image_|img_)?(1[0-9]{9})(\d{3})?(?:[-_ (].*)?$", re.IGNORECASE)
RE_COPIA = re.compile(r"^(.*)\((\d+)\)(\.[^.]+)$")  # "foto(1).jpg": schema dei duplicati di Takeout
# Processi in parallelo: su un disco esterno troppe letture insieme rallentano (il disco salta da un file all'altro)
PROCESSI = int(os.environ.get("FOTO_PROCESSI", min(os.cpu_count() or 4, 8)))
STALLO_S = int(os.environ.get("FOTO_STALLO", "60"))  # nessun file completato per questo tempo: avvisa e mostra quali file sono in lettura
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
    stem = nome.rsplit(".", 1)[0]
    oggi = datetime.now()
    candidati = []
    m = RE_NOME_AMG.search(stem)
    if m:
        a, me, g, hh, mi, ss = m.groups()
        candidati.append((a, me, g, hh, mi, ss))
    m = RE_NOME_GMA.search(stem)
    if m:
        g, me, a, hh, mi, ss = m.groups()
        candidati.append((a, me, g, hh, mi, ss))
    for a, me, g, hh, mi, ss in candidati:
        try:
            d = datetime(int(a), int(me), int(g), int(hh or 0), int(mi or 0), int(ss or 0))  # niente 31 febbraio
        except ValueError:
            continue
        if d > oggi:                       # una data nel futuro non è una data di scatto
            continue
        return d.isoformat() if hh else d.strftime("%Y-%m-%d")
    m = RE_NOME_EPOCH.match(stem)
    if m:
        d = datetime.fromtimestamp(int(m.group(1)))  # ora locale
        if datetime(2004, 1, 1) <= d <= oggi:        # solo date plausibili per una foto digitale
            return d.isoformat()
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
    sospetti_file = work / "sospetti.txt"   # file che hanno bloccato il disco in un'esecuzione precedente
    sospetti = set(sospetti_file.read_text(encoding="utf-8").splitlines()) if sospetti_file.exists() else set()
    risultati, da_fare = {}, []
    problematici = []
    for p in file:
        if p in sospetti:
            risultati[p] = {"path": p, "sha256": "", "phash": "", "width": 0, "height": 0,
                            "errore": "saltato: bloccava la lettura in un'esecuzione precedente (sospetti.txt)"}
            problematici.append(p)
            continue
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

    if sospetti & set(file):
        print(f"Salto {len(sospetti & set(file))} file sospetti (elenco in {sospetti_file}; cancellalo per riprovarli)")

    def registra(p, k, r, ok):
        risultati[p] = r
        if ok:  # i file bloccati non vanno in cache: al prossimo giro si riprovano
            out.write(json.dumps({**r, "chiave": k}) + "\n")
            out.flush()
        else:
            problematici.append(p)

    out = open(cache_file, "a", encoding="utf-8")
    pool = ProcessPool(max_workers=processi or PROCESSI)
    futuri = {pool.schedule(hash_one, args=(p,), timeout=TIMEOUT_FILE_S): (p, k) for p, k in da_fare}
    in_attesa = set(futuri)
    barra = tqdm(total=len(futuri), desc="hash")
    ultimo_progresso = time.monotonic()
    avvisato = False
    try:
        while in_attesa:
            fatti, in_attesa = wait(in_attesa, timeout=10, return_when=FIRST_COMPLETED)
            for fut in fatti:
                p, k = futuri[fut]
                try:
                    registra(p, k, fut.result(), True)
                except FuturesTimeout:
                    registra(p, k, {"path": p, "sha256": "", "phash": "", "width": 0, "height": 0,
                                    "errore": f"bloccato oltre {TIMEOUT_FILE_S} s (file danneggiato o disco lento)"}, False)
                except Exception as e:  # il processo è morto (es. memoria esaurita su un'immagine enorme)
                    registra(p, k, {"path": p, "sha256": "", "phash": "", "width": 0, "height": 0,
                                    "errore": str(e)[:100]}, False)
            if fatti:
                barra.update(len(fatti))
                ultimo_progresso, avvisato = time.monotonic(), False
            elif not avvisato and time.monotonic() - ultimo_progresso > STALLO_S:
                in_lettura = [futuri[f][0] for f in in_attesa if f.running()]
                (work / "in_corso.txt").write_text("\n".join(in_lettura), encoding="utf-8")
                barra.write(f"\n!! Nessun file completato da {STALLO_S} s. In lettura ora ({len(in_lettura)}):")
                for x in in_lettura[:10]:
                    barra.write(f"   {x}")
                barra.write("   Se il disco ha settori danneggiati, i messaggi del kernel lo mostrano: sudo dmesg | tail -30\n"
                            "   Se premi Ctrl+C ora, questi file vengono saltati al prossimo avvio.")
                avvisato = True
    except KeyboardInterrupt:
        barra.close()
        if time.monotonic() - ultimo_progresso > STALLO_S:  # interrotto durante un blocco: i file in lettura sono sospetti
            nuovi = [futuri[f][0] for f in in_attesa if f.running()]
            with open(sospetti_file, "a", encoding="utf-8") as f:
                f.writelines(x + "\n" for x in nuovi)
            print(f"\nInterrotto durante un blocco: {len(nuovi)} file aggiunti a {sospetti_file} (saltati al prossimo avvio).")
        print(f"Interrotto. Hash salvati: {len(risultati)}. Rilancia lo stesso comando per riprendere.")
        out.close()
        pool.stop()
        os._exit(130)  # esce subito, senza aspettare i processi bloccati sul disco
    barra.close()
    out.close()
    pool.close()
    pool.join()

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
        # Cascata delle fonti: EXIF > JSON > nome file (la data di modifica NON viene usata per ordinare).
        # Con DATA_DAL_NOME_PRIMA = True il nome file passa davanti a tutto.
        fonti = [("exif", exif_dt), ("json", json_dt), ("nome", riga["nome_dt"])]
        if DATA_DAL_NOME_PRIMA:
            fonti = fonti[2:] + fonti[:2]
        for fonte, v in fonti:
            if v:
                riga["date"], riga["date_source"] = v, fonte
                break
        righe.append(riga)

    df = pd.DataFrame(righe, columns=COLONNE).fillna("").astype(str)
    salva(df, work)
    con = (df["date_source"].isin(["exif", "json"])).sum()
    print(f"Catalogo salvato: {len(df)} file ({(df.tipo == 'video').sum()} video, {(df.tipo == 'gif').sum()} GIF), {con} con data EXIF/JSON, {(df['errore'] != '').sum()} illeggibili")
