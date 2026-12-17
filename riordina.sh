#!/usr/bin/env bash
# Comando unico: prepara l'ambiente (solo la prima volta), analizza un batch di foto,
# lo copia riorganizzato sull'SSD e salva il report.
#
# Uso:
#   ./riordina.sh CARTELLA_FOTO CARTELLA_SSD            batch completo
#   ./riordina.sh CARTELLA_FOTO CARTELLA_SSD --prova    solo 500 foto, nessuna copia (per controllare)
#   ./riordina.sh CARTELLA_FOTO CARTELLA_SSD --ricomincia   rifà l'analisi da zero per questo batch
set -euo pipefail

QUI="$(cd "$(dirname "$0")" && pwd)"        # cartella del progetto
VENV="${FOTO_VENV:-$HOME/foto-env}"          # ambiente Python (cambiabile con FOTO_VENV=...)

if [ $# -lt 2 ]; then
  sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
  exit 1
fi
SRC="$(realpath "$1")"
DST="$(realpath -m "$2")"
MODO="${3:-}"
[ -d "$SRC" ] || { echo "Cartella foto non trovata: $SRC"; exit 1; }

# 1. Programmi di sistema
MANCANTI=()
command -v exiftool  >/dev/null || MANCANTI+=(libimage-exiftool-perl)
command -v tesseract >/dev/null || MANCANTI+=(tesseract-ocr tesseract-ocr-ita tesseract-ocr-eng)
if [ ${#MANCANTI[@]} -gt 0 ]; then
  echo ">> Installo i programmi mancanti: ${MANCANTI[*]} (serve la password di amministratore)"
  sudo apt-get update -q && sudo apt-get install -y "${MANCANTI[@]}"
fi

# 2. Ambiente Python (solo se manca o se torch non si carica)
if ! "$VENV/bin/python" -c "import torch, torchvision, open_clip" >/dev/null 2>&1; then
  PY=""
  for v in python3.12 python3.13 python3.11 python3; do  # versioni più collaudate per PyTorch prima
    if command -v "$v" >/dev/null; then PY="$v"; break; fi
  done
  echo ">> Preparo l'ambiente Python in $VENV con $PY (solo la prima volta, qualche minuto)"
  [ -d "$VENV" ] || "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q --force-reinstall torch torchvision --index-url https://download.pytorch.org/whl/cpu
  "$VENV/bin/pip" install -q -r "$QUI/requirements.txt"
  "$VENV/bin/python" -c "import torch, torchvision, open_clip" \
    || { echo "!! L'ambiente non funziona: incolla questo output nella chat"; exit 1; }
fi
PYTHON="$VENV/bin/python"

# 3. Cartella di lavoro: una per ogni batch, con il nome della cartella delle foto
BATCH="$(basename "$SRC")"
if [ "$MODO" = "--prova" ]; then BATCH="${BATCH}_prova"; fi
WORK="$HOME/foto_work/$BATCH"
REPORT="$HOME/Downloads/foto-triage-report/$BATCH"
cd "$QUI"

if [ "$MODO" = "--ricomincia" ]; then rm -f "$WORK/catalog.csv"; fi   # la cache CLIP resta: è più veloce

# 4. Analisi (saltata se il catalogo esiste già: così un'interruzione riprende dalla copia)
if [ ! -f "$WORK/catalog.csv" ]; then
  LIMITE=()
  if [ "$MODO" = "--prova" ]; then LIMITE=(--limit 500); fi
  "$PYTHON" -m foto_triage analizza --src "$SRC" --work "$WORK" "${LIMITE[@]}"
else
  echo ">> Analisi già fatta per '$BATCH' (usa --ricomincia per rifarla)"
fi

# 5. Copia sull'SSD (non nella prova)
if [ "$MODO" != "--prova" ]; then
  mkdir -p "$DST"
  "$PYTHON" -m foto_triage apply --work "$WORK" --dst "$DST"
fi

# 6. Report
"$PYTHON" -m foto_triage report --work "$WORK" --out "$REPORT"
echo
echo ">> Fatto. Report: $REPORT/report.html"
echo ">> Dashboard:     cd \"$QUI\" && \"$VENV/bin/streamlit\" run dashboard.py   (cartella di lavoro: $WORK)"
