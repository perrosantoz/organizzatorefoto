"""Indicatori e grafici (usati sia dalla dashboard sia dal comando 'report')."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # disegna su file/memoria, senza finestre
import matplotlib.pyplot as plt
import pandas as pd

from . import valutazione
from .catalogo import numero
from .config import CONF_MIN


def riepilogo(df):
    """Indicatori principali per la dashboard e per il report."""
    cest = df["status"] == "cestina"
    seq = df[df["seq_id"] != ""]
    sha_tot = set(seq["sha256"])                                   # contenuti distinti nelle sequenze
    sha_ok = set(seq.loc[seq["status"] != "cestina", "sha256"])    # quelli ancora presenti dopo i duplicati
    n = max(1, len(df))
    return {
        "File analizzati": len(df),
        "Video": int((df["tipo"] == "video").sum()),
        "GIF": int((df["tipo"] == "gif").sum()),
        "Con metadati (EXIF/JSON)": int(((df["exif_dt"] != "") | (df["json_dt"] != "")).sum()),
        "Da cestinare": int(cest.sum()),
        "Spazio recuperabile (MB)": round(numero(df.loc[cest, "size"]).sum() / 1e6, 1),
        "In Dubbi": int((df["status"] == "dubbi").sum()),
        "Dubbi (%)": round(100 * (df["status"] == "dubbi").sum() / n, 1),
        "Date ereditate": int((df["date_source"] == "duplicato").sum()),
        "Sequenze trovate": int(seq["seq_id"].nunique()),
        "Foto in sequenze": len(seq),
        "Integrità sequenze (%) - deve essere 100": round(100 * len(sha_ok) / max(1, len(sha_tot)), 2),
    }


def _gruppo_dest(d):
    if d.startswith("Foto/Senza_data"):
        return "Foto/Senza_data"
    if d.startswith("Foto/") and d.endswith("/Dubbi"):
        return "Foto/Anno/Dubbi"
    if d.startswith("Foto/") or d.startswith("Video/"):
        return "Foto/Anno-Luogo" + ("/Ereditate" if d.endswith("Ereditate") else "")
    return "/".join(d.split("/")[:2])


def fig_categorie(df):
    d = df[df["categoria"] != ""].copy()
    fig, ax = plt.subplots(figsize=(8, 5))
    if d.empty:
        ax.set_title("Foto per categoria (nessuna classificazione ancora)")
        return fig
    d["gruppo"] = valutazione.gruppo(d)
    pd.crosstab(d["categoria"], d["gruppo"]).plot.barh(stacked=True, ax=ax)  # barre orizzontali impilate
    ax.set_title("Foto per categoria")
    ax.set_xlabel("n. foto")
    fig.tight_layout()
    return fig


def fig_confidenza(df):
    d = df[df["conf"] != ""].copy()
    fig, ax = plt.subplots(figsize=(8, 4))
    if not d.empty:
        d["gruppo"] = valutazione.gruppo(d)
        for g, s in d.groupby("gruppo"):
            ax.hist(numero(s["conf"]).dropna(), bins=20, alpha=0.6, label=g)
    ax.axvline(CONF_MIN, color="red", linestyle="--", label=f"soglia Dubbi ({CONF_MIN})")
    ax.set_title("Distribuzione della confidenza")
    ax.set_xlabel("confidenza")
    ax.legend()
    fig.tight_layout()
    return fig


def fig_destinazioni(df):
    d = df[df["dest_dir"] != ""]["dest_dir"].map(_gruppo_dest).value_counts().sort_values()
    fig, ax = plt.subplots(figsize=(8, 5))
    d.plot.barh(ax=ax)
    ax.set_title("Dove finiscono le foto")
    fig.tight_layout()
    return fig


def fig_fonte_data(df):
    d = df["date_source"].replace("", "nessuna").value_counts()
    fig, ax = plt.subplots(figsize=(6, 4))
    d.plot.bar(ax=ax)
    ax.set_title("Fonte della data")
    fig.tight_layout()
    return fig


def figure_base(df):
    f = {"categorie": fig_categorie(df), "confidenza": fig_confidenza(df), "fonte_data": fig_fonte_data(df)}
    if (df["dest_dir"] != "").any():
        f["destinazioni"] = fig_destinazioni(df)
    return f


def figure_valutazione(m):
    """Grafici che richiedono le etichette manuali: precisione/recall e curva copertura-precisione."""
    t = valutazione.tabella(m).set_index("categoria")[["precisione", "recall"]]
    fig1, ax = plt.subplots(figsize=(9, 4))
    t.plot.bar(ax=ax)
    ax.set_ylim(0, 1.05)
    ax.set_title("Precisione e recall per categoria (campione etichettato)")
    fig1.tight_layout()
    fig2, ax = plt.subplots(figsize=(7, 4))
    for g, s in m.groupby("gruppo"):
        c = valutazione.curva(s)
        ax.plot(c["copertura"], c["accuratezza"], marker="o", label=g)
    ax.set_xlabel("copertura (quota di foto NON in Dubbi)")
    ax.set_ylabel("accuratezza su quelle")
    ax.set_title("Curva copertura / precisione")
    ax.legend()
    fig2.tight_layout()
    return {"precisione_recall": fig1, "curva_copertura_precisione": fig2}


def salva_report(df, work, out):
    """Salva i grafici in PNG e un report.html (apribile con doppio clic) nella cartella indicata."""
    out = Path(out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    figure = figure_base(df)
    m = valutazione.unisci(df, work)
    if m is not None and not m.empty:
        figure.update(figure_valutazione(m))
    for nome, fig in figure.items():
        fig.savefig(out / f"{nome}.png", dpi=130)
        plt.close(fig)
    righe = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in riepilogo(df).items())
    imgs = "".join(f'<h2>{n}</h2><img src="{n}.png" style="max-width:900px">' for n in figure)
    (out / "report.html").write_text(
        f"<html><meta charset='utf-8'><body><h1>Foto Triage</h1>"
        f"<table border=1 cellpadding=4>{righe}</table>{imgs}</body></html>", encoding="utf-8")
    return out
