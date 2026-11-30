"""3 ve 12 dk sürümlerinin süre tahminlerini aynı seferler üzerinde karşılaştırır.

Model eğitmez. İki modelin CSV çıktısı ``mmsi, segment_id,
predicted_duration_min`` kolonlarını içermelidir. Gerçek süreler yalnızca
orijinal segment özetinden alınır; varsayılan değerlendirme doğrulama kümesidir.
"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


KEY_COLUMNS = ["mmsi", "segment_id"]


def read_unique_rows(path, columns):
    frame = pd.read_csv(path)
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f"{path}: eksik kolonlar: {', '.join(sorted(missing))}")
    if frame[columns].isna().any().any():
        raise ValueError(f"{path}: gerekli alanlar boş olamaz.")
    for column in KEY_COLUMNS:
        values = pd.to_numeric(frame[column], errors="raise")
        if not np.isfinite(values).all() or (values % 1 != 0).any():
            raise ValueError(f"{path}: {column} tam sayı olmalı.")
        frame[column] = values.astype("int64")
    if frame.duplicated(KEY_COLUMNS).any():
        raise ValueError(f"{path}: her sefer için yalnızca bir satır olmalı.")
    return frame


def compare_eta_predictions(
    predictions_3min,
    predictions_12min,
    summary_csv="marmara_segment_summary.csv",
    split_csv="interpolation_comparison/segment_split.csv",
    output_csv="interpolation_comparison/eta_mae_comparison.csv",
    evaluation_split="validation",
):
    """Eksik/farklı sefer kümelerini reddeder; MAE'yi dakika cinsinden raporlar."""
    if evaluation_split not in ("validation", "test"):
        raise ValueError("Değerlendirme kümesi validation veya test olmalı.")
    output_path = Path(output_csv)
    sources = (predictions_3min, predictions_12min, summary_csv, split_csv)
    if output_path.resolve() in {Path(path).resolve() for path in sources}:
        raise ValueError("Karşılaştırma raporu girdi dosyalarının üzerine yazılamaz.")
    manifest = read_unique_rows(split_csv, [*KEY_COLUMNS, "dataset_split"])
    if not manifest["dataset_split"].isin(["train", "validation", "test"]).all():
        raise ValueError("Sefer ayrımında bilinmeyen dataset_split değeri var.")
    selected = manifest.loc[manifest["dataset_split"] == evaluation_split, KEY_COLUMNS]
    if selected.empty:
        raise ValueError(f"Ortak sefer ayrımında {evaluation_split} seferi yok.")

    # 03 özetindeki kimlik global_segment_id adını taşır.
    summary = pd.read_csv(summary_csv).rename(columns={"global_segment_id": "segment_id"})
    required_summary = [*KEY_COLUMNS, "duration_min", "anchorage_wait_min"]
    if not set(required_summary).issubset(summary.columns):
        raise ValueError("Segment özeti mmsi, global_segment_id, duration_min, anchorage_wait_min içermeli.")
    if summary[KEY_COLUMNS].isna().any().any() or summary.duplicated(KEY_COLUMNS).any():
        raise ValueError("Segment özetindeki sefer kimlikleri dolu ve benzersiz olmalı.")
    truth = selected.merge(summary[required_summary], on=KEY_COLUMNS, how="left", validate="one_to_one")
    for column in ("duration_min", "anchorage_wait_min"):
        truth[column] = pd.to_numeric(truth[column], errors="raise")
        if not np.isfinite(truth[column]).all() or (truth[column] < 0).any():
            raise ValueError("Seçilen seferler için gerçek süreler eksik veya geçersiz.")

    expected_keys = set(map(tuple, selected.to_numpy()))
    rows = []
    for variant, path in (("3min", predictions_3min), ("12min", predictions_12min)):
        predictions = read_unique_rows(path, [*KEY_COLUMNS, "predicted_duration_min"])
        actual_keys = set(map(tuple, predictions[KEY_COLUMNS].to_numpy()))
        if actual_keys != expected_keys:
            raise ValueError(
                f"{variant}: tahminler aynı {evaluation_split} seferlerini kapsamalı; "
                f"eksik={len(expected_keys - actual_keys)}, fazla={len(actual_keys - expected_keys)}."
            )
        predictions["predicted_duration_min"] = pd.to_numeric(predictions["predicted_duration_min"], errors="raise")
        values = predictions["predicted_duration_min"]
        if not np.isfinite(values).all() or (values < 0).any():
            raise ValueError(f"{variant}: tahmin edilen süreler sonlu ve negatif olmayan sayılar olmalı.")
        scored = truth.merge(predictions[[*KEY_COLUMNS, "predicted_duration_min"]], on=KEY_COLUMNS, validate="one_to_one")
        errors = (scored["duration_min"] - scored["predicted_duration_min"]).abs()
        groups = {
            "ALL": np.ones(len(scored), dtype=bool),
            "DIRECT": scored["anchorage_wait_min"] == 0,
            "ANCHORED": scored["anchorage_wait_min"] > 0,
        }
        for group, mask in groups.items():
            if not np.any(mask):
                continue
            rows.append({
                "variant": variant,
                "evaluation_split": evaluation_split,
                "group": group,
                "sample_count": int(np.count_nonzero(mask)),
                "mae_min": float(errors.loc[mask].mean()),
            })
    result = pd.DataFrame(rows)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(output_path, index=False, encoding="utf-8-sig")
    print(result.to_string(index=False))
    print(f"-> MAE karşılaştırması: {output_path}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions-3min", required=True, help="3 dk girdisiyle eğitilen modelin sefer başına tahminleri")
    parser.add_argument("--predictions-12min", required=True, help="12 dk girdisiyle eğitilen modelin sefer başına tahminleri")
    parser.add_argument("--summary", default="marmara_segment_summary.csv")
    parser.add_argument("--splits", default="interpolation_comparison/segment_split.csv")
    parser.add_argument("--output", default="interpolation_comparison/eta_mae_comparison.csv")
    parser.add_argument("--split", choices=("validation", "test"), default="validation")
    args = parser.parse_args()
    try:
        compare_eta_predictions(
            args.predictions_3min, args.predictions_12min,
            args.summary, args.splits, args.output, args.split,
        )
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
