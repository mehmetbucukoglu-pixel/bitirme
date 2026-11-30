import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "14_fetch_vessel_lengths.py"
SPEC = importlib.util.spec_from_file_location("vessel_lengths", SCRIPT)
lengths = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lengths)


def raw_row(mmsi="271000001", observations=None, imo="9000001"):
    stats = lengths.new_stats()
    stats["rows"] = 10
    stats["length"].update(observations or {})
    if imo:
        stats["imo"][imo] = 10
    return lengths.build_rows({mmsi: stats}, Path("raw.csv"))[0]


def api_record(mmsi=271000001, imo=9000001, length=120.5, a=100, b=20):
    return {"AIS": {"MMSI": mmsi, "IMO": imo, "NAME": "TEST",
                    "A": a, "B": b, "TIMESTAMP": "2026-11-28 10:00:00 UTC"},
            "MASTERDATA": {"IMO": imo, "LENGTH": length}}


class VesselLengthTests(unittest.TestCase):
    def test_streamed_csv_counts_mmsi_and_ignores_unavailable_dimensions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "raw.csv"
            path.write_text("MMSI,length,to_bow,to_stern,name,imo\n"
                            "271000001,100,80,20,TEST,9000001\n"
                            "271000001.0,0,0,0,TEST,9000001\n"
                            "271000002,,30,10,BOAT,\n"
                            "271000003,,511,10,UNKNOWN,\n"
                            "invalid,90,70,20,BAD,\n", encoding="utf-8")
            stats, metadata = lengths.read_input(path, chunksize=2)
            rows = {r["mmsi"]: r for r in lengths.build_rows(stats, path)}
            self.assertEqual(metadata["input_rows"], 5)
            self.assertEqual(metadata["invalid_mmsi_rows"], 1)
            self.assertEqual(rows["271000001"]["length_m"], 100)
            self.assertEqual(rows["271000001"]["input_row_count"], 2)
            self.assertEqual(rows["271000002"]["length_m"], 40)
            self.assertEqual(rows["271000002"]["length_source"], "raw_A_plus_B")
            self.assertEqual(rows["271000003"]["length_m"], "")

    def test_raw_mode_rejects_weak_consensus(self):
        row = raw_row(observations={100.0: 5, 200.0: 5})
        self.assertEqual(row["length_m"], "")
        self.assertEqual(row["raw_length_candidate_m"], 100)
        self.assertEqual(row["status"], "REVIEW_LENGTH_CONFLICT")

    def test_raw_mode_accepts_dominant_value_with_observation_counts(self):
        row = raw_row(observations={100.0: 9, 200.0: 1})
        self.assertEqual(row["length_m"], 100)
        self.assertEqual(row["raw_length_mode_share"], 0.9)

    def test_multiple_raw_imos_require_identity_review(self):
        stats = lengths.new_stats()
        stats["length"][100.0] = 100
        stats["imo"].update({"9000001": 90, "9000002": 10})
        row = lengths.build_rows({"271000001": stats}, Path("raw.csv"))[0]
        self.assertEqual(row["length_m"], "")
        self.assertEqual(row["status"], "REVIEW_IDENTITY_CONFLICT")

    def test_api_matches_by_mmsi_and_ignores_unrequested_vessel(self):
        rows = [raw_row(), raw_row("271000002", imo="9000002")]
        payload = [api_record(271000002, 9000002, 50),
                   api_record(999999999, 9000009, 999), api_record(length=120)]
        lengths.apply_api_response(rows, payload)
        self.assertEqual([r["length_m"] for r in rows], [120, 50])

    def test_changed_imo_does_not_fill_historical_length(self):
        row = raw_row()
        lengths.apply_api_response([row], [api_record(imo=9000002)])
        self.assertEqual(row["vf_status"], "IDENTITY_CONFLICT")
        self.assertEqual(row["length_m"], "")

    def test_raw_length_is_preserved_during_website_comparison(self):
        row = raw_row(observations={119.0: 10})
        lengths.apply_api_response([row], [api_record(length=120.5)])
        self.assertEqual(row["length_m"], 119)
        self.assertEqual(row["vf_length_loa_m"], 120.5)
        self.assertEqual(row["vf_length_difference_m"], 1.5)

    def test_master_identity_is_checked(self):
        record = api_record()
        record["MASTERDATA"]["IMO"] = 9000002
        row = raw_row()
        lengths.apply_api_response([row], [record])
        self.assertEqual(row["vf_status"], "MASTER_IMO_MISMATCH")
        self.assertEqual(row["length_m"], "")

    def test_api_dimension_fallback_and_saturation(self):
        for a, b, expected in ((30, 10, 40), (0, 10, ""), (511, 10, "")):
            with self.subTest(a=a):
                row = raw_row()
                lengths.apply_api_response([row], [api_record(length=0, a=a, b=b)])
                self.assertEqual(row["length_m"], expected)

    def test_missing_and_duplicate_results_are_not_arbitrarily_selected(self):
        row = raw_row()
        lengths.apply_api_response([row], [])
        self.assertEqual(row["vf_status"], "NOT_RETURNED")
        lengths.apply_api_response([row], [api_record(), api_record(length=999)])
        self.assertEqual(row["vf_status"], "AMBIGUOUS_RESPONSE")
        self.assertEqual(row["length_m"], "")

    def test_unavailable_or_nonfinite_lengths_are_not_zero_filled(self):
        for value in (None, "", 0, -1, "NaN", "Infinity", True):
            self.assertIsNone(lengths.positive_number(value))

    def test_api_error_payload_is_not_treated_as_no_vessels(self):
        with self.assertRaisesRegex(ValueError, "API hatasi"):
            lengths.apply_api_response([raw_row()], {"error": "Insufficient credits"})

    def test_manual_website_check_keeps_provenance_and_exact_mmsi(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "checked.csv"
            path.write_text("mmsi,imo,vessel_name,length_loa_m,source_url,checked_at_utc\n"
                            "271000001,9000001,TEST,120.5,https://www.vesselfinder.com/vessels/details/9000001,2026-11-28T10:00:00Z\n", encoding="utf-8")
            rows = [raw_row()]
            lengths.apply_verified_csv(rows, path)
            self.assertEqual(rows[0]["length_m"], 120.5)
            self.assertEqual(rows[0]["length_source"], "vesselfinder_manual_LOA")
            self.assertEqual(rows[0]["vf_status"], "FOUND_MANUAL")
            self.assertEqual(rows[0]["vessel_name"], "TEST")

    def test_manual_check_rejects_duplicate_mmsis_before_mutating(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "checked.csv"
            line = "271000001,9000001,TEST,120.5,https://www.vesselfinder.com/vessels/details/9000001,2026-11-28T10:00:00Z\n"
            path.write_text("mmsi,imo,vessel_name,length_loa_m,source_url,checked_at_utc\n" + line + line, encoding="utf-8")
            rows = [raw_row()]
            with self.assertRaises(ValueError):
                lengths.apply_verified_csv(rows, path)
            self.assertEqual(rows[0]["length_m"], "")

    def test_output_keeps_all_mmsis_and_reports_missing_separately(self):
        rows = [raw_row(observations={100.0: 10}), raw_row("271000002")]
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            summary = lengths.save_outputs(rows, {"input_rows": 20}, directory)
            table = lengths.pd.read_csv(directory / "mmsi_gemi_uzunluklari.csv", dtype={"mmsi": str})
            missing = lengths.pd.read_csv(directory / "uzunlugu_eksik_gemiler.csv", dtype={"mmsi": str})
            self.assertEqual(summary["matched_lengths"], 1)
            self.assertEqual(summary["unique_mmsi"], 2)
            self.assertEqual(list(table.mmsi), ["271000001", "271000002"])
            self.assertEqual(list(missing.mmsi), ["271000002"])
            self.assertEqual(table.loc[0, "length_m"], 100)


if __name__ == "__main__":
    unittest.main()
