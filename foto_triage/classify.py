"""Classificazione: CLIP (zero-shot) + OCR + indizi dal nome/metadati, con confidenza."""
import multiprocessing as mp
import os
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import open_clip
import torch
from PIL import Image, ImageOps
from tqdm import tqdm

from .catalogo import carica, imposta, salva
from .config import ALL, CATS, KEEP, MANAGE, OCR_WORDS_MANY, OCR_WORDS_SOME
from .ocr import conta_parole
from .valutazione import applica_soglie


def carica_modello(nome, pretrained):
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")  # GPU se c'è, altrimenti CPU
    model, _, pre = open_clip.create_model_and_transforms(nome, pretrained=pretrained, device=dev)
    model.eval()  # modalità inferenza
    return model, pre, open_clip.get_tokenizer(nome), dev


@torch.no_grad()  # niente calcolo dei gradienti: serve solo l'inferenza
def embedding_testi(model, tok, dev):
    """Un vettore per categoria: media dei vettori dei suoi prompt."""
    righe = []
    for k in CATS:
        t = model.encode_text(tok(ALL[k][1]).to(dev))
        t = t / t.norm(dim=-1, keepdim=True)
        t = t.mean(dim=0)
        righe.append((t / t.norm()).float().cpu().numpy())
    return np.stack(righe)


class Immagini(torch.utils.data.Dataset):
    """Legge e prepara le immagini in parallelo (worker del DataLoader)."""

    def __init__(self, paths, pre, lato):
        self.paths, self.pre, self.lato = paths, pre, lato

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, i):
        try:
            with Image.open(self.paths[i]) as img:
                img.draft("RGB", (448, 448))  # decodifica JPEG ridotta
                img = ImageOps.exif_transpose(img).convert("RGB")
                return self.pre(img), 1
        except Exception:
            return torch.zeros(3, self.lato, self.lato), 0  # 0 = immagine non leggibile


@torch.no_grad()
def calcola_embeddings(paths, model, pre, dev, cache_file, lotto):
    """Vettore CLIP per ogni foto; i risultati sono salvati in cache e non vengono ricalcolati."""
    gia = {}
    if cache_file.exists():
        z = np.load(cache_file)
        gia = dict(zip(z["paths"].tolist(), z["emb"]))
    da_fare = [p for p in paths if p not in gia]
    if da_fare:
        res = model.visual.image_size
        lato = res if isinstance(res, int) else res[0]
        dl = torch.utils.data.DataLoader(Immagini(da_fare, pre, lato), batch_size=lotto,
                                         num_workers=max(1, (os.cpu_count() or 4) - 2))
        k = 0
        for x, ok in tqdm(dl, desc="clip"):
            with torch.autocast(device_type=dev.type, enabled=(dev.type == "cuda")):  # mezza precisione su GPU
                f = model.encode_image(x.to(dev))
            f = f.float()
            f = (f / f.norm(dim=-1, keepdim=True)).cpu().numpy()
            for j in range(len(f)):
                if ok[j]:
                    gia[da_fare[k + j]] = f[j]
            k += len(f)
        if gia:
            np.savez(cache_file, paths=np.array(list(gia.keys())), emb=np.stack(list(gia.values())))
    validi = [p for p in paths if p in gia]
    return (np.stack([gia[p] for p in validi]) if validi else np.zeros((0, 1))), validi


