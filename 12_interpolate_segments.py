"""Segment içindeki kısa AIS boşluklarını doldurur ve nokta kaynağını etiketler.

Gerçek kayıtların tamamı korunur. Segmentin ilk ölçümünden başlayan düzenli
zaman ızgarasına yalnızca kısa boşluklarda yeni noktalar eklenir. ML için
``is_regular_sample == 1`` satırları seçilebilir; uzun boşluklar eksik kalır.
Bu, tamamlanmış seferler için çevrimdışı bir hazırlık adımıdır. Canlı ETA'da
``source_end_time_utc`` tahmin anından sonraya düşen noktalar kullanılmamalıdır.
"""

import argparse
import csv
import hashlib
import json
import tempfile
from contextlib import ExitStack
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import CRS, Transformer


MARMARA_AEQD_CRS = CRS.from_proj4(
    "+proj=aeqd +lat_0=40.75 +lon_0=28.50 "
    "+datum=WGS84 +units=m +type=crs"
)
TO_WGS84 = Transformer.from_crs(MARMARA_AEQD_CRS, "EPSG:4326", always_xy=True)

REQUIRED_COLUMNS = (
    "mmsi", "segment_id", "timestamp", "latitude", "longitude", "x_m", "y_m",
)
PROVENANCE_COLUMNS = (
    "point_source", "is_interpolated", "is_regular_sample",
    "source_start_time_utc", "source_end_time_utc", "source_gap_sec",
    "interpolation_block_id",
)
# Yalnızca sefer düzeyindeki bilgiler yeni noktalara taşınır. En yakın liman,
# limana mesafe ve tanınmayan nokta alanları hesaplanmadan kopyalanmaz.
SEGMENT_COLUMNS = (
    "mmsi", "segment_id", "mmsi_seg_no", "segment_category",
    "origin_port", "dest_port", "port_voyage_id", "long_duration_flag",
    "duration_check_status", "anchorage_wait_min", "anchorage_lat", "anchorage_lon",
    "dataset_split",
)


def validate_options(interval_sec, max_interpolation_gap_min):
    if not isinstance(interval_sec, (int, np.integer)) or interval_sec <= 0:
        raise ValueError("Örnekleme aralığı pozitif bir tam sayı (saniye) olmalı.")
    if not np.isfinite(max_interpolation_gap_min) or max_interpolation_gap_min <= 0:
        raise ValueError("İnterpolasyon boşluk sınırı pozitif ve sonlu olmalı.")


def validate_columns(columns):
    missing = set(REQUIRED_COLUMNS) - set(columns)
    if missing:
        raise ValueError(f"Eksik girdi kolonları: {', '.join(sorted(missing))}")
    existing = set(PROVENANCE_COLUMNS) & set(columns)
    if existing:
        raise ValueError(
            "Girdi önceden etiketlenmiş. 03_trajectory_segmentation.py çıktısını kullanın; "
            "üretilmiş noktalar yeniden GERÇEK sayılamaz."
        )


