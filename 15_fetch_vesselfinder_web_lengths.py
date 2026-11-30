"""Listedeki her MMSI'yi VesselFinder'in acik arama sayfasinda sorgular.

python 15_fetch_vesselfinder_web_lengths.py
Sonuclar her gemiden sonra kaydedilir; tekrar calistirma kaldigi yerden surer.
Kimlik, detay sayfasindaki MMSI ile teyit edilir. LOA yoksa AIS Length / Beam
uzunlugu ayri etiketle alinir. Erisim engelinde durur; CAPTCHA/engel asmaz.
"""

import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import csv
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen


BASE = "https://www.vesselfinder.com"
FIELDS = ["mmsi", "vessel_name", "imo", "length_m", "length_kind", "beam_m",
          "status", "source_url", "search_url", "checked_at_utc", "notes"]
FINISHED = {"FOUND", "NOT_FOUND", "LENGTH_UNAVAILABLE", "IDENTITY_MISMATCH", "AMBIGUOUS_SEARCH"}


def clean(value):
    return " ".join(value.replace("\xa0", " ").split())


class VesselPage(HTMLParser):
    """Yalnizca gorunen tablo hucreleri, baslik ve sonuc linkleri okunur."""
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.rows, self.links, self.text = [], [], []
        self.title, self.name = "", ""
        self._skip = 0
        self._row = None
        self._cell = None
        self._heading = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if self._skip:
            return
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "a" and self._row is not None:
            href = attrs.get("href", "")
            path = urlsplit(urljoin(BASE, href))
            if path.hostname == "www.vesselfinder.com" and re.fullmatch(r"/vessels/(?:details|ais)/\d+", path.path):
                self.links.append(urljoin(BASE, href))
        elif tag in ("h1", "title"):
            self._heading = (tag, [])

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append(clean(" ".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
        elif self._heading and tag == self._heading[0]:
            value = clean(" ".join(self._heading[1]))
            if tag == "title":
                self.title = value
            else:
                self.name = value
            self._heading = None

    def handle_data(self, data):
        if self._skip:
            return
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)
        if self._heading:
            self._heading[1].append(data)

    def identity(self):
        for row in self.rows:
            if len(row) < 2:
                continue
            key, value = row[0].lower(), row[1]
            if key in ("mmsi", "imo / mmsi", "imo/mmsi"):
                mmsis = re.findall(r"(?<!\d)\d{9}(?!\d)", value)
                imos = re.findall(r"(?<!\d)\d{7}(?!\d)", value)
                if len(mmsis) == 1:
                    return mmsis[0], imos[0] if len(imos) == 1 else ""
        return "", ""

    def dimensions(self):
        table = {row[0].lower(): row[1] for row in self.rows if len(row) == 2}
        loa = number(table.get("length overall (m)", table.get("length overall", "")))
        beam = number(table.get("beam (m)", ""))
        ais = re.fullmatch(r"\s*([\d.]+)\s*/\s*([\d.]+)\s*m?\s*", table.get("length / beam", ""))
        ais_length = number(ais[1]) if ais else None
        ais_beam = number(ais[2]) if ais else None
        if loa is not None:
            return loa, "LOA", beam if beam is not None else ""
        if ais_length is not None:
            return ais_length, "AIS_LENGTH_BEAM", ais_beam if ais_beam is not None else ""
        return None, "", ""


def number(text):
    try:
        value = float(clean(text))
    except (ValueError, TypeError, AttributeError):
        return None
    return value if math.isfinite(value) and value > 0 else None


class AccessBlocked(RuntimeError):
    pass


class BatchStopped(RuntimeError):
    pass


class WebClient:
    def __init__(self, delay=0.5, html_dir=None, backend="auto", timeout=20):
        self.delay, self.html_dir = delay, html_dir
        self.last_request = 0.0
        self.requests = 0
        self.rate_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.timeout = timeout
        self.curl = shutil.which("curl.exe") or shutil.which("curl")
        self.backend = "curl" if backend == "auto" and self.curl else backend
        if self.backend == "curl" and not self.curl:
            raise ValueError("curl bulunamadi; --http-backend urllib kullanilabilir.")

    def download(self, url):
        user_agent = "MarmaraAISResearch/1.0 (vessel dimensions lookup)"
        if self.backend == "curl":
            command = [self.curl, "--silent", "--show-error", "--location",
                       "--proto", "=https", "--proto-redir", "=https",
                       "--connect-timeout", str(min(5, self.timeout)),
                       "--max-time", str(self.timeout), "--user-agent", user_agent,
                       "--header", "Accept: text/html", "--header", "Accept-Language: en",
                       "--write-out", "\n__MARMARA_VF_META__%{http_code} %{url_effective}", url]
            try:
                response = subprocess.run(command, capture_output=True, timeout=self.timeout + 3, check=False)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Web baglantisi {self.timeout} saniyede tamamlanamadi.") from None
            if response.returncode:
                reason = clean(response.stderr.decode("utf-8", errors="replace"))[:250]
                raise RuntimeError(f"Web ag hatasi (curl {response.returncode}): {reason}")
            body, marker, metadata = response.stdout.rpartition(b"\n__MARMARA_VF_META__")
            if not marker:
                raise RuntimeError("HTTP durum bilgisi alinamadi.")
            status_text, actual_url = metadata.decode("utf-8", errors="replace").split(" ", 1)
            status = int(status_text)
            if status in (401, 403, 429):
                self.stop_event.set()
                raise AccessBlocked(f"HTTP {status}; toplu islem durdu.")
            if status >= 400:
                raise RuntimeError(f"HTTP {status}")
            return body.decode("utf-8", errors="replace"), actual_url
        request = Request(url, headers={"User-Agent": user_agent,
                                        "Accept": "text/html", "Accept-Language": "en"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return (response.read().decode(response.headers.get_content_charset() or "utf-8", errors="replace"),
                        response.geturl())
        except HTTPError as error:
            if error.code in (401, 403, 429):
                self.stop_event.set()
                retry_after = error.headers.get("Retry-After", "")
                raise AccessBlocked(f"HTTP {error.code}; Retry-After={retry_after or 'yok'}. Toplu islem durdu.") from None
            raise RuntimeError(f"HTTP {error.code}") from None
        except (URLError, TimeoutError, OSError) as error:
            reason = getattr(error, "reason", error)
            raise RuntimeError(f"Ag hatasi: {reason}") from None

    def get(self, url, label):
        with self.rate_lock:
            if self.stop_event.is_set():
                raise BatchStopped("Toplu tarama durduruldu.")
            remaining = self.delay - (time.monotonic() - self.last_request)
            if remaining > 0 and self.stop_event.wait(remaining):
                raise BatchStopped("Toplu tarama durduruldu.")
            self.last_request = time.monotonic()
            self.requests += 1
        html, actual_url = self.download(url)
        if urlsplit(actual_url).hostname != "www.vesselfinder.com":
            self.stop_event.set()
            raise AccessBlocked("Beklenmeyen baska siteye yonlendirme.")
        if "/login" in urlsplit(actual_url).path:
            self.stop_event.set()
            raise AccessBlocked("Site oturum acmayi istiyor.")
        page = VesselPage(html)
        if any(term in page.title.lower() for term in ("just a moment", "access denied", "verify you are human", "captcha")):
            self.stop_event.set()
            raise AccessBlocked("Site insan dogrulamasi/erisim kontrolu gosterdi.")
        if self.html_dir:
            self.html_dir.mkdir(parents=True, exist_ok=True)
            (self.html_dir / f"{label}.html").write_text(html, encoding="utf-8")
        return page, actual_url


def lookup(mmsi, client):
    result = dict.fromkeys(FIELDS, "")
    # Formun 'In Service' filtresi kapali: eski/veri doneminde aktif gemiler de aransin.
    search_url = BASE + "/vessels?" + urlencode({"name": mmsi, "ins": "0"})
    result.update(mmsi=mmsi, status="PENDING", search_url=search_url,
                  checked_at_utc=datetime.now(timezone.utc).isoformat())
    try:
        search, _ = client.get(search_url, f"{mmsi}_search")
        candidates = list(dict.fromkeys(search.links))
        if not candidates:
            text = clean(" ".join(search.text)).lower()
            if re.search(r"\b0 ships?\b|no vessels found|\bno results\b|no ships found", text):
                result["status"] = "NOT_FOUND"
                return result
            raise RuntimeError("Arama sayfasinda sonuc linki veya acik 'sonuc yok' mesaji bulunamadi.")
        if len(candidates) > 5:
            result.update(status="AMBIGUOUS_SEARCH", notes=f"{len(candidates)} sonuc; otomatik secilmedi.")
            return result
        matches = []
        for candidate in candidates:
            page, actual_url = client.get(candidate, f"{mmsi}_detail_{len(matches)}")
            identity, imo = page.identity()
            if identity != mmsi:
                continue
            length, kind, beam = page.dimensions()
            matches.append(dict(vessel_name=page.name, imo=imo,
                                length_m=length if length is not None else "",
                                length_kind=kind, beam_m=beam, source_url=actual_url))
        if len(matches) == 1:
            result.update(matches[0])
            result["status"] = "FOUND" if result["length_m"] != "" else "LENGTH_UNAVAILABLE"
        else:
            result.update(status="IDENTITY_MISMATCH" if not matches else "AMBIGUOUS_SEARCH",
                          notes=f"Detay sayfasindaki MMSI ile tam eslesme sayisi: {len(matches)}")
    except BatchStopped as error:
        result.update(status="PENDING", notes=str(error))
    except AccessBlocked as error:
        result.update(status="ACCESS_BLOCKED", notes=str(error))
    except RuntimeError as error:
        result.update(status="LOOKUP_ERROR", notes=str(error))
    return result


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def save_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def checkpoint(rows, output, requests, stop_reason=""):
    save_csv(output, rows, FIELDS)
    found = [row for row in rows if row["status"] == "FOUND"]
    save_csv(output.parent / "vesselfinder_mmsi_uzunluklari.csv", found,
             ["mmsi", "vessel_name", "imo", "length_m", "length_kind", "beam_m", "source_url", "checked_at_utc"])
    summary = {"total_mmsi": len(rows), "processed": sum(r["status"] != "PENDING" for r in rows),
               "found": len(found), "pending": sum(r["status"] == "PENDING" for r in rows),
               "status_counts": dict(Counter(r["status"] for r in rows)),
               "length_kind_counts": dict(Counter(r["length_kind"] for r in found)),
               "http_requests_this_run": requests, "stop_reason": stop_reason,
               "updated_at_utc": datetime.now(timezone.utc).isoformat(), "length_unit": "metre",
               "identity_scope": "Current MMSI records; historical identity in the 2024 AIS data is not verified."}
    path = output.parent / "vesselfinder_web_ozeti.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, default=Path("vessel_lengths/mmsi_gemi_uzunluklari.csv"))
    parser.add_argument("--output", type=Path, default=Path("vessel_lengths/vesselfinder_web_lengths.csv"))
    parser.add_argument("--delay", type=float, default=0.5, help="Tum is parcaciklari icin ortak istek araligi (saniye).")
    parser.add_argument("--workers", type=int, default=4, help="Eszamanli gemi sorgusu (1-4).")
    parser.add_argument("--http-backend", choices=("auto", "curl", "urllib"), default="auto")
    parser.add_argument("--timeout", type=int, default=20, help="Her web istegi icin sure siniri (saniye).")
    parser.add_argument("--limit", type=int, help="Bu calistirmada sorgulanacak yeni MMSI sayisi.")
    parser.add_argument("--mmsi", nargs="+", help="Deneme icin yalnizca belirtilen listedeki MMSI'leri sorgula.")
    parser.add_argument("--save-html", type=Path, help="Dogrulama icin acik HTML sayfalarini bu klasore kaydet.")
    args = parser.parse_args(argv)
    if (not math.isfinite(args.delay) or args.delay < 0.5 or not 1 <= args.workers <= 4
            or not 1 <= args.timeout <= 60 or (args.limit is not None and args.limit < 1)):
        parser.error("Gecikme en az 0.5 saniye, isci sayisi 1-4, limit pozitif olmali.")
    output_paths = [args.output, args.output.parent / "vesselfinder_mmsi_uzunluklari.csv",
                    args.output.parent / "vesselfinder_web_ozeti.json"]
    if args.input.resolve() in {path.resolve() for path in output_paths}:
        parser.error("Girdi uzerine yazilamaz.")
    source_rows = read_csv(args.input)
    if not source_rows or "mmsi" not in source_rows[0]:
        parser.error("Girdide mmsi kolonu veya kayit yok.")
    mmsis = sorted({row["mmsi"].strip() for row in source_rows})
    if any(not re.fullmatch(r"[0-9]{9}", mmsi) for mmsi in mmsis):
        parser.error("Girdide 9 haneli olmayan MMSI var.")
    if args.mmsi and not set(args.mmsi).issubset(mmsis):
        parser.error("Deneme MMSI'leri girdi listesinde bulunmali.")
    previous = {r["mmsi"]: r for r in read_csv(args.output)} if args.output.exists() else {}
    rows = []
    for mmsi in mmsis:
        row = dict.fromkeys(FIELDS, "")
        row.update(mmsi=mmsi, status="PENDING")
        row.update(previous.get(mmsi, {}))
        rows.append(row)
    client = WebClient(args.delay, args.save_html, args.http_backend, args.timeout)
    eligible = [r for r in rows if r["status"] not in FINISHED
                and (not args.mmsi or r["mmsi"] in args.mmsi)]
    eligible = eligible[:args.limit] if args.limit else eligible
    checkpoint(rows, args.output, client.requests)
    print(f"Toplam {len(rows)} MMSI; bu calistirmada {len(eligible)} web aramasi.", flush=True)
    stop_reason, consecutive_errors, index = "", 0, 0
    queue = iter(eligible)
    pool = ThreadPoolExecutor(max_workers=args.workers)
    pending = {}

    def enqueue_one():
        row = next(queue, None)
        if row is not None:
            pending[pool.submit(lookup, row["mmsi"], client)] = row

    for _ in range(args.workers):
        enqueue_one()
    try:
        while pending:
            completed, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                row = pending.pop(future)
                row.update(future.result())
                if row["status"] != "PENDING":
                    index += 1
                consecutive_errors = consecutive_errors + 1 if row["status"] == "LOOKUP_ERROR" else 0
                if row["status"] == "ACCESS_BLOCKED" or consecutive_errors >= 3:
                    stop_reason = row["notes"] or "Ardisik 3 okuma hatasi; siteye yeni istek gonderilmiyor."
                    client.stop_event.set()
                summary = checkpoint(rows, args.output, client.requests, stop_reason)
                if index <= 5 or index % 10 == 0 or stop_reason:
                    print(f"[{index}/{len(eligible)}] {row['mmsi']} {row['status']} "
                          f"boy={row['length_m'] or '-'} {row['length_kind']} | "
                          f"toplam bulunan={summary['found']}, bekleyen={summary['pending']}", flush=True)
                if not client.stop_event.is_set():
                    enqueue_one()
    except KeyboardInterrupt:
        stop_reason = "Calistirma kesildi; sonuclar kaydedildi."
        client.stop_event.set()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    if not stop_reason and any(row["status"] == "LOOKUP_ERROR" for row in eligible):
        stop_reason = "Ag/okuma hatasi olan sorgular tamamlanamadi; bu satirlar tekrar denenebilir."
    summary = checkpoint(rows, args.output, client.requests, stop_reason)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 2 if stop_reason else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        print(f"HATA: {error}", file=sys.stderr)
        raise SystemExit(1)
