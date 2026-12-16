"""Dashboard locale. Avvio:  streamlit run dashboard.py"""
from pathlib import Path

import pandas as pd
import streamlit as st

from foto_triage import metrics, valutazione
from foto_triage.catalogo import anteprima, carica, percorso_catalogo
from foto_triage.config import ALL

st.set_page_config(page_title="Foto Triage", layout="wide")
work = Path(st.sidebar.text_input("Cartella di lavoro", "~/foto_work")).expanduser()
if not percorso_catalogo(work).exists():
    st.error("Catalogo non trovato. Esegui prima: python -m foto_triage analizza --src ... --limit 500")
    st.stop()


@st.cache_data  # rilegge il CSV solo se il file è cambiato (mtime)
def leggi(work_str, mtime):
    return carica(work_str)


df = leggi(str(work), percorso_catalogo(work).stat().st_mtime)
if st.sidebar.button("Ricarica dati"):
    st.cache_data.clear()
    st.rerun()

t1, t2, t3, t4, t5 = st.tabs(["Riepilogo", "Grafici", "Dubbi", "Etichetta campione", "Valutazione"])

with t1:
    for i, (k, v) in enumerate(metrics.riepilogo(df).items()):
        if i % 5 == 0:
            cols = st.columns(5)
        cols[i % 5].metric(k, v)

with t2:
    for fig in metrics.figure_base(df).values():
        st.pyplot(fig)

with t3:
    dub = df[df["status"] == "dubbi"]
    motivo = st.selectbox("Motivo", ["(tutti)"] + sorted(dub["motivo"].unique()))
    if motivo != "(tutti)":
        dub = dub[dub["motivo"] == motivo]
    pagine = max(1, (len(dub) - 1) // 12 + 1)
    pag = st.number_input("Pagina", 1, pagine, 1)
    cols = st.columns(4)
    for k, (_, r) in enumerate(dub.iloc[(pag - 1) * 12: pag * 12].iterrows()):
        try:
            cols[k % 4].image(anteprima(r["path"], 300), caption=f'{r["name"]} · {r["categoria"]} {r["conf"][:4]}')
        except Exception:
            cols[k % 4].write(f'{r["name"]} (non leggibile)')

with t4:
    sp, lp = valutazione.percorsi(work)
    if not sp.exists():
        n = st.number_input("Dimensione del campione", 50, 2000, 300)
        if st.button("Crea campione"):
            valutazione.crea_campione(df, int(n), work)
            st.rerun()
    else:
        campione = pd.read_csv(sp, dtype=str)
        fatte = pd.read_csv(lp, dtype=str) if lp.exists() else pd.DataFrame(columns=["path", "categoria_vera"])
        restanti = campione[~campione["path"].isin(fatte["path"])]
        st.progress(min(1.0, len(fatte) / max(1, len(campione))), text=f"{len(fatte)} / {len(campione)} etichettate")
        if restanti.empty:
            st.success("Campione completato: vai alla scheda Valutazione.")
        else:
            p = restanti.iloc[0]["path"]
            st.image(anteprima(p), caption=Path(p).name)
            cols = st.columns(4)
            for k, cat in enumerate(list(ALL) + ["?"]):  # "?" = non so, esclusa dalla valutazione
                if cols[k % 4].button(cat, key=f"b_{cat}"):
                    valutazione.salva_etichetta(work, p, cat)
                    st.rerun()

with t5:
    m = valutazione.unisci(df, work)
    if m is None or m.empty:
        st.info("Etichetta prima qualche foto nella scheda precedente.")
    else:
        target = st.slider("Precisione minima desiderata", 0.80, 0.99, 0.95)
        for g, s in m.groupby("gruppo"):
            ris = valutazione.soglia_per_precisione(s, target)
            if ris:
                st.write(f"**{g}**: soglia {ris[0]:.2f} → copertura {ris[1]:.0%}, precisione {ris[2]:.0%} ({len(s)} foto)")
            else:
                st.write(f"**{g}**: nessuna soglia raggiunge il {target:.0%} con questo campione ({len(s)} foto)")
        for fig in metrics.figure_valutazione(m).values():
            st.pyplot(fig)
        st.dataframe(valutazione.tabella(m))
