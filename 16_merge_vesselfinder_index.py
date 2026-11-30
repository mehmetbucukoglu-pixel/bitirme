"""VesselFinder indeks kopyalarindan alinan kaynakli olculeri web tablosuyla birlestirir.

Canli siteye baglanmaz. Codex web aramasindan cikartilan olculeri JSON
partileriyle alir; her gemi kesin MMSI, kaynak URL'si ve erisim yontemiyle saklanir.
Indekste sonuc bulunamamasi canli sitede gemi bulunmamasi anlamina gelmez.
"""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re


FIELDS = ["mmsi", "search_url", "vessel_name", "imo", "length_m", "length_kind", "beam_m",
          "status", "retrieval_method", "source_url", "source_crawled",
          "checked_at_utc", "live_status", "index_status", "notes"]
ROOT = Path(__file__).resolve().parent


def read_csv(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def positive(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return False
    return math.isfinite(number) and number > 0 and not isinstance(value, bool)


def merge_batch(state, batch, allowed):
    queried = batch["queried_mmsis"]
    if len(queried) != len(set(queried)) or not set(queried).issubset(allowed):
        raise ValueError("Partide yinelenen veya proje listesi disinda MMSI var.")
    checked_at = batch["checked_at_utc"]
    if datetime.fromisoformat(checked_at.replace("Z", "+00:00")).utcoffset() is None:
        raise ValueError("Kontrol zamaninda saat dilimi eksik.")
    records = {}
    for item in batch.get("records", []):
        mmsi = item["mmsi"]
        url = item.get("source_url", "")
        if mmsi not in queried or mmsi in records:
            raise ValueError("Olcu istenen MMSI ile kesin eslesmiyor veya yinelenmis.")
        if not re.fullmatch(r"https://www\.vesselfinder\.com/(?:[a-z]{2}/)?vessels/(?:details|ais)/[0-9]+", url):
            raise ValueError("Kaynak bir VesselFinder gemi sayfasi degil.")
        if item.get("status", "FOUND") == "FOUND":
            if not positive(item.get("length_m")) or item.get("length_kind") not in ("LOA", "AIS_LENGTH_BEAM"):
                raise ValueError("Gecerli metre uzunlugu ve uzunluk turu gerekli.")
        records[mmsi] = item
    for mmsi in queried:
        row = dict.fromkeys(FIELDS, "")
        row.update(mmsi=mmsi, status="INDEX_NO_RECORD", index_status="SEARCHED_NO_RECORD",
                   retrieval_method="SEARCH_INDEX", checked_at_utc=checked_at,
                   notes="Arama indeksinde kaynakli boy bulunamadi; canli sitede yoklugu teyit edilmedi.")
        item = records.get(mmsi)
        if item:
            for key in ("vessel_name", "imo", "length_m", "length_kind", "beam_m", "source_url", "source_crawled", "notes"):
                row[key] = item.get(key, "")
            row["status"] = item.get("status", "FOUND")
            row["index_status"] = "FOUND" if row["status"] == "FOUND" else row["status"]
            row["notes"] = row["notes"] or "VesselFinder indeks kopyasi; canli web sorgusu degildir."
        state[mmsi] = row
    return state


def combine(live, index, allowed):
    rows = []
    for mmsi in sorted(allowed):
        direct = live.get(mmsi, {})
        cached = index.get(mmsi, {})
        row = dict.fromkeys(FIELDS, "")
        row.update(mmsi=mmsi, status="PENDING", live_status=direct.get("status", "PENDING"),
                   index_status=cached.get("index_status", "PENDING"))
        if direct.get("status") == "FOUND":
            row.update({key: direct.get(key, "") for key in FIELDS if key in direct})
            row.update(retrieval_method="DIRECT_WEB", live_status="FOUND",
                       index_status=cached.get("index_status", "NOT_NEEDED"))
        elif cached:
            row.update(cached)
            row["live_status"] = direct.get("status", "PENDING")
        elif direct.get("status", "PENDING") not in ("PENDING", "LOOKUP_ERROR", "ACCESS_BLOCKED"):
            row.update({key: direct.get(key, "") for key in FIELDS if key in direct})
            row.update(retrieval_method="DIRECT_WEB", live_status=direct["status"], index_status="PENDING")
        row["search_url"] = direct.get("search_url") or f"https://www.vesselfinder.com/vessels?name={mmsi}&ins=0"
        rows.append(row)
    return rows


def run(directory, batch_path=None):
    allowed = {row["mmsi"] for row in read_csv(directory / "mmsi_gemi_uzunluklari.csv")}
    if not allowed:
        raise ValueError("Proje MMSI listesi bulunamadi.")
    live = {row["mmsi"]: row for row in read_csv(directory / "vesselfinder_web_lengths.csv")}
    index = {row["mmsi"]: row for row in read_csv(directory / "vesselfinder_index_lengths.csv")}
    if batch_path:
        batch = json.loads(batch_path.read_text(encoding="utf-8"))
        merge_batch(index, batch, allowed)
    write_csv(directory / "vesselfinder_index_lengths.csv", [index[key] for key in sorted(index)])
    rows = combine(live, index, allowed)
    write_csv(directory / "mmsi_uzunluk_sonuc.csv", rows)
    found = [row for row in rows if row["status"] == "FOUND"]
    write_csv(directory / "eslesen_gemi_uzunluklari.csv", found)
    write_csv(directory / "cozulemeyen_mmsi.csv", [row for row in rows if row["status"] != "FOUND"])
    queue = [mmsi for mmsi in sorted(allowed) if live.get(mmsi, {}).get("status") != "FOUND" and mmsi not in index]
    summary = {"total_mmsi": len(allowed), "found": len(found),
               "direct_web_found": sum(r["retrieval_method"] == "DIRECT_WEB" for r in found),
               "index_found": sum(r["retrieval_method"] == "SEARCH_INDEX" for r in found),
               "index_checked": len(index), "remaining_index_queries": len(queue),
               "all_mmsi_queried": len(queue) == 0,
               "unresolved": len(allowed) - len(found),
               "length_kind_counts": dict(Counter(r["length_kind"] for r in found)),
               "status_counts": dict(Counter(r["status"] for r in rows)),
               "updated_at_utc": datetime.now(timezone.utc).isoformat(),
               "note": "Indeks kopyalari canli sorgu degildir; 2024 tarihsel gemi kimligi ayrica teyit edilmemistir."}
    path = directory / "birlesik_uzunluk_ozeti.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return summary, queue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "vessel_lengths")
    parser.add_argument("--batch", type=Path)
    parser.add_argument("--queue", action="store_true")
    args = parser.parse_args()
    summary, queue = run(args.directory, args.batch)
    print(json.dumps(queue if args.queue else summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
