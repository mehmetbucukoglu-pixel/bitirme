"""MMSI -> gemi uzunlugu tablosu; ham AIS + istege bagli VesselFinder API.

python 14_fetch_vessel_lengths.py --input marmara_1week.csv
python 14_fetch_vessel_lengths.py --input marmara_1week.csv --fetch

Gereksinim: pandas. Web sayfalarini kazimaz. --fetch ucretli resmi API'yi
VESSELFINDER_API_KEY ortam degiskeniyle cagirir. Ham veri degistirilmez.
Kaynaklar: https://api.vesselfinder.com/docs/vessels.html
https://api.vesselfinder.com/docs/response-master.html
https://api.vesselfinder.com/docs/response-ais.html
"""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd


API_URL = "https://api.vesselfinder.com/vessels"
FIELDS = [
    "mmsi", "vessel_name", "imo", "length_m", "length_source", "status",
    "raw_length_candidate_m", "raw_length_mode_share", "raw_length_observations",
    "raw_length_values_m", "raw_dimensions_values_m", "raw_imo_values",
    "input_row_count", "input_file", "vf_name", "vf_imo", "vf_length_loa_m",
    "vf_length_ais_m", "vf_status", "vf_checked_at_utc", "vf_ais_timestamp_utc",
    "vf_source_url", "vf_length_difference_m", "notes",
]


