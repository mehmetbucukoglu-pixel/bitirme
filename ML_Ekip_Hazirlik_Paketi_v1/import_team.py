"""Adapt the team's frozen segment contract to retrospective ML previews.

This adapter keeps the original delivery unchanged. It does not certify the
causality of upstream cleaning or label confirmation, and never trains a model.
"""

import argparse
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

from prepare import BASE, TABULAR_NUMERIC, SEQUENCE_FEATURES, bool_column, features, file_sha256, utc_column


ROOT = BASE
VALID_ETA_CATEGORIES = {'PORT_TO_PORT', 'PORT_TO_GATE', 'GATE_TO_PORT', 'GATE_TO_GATE'}
SUMMARY_FIELDS = ['global_segment_id', 'mmsi', 'segment_category', 'origin_type', 'origin_port_code',
                  'dest_type', 'dest_port_code', 'start_time_utc', 'end_time_utc', 'duration_min',
                  'pure_sailing_min', 'anchorage_wait_min']
POINT_FIELDS = ['segment_id', 'mmsi', 'timestamp', 'latitude', 'longitude', 'speed', 'course']


def read_csv(path, fields):
    frame = pd.read_csv(path, dtype={'mmsi': str, 'segment_id': str, 'global_segment_id': str})
    missing = set(fields) - set(frame.columns)
    if missing:
        raise ValueError(f'{path.name}: missing columns {sorted(missing)}')
    return frame


def normalize_points(frame, observed_points):
    frame = frame.copy()
    frame['timestamp'] = utc_column(frame.timestamp, 'timestamp')
    for field in ('latitude', 'longitude', 'speed', 'course'):
        frame[field] = pd.to_numeric(frame[field], errors='raise')
    frame['speed'] = frame.speed.where(frame.speed.ge(0) & frame.speed.lt(102.2))
    frame['course'] = frame.course.where(frame.course.ge(0) & frame.course.lt(360))
    if 'is_interpolated' in frame:
        frame['is_interpolated'] = bool_column(frame.is_interpolated, 'is_interpolated')
        if observed_points and frame.is_interpolated.fillna(False).any():
            raise ValueError('--observed-points cannot describe an interpolated file')
    elif observed_points:
        frame['is_interpolated'] = False
    else:
        frame['is_interpolated'] = pd.Series(pd.NA, index=frame.index, dtype='boolean')
    if 'source_end_time_utc' in frame:
        frame['source_end_time_utc'] = utc_column(frame.source_end_time_utc, 'source_end_time_utc')
        available = frame.source_end_time_utc.copy()
    else:
        available = pd.Series(pd.NaT, index=frame.index, dtype='datetime64[ns, UTC]')
    # Observed rows require no interpolation endpoint. Cleaning remains unverified.
    real = frame.is_interpolated.eq(False).fillna(False)
    available.loc[real] = frame.loc[real, 'timestamp']
    if 'available_at_utc' in frame:
        upstream = utc_column(frame.available_at_utc, 'available_at_utc')
        available = pd.concat([available, upstream], axis=1).max(axis=1)
    frame['_preview_available_at'] = available
    return frame


