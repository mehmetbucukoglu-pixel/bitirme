import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal


SCRIPT = Path(__file__).resolve().parents[1] / "12_interpolate_segments.py"
SPEC = importlib.util.spec_from_file_location("interpolate_segments", SCRIPT)
interpolation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(interpolation)


def make_segment(seconds, x=None, y=None, mmsi=271000001, segment_id=1):
    count = len(seconds)
    if x is None:
        x = np.asarray(seconds, dtype=float)
    if y is None:
        y = np.zeros(count)
    lon, lat = interpolation.TO_WGS84.transform(list(x), list(y))
    return pd.DataFrame({
        "mmsi": mmsi,
        "segment_id": segment_id,
        "timestamp": pd.Timestamp("2026-11-01T10:00:10Z") + pd.to_timedelta(seconds, unit="s"),
        "x_m": x,
        "y_m": y,
        "latitude": lat,
        "longitude": lon,
        "speed": np.full(count, 10.0),
        "course": np.full(count, 90.0),
        "heading": np.full(count, 90.0),
        "point_state": "UNDERWAY",
        "segment_category": "PORT_TO_PORT",
        "origin_port": "A",
        "dest_port": "B",
        "nearest_port_code": "MRM-F001",
        "nearest_port_dist_m": 123.0,
    })


