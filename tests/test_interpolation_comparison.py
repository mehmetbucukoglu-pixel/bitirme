import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from test_interpolate_segments import SCRIPT, interpolation, make_segment


COMPARE_SCRIPT = SCRIPT.with_name("13_compare_eta_predictions.py")
SPEC = importlib.util.spec_from_file_location("compare_eta_predictions", COMPARE_SCRIPT)
comparison = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(comparison)


def write_evaluation_inputs(root):
    summary = root / "summary.csv"
    splits = root / "splits.csv"
    pred3, pred12 = root / "pred3.csv", root / "pred12.csv"
    pd.DataFrame({
        "mmsi": [271000001] * 3,
        "global_segment_id": [1, 2, 3],
        "duration_min": [20, 100, 30],
        "anchorage_wait_min": [0, 60, 0],
    }).to_csv(summary, index=False)
    pd.DataFrame({
        "mmsi": [271000001] * 3,
        "segment_id": [1, 2, 3],
        "dataset_split": ["validation", "validation", "train"],
    }).to_csv(splits, index=False)
    # Satır sırası farklı; gerçek süre adıyla eklenen sahte alan kullanılmamalı.
    pd.DataFrame({
        "mmsi": [271000001] * 2,
        "segment_id": [2, 1],
        "predicted_duration_min": [90, 17],
        "duration_min": [0, 0],
    }).to_csv(pred3, index=False)
    pd.DataFrame({
        "mmsi": [271000001] * 2,
        "segment_id": [1, 2],
        "predicted_duration_min": [19, 104],
    }).to_csv(pred12, index=False)
    return pred3, pred12, summary, splits


