# VIP — Empatica wristband ingestion and frustration prediction

This repo is for two core tasks:

1. Pulling **minute-level biomarker CSVs** from the Empatica-backed S3 bucket in near real time.
2. Feeding those CSVs into the trained **`final_ml` frustration model** and printing predictions every analysis tick.

The intended live path is:

```text
Empatica wristband
  -> Empatica / AWS S3 aggregated_per_minute CSVs
  -> local polling script downloads newest eda / temperature / pulse-rate files
  -> merge minute rows into model-ready columns
  -> load trained final_ml artifact
  -> print frustration prediction to terminal every new minute / 5-minute cycle
```

## The files that matter most

| Path | Why it matters |
|------|----------------|
| `poll_s3_frustration_loop.py` | Main foreground loop for the live demo: polls S3, downloads new minute CSVs, runs inference, prints results. |
| `emphatica/avro_poller.py` | Shared AWS/S3 polling and download logic; also exposes optional `/latest` Flask endpoint. |
| `predict_from_emphatica_minute_csvs.py` | Simple CLI for merging `eda.csv`, `temperature.csv`, `pulse-rate.csv` and running the trained model once. |
| `empatica_minute_filter_predict.py` | More configurable version of minute CSV preprocessing + inference. |
| `wrist_minute_preprocess.py` | Minimal merge step that maps minute biomarker CSVs into the feature columns expected by the model. |
| `train.py` | Training and inference entrypoint. `predict_frustration_final_df(...)` is the key inference API used by the polling path. |
| `train_final_ml_model.py` | Wrapper for training the `final_ml` model version. |
| `ml/` | Model loading, feature engineering, and training utilities. |
| `docs/DATAFLOW.md` | End-to-end architecture and five-minute analysis flow. |
| `docs/how_to_run.txt` | Command cheatsheet. |

## Repo layout

| Path | Purpose |
|------|---------|
| `emphatica/` | AWS/S3 minute-biomarker ingestion helpers. |
| `ml/` | Training loaders, feature builders, and model utilities. |
| `docs/` | Runbooks and dataflow docs for the project. |
| `tools/` | Older conversion / normalization helpers. |
| `legacy/` | Old scratch code, intentionally excluded from normal commit flow. |
| `Data/` | Local-only data, CSVs, Avro files, trained joblibs, documents. Gitignored. |

## Environment setup

```bash
cd /path/to/VIP
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Required runtime dependencies for the live polling path:
- `boto3`
- `pandas`
- `numpy`
- `scikit-learn`
- `joblib`

## Train or load the model

Training artifacts are expected under `Data/outputs/ml_results_final_ml/` by default.

Train a versioned model:

```bash
python train_final_ml_model.py --final-ml-version auto
```

That creates artifacts such as:
- `pipeline_frustration_finalml.joblib`
- `model_meta_finalml.json`

If you already have a trained model locally, you do not need to retrain. Just point inference at:

```bash
export VIP_MODEL_DIR=/absolute/path/to/VIP/Data/outputs/ml_results_final_ml
export VIP_MODEL_VERSION=v1   # optional if using versions/v1, versions/v2, ...
```

## One-shot prediction from minute CSVs

If you already have a folder with:
- `eda.csv`
- `temperature.csv`
- `pulse-rate.csv`

run:

```bash
python predict_from_emphatica_minute_csvs.py --dir /path/to/minute_csv_folder --model-version v1
```

or the more configurable version:

```bash
python empatica_minute_filter_predict.py --dir /path/to/minute_csv_folder --model-version v1 --json-out
```

## Real-time S3 polling every 5 minutes

For the live path you described, set AWS credentials and the Empatica participant-data prefix:

```bash
export AWS_ACCESS_KEY_ID='...'
export AWS_SECRET_ACCESS_KEY='...'
export EMPHATICA_S3_BUCKET='empatica-us-east-1-prod-data'
export EMPHATICA_S3_PARTICIPANT_PREFIX='v2/.../participant_data/'
export VIP_MODEL_DIR="$PWD/Data/outputs/ml_results_final_ml"
export PREDICT_WINDOW_ROWS=5
```

Then run the foreground polling loop:

```bash
python poll_s3_frustration_loop.py --poll-seconds 300 --predict-window-rows 5
```

What it does:
- checks S3 for the newest participant minute files
- downloads `eda.csv`, `temperature.csv`, and `pulse-rate.csv`
- detects when a truly new minute row has arrived
- merges those files into model input
- runs the trained frustration model
- prints the prediction block to the terminal

If you also want the HTTP endpoint for latest values, use:

```bash
python emphatica/avro_poller.py --poll-seconds 300 --predict
```

Then `GET /latest` returns the last downloaded sample and the last prediction.

## What not to commit

Never commit:
- `Data/`
- raw or derived `.csv` files
- `.joblib` / `.pkl` model binaries
- `.env` files
- AWS keys or any hardcoded credentials

The root `.gitignore` already excludes those.

## Safe git workflow

Use the helper below to stage only source + docs relevant to the repo:

```bash
bash scripts/git-add-code.sh
git status --short
git commit -m "Add S3 polling and final_ml inference workflow"
```

## Documentation

- `docs/DATAFLOW.md` — architecture and five-minute inference flow
- `docs/ML_GUIDE.md` — model/training details
- `docs/how_to_run.txt` — quick command reference
