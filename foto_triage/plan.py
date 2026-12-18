"""Luoghi, cartelle di destinazione e copia/spostamento dei file."""
import re
import shutil
from pathlib import Path

from tqdm import tqdm

from .catalogo import carica, numero, salva
from .config import (D_CESTINARE, D_FOTO, D_GESTIRE, D_GIF, D_VIDEO_SENZA_DATA, HOME_CC, KEEP, MANAGE,
                     VIDEO_INSIEME_ALLE_FOTO)


def nome_luogo(r):
    n = re.sub(r'[\\/:*?"<>|]', "", r.get("name", "")).strip() or "Senza_luogo"  # toglie caratteri vietati
    cc = r.get("cc", "")
    return n if cc == HOME_CC or not cc else f"{n}_{cc}"


def assegna_luoghi(df):
    """Da latitudine/longitudine al nome della città più vicina (offline, libreria reverse_geocoder)."""
    lat, lon = numero(df["lat"]), numero(df["lon"])
    ok = lat.notna() & lon.notna() & (df["status"] != "cestina")
    if not ok.any():
        return
    import reverse_geocoder as rg
    chiavi = [(round(a, 2), round(b, 2)) for a, b in zip(lat[ok], lon[ok])]  # ~1 km: meno ricerche
    uniche = sorted(set(chiavi))
    mappa = {c: nome_luogo(r) for c, r in zip(uniche, rg.search(uniche, mode=1))}
    df.loc[ok, "luogo"] = [mappa[c] for c in chiavi]


def cartella_dest(r):
    if r["status"] == "cestina":
        return f"{D_CESTINARE}/{r['motivo']}"
    if r["status"] == "dubbi":
        if r["date"] and not r["errore"]:          # dubbio con data: nella cartella Dubbi del suo anno
            return f"{D_FOTO}/{r['date'][:4]}/Dubbi"
        return f"{D_GESTIRE}/Dubbi"                 # senza data o file illeggibile
    luogo = r["luogo"] or "Senza_luogo"
    if r["tipo"] == "video":   # video: solo in base ai metadati
        if not r["date"]:
            return D_VIDEO_SENZA_DATA
        radice = D_FOTO if VIDEO_INSIEME_ALLE_FOTO else "Video"
        return f"{radice}/{r['date'][:4]}/{luogo}"
    if r["tipo"] == "gif":     # GIF: in Anno/Luogo solo con data affidabile (EXIF/JSON), altrimenti da gestire
        if r["date_source"] in ("exif", "json"):
            return f"{D_FOTO}/{r['date'][:4]}/{luogo}"
        return D_GIF
    cat = r["categoria"]
    if cat in MANAGE:
        return f"{D_GESTIRE}/{MANAGE[cat][0]}"
    if cat not in KEEP:
        return f"{D_GESTIRE}/Non_classificate"
    if r["date"]:
        base = f"{D_FOTO}/{r['date'][:4]}/{luogo}"
        return base + "/Ereditate" if r["date_source"] == "duplicato" else base
    return f"{D_FOTO}/Senza_data/{KEEP[cat][0]}"


def pianifica(work):
    df = carica(work)
    assegna_luoghi(df)
    df["dest_dir"] = [cartella_dest(r) for r in df.to_dict("records")]
    salva(df, work)
    riassunto = (df["dest_dir"].str.replace(r"^Foto/\d{4}/Dubbi$", "Foto/Anno/Dubbi", regex=True)
                 .str.replace(r"^(Foto)/\d{4}/(?!Dubbi$).*$", r"\1/Anno-Luogo", regex=True))
    print(riassunto.value_counts().to_string())


def applica(work, dst, sposta=False, salta_cestino=False):
    df = carica(work)
    dst = Path(dst).expanduser()
    operazione = shutil.move if sposta else shutil.copy2  # copy2 mantiene anche la data di modifica
    fatti = 0
    non_copiati = []  # (percorso, motivo): file danneggiati o bloccati, lasciati dove sono
    try:
        for i, r in tqdm(list(df.iterrows()), desc="copia" if not sposta else "sposta"):
            if r["dest_dir"] == "" or (r["dest"] and (dst / r["dest"]).exists()):
                continue                                       # già fatto (si può riprendere dopo un'interruzione)
            if salta_cestino and r["status"] == "cestina":
                continue
            if "bloccat" in r["errore"]:                       # si bloccherebbe di nuovo: non lo tocca
                non_copiati.append((r["path"], r["errore"]))
                continue
            cartella = dst / r["dest_dir"]
            cartella.mkdir(parents=True, exist_ok=True)
            target = cartella / r["name"]
            k = 1
            while target.exists():                             # stesso nome: aggiunge _1, _2 ... senza sovrascrivere
                target = cartella / f"{Path(r['name']).stem}_{k}{Path(r['name']).suffix}"
                k += 1
            try:
                operazione(r["path"], target)
            except (OSError, shutil.Error) as e:               # file danneggiato: lo segnala e prosegue
                non_copiati.append((r["path"], str(e)[:150]))
                if target.exists() and not sposta:
                    target.unlink()                            # niente copie a metà
                continue
            df.at[i, "dest"] = target.relative_to(dst).as_posix()
            fatti += 1
            if fatti % 500 == 0:
                salva(df, work)                                # salvataggio periodico
    finally:
        salva(df, work)
    print(f"Fatto: {fatti} file in {dst}")
    if non_copiati:
        elenco = Path(work).expanduser() / "non_copiati.txt"
        elenco.write_text("\n".join(f"{p}\t{m}" for p, m in non_copiati), encoding="utf-8")
        print(f"ATTENZIONE: {len(non_copiati)} file NON copiati (danneggiati o bloccati), restano nella cartella "
              f"originale. Elenco: {elenco}")
