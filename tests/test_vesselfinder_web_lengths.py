import csv
import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "15_fetch_vesselfinder_web_lengths.py"
SPEC = importlib.util.spec_from_file_location("vesselfinder_web", SCRIPT)
web = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(web)


def detail(mmsi="271000001", loa="119.80", ais="120 / 20 m"):
    return web.VesselPage(f"""<html><title>TEST - VesselFinder</title><h1>TEST &amp; BOAT</h1>
    <script>var wrongLength=9999;</script><table>
    <tr><td>IMO / MMSI</td><td>9000001 / {mmsi}</td></tr>
    <tr><td>Length / Beam</td><td>{ais}</td></tr>
    <tr><td>Length Overall (m)</td><td>{loa}</td></tr>
    <tr><td>Beam (m)</td><td>19.50</td></tr></table></html>""")


class FakeClient:
    def __init__(self, pages):
        self.pages = iter(pages)
        self.urls = []

    def get(self, url, label):
        self.urls.append(url)
        value = next(self.pages)
        if isinstance(value, Exception):
            raise value
        return value, url


def search():
    return web.VesselPage('<table><tr><td><a href="/vessels/details/9000001">TEST</a></td></tr></table>')


class VesselFinderWebTests(unittest.TestCase):
    def test_loa_preferred_over_rounded_ais_size_and_scripts_ignored(self):
        page = detail()
        self.assertEqual(page.identity(), ("271000001", "9000001"))
        self.assertEqual(page.dimensions(), (119.8, "LOA", 19.5))
        self.assertEqual(page.name, "TEST & BOAT")
        self.assertNotIn("9999", " ".join(page.text))

    def test_ais_fallback_for_small_vessel_without_imo(self):
        page = web.VesselPage('<h1>TENDER</h1><table><tr><td>MMSI</td><td>271046484</td></tr>'
                              '<tr><td>Length / Beam</td><td>21 / 6 m</td></tr></table>')
        self.assertEqual(page.identity(), ("271046484", ""))
        self.assertEqual(page.dimensions(), (21, "AIS_LENGTH_BEAM", 6))

    def test_missing_length_does_not_become_zero(self):
        self.assertEqual(detail(loa="-", ais="0 / 6 m").dimensions(), (None, "", ""))

    def test_only_result_table_links_are_collected(self):
        page = web.VesselPage('<a href="/vessels/details/9999999">ad</a>'
                              '<table><tr><td><a href="https://other.example/vessels/details/1234567">x</a>'
                              '<a href="/vessels/details/9000001">TEST</a></td></tr></table>')
        self.assertEqual(page.links, [web.BASE + "/vessels/details/9000001"])

    def test_query_uses_mmsi_and_includes_inactive_vessels(self):
        client = FakeClient([search(), detail()])
        result = web.lookup("271000001", client)
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual(result["length_m"], 119.8)
        self.assertIn("name=271000001", client.urls[0])
        self.assertIn("ins=0", client.urls[0])
        self.assertEqual(result["source_url"], web.BASE + "/vessels/details/9000001")

    def test_wrong_mmsi_never_gets_length(self):
        result = web.lookup("271000001", FakeClient([search(), detail(mmsi="271000002")]))
        self.assertEqual(result["status"], "IDENTITY_MISMATCH")
        self.assertEqual(result["length_m"], "")

    def test_no_results_is_distinguished_from_unreadable_page(self):
        empty = web.VesselPage('<h1>No results</h1><p>Refine your criteria and search again</p>')
        self.assertEqual(web.lookup("271000001", FakeClient([empty]))["status"], "NOT_FOUND")
        broken = web.VesselPage('<h1>Server error</h1>')
        self.assertEqual(web.lookup("271000001", FakeClient([broken]))["status"], "LOOKUP_ERROR")

    def test_access_block_is_recorded_without_trying_to_bypass(self):
        client = FakeClient([web.AccessBlocked("HTTP 403")])
        result = web.lookup("271000001", client)
        self.assertEqual(result["status"], "ACCESS_BLOCKED")
        self.assertEqual(len(client.urls), 1)

    def test_resume_does_not_fetch_completed_mmsi_and_keeps_pending_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source, output = folder / "input.csv", folder / "web.csv"
            source.write_text("mmsi\n271000001\n271000002\n", encoding="utf-8")
            cached = dict.fromkeys(web.FIELDS, "")
            cached.update(mmsi="271000001", status="FOUND", length_m=119.8)
            web.save_csv(output, [cached], web.FIELDS)
            with patch.object(web.WebClient, "get", return_value=(web.VesselPage("No results"), "")) as get:
                self.assertEqual(web.main(["--input", str(source), "--output", str(output)]), 0)
                self.assertEqual(get.call_count, 1)
                self.assertIn("271000002", get.call_args[0][0])
            rows = web.read_csv(output)
            self.assertEqual(len(rows), 2)
            self.assertEqual([r["status"] for r in rows], ["FOUND", "NOT_FOUND"])

    def test_live_access_block_stops_before_next_mmsi(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source, output = folder / "input.csv", folder / "web.csv"
            source.write_text("mmsi\n271000001\n271000002\n", encoding="utf-8")
            with patch.object(web.WebClient, "get", side_effect=web.AccessBlocked("HTTP 429")) as get:
                self.assertEqual(web.main(["--input", str(source), "--output", str(output), "--workers", "1"]), 2)
                self.assertEqual(get.call_count, 1)
            self.assertEqual([r["status"] for r in web.read_csv(output)], ["ACCESS_BLOCKED", "PENDING"])

    def test_parallel_results_are_saved_against_the_requested_mmsi(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source, output = folder / "input.csv", folder / "web.csv"
            ids = [f"27100000{i}" for i in range(1, 7)]
            source.write_text("mmsi\n" + "\n".join(ids), encoding="utf-8")
            with patch.object(web.WebClient, "get", return_value=(web.VesselPage("No results"), "")) as get:
                self.assertEqual(web.main(["--input", str(source), "--output", str(output), "--workers", "4"]), 0)
                self.assertEqual(get.call_count, 6)
            self.assertEqual([r["mmsi"] for r in web.read_csv(output)], ids)
            self.assertEqual({r["status"] for r in web.read_csv(output)}, {"NOT_FOUND"})

    def test_curl_access_denial_stops_all_workers(self):
        reply = SimpleNamespace(returncode=0, stdout=b'blocked\n__MARMARA_VF_META__403 https://www.vesselfinder.com/vessels', stderr=b'')
        with patch.object(web.shutil, "which", return_value="curl"), patch.object(web.subprocess, "run", return_value=reply):
            client = web.WebClient(backend="curl")
            with self.assertRaises(web.AccessBlocked):
                client.get(web.BASE + "/vessels", "test")
            self.assertTrue(client.stop_event.is_set())

    def test_curl_timeout_is_lookup_error_instead_of_not_found(self):
        reply = SimpleNamespace(returncode=28, stdout=b'', stderr=b'Connection timed out')
        with patch.object(web.shutil, "which", return_value="curl"), patch.object(web.subprocess, "run", return_value=reply):
            result = web.lookup("271000001", web.WebClient(backend="curl"))
            self.assertEqual(result["status"], "LOOKUP_ERROR")
            self.assertIn("curl 28", result["notes"])

    def test_network_failure_returns_nonzero_even_for_one_vessel_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            source, output = folder / "input.csv", folder / "web.csv"
            source.write_text("mmsi\n271000001\n", encoding="utf-8")
            with patch.object(web.WebClient, "get", side_effect=RuntimeError("Connection timed out")):
                self.assertEqual(web.main(["--input", str(source), "--output", str(output), "--limit", "1"]), 2)
            self.assertEqual(web.read_csv(output)[0]["status"], "LOOKUP_ERROR")


if __name__ == "__main__":
    unittest.main()