def interpolate_segment(segment, interval_sec=60, max_interpolation_gap_min=3.0):
    """Tek MMSI + segment için gerçek noktalar ve etiketli ara noktalar döndürür.

    point_state mevcutsa durum değiştiren veya durumu bilinmeyen kenarlara
    nokta eklenmez. Uzun boşluklar/durum sınırları interpolation_block_id ile
    ayrılır; bu ayrım orijinal segment_id veya sefer süresini değiştirmez.
    """
    validate_options(interval_sec, max_interpolation_gap_min)
    validate_columns(segment.columns)
    if segment.empty:
        return segment.reindex(columns=[*segment.columns, *PROVENANCE_COLUMNS])
    if segment[["mmsi", "segment_id"]].isna().any().any():
        raise ValueError("MMSI ve segment_id boş olamaz.")
    if len(segment[["mmsi", "segment_id"]].drop_duplicates()) != 1:
        raise ValueError("İnterpolasyon yalnızca aynı MMSI ve segment içinde yapılabilir.")

    real = segment.copy()
    real["timestamp"] = pd.to_datetime(real["timestamp"], utc=True, errors="raise")
    if real["timestamp"].isna().any():
        raise ValueError("Zaman damgaları boş olamaz.")
    real = real.sort_values("timestamp", kind="stable").reset_index(drop=True)
    if real["timestamp"].duplicated().any():
        raise ValueError("Aynı segmentte tekrarlı zaman damgası var; önce çakışmaları temizleyin.")

    coordinates = real[["x_m", "y_m", "latitude", "longitude"]].apply(
        pd.to_numeric, errors="raise"
    )
    if not np.isfinite(coordinates.to_numpy(dtype=np.float64)).all():
        raise ValueError("Konumlar sonlu sayılar olmalı; eksik konumlar doldurulmaz.")
    if (coordinates["latitude"].abs() > 90).any() or (coordinates["longitude"].abs() > 180).any():
        raise ValueError("Enlem veya boylam geçerli aralığın dışında.")

    ts_ns = real["timestamp"].dt.as_unit("ns").astype("int64").to_numpy()
    step_ns = int(interval_sec) * 1_000_000_000
    gaps_ns = np.diff(ts_ns)
    can_fill = gaps_ns <= max_interpolation_gap_min * 60 * 1_000_000_000
    if "point_state" in real:
        states = real["point_state"]
        same_state = states.iloc[:-1].reset_index(drop=True).eq(
            states.iloc[1:].reset_index(drop=True)
        )
        known_state = states.iloc[:-1].notna().to_numpy() & states.iloc[1:].notna().to_numpy()
        can_fill &= same_state.fillna(False).to_numpy(dtype=bool) & known_state
    block_ids = np.r_[1, 1 + np.cumsum(~can_fill)]

    real["point_source"] = "GERÇEK"
    real["is_interpolated"] = np.uint8(0)
    real["is_regular_sample"] = ((ts_ns - ts_ns[0]) % step_ns == 0).astype(np.uint8)
    real["source_start_time_utc"] = real["timestamp"]
    real["source_end_time_utc"] = real["timestamp"]
    real["source_gap_sec"] = 0.0
    real["interpolation_block_id"] = block_ids

    grid_ns = ts_ns[0] + np.arange((ts_ns[-1] - ts_ns[0]) // step_ns + 1) * step_ns
    left = np.searchsorted(ts_ns, grid_ns, side="right") - 1
    # Izgaraya zaten denk gelen gerçek ölçümler tekrar üretilmez.
    new = ts_ns[left] != grid_ns
    grid_ns, left = grid_ns[new], left[new]
    allowed = can_fill[left]
    grid_ns, left = grid_ns[allowed], left[allowed]
    if not len(grid_ns):
        return real
    right = left + 1
    fraction = (grid_ns - ts_ns[left]) / gaps_ns[left]

    data = {column: np.full(len(grid_ns), np.nan) for column in segment.columns}
    for column in SEGMENT_COLUMNS:
        if column in segment:
            if real[column].nunique(dropna=False) != 1:
                raise ValueError(f"Sefer alanı segment içinde sabit olmalı: {column}")
            data[column] = np.repeat(real[column].iloc[0], len(grid_ns))
    data["timestamp"] = pd.to_datetime(grid_ns, utc=True)
    for column in ("x_m", "y_m"):
        values = coordinates[column].to_numpy(dtype=np.float64)
        data[column] = values[left] + fraction * (values[right] - values[left])
    # Liste girdisi, eski pyproj sürümlerinde tek elemanlı NumPy dizilerinin
    # hatalı skaler dönüşümüne girmesini de engeller.
    data["longitude"], data["latitude"] = TO_WGS84.transform(
        data["x_m"].tolist(), data["y_m"].tolist()
    )

    for column in ("speed", "course", "heading"):
        if column not in real:
            continue
        values = pd.to_numeric(real[column], errors="coerce").to_numpy(dtype=np.float64)
        a, b = values[left], values[right]
        valid = np.isfinite(a) & np.isfinite(b) & (a >= 0) & (b >= 0)
        if column == "speed":
            valid &= (a <= 50) & (b <= 50)
            interpolated = a + fraction * (b - a)
        else:
            # 359 -> 1 derece geçişi 0 üzerinden gider; 180 üzerinden değil.
            valid &= (a < 360) & (b < 360)
            delta = (b - a + 180) % 360 - 180
            interpolated = (a + fraction * delta) % 360
        data[column] = np.where(valid, interpolated, np.nan)
    if "point_state" in real:
        data["point_state"] = real["point_state"].to_numpy()[left]

    data.update({
        "point_source": "İNTERPOLASYON",
        "is_interpolated": np.uint8(1),
        "is_regular_sample": np.uint8(1),
        "source_start_time_utc": pd.to_datetime(ts_ns[left], utc=True),
        "source_end_time_utc": pd.to_datetime(ts_ns[right], utc=True),
        "source_gap_sec": gaps_ns[left] / 1_000_000_000,
        "interpolation_block_id": block_ids[left],
    })
    synthetic = pd.DataFrame(data, columns=real.columns)
    return pd.concat([real, synthetic], ignore_index=True).sort_values(
        "timestamp", kind="stable"
    ).reset_index(drop=True)


def iter_csv_segments(input_csv, chunksize):
    """03 çıktısını tüm dosyayı belleğe almadan, segmentleri bölmeden okur."""
    carry = None
    previous_key = None
    with pd.read_csv(
        input_csv, chunksize=chunksize, dtype={"mmsi": "int64", "segment_id": "int64"},
        low_memory=False,
    ) as reader:
        for chunk in reader:
            if carry is not None:
                chunk = pd.concat([carry, chunk], ignore_index=True)
            if chunk.empty:
                continue
            keys = chunk[["mmsi", "segment_id"]].to_numpy()
            starts = np.r_[0, np.flatnonzero(np.any(keys[1:] != keys[:-1], axis=1)) + 1]
            for start, end in zip(starts[:-1], starts[1:]):
                key = tuple(keys[start])
                if previous_key is not None and key <= previous_key:
                    raise ValueError("Girdi MMSI ve segment_id sırasıyla gruplanmış olmalı (03 çıktısı).")
                previous_key = key
                yield chunk.iloc[start:end].copy()
            carry = chunk.iloc[starts[-1]:].copy()
    if carry is not None and not carry.empty:
        key = tuple(carry[["mmsi", "segment_id"]].iloc[0])
        if previous_key is not None and key <= previous_key:
            raise ValueError("Girdi MMSI ve segment_id sırasıyla gruplanmış olmalı (03 çıktısı).")
        yield carry


def prepare_interpolated_trajectories(
    input_csv="marmara_segmented_trajectories.csv",
    output_csv="marmara_interpolated_trajectories.csv",
    output_stats_json="interpolasyon_ozeti.json",
    interval_sec=60,
    max_interpolation_gap_min=3.0,
    chunksize=250_000,
):
    validate_options(interval_sec, max_interpolation_gap_min)
    if not isinstance(chunksize, int) or chunksize <= 0:
        raise ValueError("chunksize pozitif bir tam sayı olmalı.")
    input_path, output_path, stats_path = map(Path, (input_csv, output_csv, output_stats_json))
    if len({path.resolve() for path in (input_path, output_path, stats_path)}) != 3:
        raise ValueError("Girdi, çıktı ve rapor yolları birbirinden farklı olmalı.")
    columns = pd.read_csv(input_path, nrows=0).columns.tolist()
    validate_columns(columns)
    if "point_state" not in columns:
        print("-> point_state yok: durum geçişi kontrolü için 03 çıktısını yeniden üretin.")
    stats = {
        "interval_sec": int(interval_sec),
        "max_interpolation_gap_min": float(max_interpolation_gap_min),
        "point_state_available": "point_state" in columns,
        "segment_count": 0,
        "real_point_count": 0,
        "interpolated_point_count": 0,
        "regular_sample_count": 0,
        "unfilled_boundary_count": 0,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    # Hatalı bir segment bulunursa önceki tamamlanmış çıktı korunur.
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", dir=output_path.parent,
            prefix=output_path.name + ".", suffix=".tmp", delete=False,
        ) as output:
            temporary_path = Path(output.name)
            for segment in iter_csv_segments(input_path, chunksize):
                points = interpolate_segment(segment, interval_sec, max_interpolation_gap_min)
                points.to_csv(output, index=False, header=stats["segment_count"] == 0)
                stats["segment_count"] += 1
                stats["real_point_count"] += len(segment)
                stats["interpolated_point_count"] += int(points["is_interpolated"].sum())
                stats["regular_sample_count"] += int(points["is_regular_sample"].sum())
                stats["unfilled_boundary_count"] += int(points["interpolation_block_id"].max()) - 1
                if stats["segment_count"] % 1000 == 0:
                    print(f"-> {stats['segment_count']:,} segment hazırlandı.")
            if not stats["segment_count"]:
                pd.DataFrame(columns=[*columns, *PROVENANCE_COLUMNS]).to_csv(output, index=False)
        temporary_path.replace(output_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"-> Etiketli noktalar: {output_path}")
    print(
        f"   GERÇEK: {stats['real_point_count']:,} | "
        f"İNTERPOLASYON: {stats['interpolated_point_count']:,} | "
        f"Düzenli örnek: {stats['regular_sample_count']:,}"
    )
    print(f"-> İnterpolasyon özeti: {stats_path}")
    return stats


def segment_dataset_split(mmsi, segment_id, seed=42):
    """Seferi sabit bir hash ile yaklaşık %70/%15/%15 oranlarında ayırır."""
    key = f"{seed}:{int(mmsi)}:{int(segment_id)}".encode("utf-8")
    fraction = int.from_bytes(hashlib.sha256(key).digest()[:8], "big") / 2**64
    if fraction < 0.70:
        return "train"
    if fraction < 0.85:
        return "validation"
    return "test"


def prepare_interpolation_comparison(
    input_csv="marmara_segmented_trajectories.csv",
    output_dir="interpolation_comparison",
    interval_sec=60,
    chunksize=250_000,
    seed=42,
):
    """Aynı seferlerden 3 ve 12 dk sürümlerini, ortak sefer ayrımıyla üretir.

    Girdi tek geçişte okunur; her iki çıktı aynı gerçek kayıtları içerir.
    Hash ayrımı sefer düzeyindedir, zaman veya gemi düzeyinde holdout değildir.
    """
    validate_options(interval_sec, 3.0)
    if not isinstance(chunksize, int) or chunksize <= 0:
        raise ValueError("chunksize pozitif bir tam sayı olmalı.")
    input_path, root = Path(input_csv), Path(output_dir)
    columns = pd.read_csv(input_path, nrows=0).columns.tolist()
    validate_columns(columns)
    if "dataset_split" in columns:
        raise ValueError("Karşılaştırma girdisi ayrılmamış 03 çıktısı olmalı; dataset_split zaten var.")
    filenames = {
        "3min": "marmara_interpolated_3min.csv",
        "12min": "marmara_interpolated_12min.csv",
    }
    manifest_name = "segment_split.csv"
    report_name = "interpolation_comparison_summary.json"
    output_names = [*filenames.values(), manifest_name, report_name]
    if input_path.resolve() in {(root / name).resolve() for name in output_names}:
        raise ValueError("Karşılaştırma çıktısı girdi dosyasının üzerine yazılamaz.")
    if "point_state" not in columns:
        print("-> point_state yok: durum geçişi kontrolü için 03 çıktısını yeniden üretin.")
    report = {
        "input_csv": str(input_path),
        "interval_sec": int(interval_sec),
        "point_state_available": "point_state" in columns,
        "split_seed": int(seed),
        "split_method": "segment_hash_70_15_15",
        "split_manifest": manifest_name,
        "split_segment_counts": {"train": 0, "validation": 0, "test": 0},
        "variants": {
            name: {
                "output_csv": filename,
                "max_interpolation_gap_min": gap,
                "segment_count": 0,
                "real_point_count": 0,
                "interpolated_point_count": 0,
                "regular_sample_count": 0,
                "unfilled_boundary_count": 0,
            }
            for (name, filename), gap in zip(filenames.items(), (3.0, 12.0))
        },
    }
    root.mkdir(parents=True, exist_ok=True)
    # Her iki sürüm de doğrulanana kadar önceki çıktılara dokunma.
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=root) as directory:
        staging = Path(directory)
        with ExitStack() as stack:
            outputs = {
                name: stack.enter_context((staging / filename).open("w", encoding="utf-8-sig", newline=""))
                for name, filename in filenames.items()
            }
            manifest = stack.enter_context((staging / manifest_name).open("w", encoding="utf-8-sig", newline=""))
            manifest_writer = csv.writer(manifest)
            manifest_writer.writerow(["mmsi", "segment_id", "dataset_split"])
            segment_count = 0
            for segment in iter_csv_segments(input_path, chunksize):
                mmsi, segment_id = (int(segment[column].iloc[0]) for column in ("mmsi", "segment_id"))
                split = segment_dataset_split(mmsi, segment_id, seed)
                for name, stats in report["variants"].items():
                    points = interpolate_segment(segment, interval_sec, stats["max_interpolation_gap_min"])
                    points["dataset_split"] = split
                    points.to_csv(outputs[name], index=False, header=segment_count == 0)
                    stats["segment_count"] += 1
                    stats["real_point_count"] += len(segment)
                    stats["interpolated_point_count"] += int(points["is_interpolated"].sum())
                    stats["regular_sample_count"] += int(points["is_regular_sample"].sum())
                    stats["unfilled_boundary_count"] += int(points["interpolation_block_id"].max()) - 1
                manifest_writer.writerow([mmsi, segment_id, split])
                report["split_segment_counts"][split] += 1
                segment_count += 1
                if segment_count % 1000 == 0:
                    print(f"-> Her iki sürüm için {segment_count:,} segment hazırlandı.")
            if not segment_count:
                for output in outputs.values():
                    pd.DataFrame(columns=[*columns, *PROVENANCE_COLUMNS, "dataset_split"]).to_csv(output, index=False)
        (staging / report_name).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        for name in output_names:
            (staging / name).replace(root / name)
    for name, stats in report["variants"].items():
        print(
            f"-> {name}: {root / stats['output_csv']} | "
            f"GERÇEK: {stats['real_point_count']:,} | "
            f"İNTERPOLASYON: {stats['interpolated_point_count']:,}"
        )
    print(f"-> Ortak sefer ayrımı: {root / manifest_name}")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="marmara_segmented_trajectories.csv", help="03 betiğinin nokta çıktısı")
    parser.add_argument("--output", default="marmara_interpolated_trajectories.csv", help="Tek sürüm için etiketli nokta çıktısı")
    parser.add_argument("--stats", default="interpolasyon_ozeti.json", help="Tek sürüm için sayı ve parametre özeti")
    parser.add_argument("--interval-sec", type=int, default=60, help="Düzenli örnekleme aralığı; varsayılan 60 sn")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--max-interpolation-gap-min", type=float, default=3.0, help="Tek sürüm boşluk sınırı; varsayılan 3 dk")
    mode.add_argument("--compare", action="store_true", help="Aynı veriden 3 ve 12 dk sürümlerini birlikte hazırla")
    parser.add_argument("--output-dir", default="interpolation_comparison", help="--compare çıktılarının klasörü")
    parser.add_argument("--seed", type=int, default=42, help="--compare ortak sefer ayrımının tohumu")
    parser.add_argument("--chunksize", type=int, default=250_000, help="Bir seferde okunacak CSV satır sayısı")
    args = parser.parse_args()
    try:
        if args.compare:
            if args.output != "marmara_interpolated_trajectories.csv" or args.stats != "interpolasyon_ozeti.json":
                raise ValueError("--compare ile çıktı klasörünü --output-dir üzerinden belirtin.")
            prepare_interpolation_comparison(
                args.input, args.output_dir, args.interval_sec, args.chunksize, args.seed,
            )
        else:
            prepare_interpolated_trajectories(
                args.input, args.output, args.stats,
                args.interval_sec, args.max_interpolation_gap_min, args.chunksize,
            )
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
