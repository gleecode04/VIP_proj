#!/usr/bin/env python3
"""
Foreground loop: same S3 biomarker polling logic as emphatica/avro_poller.py, then merge
three CSVs and print final_ml frustration whenever a new minute arrives.

No Flask server — run until Ctrl+C.

Requires:
  export AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY
  export EMPHATICA_S3_PARTICIPANT_PREFIX="v2/.../participant_data/"
  Trained model under VIP_MODEL_DIR (default Data/outputs/ml_results_final_ml)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import warnings
from contextlib import contextmanager
from datetime import datetime, timezone

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from emphatica.avro_poller import (
    PollerConfig,
    download_key,
    make_s3_client,
    pick_most_recent_participant_and_keys,
    read_last_value,
    run_frustration_predict_from_paths,
    utc_dates_to_check,
)
from emphatica.avro_poller import load_config_from_env_and_args


@contextmanager
def _suppress_sklearn_unpickle_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            from sklearn.exceptions import InconsistentVersionWarning

            warnings.simplefilter("ignore", InconsistentVersionWarning)
        except ImportError:
            pass
        warnings.filterwarnings("ignore", message="Trying to unpickle")
        yield


def _print_prediction_block(
    n: int,
    paths: dict[str, str],
    pred: dict,
    *,
    eda_time: str | None,
    temp_time: str | None,
    pulse_time: str | None,
) -> None:
    wall = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print()
    print("=" * 72)
    print(f"  Prediction {n}")
    print(f"  Run time (UTC):        {wall}")
    print(f"  Last row EDA time:     {eda_time or '—'}")
    print(f"  Last row temp time:    {temp_time or '—'}")
    print(f"  Last row pulse time:   {pulse_time or '—'}")
    print("  CSV files merged for this prediction:")
    for label, key in (("EDA", "eda"), ("Temperature", "temp"), ("Pulse (BVP proxy)", "pulse")):
        p = paths[key]
        exists = os.path.isfile(p)
        print(f"    [{label}] {p}  {'(ok)' if exists else '(missing)'}")
    print("-" * 72)
    if pred.get("skipped"):
        print("  Outcome: skipped —", pred.get("reason", pred))
    elif "error" in pred:
        print("  Outcome: error —", pred["error"])
    else:
        level = pred.get("frustration", "?")
        print(f"  Outcome: frustration = {level!r}")
        print("  Detail:", json.dumps(pred, indent=2))
    print("=" * 72)


def poll_foreground(cfg: PollerConfig) -> None:
    s3 = make_s3_client(cfg)
    last_sig = None
    last_mods: dict = {}
    prediction_n = 0

    print("S3 → merge → final_ml frustration (Ctrl+C to stop)")
    print("  bucket:", cfg.s3_bucket)
    print("  prefix:", cfg.s3_base_prefix)
    print("  local:", cfg.local_biomarker_dir)
    print("  model:", cfg.vip_model_dir)
    print("  window_rows:", cfg.predict_window_rows)

    while True:
        try:
            days = utc_dates_to_check(days_back=1)
            prefixes = [f"{cfg.s3_base_prefix}{d}/" for d in days]

            pid, keys, mods, used_prefix = pick_most_recent_participant_and_keys(
                s3, cfg.s3_bucket, cfg.s3_base_prefix, prefixes, days
            )

            if not pid or not all(k in keys for k in ("eda", "temp", "pulse")):
                print("[poll] waiting for biomarker files (eda/temp/pulse on S3)…")
                time.sleep(cfg.poll_seconds)
                continue

            changed = cfg.force_download_every_poll or any(
                mods[k] != last_mods.get(k) for k in mods
            )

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
                print("[poll] S3 touched but no new minute row yet")
            else:
                last_sig = sig
                print(
                    "[poll] new minute",
                    json.dumps(
                        {
                            "participant_id": pid,
                            "eda_time": eda_ts,
                            "temp_time": temp_ts,
                            "pulse_time": pulse_ts,
                        }
                    ),
                )
                with _suppress_sklearn_unpickle_warnings():
                    pred = run_frustration_predict_from_paths(cfg, paths)
                if pred is not None:
                    prediction_n += 1
                    _print_prediction_block(
                        prediction_n,
                        paths,
                        pred,
                        eda_time=eda_ts,
                        temp_time=temp_ts,
                        pulse_time=pulse_ts,
                    )

        except KeyboardInterrupt:
            print("\nStopped.")
            raise SystemExit(0)
        except Exception as e:
            print("[poll] error:", e)

        time.sleep(cfg.poll_seconds)


def main():
    p = argparse.ArgumentParser(description="Poll S3 biomarker CSVs and print frustration (foreground).")
    p.add_argument("--poll-seconds", type=int, default=None)
    p.add_argument("--s3-bucket", default=None)
    p.add_argument("--s3-prefix", default=None)
    p.add_argument("--local-dir", default=None)
    p.add_argument("--force-download", action="store_true")
    p.add_argument("--vip-model-dir", default=None)
    p.add_argument("--predict-window-rows", type=int, default=None)
    args = p.parse_args()

    args.host = "0.0.0.0"
    args.port = 0
    args.predict = True

    cfg = load_config_from_env_and_args(args)
    poll_foreground(cfg)


if __name__ == "__main__":
    main()
