import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "16_merge_vesselfinder_index.py"
SPEC = importlib.util.spec_from_file_location("vf_index", SCRIPT)
index = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(index)


def record(mmsi="271000001", length=120.5):
    return {"mmsi": mmsi, "imo": "9000001", "vessel_name": "TEST",
            "length_m": length, "length_kind": "LOA", "status": "FOUND",
            "source_url": "https://www.vesselfinder.com/vessels/details/9000001",
            "source_crawled": "last week"}


def batch(records, ids=None):
    return {"queried_mmsis": ids or ["271000001"],
            "checked_at_utc": "2026-11-28T15:00:00+00:00", "records": records}


class VesselFinderIndexTests(unittest.TestCase):
    def test_direct_web_measurement_has_priority_over_index(self):
        live = {"271000001": dict(record(length=121), status="FOUND")}
        cached = index.merge_batch({}, batch([record()]), {"271000001"})
        row = index.combine(live, cached, {"271000001"})[0]
        self.assertEqual(row["length_m"], 121)
        self.assertEqual(row["retrieval_method"], "DIRECT_WEB")

    def test_index_is_labelled_and_original_live_status_is_preserved(self):
        cached = index.merge_batch({}, batch([record()]), {"271000001"})
        row = index.combine({"271000001": {"status": "LOOKUP_ERROR"}}, cached, {"271000001"})[0]
        self.assertEqual(row["retrieval_method"], "SEARCH_INDEX")
        self.assertEqual(row["live_status"], "LOOKUP_ERROR")
        self.assertEqual(row["source_crawled"], "last week")

    def test_no_index_result_is_not_reported_as_live_not_found(self):
        cached = index.merge_batch({}, batch([]), {"271000001"})
        row = index.combine({}, cached, {"271000001"})[0]
        self.assertEqual(row["status"], "INDEX_NO_RECORD")
        self.assertEqual(row["length_m"], "")
        self.assertEqual(row["live_status"], "PENDING")

    def test_foreign_ids_and_non_vesselfinder_sources_are_rejected(self):
        with self.assertRaises(ValueError):
            index.merge_batch({}, batch([record("271000002")]), {"271000001"})
        bad = record()
        bad["source_url"] = "https://example.com/vessels/details/9000001"
        with self.assertRaises(ValueError):
            index.merge_batch({}, batch([bad]), {"271000001"})

    def test_zero_and_nonfinite_lengths_are_rejected(self):
        for value in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                index.merge_batch({}, batch([record(length=value)]), {"271000001"})

    def test_conflicting_identity_is_retained_without_usable_length(self):
        item = record(length="")
        item["status"] = "INDEX_CONFLICT"
        cached = index.merge_batch({}, batch([item]), {"271000001"})
        row = index.combine({}, cached, {"271000001"})[0]
        self.assertEqual(row["status"], "INDEX_CONFLICT")
        self.assertEqual(row["length_m"], "")

    def test_export_covers_all_mmsis_and_preserves_missing_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "mmsi_gemi_uzunluklari.csv").write_text("mmsi\n271000001\n271000002\n", encoding="utf-8")
            payload = directory / "batch.json"
            payload.write_text(json.dumps(batch([record()], ["271000001", "271000002"])), encoding="utf-8")
            summary, queue = index.run(directory, payload)
            rows = index.read_csv(directory / "mmsi_uzunluk_sonuc.csv")
            self.assertEqual(summary["total_mmsi"], 2)
            self.assertEqual(summary["found"], 1)
            self.assertEqual(summary["unresolved"], 1)
            self.assertEqual(queue, [])
            self.assertEqual({r["mmsi"] for r in rows}, {"271000001", "271000002"})
            self.assertEqual(rows[1]["length_m"], "")
            self.assertIn("name=271000002", rows[1]["search_url"])
            self.assertTrue(summary["all_mmsi_queried"])


if __name__ == "__main__":
    unittest.main()
