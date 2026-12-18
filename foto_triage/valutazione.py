"""Etichettatura manuale di un campione e calcolo di precisione, recall e soglie."""
import csv
from pathlib import Path

import numpy as np
import pandas as pd

from .catalogo import imposta, numero
from .config import ALL, CONF_MIN, MARGIN_MIN


def percorsi(work):
    w = Path(work).expanduser()
    return w / "sample.csv", w / "labels.csv"


def gruppo(df):
    """'con metadati' se ha data EXIF o JSON, altrimenti 'senza metadati'."""
    return np.where((df["exif_dt"] != "") | (df["json_dt"] != ""), "con metadati", "senza metadati")


def crea_campione(df, n, work, seme=7):
    """Campione casuale: metà foto con metadati e metà senza, per misurare i due casi separatamente."""
    ok = df[(df["status"] != "cestina") & (df["errore"] == "") & (df["tipo"] == "foto")]
    con = ok[(ok["exif_dt"] != "") | (ok["json_dt"] != "")]
    senza = ok.drop(con.index)
    k = n // 2
    s = pd.concat([con.sample(min(k, len(con)), random_state=seme),
                   senza.sample(min(n - k, len(senza)), random_state=seme)])
    s = s.sample(frac=1, random_state=seme)  # mescola, così non si etichetta prima un gruppo e poi l'altro
    s[["path"]].to_csv(percorsi(work)[0], index=False)


def salva_etichetta(work, path, categoria):
    _, lp = percorsi(work)
    nuovo = not lp.exists()
    with open(lp, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if nuovo:
            w.writerow(["path", "categoria_vera"])
        w.writerow([path, categoria])


def unisci(df, work):
    """Unisce le etichette manuali (ignora '?') con le previsioni; None se non ci sono etichette."""
    _, lp = percorsi(work)
    if not lp.exists():
        return None
    lab = pd.read_csv(lp, dtype=str, keep_default_na=False).drop_duplicates("path", keep="last")
    lab = lab[lab["categoria_vera"].isin(list(ALL))]
    m = df.merge(lab, on="path")
    m = m[m["categoria"] != ""].copy()
    m["conf_n"] = numero(m["conf"])
    m["gruppo"] = gruppo(m)
    m["ok"] = m["categoria"] == m["categoria_vera"]
    return m


def tabella(m):
    righe = []
    for c in ALL:
        pred, vera = m["categoria"] == c, m["categoria_vera"] == c
        tp = int((pred & vera).sum())
        righe.append({"categoria": c, "precisione": tp / pred.sum() if pred.sum() else np.nan,
                      "recall": tp / vera.sum() if vera.sum() else np.nan,
                      "n_veri": int(vera.sum()), "n_predetti": int(pred.sum())})
    return pd.DataFrame(righe)


def curva(m, soglie=None):
    """Per ogni soglia di confidenza: copertura (quota non in Dubbi) e accuratezza su quelle."""
    soglie = np.arange(0.2, 0.96, 0.02) if soglie is None else soglie
    out = []
    for t in soglie:
        sel = m[m["conf_n"] >= t]
        if len(sel) >= 5:
            out.append((len(sel) / len(m), sel["ok"].mean(), t))
    return pd.DataFrame(out, columns=["copertura", "accuratezza", "soglia"])


def soglia_per_precisione(m, target):
    """La soglia più bassa che garantisce almeno 'target' di accuratezza (con almeno 10 foto)."""
    for t in np.arange(0.2, 0.96, 0.01):
        sel = m[m["conf_n"] >= t]
        if len(sel) >= 10 and sel["ok"].mean() >= target:
            return float(t), len(sel) / len(m), float(sel["ok"].mean())
    return None


def applica_soglie(df):
    """Rimette in 'Dubbi' le foto con confidenza bassa (si può ripetere senza ricalcolare nulla)."""
    reset = (df["status"] == "dubbi") & (df["motivo"] == "bassa confidenza")
    imposta(df, reset, status="keep", motivo="")
    basso = (df["status"] == "keep") & ((numero(df["conf"]) < CONF_MIN) | (numero(df["margin"]) < MARGIN_MIN))
    imposta(df, basso, status="dubbi", motivo="bassa confidenza")
