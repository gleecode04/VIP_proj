# VIP — How To Run

This repo does two main things:

1. Pulls **minute-level biomarker CSVs** from the Empatica-backed AWS S3 bucket.
2. Uses a trained **`final_ml` frustration model** to predict frustration from those CSVs.

If you are new to the repo, the main script to care about is:

- `poll_s3_frustration_loop.py`

That is the live loop that:
- polls S3
- downloads the newest `eda.csv`, `temperature.csv`, and `pulse-rate.csv`
- merges them into model input
- runs the trained model
- prints the prediction in the terminal

## Project structure

| Path | Purpose |
|------|---------|
| `poll_s3_frustration_loop.py` | Main live demo loop for S3 polling + terminal prediction output |
| `emphatica/avro_poller.py` | Shared S3 polling/downloading logic; optional Flask `/latest` endpoint |
| `predict_from_emphatica_minute_csvs.py` | Simple one-shot prediction from a local folder of minute CSVs |
| `empatica_minute_filter_predict.py` | More configurable preprocessing + prediction CLI |
| `wrist_minute_preprocess.py` | Merges minute CSVs into model-ready columns |
| `train.py` | Main training/inference implementation |
| `train_final_ml_model.py` | Convenience wrapper for training `final_ml` |
| `ml/` | Model loading, feature engineering, training helpers |
| `docs/` | Longer-form docs and notes |
| `Data/` | Local-only data and model artifacts; intentionally not committed |

## Setup

From the repo root:

```bash
cd /path/to/VIP
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If the repo already includes a `.venv`, you can just do:

```bash
cd /path/to/VIP
source .venv/bin/activate
```

## What files the model expects

For minute-level prediction, the code expects a folder containing:

```text
eda.csv
temperature.csv
pulse-rate.csv
```

Typical important columns are:
- `timestamp_unix`
- `eda_scl_usiemens`
- `temperature_celsius`
- `pulse_rate_bpm`

## Fastest way to test that the repo works

If you already have:
- local dependencies installed
- a trained model under `Data/outputs/ml_results_final_ml/`
- sample minute CSVs under `Data/examples/empatica_minute/`

run:

```bash
source .venv/bin/activate
python predict_from_emphatica_minute_csvs.py \
  --dir Data/examples/empatica_minute \
  --output-dir Data/outputs/ml_results_final_ml \
  --json
```

That should print a JSON prediction result to the terminal.

## Run a one-shot prediction on your own local CSV folder

If you have your own folder with `eda.csv`, `temperature.csv`, and `pulse-rate.csv`:

```bash
source .venv/bin/activate
python predict_from_emphatica_minute_csvs.py \
  --dir /absolute/path/to/minute_csv_folder \
  --output-dir Data/outputs/ml_results_final_ml \
  --json
```

If you trained into a versioned subfolder:

```bash
source .venv/bin/activate
python predict_from_emphatica_minute_csvs.py \
  --dir /absolute/path/to/minute_csv_folder \
  --model-version v1 \
  --json
```

## Train the model

Training artifacts are written under:

```text
Data/outputs/ml_results_final_ml/
```

Train a model version:

```bash
source .venv/bin/activate
python train_final_ml_model.py --final-ml-version auto
```

Or run the main training entry directly:

```bash
source .venv/bin/activate
python train.py \
  --feature-source final_ml \
  --final-ml-root Data/final_files_ML \
  --final-ml-version auto
```

This creates files such as:
- `pipeline_frustration_finalml.joblib`
- `model_meta_finalml.json`

## Run live S3 polling every 5 minutes

This is the main live workflow.

Set your environment variables first:

```bash
export AWS_ACCESS_KEY_ID='YOUR_KEY'
export AWS_SECRET_ACCESS_KEY='YOUR_SECRET'
export EMPHATICA_S3_BUCKET='empatica-us-east-1-prod-data'
export EMPHATICA_S3_PARTICIPANT_PREFIX='v2/.../participant_data/'
export VIP_MODEL_DIR="$PWD/Data/outputs/ml_results_final_ml"
export PREDICT_WINDOW_ROWS=5
```

Then run:

```bash
source .venv/bin/activate
python poll_s3_frustration_loop.py --poll-seconds 300 --predict-window-rows 5
```

What happens each cycle:
- the script checks the latest participant minute biomarker files on S3
- it downloads the newest CSVs to `Data/incoming_biomarkers/...`
- it detects whether a truly new minute arrived
- it merges the sensor streams
- it runs the frustration model
- it prints the result block in the terminal

## Run the optional HTTP endpoint

If you want a local endpoint that stores the latest downloaded values and prediction:

```bash
source .venv/bin/activate
python emphatica/avro_poller.py --poll-seconds 300 --predict
```

Then query:

```bash
curl http://127.0.0.1:7000/latest
```

## Common commands

Install dependencies:

```bash
pip install -r requirements.txt
```

Run one-shot prediction:

```bash
python predict_from_emphatica_minute_csvs.py --dir Data/examples/empatica_minute --output-dir Data/outputs/ml_results_final_ml --json
```

Run configurable minute preprocessing + prediction:

```bash
python empatica_minute_filter_predict.py --dir Data/examples/empatica_minute --json-out
```

Run live S3 polling:

```bash
python poll_s3_frustration_loop.py --poll-seconds 300 --predict-window-rows 5
```

## Troubleshooting

`ModuleNotFoundError: pandas` or `boto3`

Use the repo venv:

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

`Missing AWS credentials`

Set:

```bash
export AWS_ACCESS_KEY_ID='...'
export AWS_SECRET_ACCESS_KEY='...'
```

`Missing EMPHATICA_S3_PARTICIPANT_PREFIX`

Set the participant-data path inside the bucket, for example:

```bash
export EMPHATICA_S3_PARTICIPANT_PREFIX='v2/.../participant_data/'
```

`Prediction failed because model files are missing`

Make sure these exist locally:
- `Data/outputs/ml_results_final_ml/pipeline_frustration_finalml.joblib`
- `Data/outputs/ml_results_final_ml/model_meta_finalml.json`

If they do not exist, train the model first.

`InconsistentVersionWarning` from scikit-learn

That means the saved model artifact was created with a different scikit-learn version than the current environment. Inference may still work, but the clean fix is to retrain or align the environment version.

## What not to commit

Do not commit:
- `Data/`
- `.csv` files
- `.joblib` / `.pkl` model artifacts
- `.env` files
- AWS credentials

The root `.gitignore` is already set up to exclude these.

## Safe git workflow

To stage only code and docs:

```bash
bash scripts/git-add-code.sh
git status --short
git commit -m "Describe your change"
git push origin main
```

## Extra docs

- `docs/DATAFLOW.md`
- `docs/ML_GUIDE.md`
- `docs/how_to_run.txt`
