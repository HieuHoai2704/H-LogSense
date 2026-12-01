"""The Window LR detector: a frozen logistic regression over 5-minute host windows.

It is trained once on the original Loghub BGL archive (scripts/ml/train_window_model.py) with the
features of the window baseline study (docs/ml/BGL_WINDOW_BASELINE_RESULTS_VI.md): five window
statistics, the mean template rarity, counts of the 256 most common templates and a 24-dimension
embedding of the template text. Its threshold is fixed on a separate calibration month at a 0.2%
false-positive budget. In the app it only scores windows; it never trains on a user's dataset.

The model file is a trusted joblib written by the training script on this machine, never an upload.
Its SHA-256 is checked against the manifest before it is loaded.
"""

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import numpy as np
from scipy.sparse import csr_matrix, hstack
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.models import DetectorRun, LogEvent
from app.paths import MODEL_ARTIFACTS_DIR, WINDOW_FEATURES_DIR
from app.services.investigation import iso

SECONDS = 300
MODEL_DIR = MODEL_ARTIFACTS_DIR / "window-lr"
NORMALIZE = re.compile(r"\b(?:0x[0-9a-fA-F]+|\d+)\b")
SEVERE = {"ERROR", "FATAL", "SEVERE", "FAILURE"}
BASE_NAMES = [
    "log1p_event_count",
    "high_severity_fraction",
    "distinct_template_fraction",
    "dominant_template_fraction",
    "log1p_mean_message_length",
]
VARIANTS = ("base-lr", "count-lr", "window-lr")


class ModelUnavailable(RuntimeError):
    """No trained Window LR model on this machine yet."""


def digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def template(message: str) -> str:
    """The study's template: whole decimal and hexadecimal tokens become <*>."""
    return NORMALIZE.sub("<*>", message)


def window_matrix(windows: list[dict[str, Any]]) -> dict[str, Any]:
    """The study's raw window data (catalog, template counts, five statistics) for ``windows``.

    Each window is {"templates": Counter[str], "count", "severe", "chars"}."""
    catalog: dict[str, int] = {}
    indices, counts, offsets, base = [], [], [0], []
    for window in windows:
        size = window["count"]
        ids: Counter[int] = Counter()
        for text, n in window["templates"].items():
            ids[catalog.setdefault(text, len(catalog))] += n
        for key, n in sorted(ids.items()):
            indices.append(key)
            counts.append(n)
        offsets.append(len(indices))
        base.append(
            (
                math.log1p(size),
                window["severe"] / size,
                len(ids) / size,
                max(ids.values()) / size,
                math.log1p(window["chars"] / size),
            )
        )
    matrix = csr_matrix(
        (np.asarray(counts, dtype=np.int32), np.asarray(indices, dtype=np.int32), np.asarray(offsets)),
        shape=(len(windows), len(catalog)),
    )
    return {
        "catalog": list(catalog),
        "counts": matrix,
        "base": np.asarray(base, dtype=np.float32).reshape(-1, 5),
    }


def transform(data: dict[str, Any], representation: dict[str, Any]) -> dict[str, Any]:
    """Feature matrices of the study (same arithmetic as scripts/ml/bgl_window_baseline.transform).

    "base": five window statistics; "count": base, mean rarity and top-256 template counts;
    "hybrid": count plus the template-text embedding. A unit test checks parity with the study."""
    catalog, counts, base = data["catalog"], data["counts"], data["base"]
    top, df = representation["top"], representation["template_df"]
    embedding = representation["reducer"].transform(representation["vectorizer"].transform(catalog))
    totals = np.asarray(counts.sum(axis=1)).ravel()
    text = np.asarray(counts @ embedding, dtype=np.float32) / totals[:, None].astype(np.float32)
    rarity = np.array(
        [math.log((1 + representation["train_windows"]) / (1 + df.get(key, 0))) for key in catalog],
        dtype=np.float32,
    )
    mean_rarity = (counts @ rarity) / totals
    rows = np.repeat(np.arange(counts.shape[0], dtype=np.int32), np.diff(counts.indptr))
    mapping = np.array([top.get(key, -1) for key in catalog], dtype=np.int32)[counts.indices]
    keep = mapping >= 0
    known = csr_matrix(
        (np.log1p(counts.data[keep]).astype(np.float32), (rows[keep], mapping[keep])),
        shape=(len(base), len(top)),
    )
    core = np.column_stack((base, mean_rarity.astype(np.float32)))
    count = hstack((csr_matrix(core), known), format="csr")
    hybrid = hstack((count, csr_matrix(text)), format="csr")
    return {"base": base, "count": count, "hybrid": hybrid}