class InterpolationTests(unittest.TestCase):
    def test_real_measurements_survive_and_grid_uses_original_off_minute_times(self):
        original = make_segment([0, 90, 180], x=[0, 900, 1800], y=[0, 450, 900])
        result = interpolation.interpolate_segment(original)
        actual = result[result["is_interpolated"] == 0]
        assert_frame_equal(actual[original.columns].reset_index(drop=True), original, check_dtype=False)
        self.assertEqual(actual["point_source"].tolist(), ["GERÇEK"] * 3)
        regular = result[result["is_regular_sample"] == 1]
        self.assertEqual(regular["timestamp"].diff().dropna().dt.total_seconds().tolist(), [60, 60, 60])
        self.assertEqual(regular["is_interpolated"].tolist(), [0, 1, 1, 0])
        synthetic = result[result["is_interpolated"] == 1]
        np.testing.assert_allclose(synthetic["x_m"], [600, 1200])
        np.testing.assert_allclose(synthetic["y_m"], [300, 600])
        self.assertFalse(result["timestamp"].duplicated().any())
        self.assertTrue(synthetic["nearest_port_code"].isna().all())
        self.assertTrue(synthetic["nearest_port_dist_m"].isna().all())
        self.assertTrue(synthetic["latitude"].between(40, 42).all())
        self.assertTrue(synthetic["longitude"].between(28, 29).all())

    def test_long_gap_stays_empty_and_does_not_change_voyage_bounds(self):
        original = make_segment([0, 120, 1200, 1320])
        result = interpolation.interpolate_segment(original)
        seconds = (result["timestamp"] - original["timestamp"].iloc[0]).dt.total_seconds()
        self.assertEqual(seconds.tolist(), [0, 60, 120, 1200, 1260, 1320])
        self.assertEqual(result["interpolation_block_id"].tolist(), [1, 1, 1, 2, 2, 2])
        self.assertEqual(result["segment_id"].unique().tolist(), [1])
        self.assertEqual(result["timestamp"].min(), original["timestamp"].min())
        self.assertEqual(result["timestamp"].max(), original["timestamp"].max())

    def test_anchorage_wait_and_state_transition_are_preserved(self):
        original = make_segment(list(range(0, 1921, 120)), x=[0] * 16 + [120])
        original["point_state"] = ["ANCHOR_STOP"] * 16 + ["UNDERWAY"]
        original["speed"] = [0.0] * 16 + [10.0]
        original["anchorage_wait_min"] = 30.0
        result = interpolation.interpolate_segment(original)
        synthetic = result[result["is_interpolated"] == 1]
        self.assertEqual(len(synthetic), 15)
        self.assertTrue((synthetic["x_m"] == 0).all())
        self.assertTrue((synthetic["speed"] == 0).all())
        self.assertTrue((synthetic["point_state"] == "ANCHOR_STOP").all())
        self.assertTrue((result["anchorage_wait_min"] == 30).all())
        anchor = result[result["point_state"] == "ANCHOR_STOP"]
        self.assertEqual((anchor["timestamp"].max() - anchor["timestamp"].min()).total_seconds(), 1800)
        self.assertEqual(result["interpolation_block_id"].max(), 2)

    def test_angles_wrap_and_ais_unavailable_values_are_not_interpolated(self):
        original = make_segment([0, 120, 240])
        original["course"] = [359.0, 1.0, 360.0]
        original["heading"] = [359.0, 1.0, 511.0]
        original["speed"] = [10.0, 12.0, 102.3]
        result = interpolation.interpolate_segment(original)
        synthetic = result[result["is_interpolated"] == 1].reset_index(drop=True)
        self.assertEqual(synthetic.loc[0, "course"], 0)
        self.assertEqual(synthetic.loc[0, "heading"], 0)
        self.assertEqual(synthetic.loc[0, "speed"], 11)
        self.assertTrue(synthetic.loc[1, ["speed", "course", "heading"]].isna().all())

    def test_source_times_allow_prediction_cutoff_filtering(self):
        original = make_segment([0, 180])
        result = interpolation.interpolate_segment(original)
        synthetic = result[result["is_interpolated"] == 1]
        self.assertTrue((synthetic["source_start_time_utc"] < synthetic["timestamp"]).all())
        self.assertTrue((synthetic["source_end_time_utc"] > synthetic["timestamp"]).all())
        self.assertTrue((synthetic["source_gap_sec"] == 180).all())
        cutoff = original["timestamp"].iloc[0] + pd.Timedelta(seconds=120)
        usable = result[(result["timestamp"] <= cutoff) & (result["source_end_time_utc"] <= cutoff)]
        self.assertEqual(usable["is_interpolated"].tolist(), [0])
        self.assertEqual(len(interpolation.interpolate_segment(make_segment([0, 181]))), 2)

    def test_single_point_and_old_output_without_point_state(self):
        single = interpolation.interpolate_segment(make_segment([0]))
        self.assertEqual(single["is_interpolated"].tolist(), [0])
        original = make_segment([0, 120]).drop(columns="point_state")
        self.assertEqual(interpolation.interpolate_segment(original)["is_interpolated"].tolist(), [0, 1, 0])

    def test_invalid_inputs_fail_instead_of_fabricating_real_points(self):
        invalid = [make_segment([0, 0]), make_segment([0, 120]).drop(columns="x_m")]
        mixed = make_segment([0, 120])
        mixed.loc[1, "segment_id"] = 2
        invalid.append(mixed)
        bad_coordinates = make_segment([0, 120])
        bad_coordinates.loc[0, "x_m"] = np.inf
        invalid.append(bad_coordinates)
        invalid.append(interpolation.interpolate_segment(make_segment([0, 120])))
        for frame in invalid:
            with self.subTest(columns=frame.columns.tolist()):
                with self.assertRaises(ValueError):
                    interpolation.interpolate_segment(frame)
        for options in ({"interval_sec": 0}, {"max_interpolation_gap_min": float("nan")}):
            with self.assertRaises(ValueError):
                interpolation.interpolate_segment(make_segment([0, 120]), **options)

    def test_chunk_boundaries_never_join_different_segments_or_ships(self):
        original = pd.concat([
            make_segment([0, 120, 240]),
            make_segment([300, 420], segment_id=2),
            make_segment([0, 120], mmsi=271000002),
        ], ignore_index=True)
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            source = root / "input.csv"
            original.to_csv(source, index=False)
            original_bytes = source.read_bytes()
            outputs = []
            for chunksize in (1, 2, 100):
                output, stats = root / f"output_{chunksize}.csv", root / f"stats_{chunksize}.json"
                report = interpolation.prepare_interpolated_trajectories(source, output, stats, chunksize=chunksize)
                self.assertEqual(report["segment_count"], 3)
                self.assertEqual(report["real_point_count"], 7)
                self.assertEqual(report["interpolated_point_count"], 4)
                self.assertEqual(json.loads(stats.read_text(encoding="utf-8")), report)
                outputs.append(pd.read_csv(output))
            for output in outputs[1:]:
                assert_frame_equal(outputs[0], output)
            self.assertEqual(source.read_bytes(), original_bytes)

    def test_failed_input_preserves_previous_output_and_removes_temporary_file(self):
        invalid = pd.concat([
            make_segment([0, 120]),
            make_segment([0, 0], segment_id=2),
        ], ignore_index=True)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, stats = root / "input.csv", root / "output.csv", root / "stats.json"
            invalid.to_csv(source, index=False)
            output.write_text("previous output", encoding="utf-8")
            with self.assertRaises(ValueError):
                interpolation.prepare_interpolated_trajectories(source, output, stats, chunksize=1)
            self.assertEqual(output.read_text(encoding="utf-8"), "previous output")
            self.assertFalse(list(root.glob("*.tmp")))
            with self.assertRaises(ValueError):
                interpolation.prepare_interpolated_trajectories(source, source, stats)

    def test_empty_csv_and_out_of_order_segments(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            source, output, stats = root / "input.csv", root / "output.csv", root / "stats.json"
            make_segment([0]).iloc[:0].to_csv(source, index=False)
            report = interpolation.prepare_interpolated_trajectories(source, output, stats)
            self.assertEqual(report["real_point_count"], 0)
            self.assertTrue(pd.read_csv(output).empty)
            invalid = pd.concat([make_segment([0], segment_id=2), make_segment([120])], ignore_index=True)
            invalid.to_csv(source, index=False)
            with self.assertRaises(ValueError):
                interpolation.prepare_interpolated_trajectories(source, output, stats, chunksize=1)


if __name__ == "__main__":
    unittest.main()
