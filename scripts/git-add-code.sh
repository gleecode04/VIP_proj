#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

git add -- \
  README.md \
  .gitignore \
  requirements.txt \
  train.py \
  train_final_ml_model.py \
  empatica_minute_filter_predict.py \
  predict_from_emphatica_minute_csvs.py \
  poll_s3_frustration_loop.py \
  poll_wrist_frustration.py \
  prediction_server.py \
  wrist_minute_preprocess.py \
  process_converted_data.py \
  setup_ml_input.py \
  read.py \
  sriram_avro_to_csv.py

if [[ -d docs ]]; then
  git add -- docs
fi

if [[ -d ml ]]; then
  git add -- ml
fi

if [[ -d emphatica ]]; then
  git add -- emphatica
fi

if [[ -d tools ]]; then
  git add -- tools
fi

echo "Staged code-only files. Review with:"
echo "  git status --short"
