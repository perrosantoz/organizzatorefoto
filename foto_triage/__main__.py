"""Comandi da terminale: python -m foto_triage <comando> --help"""
import argparse


def main():
    p = argparse.ArgumentParser(prog="foto_triage", description="Riordina le foto esportate da Google.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def nuovo(nome, aiuto):
        sp = sub.add_parser(nome, help=aiuto)
        sp.add_argument("--work", default="~/foto_work", help="cartella di lavoro (catalogo e cache)")
        return sp

    for nome, aiuto in (("scan", "inventario e metadati"), ("analizza", "scan + dedup + classify + plan")):
        sp = nuovo(nome, aiuto)
        sp.add_argument("--src", required=True, help="cartella con le foto esportate")
        sp.add_argument("--limit", type=int, default=0, help="usa solo N foto a caso (per le prove)")
        sp.add_argument("--force", action="store_true", help="ricomincia ignorando il catalogo esistente")
    nuovo("dedup", "sequenze, duplicati, date ereditate")
    sp = nuovo("classify", "classificazione CLIP + OCR")
    sp.add_argument("--model", default="ViT-B-32")
    sp.add_argument("--pretrained", default="laion2b_s34b_b79k")
    nuovo("soglie", "riapplica le soglie di confidenza senza ricalcolare")
    nuovo("plan", "luoghi e cartelle di destinazione")
    sp = nuovo("apply", "copia (o sposta) i file nell'SSD")
    sp.add_argument("--dst", required=True)
    sp.add_argument("--move", action="store_true", help="sposta invece di copiare")
    sp.add_argument("--salta-cestino", action="store_true", help="non copiare i file da cestinare")
    sp = nuovo("report", "grafici PNG + report.html")
    sp.add_argument("--out", default="~/Downloads/foto-triage-report")
    sp = nuovo("finalize", "toglie i metadati e rinomina con la data (irreversibile)")
    sp.add_argument("--dst", required=True)
    sp.add_argument("--yes", action="store_true", help="conferma esplicita")
    sp.add_argument("--no-strip", action="store_true")
    sp.add_argument("--no-rename", action="store_true")
    a = p.parse_args()

    # import "pigri": scan e dedup non caricano PyTorch
    if a.cmd in ("scan", "analizza"):
        from . import scan
        scan.esegui(a.src, a.work, a.limit, a.force)
    if a.cmd in ("dedup", "analizza"):
        from . import dedup
        dedup.esegui(a.work)
    if a.cmd in ("classify", "analizza"):
        from . import classify
        classify.esegui(a.work, getattr(a, "model", "ViT-B-32"), getattr(a, "pretrained", "laion2b_s34b_b79k"))
    if a.cmd == "soglie":
        from .catalogo import carica, salva
        from .valutazione import applica_soglie
        df = carica(a.work)
        applica_soglie(df)
        salva(df, a.work)
        print(df["status"].value_counts().to_string())
    if a.cmd in ("plan", "analizza"):
        from . import plan
        plan.pianifica(a.work)
    if a.cmd == "apply":
        from . import plan
        plan.applica(a.work, a.dst, a.move, a.salta_cestino)
    if a.cmd == "report":
        from . import metrics
        from .catalogo import carica
        print("Report in:", metrics.salva_report(carica(a.work), a.work, a.out))
    if a.cmd == "finalize":
        if not a.yes:
            raise SystemExit("Operazione irreversibile: ripeti il comando con --yes dopo aver fatto una prova su una copia.")
        from . import finalize
        finalize.esegui(a.work, a.dst, not a.no_strip, not a.no_rename)


if __name__ == "__main__":  # necessario: i processi "spawn" reimportano questo file
    main()