INPUTS = {"base-lr": "base", "count-lr": "count", "window-lr": "hybrid"}


def decision(bundle: dict[str, Any], name: str, values: dict[str, Any]) -> np.ndarray:
    scaler, estimator = bundle["models"][name]
    return np.asarray(estimator.decision_function(scaler.transform(values[INPUTS[name]])), dtype=np.float64)


def load_model(directory: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """The trained bundle and its manifest, after checking the file hash."""
    import joblib

    directory = directory or MODEL_DIR
    manifest_path, bundle_path = directory / "manifest.json", directory / "model.joblib"
    if not manifest_path.is_file() or not bundle_path.is_file():
        raise ModelUnavailable("Train the Window LR model first: python -m scripts.ml.train_window_model")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("model_sha256") != digest(bundle_path):
        raise ValueError("The Window LR model file changed after training; train it again.")
    return joblib.load(bundle_path), manifest  # trusted local file written by the training script


def model_status(directory: Path | None = None) -> dict[str, Any] | None:
    """The manifest of the trained model (metrics for the evaluation view), or None."""
    path = (directory or MODEL_DIR) / "manifest.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def contributions(bundle: dict[str, Any], values: dict[str, Any], width: int) -> np.ndarray:
    """Every window's weighted template columns, scaled once for the whole batch (rows × width).

    Column order follows ``transform``: five window statistics, the mean rarity, then the top-N
    template counts, so the template block starts at index 6."""
    scaler, estimator = bundle["models"]["window-lr"]
    offset = 6
    scaled = scaler.transform(values["hybrid"])[:, offset : offset + width]
    return np.asarray(scaled.todense()) * estimator.coef_.ravel()[offset : offset + width]


def explain(bundle: dict[str, Any], values: dict[str, Any], row: int, catalog_top: list[str], counts) -> list:
    """The templates that pushed this window's score up most: [(template, count), ...] (at most 3)."""
    return reasons(contributions(bundle, values, len(catalog_top))[row], catalog_top, counts)


def reasons(weighted: np.ndarray, catalog_top: list[str], counts) -> list:
    order = [i for i in np.argsort(-weighted) if weighted[i] > 0][:3]
    return [(catalog_top[i], int(counts.get(catalog_top[i], 0))) for i in order]


def windows_from_events(rows, seconds: int = SECONDS):
    """Group (id, timestamp, host, severity, message) rows, ordered by time, into host windows."""
    from app.services.window_detection import second

    current: int | None = None
    groups: dict[str, dict[str, Any]] = {}

    def emit():
        for host, group in sorted(groups.items()):
            yield dict(group, host=host, bucket=current)

    for row in rows:
        bucket = second(row.timestamp) // seconds
        if current is not None and bucket != current:
            yield from emit()
            groups = {}
        current = bucket
        if row.host is None:
            continue
        group = groups.setdefault(
            row.host, {"count": 0, "severe": 0, "chars": 0, "templates": Counter(), "sample_ids": []}
        )
        group["count"] += 1
        group["severe"] += (row.severity or "").upper() in SEVERE
        group["chars"] += len(row.message)
        group["templates"][template(row.message)] += 1
        if len(group["sample_ids"]) < 20:
            group["sample_ids"].append(row.id)
    if current is not None:
        yield from emit()


BATCH_WINDOWS = 5000


def run_window_lr(engine: Engine, dataset_id: int, job_key: str, configuration: dict) -> dict[str, Any]:
    """Score every 5-minute host window of the dataset with the frozen Window LR model."""
    from app.services.window_detection import evaluate_windows, register_window_run, window_range

    bundle, manifest = load_model()
    threshold = float(manifest["thresholds"]["window-lr"])
    revision, maximum, start, end = window_range(engine, dataset_id, {}, SECONDS)
    config = dict(
        detector="lr",
        window_seconds=SECONDS,
        seed=manifest.get("seed", 42),
        threshold=threshold,
        threshold_policy="fixed on the BGL calibration month at a 0.2% false-positive budget",
        score_direction="higher",
        model_sha256=manifest["model_sha256"],
        trained_on=manifest["ranges"]["train"],
        test_end=iso(end),
        input_revision=revision,
        maximum_event_id=maximum,
        feature_file_sha256=manifest["model_sha256"],  # the retry check compares this key
        feature_schema={"names": BASE_NAMES, "version": "window-lr-1", "label_free": False},
    )
    run_id, existing = register_window_run(engine, dataset_id, job_key, "lr", config, revision, {})
    if run_id is None:
        return {"run_id": existing, "state": "completed", "retry": "idempotent"}
    top = sorted(bundle["representation"]["top"], key=bundle["representation"]["top"].get)
    flagged = 0
    WINDOW_FEATURES_DIR.mkdir(parents=True, exist_ok=True)
    cache = WINDOW_FEATURES_DIR / (uuid4().hex + ".jsonl")
    try:
        # The windows are written out first and scored afterwards. Scoring takes minutes on a large
        # dataset, and a read cursor left open that long is dropped by the server.
        with Session(engine) as session, cache.open("w", encoding="utf-8") as output:
            rows = session.execute(
                select(LogEvent.id, LogEvent.timestamp, LogEvent.host, LogEvent.severity, LogEvent.message)
                .where(LogEvent.dataset_id == dataset_id, LogEvent.id <= maximum)
                .order_by(LogEvent.timestamp, LogEvent.id)
                .execution_options(yield_per=1000)
            )
            for window in windows_from_events(rows):
                output.write(json.dumps(dict(window, templates=dict(window["templates"]))) + "\n")
        batch: list[dict[str, Any]] = []
        with cache.open(encoding="utf-8") as stream:
            for line in stream:
                batch.append(json.loads(line))
                if len(batch) == BATCH_WINDOWS:
                    flagged += score_batch(
                        engine, dataset_id, revision, maximum, run_id, batch, bundle, top, threshold
                    )
                    batch = []
        if batch:
            flagged += score_batch(
                engine, dataset_id, revision, maximum, run_id, batch, bundle, top, threshold
            )
        metrics = evaluate_windows(engine, dataset_id, run_id)
        with Session(engine) as session, session.begin():
            from app.domain import EvaluationReport

            report = session.scalar(select(EvaluationReport).where(EvaluationReport.run_id == run_id))
            if report is not None:  # a frozen model scores every window, not a held-back split
                report.metrics = dict(report.metrics, scope="all observed windows; model trained on BGL")
            session.get_one(DetectorRun, run_id).state = "completed"
    except Exception:
        with Session(engine) as session, session.begin():
            session.get_one(DetectorRun, run_id).state = "failed"
        raise
    finally:
        cache.unlink(missing_ok=True)
    return {"run_id": run_id, "state": "completed", "flagged": flagged, "f1": metrics.get("f1")}


def score_batch(engine, dataset_id, revision, maximum, run_id, windows, bundle, top, threshold) -> int:
    from app.services.window_detection import persist_in_batches

    values = transform(window_matrix(windows), bundle["representation"])
    scores = decision(bundle, "window-lr", values)
    # Scaled once for the whole batch: per-row scaling was the slowest part of a run.
    weighted = contributions(bundle, values, len(top)) if (scores > threshold).any() else None
    records = []
    for index, (window, value) in enumerate(zip(windows, scores, strict=True)):
        evidence = {
            "model": "window-lr",
            "probability": round(1 / (1 + math.exp(-min(max(float(value), -50.0), 50.0))), 4),
            "explanation": "Window LR score above its calibrated threshold",
        }
        if value > threshold and weighted is not None:
            evidence["top_templates"] = reasons(weighted[index], top, window["templates"])
        records.append(
            {
                "host": window["host"],
                "bucket": window["bucket"],
                "count": window["count"],
                "sample_ids": window["sample_ids"],
                "features": [float(v) for v in values["base"][index]],
                "score": float(value),
                "evidence": evidence,
            }
        )
    persist_in_batches(
        engine,
        dataset_id,
        revision,
        maximum,
        run_id,
        records,
        (None, threshold, {"threshold": threshold}, SECONDS),
        feature_names=BASE_NAMES,
        direction="higher",
        priority="High",
    )
    return int((scores > threshold).sum())