def make_preview(summary, points, observed_points):
    if summary.global_segment_id.isna().any() or summary.global_segment_id.duplicated().any():
        raise ValueError('Summary global_segment_id must be unique and nonempty')
    summary = summary.copy()
    summary['start_time_utc'] = utc_column(summary.start_time_utc, 'start_time_utc')
    summary['end_time_utc'] = utc_column(summary.end_time_utc, 'end_time_utc')
    for name in ('duration_min', 'pure_sailing_min', 'anchorage_wait_min'):
        summary[name] = pd.to_numeric(summary[name], errors='raise')
    if (summary.end_time_utc < summary.start_time_utc).any():
        raise ValueError('Segment end precedes its start')
    points = normalize_points(points, observed_points)
    lookup = summary.set_index('global_segment_id')
    if not points.segment_id.isin(lookup.index).all():
        raise ValueError('Point segment_id not present in summary')
    if not points.mmsi.eq(points.segment_id.map(lookup.mmsi)).all():
        raise ValueError('MMSI mismatch between points and segment summary')
    groups = dict(tuple(points.groupby('segment_id', sort=False)))
    rows, labels, audits, sequences, masks = [], [], [], [], []
    for segment in summary.itertuples(index=False):
        reasons = []
        if segment.segment_category != 'PORT_TO_PORT' or segment.origin_type != 'PORT' or segment.dest_type != 'PORT':
            reasons.append('outside_initial_port_destination_task')
        if pd.isna(segment.origin_port_code) or pd.isna(segment.dest_port_code):
            reasons.append('missing_port_code')
        elif segment.origin_port_code == segment.dest_port_code:
            reasons.append('same_port_return')
        cutoff = segment.start_time_utc + pd.Timedelta(minutes=30)
        if pd.isna(cutoff) or pd.isna(segment.end_time_utc) or segment.end_time_utc <= cutoff:
            reasons.append('arrival_by_30m_or_time_unknown')
        trajectory = groups.get(segment.global_segment_id, points.iloc[:0])
        window = trajectory[trajectory.timestamp.between(segment.start_time_utc, cutoff)]
        known = window._preview_available_at.notna() & window._preview_available_at.le(cutoff)
        valid = window.latitude.between(-90, 90) & window.longitude.between(-180, 180)
        accepted = window[known & valid & window.is_interpolated.notna()]
        if accepted.timestamp.duplicated().any():
            reasons.append('duplicate_prefix_timestamps')
        if accepted.empty or not accepted.is_interpolated.eq(False).any():
            reasons.append('no_usable_observed_prefix')
        audit = {'segment_id': segment.global_segment_id, 'mmsi': segment.mmsi,
                 'segment_category': segment.segment_category, 'preview_eligible': not reasons,
                 'reason': '|'.join(reasons), 'candidate_prefix_points': len(window),
                 'excluded_prefix_points': len(window)-len(accepted),
                 'future_endpoint_points': int(window._preview_available_at.gt(cutoff).sum()),
                 'unknown_provenance_points': int(window._preview_available_at.isna().sum()),
                 'cleaning_causality': 'NOT_CERTIFIED', 'label_evidence': 'TEAM_SEGMENT_LABEL_CANDIDATE'}
        if not reasons:
            vector, sequence, mask = features(accepted, segment.start_time_utc, 30)
            trip_id = f'team-segment-{segment.global_segment_id}'
            rows.append({'trip_id': trip_id, 'origin_port_id': segment.origin_port_code, **vector})
            labels.append({'trip_id': trip_id, 'segment_id': segment.global_segment_id, 'mmsi': segment.mmsi,
                           'destination_port_id': segment.dest_port_code, 'start_time_utc': segment.start_time_utc,
                           'end_time_utc': segment.end_time_utc, 'duration_min': segment.duration_min,
                           'pure_sailing_min': segment.pure_sailing_min, 'anchorage_wait_min': segment.anchorage_wait_min,
                           'has_anchorage_retrospective': segment.anchorage_wait_min > 0,
                           'source_port_voyage_id': getattr(segment, 'port_voyage_id', None)})
            sequences.append(sequence)
            masks.append(mask)
            audit.update({name: vector[name] for name in ('raw_point_count', 'max_gap_seconds', 'occupied_minute_count')})
        audits.append(audit)
    return (pd.DataFrame(rows, columns=['trip_id', 'origin_port_id', *TABULAR_NUMERIC]),
            pd.DataFrame(labels), pd.DataFrame(audits), sequences, masks)