class InterpolationComparisonTests(unittest.TestCase):
    def test_both_inputs_share_real_measurements_and_splits_but_fill_different_gaps(self):
        original = pd.concat([
            make_segment([0, 120, 420, 1140, 1920]),
            make_segment([0, 120], segment_id=2),
        ], ignore_index=True)
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            source = root / "source.csv"
            original.to_csv(source, index=False)
            source_bytes = source.read_bytes()
            report = interpolation.prepare_interpolation_comparison(source, root / "results", chunksize=1)
            manifest = pd.read_csv(root / "results" / "segment_split.csv")
            self.assertEqual(len(manifest), 2)
            original_from_csv = pd.read_csv(source)
            for name, expected_synthetic in (("3min", 2), ("12min", 17)):
                data = pd.read_csv(root / "results" / f"marmara_interpolated_{name}.csv")
                real = data[data["is_interpolated"] == 0]
                assert_frame_equal(
                    real[original.columns].reset_index(drop=True), original_from_csv, check_dtype=False,
                )
                self.assertEqual(int(data["is_interpolated"].sum()), expected_synthetic)
                assignments = data[["mmsi", "segment_id", "dataset_split"]].drop_duplicates().reset_index(drop=True)
                assert_frame_equal(assignments, manifest)
                generated = data[data["is_interpolated"] == 1]
                self.assertTrue((generated["source_gap_sec"] <= int(name[:-3]) * 60).all())
                self.assertTrue((generated["is_regular_sample"] == 1).all())
                self.assertEqual(report["variants"][name]["real_point_count"], 7)
                self.assertEqual(report["variants"][name]["interpolated_point_count"], expected_synthetic)
            self.assertEqual(source.read_bytes(), source_bytes)
            second = root / "second"
            interpolation.prepare_interpolation_comparison(source, second, chunksize=100)
            for name in ("marmara_interpolated_3min.csv", "marmara_interpolated_12min.csv", "segment_split.csv"):
                assert_frame_equal(pd.read_csv(root / "results" / name), pd.read_csv(second / name))

    def test_failed_comparison_preserves_all_previous_outputs(self):
        original = pd.concat([make_segment([0, 120]), make_segment([0, 0], segment_id=2)], ignore_index=True)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "source.csv", root / "results"
            original.to_csv(source, index=False)
            output.mkdir()
            names = (
                "marmara_interpolated_3min.csv", "marmara_interpolated_12min.csv",
                "segment_split.csv", "interpolation_comparison_summary.json",
            )
            for name in names:
                (output / name).write_text("previous output", encoding="utf-8")
            with self.assertRaises(ValueError):
                interpolation.prepare_interpolation_comparison(source, output, chunksize=1)
            for name in names:
                self.assertEqual((output / name).read_text(encoding="utf-8"), "previous output")
            self.assertFalse(list(output.glob(".prepare-*")))

    def test_empty_input_has_two_readable_outputs_and_an_empty_manifest(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            source = root / "source.csv"
            make_segment([0]).iloc[:0].to_csv(source, index=False)
            report = interpolation.prepare_interpolation_comparison(source, root / "results")
            self.assertEqual(sum(report["split_segment_counts"].values()), 0)
            for name in ("marmara_interpolated_3min.csv", "marmara_interpolated_12min.csv", "segment_split.csv"):
                self.assertTrue(pd.read_csv(root / "results" / name).empty)

    def test_mae_uses_matching_voyages_original_truth_and_separate_anchor_groups(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            inputs = write_evaluation_inputs(root)
            result = comparison.compare_eta_predictions(*inputs, output_csv=root / "metrics.csv")
            scores = result.set_index(["variant", "group"])
            self.assertEqual(scores.loc[("3min", "ALL"), "mae_min"], 6.5)
            self.assertEqual(scores.loc[("12min", "ALL"), "mae_min"], 2.5)
            self.assertEqual(scores.loc[("3min", "DIRECT"), "mae_min"], 3)
            self.assertEqual(scores.loc[("3min", "ANCHORED"), "mae_min"], 10)
            self.assertEqual(scores.loc[("12min", "ALL"), "sample_count"], 2)
            assert_frame_equal(result, pd.read_csv(root / "metrics.csv"))

    def test_missing_extra_duplicate_or_invalid_predictions_cannot_be_scored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pred3, pred12, summary, splits = write_evaluation_inputs(root)
            valid = pd.read_csv(pred12)
            extra = pd.concat([valid, valid.iloc[:1].assign(segment_id=3)], ignore_index=True)
            for bad in (
                valid.iloc[:1], extra, pd.concat([valid, valid.iloc[:1]], ignore_index=True),
                valid.assign(predicted_duration_min=[np.inf, 10]),
                valid.assign(predicted_duration_min=[-1, 10]),
                valid.drop(columns="predicted_duration_min"),
            ):
                with self.subTest(rows=len(bad), columns=bad.columns.tolist()):
                    bad.to_csv(pred12, index=False)
                    with self.assertRaises(ValueError):
                        comparison.compare_eta_predictions(pred3, pred12, summary, splits, root / "metrics.csv")
                    self.assertFalse((root / "metrics.csv").exists())

    def test_missing_truth_empty_holdout_and_overwriting_source_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pred3, pred12, summary, splits = write_evaluation_inputs(root)
            with self.assertRaises(ValueError):
                comparison.compare_eta_predictions(pred3, pred12, summary, splits, pred3)
            with self.assertRaises(ValueError):
                comparison.compare_eta_predictions(pred3, pred12, summary, splits, root / "metrics.csv", "test")
            truth = pd.read_csv(summary)
            truth.iloc[:1].to_csv(summary, index=False)
            with self.assertRaises(ValueError):
                comparison.compare_eta_predictions(pred3, pred12, summary, splits, root / "metrics.csv")

    def test_prepare_and_score_command_line_entry_points(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "source.csv", root / "results"
            make_segment([0, 120, 420]).to_csv(source, index=False)
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            subprocess.run(
                [sys.executable, str(SCRIPT), "--compare", "--input", str(source), "--output-dir", str(output)],
                check=True, capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertTrue((output / "marmara_interpolated_3min.csv").exists())
            self.assertTrue((output / "marmara_interpolated_12min.csv").exists())
            pred3, pred12, summary, splits = write_evaluation_inputs(root)
            subprocess.run(
                [sys.executable, str(COMPARE_SCRIPT), "--predictions-3min", str(pred3),
                 "--predictions-12min", str(pred12), "--summary", str(summary),
                 "--splits", str(splits), "--output", str(root / "metrics.csv")],
                check=True, capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(pd.read_csv(root / "metrics.csv").shape[0], 6)


if __name__ == "__main__":
    unittest.main()
