# Empatica S3 ingestion

This folder contains the code used to pull minute-level biomarker CSVs from the Empatica-backed S3 bucket and optionally trigger model inference.

## Primary files

- `avro_poller.py`
  Flask-backed poller. Downloads the latest `aggregated_per_minute` biomarker CSVs, tracks the newest valid row, and can run `final_ml` prediction after each new minute.
- `fetch_s3.py`
  Lower-level S3 fetch helper.
- `poll_inference.py`
  Simple interval loop for repeatedly running inference on a local biomarker session folder.
- `ingest_minute_biomarkers.py`
  Aggregates a local session folder of minute biomarker CSVs into model features.

## Required environment variables

```bash
export AWS_ACCESS_KEY_ID='...'
export AWS_SECRET_ACCESS_KEY='...'
export EMPHATICA_S3_PARTICIPANT_PREFIX='v2/.../participant_data/'
```

Optional:

```bash
export EMPHATICA_S3_BUCKET='empatica-us-east-1-prod-data'
export EMPHATICA_LOCAL_BIOMARKER_DIR="$PWD/Data/incoming_biomarkers"
export VIP_MODEL_DIR="$PWD/Data/outputs/ml_results_final_ml"
export PREDICT_WINDOW_ROWS=5
```

## Run the poller

Foreground terminal output:

```bash
python poll_s3_frustration_loop.py --poll-seconds 300 --predict-window-rows 5
```

Flask endpoint plus background poll thread:

```bash
python emphatica/avro_poller.py --poll-seconds 300 --predict
```

The live predictor expects the trained `final_ml` artifact to exist locally under `VIP_MODEL_DIR`.