def run(repo, delivery, output, points_path, observed_points):
    output.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    summary_path = delivery / 'marmara_segment_summary.csv'
    chosen_points = points_path or delivery / 'marmara_interpolated_trajectories.csv'
    port_path = delivery / 'Marmara_Liman_Listesi_v2.csv'
    expectations = {'segment_summary': summary_path, 'point_observations': chosen_points,
                    'current_port_registry': port_path}
    missing = [str(path) for path in expectations.values() if not path.exists()]
    upstream_report = json.loads((repo / 'segmentasyon_ozeti.json').read_text(encoding='utf-8'))
    categories = upstream_report['kategori_dagilimi']
    report = {'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'repository_commit': commit,
              'delivery_directory': str(delivery), 'status': 'AWAITING_TEAM_DATA' if missing else 'DATA_FOUND',
              'files': {name: {'path': str(path), 'exists': path.exists()} for name, path in expectations.items()},
              'missing_files': missing,
              'missing_documented_scripts': [name for name in ['12_interpolate_segments.py', '13_compare_eta_predictions.py']
                                            if not (repo / name).exists()],
              'upstream_reported_counts': {'total_segments': upstream_report['toplam_gecerli_segment'],
                  'mmsi': upstream_report['benzersiz_gemi_sayisi'], 'port_to_port_segments': categories.get('PORT_TO_PORT', 0),
                  'eta_four_category_segments': sum(categories.get(category, 0) for category in VALID_ETA_CATEGORIES)},
              'counts_evidence': 'Tracked segmentation summary only; not verified against delivered CSV rows.',
              'task': 'First-30-minute destination-port classification on team PORT_TO_PORT segments.',
              'causality': 'Retrospective preview only. Upstream cleaning, departure confirmation and label evidence not certified.',
              'eta_note': 'Four-category ETA pool is separate. Full-route anchorage is audit/stratum metadata, never an input or online router.',
              'interpolation_comparison': 'Run this adapter separately for 3min and 12min files. Enforce identical segment splits in training.'}
    if not missing:
        summary = read_csv(summary_path, SUMMARY_FIELDS)
        points = read_csv(chosen_points, POINT_FIELDS)
        ports = pd.read_csv(port_path)
        if 'port_code' not in ports or ports.port_code.duplicated().any():
            raise ValueError('Port registry must have unique port_code')
        physical = summary.segment_category.eq('PORT_TO_PORT')
        for column in ('origin_port_code', 'dest_port_code'):
            if not summary.loc[physical, column].isin(ports.port_code).all():
                raise ValueError(f'{column} contains a code absent from the current port registry')
        x, labels, audit, sequences, masks = make_preview(summary, points, observed_points)
        x.to_parquet(output / 'X_tabular.parquet', index=False)
        labels.to_parquet(output / 'targets_and_groups.parquet', index=False)
        audit.to_csv(output / 'segment_preparation_review.csv', index=False, encoding='utf-8-sig')
        np.savez_compressed(output / 'X_sequences.npz', trip_ids=x.trip_id.to_numpy(dtype=str),
                            values=np.stack(sequences) if sequences else np.empty((0, 30, 5)),
                            valid_mask=np.stack(masks) if masks else np.empty((0, 30, 5), dtype=bool),
                            feature_names=np.array(SEQUENCE_FEATURES), step_end_seconds=np.arange(60, 1801, 60))
        report.update(status='RETROSPECTIVE_PREVIEW_READY', prepared_segments=len(x), delivered_segments=len(summary),
                      input_sha256={name: file_sha256(path) for name, path in expectations.items()})
    (output / 'integration_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    rows = ''.join(f'<tr><td>{escape(name)}</td><td>{escape(str(path))}</td><td>{"Mevcut" if path.exists() else "Bekleniyor"}</td></tr>'
                   for name, path in expectations.items())
    counts = report['upstream_reported_counts']
    html = f'''<!doctype html><html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>GitHub veri entegrasyon raporu</title><style>body{{font:16px/1.6 system-ui;max-width:1050px;margin:36px auto;padding:20px;color:#17313a}}td,th{{padding:10px;border-bottom:1px solid #ddd;text-align:left}}table{{width:100%;font-size:14px}}code{{overflow-wrap:anywhere}}</style>
<h1>GitHub veri entegrasyon raporu</h1><p>Kaynak commit <code>{commit}</code></p>
<p><strong>Durum {escape(report['status'])}</strong></p><p>Depodaki özet {counts['total_segments']:,} segment ve {counts['mmsi']:,} MMSI bildiriyor.
Limanlar arası segment {counts['port_to_port_segments']:,}; ekibin dört kategorili ETA havuzu {counts['eta_four_category_segments']:,}.</p>
<p>Bu sayılar ekip raporundan okundu. Gerçek CSV satırlarıyla doğrulama veri tesliminde yapılacak.</p>
<table><tr><th>Girdi</th><th>Dosya</th><th>Durum</th></tr>{rows}</table>
<h2>Uyarlanan bağlantı</h2><p>global_segment_id → segment_id bağlantısı, ilk 30 dakika, interpolasyon kaynak bitiş zamanı ve gerçek/üretilmiş nokta ayrımı kullanılıyor.
Random Forest/CatBoost tablosu ve LSTM/GRU dizileri aynı segment sırasıyla hazırlanıyor.</p>
<p>İlk varış limanı deneyinde PORT_TO_PORT kayıtları kullanılıyor. Kapı uçlu kayıtlar ayrı ETA havuzunda korunuyor.
Segment tabanlı bu önizleme tam fiziksel seferin bütünlüğünü ayrıca sertifikalandırmıyor.</p>
<h2>Deney sınırları</h2><p>3 ve 12 dakikalık interpolasyon dosyaları ayrı çalıştırılıp aynı test segmentlerinde karşılaştırılacak.
Temizlemenin gelecekteki gözlemlere bağımlılığı ve kalkışın tahmin anında teyit edilebilirliği henüz doğrulanmadı.
Toplam rota hızları ve demirleme bilgileri özellik tablosuna eklenmiyor.</p>
<p>Rehberde bulunan fakat depoda bulunamayan betikler {escape(', '.join(report['missing_documented_scripts']) or 'yok')}.</p>
<p><a href="integration_report.json">Makine tarafından okunabilir rapor</a></p></html>'''
    (output / 'integration_report.html').write_text(html, encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--delivery', type=Path, default=Path.cwd())
    parser.add_argument('--points', type=Path)
    parser.add_argument('--observed-points', action='store_true', help='Explicitly identify an observed-only point delivery')
    parser.add_argument('--output', type=Path, default=BASE / 'prepared_team')
    args = parser.parse_args()
    run(args.repo, args.delivery, args.output, args.points, args.observed_points)
