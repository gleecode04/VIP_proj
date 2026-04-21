"""
Poll Empatica study S3 for `digital_biomarkers/aggregated_per_minute` CSVs, download
`eda.csv` / `temperature.csv` / `pulse-rate.csv` locally, and expose last row via Flask GET /latest.

Credentials: **environment variables first** (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`).
If those are unset, optional **empty-string placeholders** below can be filled for local-only
runs — **never commit real keys**; rotate any key that was ever pasted into chat or git.

Optional: after each new minute, run final_ml frustration prediction on the merged
three-file folder (needs enough rows — default inference window is 5 minutes of rows).

This path is **S3 only** (same bucket Empatica uses after upload). There is no separate
“website download” API in this script — use the Empatica portal for keys/URLs, then S3 here.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Any

import boto3
import pandas as pd
from flask import Flask, jsonify

# --- Repo root (parent of emphatica/) for optional prediction imports ---
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# Local dev fallback ONLY when env vars are not set (env always wins). Keep empty in git.
FILE_DEV_AWS_ACCESS_KEY_ID = ""
FILE_DEV_AWS_SECRET_ACCESS_KEY = ""

app = Flask(__name__)
latest_sample: dict[str, Any] = {
    "eda": None,
    "temp": None,
    "pulse_rate": None,
    "eda_time": None,
    "temp_time": None,
    "pulse_time": None,
    "participant_id": None,
    "source_prefix": None,
    "updated_at": None,
    "note": "waiting for first sample",
    "last_prediction": None,
}


@dataclass
class PollerConfig:
    aws_access_key_id: str
    aws_secret_access_key: str
    aws_region: str
    s3_bucket: str
    s3_base_prefix: str
    local_biomarker_dir: str
    poll_seconds: int
    force_download_every_poll: bool
    flask_host: str
    flask_port: int
    predict_after_new_minute: bool
    vip_model_dir: str
    predict_window_rows: int


@app.route("/latest", methods=["GET"])
def latest():
    return jsonify(latest_sample)


def make_s3_client(cfg: PollerConfig):
    return boto3.client(
        "s3",
        region_name=cfg.aws_region,
        aws_access_key_id=cfg.aws_access_key_id,
        aws_secret_access_key=cfg.aws_secret_access_key,
    )


def list_objects_all(s3, bucket: str, prefix: str):
    out = []
    token = None
    while True:
        args = {"Bucket": bucket, "Prefix": prefix}
        if token:
            args["ContinuationToken"] = token
        resp = s3.list_objects_v2(**args)
        out.extend(resp.get("Contents", []))
        if resp.get("IsTruncated"):
            token = resp["NextContinuationToken"]
        else:
            break
    return out


def download_key(s3, bucket: str, key: str, local_path: str):
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    s3.download_file(bucket, key, local_path)


def looks_like_epoch_ms(x):
    try:
        return float(x) > 1e11
    except Exception:
        return False


def epoch_ms_to_iso(v):
    try:
        dt = datetime.fromtimestamp(float(v) / 1000.0, tz=timezone.utc).astimezone()
        return dt.isoformat(timespec="seconds")
    except Exception:
        return None


def find_timestamp_col(df):
    for c in df.columns:
        cl = c.lower()
        if "timestamp_iso" == cl:
            return c
    for c in df.columns:
        cl = c.lower()
        if "timestamp_unix" == cl:
            return c
    for c in df.columns:
        cl = c.lower()
        if "time" in cl or "stamp" in cl or "unix" in cl or "epoch" in cl:
            return c
    return None


def choose_value_col(df, kind):
    preferred = {
        "eda": ["eda_scl_usiemens", "eda", "EDA", "value"],
        "temp": ["temperature_celsius", "temp_celsius", "temperature", "temp", "value"],
        "pulse": ["pulse_rate", "pulse-rate", "pulse", "hr", "heart_rate", "bpm", "value"],
    }[kind]

    for c in preferred:
        if c in df.columns and pd.api.types.is_numeric_dtype(df[c]):
            return c

    ts_col = find_timestamp_col(df)
    for c in df.columns:
        if c != ts_col and pd.api.types.is_numeric_dtype(df[c]):
            try:
                if not looks_like_epoch_ms(df.iloc[-1][c]):
                    return c
            except Exception:
                return c
    return None


def read_last_value(csv_path, kind):
    df = pd.read_csv(csv_path)
    if df.empty:
        return None, None

    ts_col = find_timestamp_col(df)
    val_col = choose_value_col(df, kind)
    if not val_col:
        print(f"[DEBUG] No value column for {kind}: {list(df.columns)}")
        return None, None

    for i in range(len(df) - 1, -1, -1):
        row = df.iloc[i]
        val = row.get(val_col, None)
        if pd.isna(val) or looks_like_epoch_ms(val):
            continue

        ts_val = None
        if ts_col and ts_col in df.columns:
            ts_raw = row.get(ts_col, None)
            if pd.notna(ts_raw):
                if looks_like_epoch_ms(ts_raw):
                    ts_val = epoch_ms_to_iso(ts_raw)
                else:
                    ts_val = str(ts_raw)

        return ts_val, float(val)

    return None, None


def utc_dates_to_check(days_back=1):
    now_utc = datetime.now(timezone.utc)
    return [(now_utc - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(0, days_back + 1)]


def pick_most_recent_participant_and_keys(s3, bucket: str, s3_base_prefix: str, date_prefixes, date_strings):
    candidates = []

    for prefix, day in zip(date_prefixes, date_strings):
        objs = list_objects_all(s3, bucket, prefix)
        for o in objs:
            k = o["Key"]
            if "/digital_biomarkers/aggregated_per_minute/" not in k:
                continue
            if not k.lower().endswith(".csv"):
                continue
            if f"_{day}_" not in k:
                continue
            candidates.append(o)

    if not candidates:
        return None, {}, {}, None

    groups = {}
    for o in candidates:
        parts = o["Key"].split("/")
        pid = None
        for day in date_strings:
            if day in parts:
                try:
                    pid = parts[parts.index(day) + 1]
                except Exception:
                    pid = None
                if pid:
                    break
        if not pid:
            continue
        groups.setdefault(pid, []).append(o)

    if not groups:
        return None, {}, {}, None

    best_pid = max(groups, key=lambda p: max(x["LastModified"] for x in groups[p]))
    keys = {}
    mods = {}
    used_prefix = None
    best_objs = groups[best_pid]

    def newest_ending(suffix):
        m = [o for o in best_objs if o["Key"].endswith(suffix)]
        if not m:
            return None
        return max(m, key=lambda x: x["LastModified"])

    eda_o = newest_ending("_eda.csv")
    temp_o = newest_ending("_temperature.csv")
    pulse_o = newest_ending("_pulse-rate.csv")

    if eda_o:
        keys["eda"] = eda_o["Key"]
        mods["eda"] = eda_o["LastModified"]
    if temp_o:
        keys["temp"] = temp_o["Key"]
        mods["temp"] = temp_o["LastModified"]
    if pulse_o:
        keys["pulse"] = pulse_o["Key"]
        mods["pulse"] = pulse_o["LastModified"]

    newest_obj = max(best_objs, key=lambda x: x["LastModified"])
    newest_key_parts = newest_obj["Key"].split("/")
    for day in date_strings:
        if day in newest_key_parts:
            used_prefix = f"{s3_base_prefix}{day}/"
            break

    return best_pid, keys, mods, used_prefix


def run_frustration_predict_from_paths(cfg: PollerConfig, paths: dict[str, str]) -> dict | None:
    """
    Merge downloaded minute CSVs and run final_ml frustration prediction.
    Returns a result dict (including skipped/error), or None if prediction is disabled in cfg.
    """
    if not cfg.predict_after_new_minute:
        return None
    try:
        from wrist_minute_preprocess import merge_emphatica_minute_csvs
        from train import predict_frustration_final_df
    except ImportError as e:
        return {"error": f"import failed: {e}"}

    try:
        merged = merge_emphatica_minute_csvs(
            paths["eda"],
            paths["temp"],
            paths["pulse"],
            ffill=True,
            interpolate_numeric=True,
        )
        n_need = max(1, int(cfg.predict_window_rows))
        if len(merged) < n_need:
            return {
                "skipped": True,
                "reason": f"need at least {n_need} merged rows for final_ml window; have {len(merged)}",
            }
        return predict_frustration_final_df(merged, cfg.vip_model_dir, cfg.predict_window_rows)
    except Exception as e:
        return {"error": str(e)}


def _maybe_predict_frustration(cfg: PollerConfig, paths: dict[str, str]) -> None:
    out = run_frustration_predict_from_paths(cfg, paths)
    if out is not None:
        latest_sample["last_prediction"] = out
        print("[predict]", json.dumps(out))


def poll_loop(cfg: PollerConfig):
    s3 = make_s3_client(cfg)
    last_sig = None
    last_mods: dict[str, Any] = {}

    print("Polling S3 for biomarker CSV updates...")
    print("  bucket:", cfg.s3_bucket)
    print("  prefix:", cfg.s3_base_prefix)
    print("  local:", cfg.local_biomarker_dir)

    while True:
        try:
            days = utc_dates_to_check(days_back=1)
            prefixes = [f"{cfg.s3_base_prefix}{d}/" for d in days]

            pid, keys, mods, used_prefix = pick_most_recent_participant_and_keys(
                s3, cfg.s3_bucket, cfg.s3_base_prefix, prefixes, days
            )

            if not pid or not all(k in keys for k in ("eda", "temp", "pulse")):
                latest_sample["note"] = "waiting for biomarker files"
                time.sleep(cfg.poll_seconds)
                continue

            changed = cfg.force_download_every_poll or any(
                mods[k] != last_mods.get(k) for k in mods
            )

            print(f"[DEBUG] Participant: {pid}")
            print(f"[DEBUG] LastModified eda={mods.get('eda')} temp={mods.get('temp')} pulse={mods.get('pulse')}")
            print(f"[DEBUG] changed={changed}")

            if not changed:
                time.sleep(cfg.poll_seconds)
                continue

            local_day = used_prefix.split("/")[-2] if used_prefix else days[0]
            local_dir = os.path.join(cfg.local_biomarker_dir, local_day, pid)

            paths = {
                "eda": os.path.join(local_dir, "eda.csv"),
                "temp": os.path.join(local_dir, "temperature.csv"),
                "pulse": os.path.join(local_dir, "pulse-rate.csv"),
            }

            for k in paths:
                download_key(s3, cfg.s3_bucket, keys[k], paths[k])
                last_mods[k] = mods[k]

            eda_ts, eda_val = read_last_value(paths["eda"], "eda")
            temp_ts, temp_val = read_last_value(paths["temp"], "temp")
            pulse_ts, pulse_val = read_last_value(paths["pulse"], "pulse")

            sig = (eda_ts, temp_ts, pulse_ts, eda_val, temp_val, pulse_val)

            if sig == last_sig:
                latest_sample["note"] = "S3 updated but last valid value unchanged (no new minute row yet)"
                print("[DEBUG] last valid value unchanged:", sig)
            else:
                latest_sample.update(
                    {
                        "eda": eda_val,
                        "temp": temp_val,
                        "pulse_rate": pulse_val,
                        "eda_time": eda_ts,
                        "temp_time": temp_ts,
                        "pulse_time": pulse_ts,
                        "participant_id": pid,
                        "source_prefix": used_prefix if used_prefix else prefixes[0],
                        "updated_at": datetime.now().isoformat(timespec="seconds"),
                        "note": "new minute detected",
                    }
                )
                last_sig = sig
                print("Updated /latest:", latest_sample)
                _maybe_predict_frustration(cfg, paths)

        except Exception as e:
            print("Poll error:", e)

        time.sleep(cfg.poll_seconds)


def _default_local_dir() -> str:
    return os.path.join(_REPO_ROOT, "Data", "incoming_biomarkers")


def _default_model_dir() -> str:
    return os.path.join(_REPO_ROOT, "Data", "outputs", "ml_results_final_ml")


def load_config_from_env_and_args(ns: argparse.Namespace) -> PollerConfig:
    ak = os.environ.get("AWS_ACCESS_KEY_ID", "").strip()
    sk = os.environ.get("AWS_SECRET_ACCESS_KEY", "").strip()
    if not ak or not sk:
        raise SystemExit(
            "Missing AWS credentials. Export AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY "
            "(from Empatica access CSV / IAM; never commit them to git)."
        )

    prefix = (ns.s3_prefix or os.environ.get("EMPHATICA_S3_PARTICIPANT_PREFIX", "")).strip()
    if not prefix:
        raise SystemExit(
            "Set EMPHATICA_S3_PARTICIPANT_PREFIX to your study path under the bucket, "
            "e.g. v2/597/1/1/participant_data/ (must include trailing slash)."
        )
    if not prefix.endswith("/"):
        prefix += "/"

    bucket = (ns.s3_bucket or os.environ.get("EMPHATICA_S3_BUCKET", "empatica-us-east-1-prod-data")).strip()

    local_dir = (ns.local_dir or os.environ.get("EMPHATICA_LOCAL_BIOMARKER_DIR", _default_local_dir())).strip()
    os.makedirs(local_dir, exist_ok=True)

    poll = int(ns.poll_seconds or os.environ.get("EMPHATICA_POLL_SECONDS", "30"))
    region = os.environ.get("AWS_REGION", "us-east-1").strip()

    predict = bool(ns.predict) or os.environ.get("EMPHATICA_PREDICT_AFTER_NEW_MINUTE", "").strip() in (
        "1",
        "true",
        "yes",
    )
    model_dir = (ns.vip_model_dir or os.environ.get("VIP_MODEL_DIR", _default_model_dir())).strip()
    win = int(ns.predict_window_rows or os.environ.get("PREDICT_WINDOW_ROWS", "5"))

    return PollerConfig(
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        aws_region=region,
        s3_bucket=bucket,
        s3_base_prefix=prefix,
        local_biomarker_dir=local_dir,
        poll_seconds=poll,
        force_download_every_poll=bool(ns.force_download),
        flask_host=ns.host,
        flask_port=int(ns.port),
        predict_after_new_minute=predict,
        vip_model_dir=model_dir,
        predict_window_rows=win,
    )


def main():
    p = argparse.ArgumentParser(description="S3 biomarker minute CSV poller + optional final_ml predict.")
    p.add_argument("--host", default=os.environ.get("FLASK_HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=int(os.environ.get("FLASK_PORT", "7000")))
    p.add_argument("--poll-seconds", type=int, default=None, help="Override EMPHATICA_POLL_SECONDS")
    p.add_argument("--s3-bucket", default=None, help="Override EMPHATICA_S3_BUCKET")
    p.add_argument("--s3-prefix", default=None, help="Study participant_data/ prefix (or set EMPHATICA_S3_PARTICIPANT_PREFIX)")
    p.add_argument("--local-dir", default=None, help="Download root (default: Data/incoming_biomarkers under repo)")
    p.add_argument("--force-download", action="store_true", help="Re-download every poll even if LastModified unchanged")
    p.add_argument("--predict", action="store_true", help="Run final_ml prediction after each new minute (needs trained model)")
    p.add_argument("--vip-model-dir", default=None, help="Model directory (default Data/outputs/ml_results_final_ml)")
    p.add_argument("--predict-window-rows", type=int, default=None, help="Rows for rolling mean proba (default 5)")
    args = p.parse_args()

    cfg = load_config_from_env_and_args(args)
    threading.Thread(target=poll_loop, args=(cfg,), daemon=True).start()
    app.run(host=cfg.flask_host, port=cfg.flask_port)


if __name__ == "__main__":
    main()