def softmax(x):
    e = np.exp(x - x.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


def fattori(r, parole):
    """Moltiplicatori euristici per categoria, in base a metadati, nome file e testo letto (OCR). Da tarare."""
    f = {k: 1.0 for k in CATS}
    nome = r["name"].lower()
    ha_cam = bool(r["make"] or r["model"])
    try:
        w, h = float(r["width"]), float(r["height"])
    except ValueError:
        w = h = 0
    if ha_cam:  # ha dati fotocamera: quasi certamente una foto vera
        for k in KEEP:
            f[k] *= 3.0
        for k in MANAGE:
            f[k] *= 0.5
    if "screenshot" in nome or "schermata" in nome:
        f["screenshot"] *= 6.0
        f["chat"] *= 2.0
    if re.search(r"-wa\d{3,}", nome):  # arrivata da WhatsApp: indizio debole
        for k in ("meme", "chat", "scaricate"):
            f[k] *= 1.5
    if not ha_cam and min(w, h) > 0 and max(w, h) / min(w, h) >= 1.9:  # proporzioni da schermo di telefono
        f["screenshot"] *= 2.0
        f["chat"] *= 1.5
    if parole >= OCR_WORDS_MANY:
        for k in ("documenti", "chat", "meme", "screenshot"):
            f[k] *= 3.0
        for k in KEEP:
            f[k] *= 0.4
    elif parole >= OCR_WORDS_SOME:
        for k in ("documenti", "chat", "meme", "screenshot"):
            f[k] *= 1.8
        for k in KEEP:
            f[k] *= 0.7
    return f


def esegui(work, nome="ViT-B-32", pretrained="laion2b_s34b_b79k", lotto=64):
    work = Path(work).expanduser()
    df = carica(work)
    attivi = df[(df["status"] != "cestina") & (df["errore"] == "") & (df["tipo"] == "foto")]  # video e GIF esclusi
    model, pre, tok, dev = carica_modello(nome, pretrained)
    print("Dispositivo:", dev)
    emb, validi = calcola_embeddings(attivi["path"].tolist(), model, pre, dev,
                                     work / f"emb_{nome}_{pretrained}.npz", lotto)
    T = embedding_testi(model, tok, dev)

    pos = {p: i for i, p in zip(df.index, df["path"])}       # percorso -> indice di riga
    righe_idx = [pos[p] for p in validi]
    persi = set(attivi.index) - set(righe_idx)               # immagini che CLIP non è riuscito a leggere
    if persi:
        imposta(df, list(persi), status="dubbi", motivo="file illeggibile")
    if not righe_idx:
        salva(df, work)
        return
    sub = df.loc[righe_idx]
    probs = softmax(100.0 * emb @ T.T)                       # 100 = "temperatura" standard di CLIP

    # OCR solo dove serve: niente dati fotocamera, categoria "da gestire" o CLIP poco sicuro
    ha_cam = ((sub["make"] != "") | (sub["model"] != "")).to_numpy()
    top_cat = np.array([CATS[i] for i in probs.argmax(axis=1)])
    serve = ~ha_cam | np.isin(top_cat, list(MANAGE)) | (probs.max(axis=1) < 0.6)
    gia = {r.path: int(r.ocr_words) for r in sub.itertuples() if r.ocr_words != ""}
    da_ocr = [p for p, s in zip(validi, serve) if s and p not in gia]
    parole = dict(gia)
    if da_ocr:
        # contesto "spawn": processi puliti, senza ereditare PyTorch (evita blocchi con fork + thread)
        with ProcessPoolExecutor(os.cpu_count(), mp_context=mp.get_context("spawn")) as ex:
            parole.update(zip(da_ocr, tqdm(ex.map(conta_parole, da_ocr, chunksize=8), total=len(da_ocr), desc="ocr")))

    F = np.array([[fattori(r, parole.get(r["path"], 0))[k] for k in CATS] for r in sub.to_dict("records")])
    P = probs * F
    P = P / P.sum(axis=1, keepdims=True)                     # rinormalizza: la somma torna 1
    ordine = np.argsort(-P, axis=1)
    n = np.arange(len(P))
    conf = P[n, ordine[:, 0]]
    marg = conf - P[n, ordine[:, 1]]

    df.loc[righe_idx, "cat_clip"] = top_cat
    df.loc[righe_idx, "categoria"] = [CATS[i] for i in ordine[:, 0]]
    df.loc[righe_idx, "conf"] = [f"{c:.4f}" for c in conf]
    df.loc[righe_idx, "margin"] = [f"{m:.4f}" for m in marg]
    df.loc[righe_idx, "ocr_words"] = [str(parole[p]) if p in parole else "" for p in validi]
    applica_soglie(df)
    salva(df, work)
    print(df["categoria"].value_counts().to_string())
    print("Dubbi:", int((df["status"] == "dubbi").sum()))
