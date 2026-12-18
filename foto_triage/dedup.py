"""Sequenze, duplicati esatti e copie senza metadati. Non cancella nulla: assegna solo uno 'status'."""
import numpy as np
import pandas as pd

from .catalogo import carica, imposta, salva
from .config import DUP_MAX, MARGIN, MOD_MAX, SEQ_GAP_S

ORDINE_FONTE = {"exif": 0, "json": 1, "nome": 2, "duplicato": 3, "": 4}  # quale copia tenere
TAB_POPCOUNT = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)  # bit a 1 per ogni byte


def hamming_matrice(a, b):
    """Distanza di Hamming fra ogni elemento di a (n,) e ogni elemento di b (m,): matrice (n, m)."""
    x = np.bitwise_xor(a[:, None], b[None, :])                   # bit diversi, per ogni coppia
    byte = np.ascontiguousarray(x).view(np.uint8).reshape(x.shape + (8,))  # ogni uint64 diventa 8 byte
    return TAB_POPCOUNT[byte].sum(axis=2, dtype=np.int16)        # conta i bit a 1


def ha_metadati(df):
    """True se la foto ha una propria data EXIF o JSON, qualunque sia la fonte scelta per ordinarla."""
    return (df["exif_dt"] != "") | (df["json_dt"] != "")


def data_scatto(df):
    """Data di scatto dai metadati (EXIF, poi JSON): base per sequenze, indipendente da DATA_DAL_NOME_PRIMA."""
    return df["exif_dt"].where(df["exif_dt"] != "", df["json_dt"])


def assegna_sequenze(df):
    """Foto della stessa fotocamera con scatti a meno di SEQ_GAP_S secondi: stesso seq_id."""
    scatto = data_scatto(df)
    sel = df[(df["tipo"] == "foto") & (scatto.str.len() == 19)]
    contatore = 0
    for _, g in sel.groupby(sel["make"] + "|" + sel["model"]):
        g = g.assign(_t=pd.to_datetime(scatto[g.index], format="ISO8601")).sort_values(["_t", "name"])
        nuovo = (g["_t"].diff().dt.total_seconds().fillna(1e9) > SEQ_GAP_S).cumsum()  # nuovo blocco quando il salto è grande
        for _, blocco in g.groupby(nuovo):
            if len(blocco) >= 2:
                contatore += 1
                imposta(df, blocco.index, seq_id=f"S{contatore:06d}")


def duplicati_esatti(df):
    """File con lo stesso SHA-256: se ne tiene uno (quello con i metadati migliori), gli altri vanno in cestino."""
    dup = df[df.duplicated("sha256", keep=False) & (df["sha256"] != "")]
    for _, g in dup.groupby("sha256"):
        g = g.assign(_m=~ha_metadati(g), _o=g["date_source"].map(ORDINE_FONTE).fillna(4),  # tiene prima chi ha metadati
                     _l=g["path"].str.len()).sort_values(["_m", "_o", "_l", "path"])
        tieni = g.index[0]
        for i in g.index[1:]:
            imposta(df, i, status="cestina", motivo="identico", riferimento=df.at[tieni, "path"])


def copie_senza_metadati(df):
    """Per le foto senza data EXIF/JSON cerca l'originale con metadati più simile (hash percettivo)."""
    tenute = df[(df["status"] == "keep") & (df["phash"] != "") & (df["tipo"] == "foto")]  # solo foto
    ancore = tenute[ha_metadati(tenute)]   # mai cestinare una foto con i propri metadati
    cand = tenute[~ha_metadati(tenute)]
    if ancore.empty or cand.empty:
        return
    ha = np.array([int(h, 16) for h in ancore["phash"]], dtype=np.uint64)
    hc = np.array([int(h, 16) for h in cand["phash"]], dtype=np.uint64)
    idx_a, idx_c = ancore.index.to_numpy(), cand.index.to_numpy()
    for s in range(0, len(hc), 256):  # a blocchi da 256 candidati per non esaurire la memoria
        d = hamming_matrice(hc[s:s + 256], ha)
        ordine = np.argsort(d, axis=1)
        for r in range(d.shape[0]):
            i1 = ordine[r, 0]
            d1 = int(d[r, i1])
            d2 = int(d[r, ordine[r, 1]]) if d.shape[1] > 1 else 99
            ic, ia = idx_c[s + r], idx_a[i1]
            if d1 > MOD_MAX:
                continue                                    # nessuna somiglianza: resta com'è
            if d2 - d1 < MARGIN:                            # più originali simili (raffica?): decide l'utente
                imposta(df, ic, status="dubbi", motivo="ambiguo (simile a piu foto)", riferimento=df.at[ia, "path"])
            elif d1 <= DUP_MAX:                             # copia identica con un unico originale
                imposta(df, ic, status="cestina", motivo="copia_senza_metadati", riferimento=df.at[ia, "path"])
            else:                                           # versione modificata: eredita data e luogo
                imposta(df, ic, date=df.at[ia, "date"], date_source="duplicato",
                        lat=df.at[ia, "lat"], lon=df.at[ia, "lon"], riferimento=df.at[ia, "path"])


def esegui(work):
    df = carica(work)
    for c, v in (("status", "keep"), ("motivo", ""), ("riferimento", ""), ("seq_id", "")):
        df[c] = v
    imposta(df, df["errore"] != "", status="dubbi", motivo="file illeggibile")
    assegna_sequenze(df)          # prima dei duplicati, così si misura l'integrità delle sequenze
    duplicati_esatti(df)
    copie_senza_metadati(df)
    salva(df, work)
    print(df["status"].value_counts().to_string())
    print("Sequenze:", df.loc[df["seq_id"] != "", "seq_id"].nunique())
    print("Date ereditate:", int((df["date_source"] == "duplicato").sum()))
