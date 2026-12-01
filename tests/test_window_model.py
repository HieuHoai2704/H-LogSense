"""The app's Window LR features match the window baseline study, and its model loading is guarded."""

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from app.parsers.bgl import LEGACY_VERSION, parse_line
from app.services import window_model
from scripts.ml.bgl_window_baseline import collect, epoch, fit_representation, transform as study_transform

DATE = "2005-08-01"


def trained_representation(extra):
    """A representation fitted on a vocabulary large enough for the 24-dimension text projection."""
    from scipy.sparse import csr_matrix

    catalog = [f"component failure mode {i:04d} handshake pending {i % 7}" for i in range(50)] + list(extra)
    return fit_representation(
        {"catalog": catalog, "counts": csr_matrix(np.eye(len(catalog), dtype=np.int32))}
    )


def bgl_lines():
    start = epoch(DATE)
    rows = []
    for minute in range(40):
        for host in ("R00-M0", "R01-M1", "R02-M0"):
            stamp = start + minute * 37 + (hash(host) % 5)
            level = "FATAL" if minute % 9 == 0 and host == "R01-M1" else "INFO"
            label = "KERNDTLB" if level == "FATAL" else "-"
            message = (
                f"machine check interrupt 0x{minute:04x}"
                if level == "FATAL"
                else f"generating core.{minute * 7}"
            )
            rows.append(
                (
                    stamp,
                    f"{label} {stamp} 2005.08.01 {host} 2005-08-01-00.00.00.000000 {host} RAS KERNEL {level} {message}\n",
                )
            )
    return [line for _, line in sorted(rows)]


class WindowFeatureParityTests(unittest.TestCase):
    def test_app_windows_and_features_equal_the_study(self):
        lines = bgl_lines()
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "bgl.zip"
            with ZipFile(archive, "w") as package:
                package.writestr("BGL.log", "".join(lines))
            study = collect(archive, (DATE, "2005-08-02"))
        representation = trained_representation(study["catalog"])
        expected = study_transform(study, representation)

        events = []
        for number, line in enumerate(lines, 1):
            record = parse_line(line.encode(), number, 0, LEGACY_VERSION)
            events.append(
                SimpleNamespace(
                    id=number,
                    timestamp=record.timestamp,
                    host=record.host,
                    severity=record.attributes["level"],
                    message=record.message,
                )
            )
        windows = list(window_model.windows_from_events(events))
        actual = window_model.transform(window_model.window_matrix(windows), representation)
        self.assertEqual(len(windows), len(study["y"]))
        for name in ("base", "count", "hybrid"):
            left = expected[name] if isinstance(expected[name], np.ndarray) else expected[name].toarray()
            right = actual[name] if isinstance(actual[name], np.ndarray) else actual[name].toarray()
            np.testing.assert_allclose(right, left, rtol=1e-5, atol=1e-6, err_msg=name)

    def test_template_replaces_whole_numbers_only(self):
        self.assertEqual(window_model.template("core.2910 at 0x1f node7"), "core.<*> at <*> node7")


def tiny_bundle(directory: Path):
    """A small trained bundle with the app's layout, for tests that must not need BGL.zip."""
    windows = [
        {"templates": {"generating core.<*>": 3}, "count": 3, "severe": 0, "chars": 60},
        {"templates": {"machine check interrupt <*>": 4}, "count": 4, "severe": 4, "chars": 120},
    ] * 20
    data = window_model.window_matrix(windows)
    representation = trained_representation(data["catalog"])
    representation["train_windows"] = len(windows)
    values = window_model.transform(data, representation)
    y = np.array([0, 1] * 20)
    models = {}
    for name in window_model.VARIANTS:
        scaler = StandardScaler(with_mean=False)
        models[name] = (
            scaler,
            LogisticRegression().fit(scaler.fit_transform(values[window_model.INPUTS[name]]), y),
        )
    import joblib

    directory.mkdir(parents=True, exist_ok=True)
    joblib.dump({"representation": representation, "models": models}, directory / "model.joblib")
    manifest = {
        "model_sha256": window_model.digest(directory / "model.joblib"),
        "thresholds": dict.fromkeys(window_model.VARIANTS, 0.0),
        "ranges": {"train": ["2005-06-03", "2005-08-01"]},
        "seed": 42,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


class ModelLoadingTests(unittest.TestCase):
    def test_missing_model_says_how_to_train(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(window_model, "MODEL_DIR", Path(directory)),
        ):
            with self.assertRaisesRegex(window_model.ModelUnavailable, "train_window_model"):
                window_model.load_model()
            self.assertIsNone(window_model.model_status())

    def test_changed_model_file_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = tiny_bundle(Path(directory) / "window-lr")
            with patch.object(window_model, "MODEL_DIR", root):
                bundle, manifest = window_model.load_model()
                self.assertIn("window-lr", bundle["models"])
                with (root / "model.joblib").open("ab") as stream:
                    stream.write(b"tampered")
                with self.assertRaisesRegex(ValueError, "changed after training"):
                    window_model.load_model()

    def test_explanation_names_the_templates_that_raised_the_score(self):
        with tempfile.TemporaryDirectory() as directory:
            root = tiny_bundle(Path(directory) / "window-lr")
            with patch.object(window_model, "MODEL_DIR", root):
                bundle, _ = window_model.load_model()
        window = {"templates": {"machine check interrupt <*>": 4}, "count": 4, "severe": 4, "chars": 120}
        values = window_model.transform(window_model.window_matrix([window]), bundle["representation"])
        top = sorted(bundle["representation"]["top"], key=bundle["representation"]["top"].get)
        reasons = window_model.explain(bundle, values, 0, top, window["templates"])
        self.assertTrue(all(text in top for text, _ in reasons))
        self.assertLessEqual(len(reasons), 3)


if __name__ == "__main__":
    unittest.main()