def positive_number(value):
    """0, NaN, inf, negatif veya eksik olculer uzunluk olarak kullanilmaz."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def normalize_mmsi(value):
    value = re.sub(r"\.0+$", "", str(value).strip())
    return value if re.fullmatch(r"\d{9}", value) and value != "000000000" else None


def new_stats():
    return {"rows": 0, "length": Counter(), "dimensions": Counter(),
            "name": Counter(), "imo": Counter()}


def update_counts(stats, mmsis, values, key):
    selected = values.notna()
    for (mmsi, value), count in values[selected].groupby(
        [mmsis[selected], values[selected]], sort=False
    ).size().items():
        stats[mmsi][key][value] += int(count)


def read_input(path, chunksize=250000):
    """Yalnizca gerekli kolonlari parcalar halinde okur; satir silmez/yazmaz."""
    columns = pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns
    aliases = {str(c).strip().lower(): c for c in columns}
    if "mmsi" not in aliases:
        raise ValueError("Girdide mmsi kolonu yok.")
    selected = [aliases[c] for c in (
        "mmsi", "name", "imo", "length", "to_bow", "to_stern"
    ) if c in aliases]
    stats = defaultdict(new_stats)
    metadata = {"input_file": str(path.resolve()), "input_rows": 0,
                "invalid_mmsi_rows": 0, "columns_used": selected}
    for index, chunk in enumerate(pd.read_csv(
        path, usecols=selected, dtype="string", chunksize=chunksize,
        encoding="utf-8-sig"
    ), 1):
        chunk.columns = [c.strip().lower() for c in chunk.columns]
        metadata["input_rows"] += len(chunk)
        mmsis = chunk["mmsi"].str.strip().str.replace(r"\.0+$", "", regex=True)
        valid = mmsis.str.fullmatch(r"\d{9}", na=False) & mmsis.ne("000000000")
        metadata["invalid_mmsi_rows"] += int((~valid).sum())
        chunk, mmsis = chunk.loc[valid], mmsis.loc[valid]
        for mmsi, count in mmsis.value_counts().items():
            stats[mmsi]["rows"] += int(count)
        if "length" in chunk:
            lengths = pd.to_numeric(chunk["length"], errors="coerce")
            lengths = lengths.where(lengths.gt(0) & lengths.lt(float("inf")))
            update_counts(stats, mmsis, lengths, "length")
        if {"to_bow", "to_stern"}.issubset(chunk.columns):
            bow = pd.to_numeric(chunk["to_bow"], errors="coerce")
            stern = pd.to_numeric(chunk["to_stern"], errors="coerce")
            # 0 bilinmeyen, 511 doygun (511 m veya daha fazla) AIS boyutudur.
            valid_dims = bow.gt(0) & stern.gt(0) & bow.lt(511) & stern.lt(511)
            dimensions = (bow + stern).where(valid_dims)
            update_counts(stats, mmsis, dimensions, "dimensions")
        for column in ("name", "imo"):
            if column not in chunk:
                continue
            values = chunk[column].str.strip()
            if column == "imo":
                values = values.str.replace(r"\.0+$", "", regex=True)
                values = values.where(values.str.fullmatch(r"\d{7}", na=False)
                                      & values.ne("0000000"))
            else:
                values = values.where(values.ne(""))
            update_counts(stats, mmsis, values, column)
        if index == 1 or index % 5 == 0:
            print(f"Okunan: {metadata['input_rows']:,} satir; {len(stats):,} MMSI", flush=True)
    return stats, metadata


def counter_json(counter):
    return json.dumps(dict(sorted(counter.items())), ensure_ascii=False, separators=(",", ":"))


def build_rows(stats, input_file, min_share=0.9):
    rows = []
    for mmsi, item in sorted(stats.items()):
        row = dict.fromkeys(FIELDS, "")
        row.update(mmsi=mmsi, input_file=str(input_file.resolve()),
                   input_row_count=item["rows"], status="MISSING_LENGTH",
                   vf_status="NOT_REQUESTED", raw_imo_values=counter_json(item["imo"]),
                   raw_length_values_m=counter_json(item["length"]),
                   raw_dimensions_values_m=counter_json(item["dimensions"]))
        for key, field in (("name", "vessel_name"), ("imo", "imo")):
            if item[key]:
                row[field] = sorted(item[key], key=lambda v: (-item[key][v], v))[0]
        counter = item["length"] or item["dimensions"]
        if counter:
            candidate = sorted(counter, key=lambda v: (-counter[v], v))[0]
            count = sum(counter.values())
            share = counter[candidate] / count
            row.update(raw_length_candidate_m=float(candidate),
                       raw_length_mode_share=share, raw_length_observations=count)
            if share >= min_share:
                row.update(length_m=float(candidate), status="FOUND_RAW",
                           length_source="raw_length" if item["length"] else "raw_A_plus_B")
            else:
                row.update(status="REVIEW_LENGTH_CONFLICT",
                           notes="Ham veride baskin uzunluk orani esigin altinda; otomatik secilmedi.")
        if len(item["imo"]) > 1:
            row.update(length_m="", length_source="", status="REVIEW_IDENTITY_CONFLICT",
                       notes="Ayni MMSI birden fazla IMO bildirmis; kimlik kontrolu gerekli.")
        rows.append(row)
    return rows


def apply_api_response(rows, payload, checked_at=None):
    """Eslesme yanit sirasi/adla degil, kesin MMSI ile yapilir."""
    if isinstance(payload, dict) and "error" in payload:
        raise ValueError("VesselFinder API hatasi: " + str(payload["error"]))
    if not isinstance(payload, list):
        raise ValueError("API yaniti JSON listesi olmali.")
    indexed = defaultdict(list)
    for record in payload:
        if not isinstance(record, dict) or not isinstance(record.get("AIS"), dict):
            raise ValueError("API kaydinda AIS nesnesi eksik.")
        identity = normalize_mmsi(record["AIS"].get("MMSI"))
        if identity is None:
            raise ValueError("API kaydinda gecerli MMSI eksik.")
        indexed[identity].append(record)
    checked_at = checked_at or datetime.now(timezone.utc).isoformat()
    for row in rows:
        row["vf_checked_at_utc"] = checked_at
        matches = indexed[row["mmsi"]]
        if not matches:
            row["vf_status"] = "NOT_RETURNED"
            continue
        if len(matches) > 1:
            row["vf_status"] = "AMBIGUOUS_RESPONSE"
            continue
        record = matches[0]
        ais = record["AIS"]
        master = record.get("MASTERDATA") or {}
        if not isinstance(master, dict):
            raise ValueError("MASTERDATA nesne olmali.")
        imo = re.sub(r"\.0+$", "", str(ais.get("IMO", "")))
        if not re.fullmatch(r"[1-9]\d{6}", imo):
            imo = ""
        row.update(vf_name=ais.get("NAME", ""), vf_imo=imo,
                   vf_ais_timestamp_utc=ais.get("TIMESTAMP", ""),
                   vf_source_url=(f"https://www.vesselfinder.com/vessels/details/{imo}"
                                  if imo else f"https://www.vesselfinder.com/vessels?name={row['mmsi']}"))
        if row["status"] == "REVIEW_IDENTITY_CONFLICT" or (row["imo"] and imo and row["imo"] != imo):
            row["vf_status"] = "IDENTITY_CONFLICT"
            row["notes"] = "Ham AIS ile guncel VesselFinder kimligi uyusmuyor; uzunluk aktarilmadi."
            continue
        master_imo = str(master.get("IMO", ""))
        if master and (not imo or master_imo != imo):
            row["vf_status"] = "MASTER_IMO_MISMATCH"
            continue
        row["vessel_name"] = row["vessel_name"] or ais.get("NAME", "")
        row["imo"] = row["imo"] or imo
        loa = positive_number(master.get("LENGTH"))
        bow, stern = positive_number(ais.get("A")), positive_number(ais.get("B"))
        ais_length = bow + stern if bow and stern and bow < 511 and stern < 511 else None
        row.update(vf_length_loa_m=loa if loa is not None else "",
                   vf_length_ais_m=ais_length if ais_length is not None else "")
        length = loa if loa is not None else ais_length
        row["vf_status"] = "FOUND" if length is not None else "MISSING_LENGTH"
        if length is not None:
            if row["length_m"] != "":
                row["vf_length_difference_m"] = length - float(row["length_m"])
            else:
                row.update(length_m=length, status="FOUND_VESSELFINDER",
                           length_source="vesselfinder_LOA" if loa is not None else "vesselfinder_A_plus_B")
                row["notes"] = "Guncel API kaydi; veri donemine ait tarihsel uzunluk dogrulamasi degildir."
    return rows


def apply_verified_csv(rows, path):
    """Kaynagi ve kontrol zamani yazilmis manuel web kontrollerini aktarir."""
    table = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    required = {"mmsi", "imo", "vessel_name", "length_loa_m", "source_url", "checked_at_utc"}
    if not required.issubset(table.columns):
        raise ValueError("Web kontrol CSV'sinde gerekli kolonlar eksik.")
    indexed = {r["mmsi"]: r for r in rows}
    seen = set()
    validated = []
    for record in table.to_dict("records"):
        mmsi = normalize_mmsi(record["mmsi"])
        imo, length = record["imo"], positive_number(record["length_loa_m"])
        if (mmsi not in indexed or mmsi in seen or length is None
                or not re.fullmatch(r"[1-9]\d{6}", imo)
                or record["source_url"] != f"https://www.vesselfinder.com/vessels/details/{imo}"):
            raise ValueError("Web kontrol CSV'sinde gecersiz/yinelenen kimlik, uzunluk veya kaynak.")
        try:
            checked_at = datetime.fromisoformat(record["checked_at_utc"].replace("Z", "+00:00"))
            if checked_at.utcoffset() is None:
                raise ValueError("Timezone eksik")
        except ValueError:
            raise ValueError("Web kontrol zamani saat dilimi iceren ISO 8601 olmali.") from None
        seen.add(mmsi)
        validated.append((indexed[mmsi], record, length))
    for row, record, length in validated:
        row.update(vf_name=record["vessel_name"], vf_imo=record["imo"],
                   vf_checked_at_utc=record["checked_at_utc"], vf_source_url=record["source_url"])
        if row["status"] == "REVIEW_IDENTITY_CONFLICT" or (row["imo"] and row["imo"] != record["imo"]):
            row["vf_status"] = "IDENTITY_CONFLICT"
            continue
        row.update(vf_length_loa_m=length, vf_status="FOUND_MANUAL")
        row["vessel_name"] = row["vessel_name"] or record["vessel_name"]
        row["imo"] = row["imo"] or record["imo"]
        if row["length_m"] != "":
            row["vf_length_difference_m"] = length - float(row["length_m"])
        else:
            row.update(length_m=length, length_source="vesselfinder_manual_LOA",
                       status="FOUND_VESSELFINDER_MANUAL",
                       notes="Web sayfasinda manuel kontrol; guncel kayit, tarihsel kimlik teyidi yok.")
    return rows


def fetch_api(mmsis, api_key):
    query = urlencode({"userkey": api_key, "mmsi": ",".join(mmsis),
                       "format": "json", "extradata": "master"})
    request = Request(API_URL + "?" + query,
                      headers={"User-Agent": "MarmaraAISResearch/1.0", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=40) as response:
            return json.load(response)
    except HTTPError as error:
        # HTTPError/URLError tum URL ile gizli anahtari loglamamali.
        raise RuntimeError(f"API HTTP {error.code}; sorgu tekrarlanmadi.") from None
    except (URLError, TimeoutError, ValueError):
        raise RuntimeError("API ag/JSON hatasi; kredi harcamasini tekrarlamamak icin duruldu.") from None


def save_outputs(rows, metadata, directory):
    directory.mkdir(parents=True, exist_ok=True)
    for name, selected in (
        ("mmsi_gemi_uzunluklari.csv", rows),
        ("uzunlugu_eksik_gemiler.csv", [r for r in rows if r["length_m"] == ""]),
    ):
        path = directory / name
        temporary = path.with_suffix(".csv.tmp")
        pd.DataFrame(selected, columns=FIELDS).to_csv(temporary, index=False, encoding="utf-8-sig")
        temporary.replace(path)
    compact = [dict(mmsi=r["mmsi"], vessel_name=r["vessel_name"], length_m=r["length_m"],
                    length_source=r["length_source"],
                    source=r["vf_source_url"] if r["length_source"].startswith("vesselfinder") else r["input_file"])
               for r in rows if r["length_m"] != ""]
    path = directory / "bulunan_uzunluklar.csv"
    temporary = path.with_suffix(".csv.tmp")
    pd.DataFrame(compact, columns=["mmsi", "vessel_name", "length_m", "length_source", "source"]).to_csv(
        temporary, index=False, encoding="utf-8-sig")
    temporary.replace(path)
    summary = dict(metadata, unique_mmsi=len(rows),
                   matched_lengths=sum(r["length_m"] != "" for r in rows),
                   missing_lengths=sum(r["length_m"] == "" for r in rows),
                   status_counts=dict(Counter(r["status"] for r in rows)),
                   length_source_counts=dict(Counter(r["length_source"] for r in rows if r["length_m"] != "")),
                   vf_status_counts=dict(Counter(r["vf_status"] for r in rows)),
                   length_unit="metre", created_at_utc=datetime.now(timezone.utc).isoformat())
    summary["coverage_percent"] = round(100 * summary["matched_lengths"] / len(rows), 4) if rows else 0
    path = directory / "uzunluk_eslestirme_ozeti.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, default=Path("marmara_1week.csv"))
    parser.add_argument("--output-dir", type=Path, default=Path("vessel_lengths"))
    parser.add_argument("--chunksize", type=int, default=250000)
    parser.add_argument("--min-mode-share", type=float, default=0.9,
                        help="Ham veride secilecek boyun pozitif gozlemler icindeki en az payi (0-1).")
    parser.add_argument("--fetch", action="store_true", help="Eksik boylari ucretli resmi API'den sorgula.")
    parser.add_argument("--verified-csv", type=Path,
                        help="Kaynak ve zaman bilgisi iceren manuel VesselFinder kontrol tablosu.")
    parser.add_argument("--verify-all", action="store_true", help="--fetch ile tum MMSI'leri API'de karsilastir.")
    parser.add_argument("--limit", type=int, help="En fazla bu kadar gemiyi API'de sorgula.")
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args(argv)
    if not args.input.is_file():
        parser.error(f"Girdi bulunamadi: {args.input}. --input ile tam dosya yolunu verin.")
    if (args.chunksize < 1 or args.batch_size < 1 or args.delay < 0
            or not 0.5 < args.min_mode_share <= 1 or (args.limit is not None and args.limit < 1)):
        parser.error("Gecersiz parca/batch/gecikme/uzlasma/limit parametresi.")
    if args.verify_all and not args.fetch:
        parser.error("--verify-all icin --fetch gerekli.")
    output_names = ("mmsi_gemi_uzunluklari.csv", "uzunlugu_eksik_gemiler.csv",
                    "bulunan_uzunluklar.csv", "uzunluk_eslestirme_ozeti.json")
    inputs = [args.input] + ([args.verified_csv] if args.verified_csv else [])
    if any(source.resolve() == (args.output_dir / name).resolve()
           for source in inputs for name in output_names):
        parser.error("Girdi, cikti dosyasi olarak kullanilamaz.")
    stats, metadata = read_input(args.input, args.chunksize)
    rows = build_rows(stats, args.input, args.min_mode_share)
    metadata.update(min_mode_share=args.min_mode_share, vf_api_requested=args.fetch)
    if args.verified_csv:
        apply_verified_csv(rows, args.verified_csv)
        metadata["verified_web_checks"] = str(args.verified_csv.resolve())
    summary = save_outputs(rows, metadata, args.output_dir)
    exit_code = 0
    if args.fetch:
        api_key = os.environ.get("VESSELFINDER_API_KEY", "").strip()
        if not api_key:
            print("API sorgulanmadi: VESSELFINDER_API_KEY tanimli degil. Ham eslesmeler kaydedildi.", file=sys.stderr)
            exit_code = 2
        else:
            targets = [r for r in rows if args.verify_all or r["length_m"] == ""]
            targets = targets[:args.limit] if args.limit else targets
            print(f"Ucretli API: {len(targets)} MMSI (AIS + Master).", flush=True)
            for start in range(0, len(targets), args.batch_size):
                batch = targets[start:start + args.batch_size]
                try:
                    payload = fetch_api([r["mmsi"] for r in batch], api_key)
                    apply_api_response(batch, payload)
                except (RuntimeError, ValueError) as error:
                    print(str(error).replace(api_key, "[REDACTED]"), file=sys.stderr)
                    exit_code = 2
                    break
                summary = save_outputs(rows, metadata, args.output_dir)
                print(f"API kontrolu: {min(start + len(batch), len(targets))}/{len(targets)}", flush=True)
                if start + args.batch_size < len(targets):
                    time.sleep(args.delay)
    print(f"Sonuc: {summary['matched_lengths']}/{summary['unique_mmsi']} uzunluk bulundu; "
          f"{summary['missing_lengths']} eksik/kontrol gerekli.")
    print(f"Tablo: {(args.output_dir / output_names[0]).resolve()}")
    return exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, pd.errors.ParserError) as error:
        print(f"HATA: {error}", file=sys.stderr)
        raise SystemExit(1)
