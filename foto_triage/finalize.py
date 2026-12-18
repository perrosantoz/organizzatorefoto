"""Fase finale (opzionale): toglie i metadati e rinomina con la data. IRREVERSIBILE sulla copia in SSD."""
import re
import subprocess
from pathlib import Path

from tqdm import tqdm

from .catalogo import carica, salva
from .config import D_FOTO

ESTENSIONI_STRIP = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}  # HEIC escluso: scrittura poco affidabile
RE_GIA_DATATO = re.compile(r"^\d{4}-\d{2}-\d{2}_")


def togli_metadati(files):
    """exiftool -all= cancella tutto, poi -tagsfromfile @ ripristina SOLO orientamento e profilo colore."""
    for i in tqdm(range(0, len(files), 100), desc="metadati"):
        subprocess.run(["exiftool", "-all=", "-tagsfromfile", "@", "-Orientation", "-icc_profile",
                        "-overwrite_original", "-charset", "filename=utf8", *files[i:i + 100]],
                       capture_output=True)


def prefisso(date):
    """'2023-07-14T15:30:22' -> '2023-07-14_153022'; se manca l'ora -> '2023-07-14'."""
    return date[:10] + "_" + date[11:19].replace(":", "") if len(date) >= 19 else date[:10]


def esegui(work, dst, strip=True, rinomina=True):
    dst = Path(dst).expanduser()
    df = carica(work)
    presenti = df[(df["dest"] != "") & (df["status"] != "cestina")]
    if strip:
        files = [str(dst / d) for d in presenti["dest"]
                 if Path(d).suffix.lower() in ESTENSIONI_STRIP and (dst / d).exists()]
        togli_metadati(files)
        print(f"Metadati rimossi da {len(files)} file")
    if rinomina:
        log = ["vecchio;nuovo"]
        da_fare = presenti[(presenti["date"] != "")
                           & (presenti["dest"].str.startswith(D_FOTO + "/") | presenti["dest"].str.startswith("Video/"))]
        for i, r in da_fare.iterrows():
            vecchio = dst / r["dest"]
            if not vecchio.exists() or RE_GIA_DATATO.match(vecchio.name):
                continue
            pre = prefisso(r["date"])
            nuovo = vecchio.with_name(f"{pre}_{vecchio.name}")
            k = 1
            while nuovo.exists():  # collisione: aggiunge _1, _2 ...
                nuovo = vecchio.with_name(f"{pre}_{vecchio.stem}_{k}{vecchio.suffix}")
                k += 1
            vecchio.rename(nuovo)
            df.at[i, "dest"] = nuovo.relative_to(dst).as_posix()
            log.append(f"{vecchio.name};{nuovo.name}")
        salva(df, work)
        (Path(work).expanduser() / "rename_log.csv").write_text("\n".join(log), encoding="utf-8")
        print(f"Rinominati {len(log) - 1} file (log: rename_log.csv)")
