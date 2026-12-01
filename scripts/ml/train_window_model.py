"""Train the Window LR detector used by the app, with its content ablation, on the original BGL archive.

Usage (about two minutes, one time per machine):
    python -m scripts.ml.train_window_model

It follows the window baseline study (scripts/ml/bgl_window_baseline.py, left unchanged so its frozen
results stay verifiable): the same months, windows, features, negative sampling and 0.2% FPR budget.
Three logistic regressions are fitted on the training months and differ only in what they may see:

    base-lr    five window statistics only (no template identity, no message text)
    count-lr   base + mean template rarity + counts of the 256 most common templates
    window-lr  count + a 24-dimension embedding of the template text   <- used by the app

Each threshold is fixed on the calibration month; September and October 2005 to January 2006 are
scored once afterwards. The app loads model.joblib only when manifest.json carries its SHA-256.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import time

import joblib
import numpy as np
import sklearn
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from app.services.detector_calibration import binary_metrics
from app.services.window_model import INPUTS, MODEL_DIR, VARIANTS, decision, digest, transform
from scripts.ml.bgl_window_baseline import (
    ARCHIVE_SHA,
    MAX_FPR,
    NEGATIVE_LIMIT,
    RANGES,
    REPO_ROOT,
    SEED,
    calibrate,
    collect,
    fit_representation,
)


def collect_phase(archive, phase):
    started = time.perf_counter()
    data = collect(archive, RANGES[phase])
    source = data["source"]
    print(
        f"{phase}: {source['windows']} windows, {source['positives']} positive"
        f" ({time.perf_counter() - started:.0f}s)",
        flush=True,
    )
    return data


def fit(values, y):
    rng = np.random.default_rng(SEED)
    negatives, positives = np.flatnonzero(y == 0), np.flatnonzero(y == 1)
    chosen = np.sort(
        np.r_[positives, rng.choice(negatives, size=min(len(negatives), NEGATIVE_LIMIT), replace=False)]
    )
    models = {}
    for name in VARIANTS:
        x = values[INPUTS[name]][chosen]
        scaler = StandardScaler(with_mean=False)
        estimator = LogisticRegression(
            C=1.0, solver="liblinear", random_state=SEED, max_iter=300, class_weight="balanced"
        ).fit(scaler.fit_transform(x), y[chosen])
        models[name] = (scaler, estimator)
    return models, {"supervised_windows": int(len(chosen)), "positive_windows": int(len(positives))}


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--archive", type=Path, default=REPO_ROOT / "data/raw/BGL.zip")
    parser.add_argument("--out", type=Path, default=MODEL_DIR)
    options = parser.parse_args()
    if digest(options.archive) != ARCHIVE_SHA:
        raise SystemExit("Expected the checksummed original Loghub BGL archive (data/raw/BGL.zip).")
    started = time.perf_counter()
    with threadpool_limits(limits=4):
        train = collect_phase(options.archive, "train")
        representation = fit_representation(train)
        models, sampling = fit(transform(train, representation), train["y"])
        sources = {"train": train["source"]}
        del train
        bundle = {"representation": representation, "models": models}

        calibration = collect_phase(options.archive, "calibration")
        values = transform(calibration, representation)
        thresholds, calibrated = {}, {}
        for name in VARIANTS:
            thresholds[name], calibrated[name] = calibrate(calibration["y"], decision(bundle, name, values))
        sources["calibration"] = calibration["source"]
        del calibration, values

        results = {"calibration": calibrated}
        for phase in ("test", "later_test"):
            data = collect_phase(options.archive, phase)
            values = transform(data, representation)
            results[phase] = {
                name: binary_metrics(data["y"], decision(bundle, name, values), thresholds[name], "higher")
                for name in VARIANTS
            }
            sources[phase] = data["source"]
            del data, values

    options.out.mkdir(parents=True, exist_ok=True)
    temporary = options.out / "model.joblib.partial"
    joblib.dump(bundle, temporary, compress=3)
    os.replace(temporary, options.out / "model.joblib")
    manifest = {
        "detector": "host-window-lr",
        "trained_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model_sha256": digest(options.out / "model.joblib"),
        "archive_sha256": ARCHIVE_SHA,
        "ranges": RANGES,
        "window_seconds": 300,
        "max_fpr": MAX_FPR,
        "seed": SEED,
        "thresholds": thresholds,
        "variants": {
            "base-lr": "five window statistics only",
            "count-lr": "base + mean template rarity + top-256 template counts",
            "window-lr": "count + 24-dimension template-text embedding (used by the app)",
        },
        "sampling": sampling,
        "sources": sources,
        "results": results,
        "sklearn": sklearn.__version__,
        "python": platform.python_version(),
        "elapsed_seconds": round(time.perf_counter() - started, 1),
    }
    (options.out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )
    for phase in ("test", "later_test"):
        for name in VARIANTS:
            m = {key: results[phase][name][key] or 0.0 for key in ("precision", "recall", "f1", "fpr")}
            print(
                f"{phase:<10} {name:<9} precision {m['precision']:.4f} recall {m['recall']:.4f}"
                f" f1 {m['f1']:.4f} fpr {m['fpr']:.5f}",
                flush=True,
            )
    print(f"Saved {options.out / 'model.joblib'}")


if __name__ == "__main__":
    main()
