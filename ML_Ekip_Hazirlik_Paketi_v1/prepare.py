"""Build aligned tabular and sequence inputs from the AIS delivery contract."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


BASE = Path(__file__).resolve().parent
SEQUENCE_FEATURES = ['latitude', 'longitude', 'speed', 'course_sin', 'course_cos']
TABULAR_NUMERIC = [
    'start_latitude', 'start_longitude', 'last_latitude', 'last_longitude',
    'delta_latitude', 'delta_longitude', 'speed_median', 'speed_p90', 'speed_std',
    'course_sin_mean', 'course_cos_mean', 'point_count', 'raw_point_count',
    'interpolation_ratio', 'max_gap_seconds', 'first_offset_seconds',
    'last_offset_seconds', 'occupied_minute_count',
]


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def parse_flags(value):
    if isinstance(value, (list, np.ndarray)):
        return list(value)
    if pd.isna(value):
        return None
    parsed = json.loads(value)
    if not isinstance(parsed, list) or any(not isinstance(item, str) for item in parsed):
        raise ValueError('quality_flags must be a JSON array of strings')
    return parsed


def utc_column(series, name):
    for value in series.dropna().unique():
        if pd.Timestamp(value).tzinfo is None:
            raise ValueError(f'{name} contains a timestamp without a time zone')
    return pd.to_datetime(series, utc=True, errors='raise')


def bool_column(series, name):
    values = {True: True, False: False, 'true': True, 'false': False,
              'True': True, 'False': False, '1': True, '0': False}
    invalid = series.notna() & ~series.isin(list(values))
    if invalid.any():
        raise ValueError(f'{name} must contain true, false, or empty')
    return series.map(values).astype('boolean')


def load_table(input_dir, name, contract, mappings):
    paths = [path for path in [input_dir / f'{name}.parquet', input_dir / f'{name}.csv'] if path.exists()]
    if len(paths) != 1:
        raise ValueError(f'Provide exactly one {name}.csv or {name}.parquet in {input_dir}')
    path = paths[0]
    frame = pd.read_parquet(path) if path.suffix == '.parquet' else pd.read_csv(path, dtype=str)
    frame = frame.rename(columns=mappings.get(name, {}))
    if frame.columns.duplicated().any():
        raise ValueError(f'{name} has duplicate columns after name mapping')
    fields = contract['tables'][name]['fields']
    required = [field['name'] for field in fields if field['requirement'] in ('required', 'required_column')]
    missing = set(required) - set(frame.columns)
    if missing:
        raise ValueError(f'{name} is missing columns: {sorted(missing)}')
    for field in fields:
        column = field['name']
        if column not in frame:
            frame[column] = pd.NA
        dtype = field['type']
        if dtype.startswith('datetime'):
            frame[column] = utc_column(frame[column], column)
        elif dtype.startswith('float'):
            frame[column] = pd.to_numeric(frame[column], errors='raise').astype(float)
        elif dtype.startswith('boolean'):
            frame[column] = bool_column(frame[column], column)
        elif dtype.startswith('string'):
            frame[column] = frame[column].astype('string').replace(r'^\s*$', pd.NA, regex=True)
    keys = contract['tables'][name]['primary_key']
    if frame[keys].isna().any().any() or frame.duplicated(keys).any():
        raise ValueError(f'{name} primary key must be present and unique: {keys}')
    if name in ('points', 'trips'):
        frame['quality_flags'] = frame.quality_flags.map(parse_flags)
    return frame, path


def features(points, departure, bins):
    """Aggregate only available prefix observations. Never fill missing steps."""
    rows = points.sort_values('timestamp', kind='stable').copy()
    elapsed = (rows.timestamp - departure).dt.total_seconds()
    rows['course_sin'] = np.sin(np.radians(rows.course))
    rows['course_cos'] = np.cos(np.radians(rows.course))
    first, last = rows.iloc[0], rows.iloc[-1]
    boundaries = np.r_[0., elapsed.to_numpy(), 1800.]
    result = {
        'start_latitude': first.latitude, 'start_longitude': first.longitude,
        'last_latitude': last.latitude, 'last_longitude': last.longitude,
        'delta_latitude': last.latitude - first.latitude, 'delta_longitude': last.longitude - first.longitude,
        'speed_median': rows.speed.median(), 'speed_p90': rows.speed.quantile(.9),
        'speed_std': rows.speed.std(ddof=0), 'course_sin_mean': rows.course_sin.mean(),
        'course_cos_mean': rows.course_cos.mean(), 'point_count': len(rows),
        'raw_point_count': int((~rows.is_interpolated).sum()),
        'interpolation_ratio': float(rows.is_interpolated.mean()),
        'max_gap_seconds': float(np.diff(boundaries).max()),
        'first_offset_seconds': float(elapsed.iloc[0]), 'last_offset_seconds': float(elapsed.iloc[-1]),
    }
    # Thirty bins [0,60), ... [1740,1800], using last value in each bin.
    rows['_bin'] = np.minimum((elapsed // 60).astype(int), bins - 1)
    # Choose a single actual last row, preserving its missing fields.
    steps = rows.drop_duplicates('_bin', keep='last').set_index('_bin')[SEQUENCE_FEATURES].reindex(range(bins))
    result['occupied_minute_count'] = int(rows._bin.nunique())
    sequence = steps.to_numpy(dtype=np.float32)
    return result, sequence, np.isfinite(sequence)


def prepare(input_dir, output, config_path):
    config = json.loads(config_path.read_text(encoding='utf-8'))
    contract_path = BASE / 'schema.json'
    contract = json.loads(contract_path.read_text(encoding='utf-8'))
    loaded = {name: load_table(input_dir, name, contract, config['column_mappings'])
              for name in ('trips', 'points', 'port_registry')}
    trips, points, ports = [loaded[name][0] for name in ('trips', 'points', 'port_registry')]
    if trips.empty or points.empty or ports.empty:
        raise ValueError('Templates are empty. Place real delivery files in the input directory first.')
    manifest_path = input_dir / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('delivery_ready') is not True or manifest.get('timezone') != 'UTC':
        raise ValueError('Complete manifest.json and set delivery_ready=true with timezone=UTC')
    if manifest.get('schema_version') != contract['schema_version']:
        raise ValueError('Manifest schema version differs from schema.json')
    for name in ('run_id', 'code_commit', 'port_registry_version', 'interpolation_parameters', 'cleaning_parameters'):
        if manifest.get(name) in (None, '', {}):
            raise ValueError(f'Manifest is incomplete: {name}')
    if not points.trip_id.isin(trips.trip_id).all():
        raise ValueError('Some points have no matching trip_id')
    if not trips.mmsi.str.fullmatch(r'\d{9}', na=False).all():
        raise ValueError('MMSI must be a 9-digit string')
    if not points.timestamp.notna().all():
        raise ValueError('Points contain missing timestamps')
    for name in ('course', 'heading'):
        if not (points[name].isna() | points[name].between(0, 360, inclusive='left')).all():
            raise ValueError(f'Normalize sentinel/invalid {name} to empty and add quality flags')
    if not (points.speed.isna() | points.speed.between(0, 102.2, inclusive='left')).all():
        raise ValueError('Normalize invalid, unavailable, or saturated SOG to empty with quality flags')

    registry = ports.set_index('port_id')
    groups = dict(tuple(points.groupby('trip_id', sort=False)))
    review, tabular, targets, sequences, masks = [], [], [], [], []
    for trip in trips.itertuples(index=False):
        reasons = []
        cutoff = trip.departure_time_utc + pd.Timedelta(minutes=30)
        if trip.trip_status != 'COMPLETE' or trip.route_scope != 'MARMARA_INTERNAL':
            reasons.append('incomplete_or_out_of_scope')
        if pd.isna(trip.departure_observed) or not trip.departure_observed or pd.isna(trip.arrival_observed) or not trip.arrival_observed:
            reasons.append('endpoints_not_observed')
        if pd.isna(cutoff) or pd.isna(trip.arrival_time_utc) or trip.arrival_time_utc < cutoff:
            reasons.append('full_30m_window_not_available')
        if pd.isna(trip.departure_available_at_utc) or pd.isna(cutoff) or trip.departure_available_at_utc > cutoff:
            reasons.append('departure_availability_unknown_or_late')
        if trip.quality_flags is None or trip.quality_flags:
            reasons.append('trip_quality_needs_review')
        if trip.physical_berth_verification not in config['allowed_geographic_evidence']:
            reasons.append('geographic_evidence_needs_review')
        for field in ('origin_port_id', 'destination_port_id'):
            port = getattr(trip, field)
            if pd.isna(port) or port not in registry.index:
                reasons.append(f'{field}_missing_from_registry')
                continue
            entry = registry.loc[port]
            if (entry.entity_type not in ('PORT', 'TERMINAL', 'BERTH') or pd.isna(entry.in_marmara_scope)
                    or not entry.in_marmara_scope or entry.geometry_verification not in config['allowed_geographic_evidence']):
                reasons.append(f'{field}_scope_or_evidence_unknown')
        if pd.notna(trip.origin_port_id) and trip.origin_port_id == trip.destination_port_id:
            reasons.append('same_port_return_separate_review')

        vessel = groups.get(trip.trip_id, points.iloc[:0])
        window = vessel[vessel.timestamp.between(trip.departure_time_utc, cutoff)] if pd.notna(cutoff) else vessel.iloc[:0]
        known_time = window.available_at_utc.notna() & window.available_at_utc.le(cutoff)
        coords_ok = window.latitude.between(-90, 90) & window.longitude.between(-180, 180)
        flags_ok = window.quality_flags.map(lambda value: value == [])
        sources_known = (window.is_interpolated.eq(False) |
                         (window.source_before_id.notna() & window.source_after_id.notna()))
        accepted = window[known_time & coords_ok & flags_ok & window.is_interpolated.notna() & sources_known]
        if accepted.timestamp.duplicated().any():
            reasons.append('duplicate_prefix_timestamps')
        if accepted.empty:
            reasons.append('no_usable_prefix_points')
        raw_count = int(accepted.is_interpolated.eq(False).sum())
        if raw_count == 0:
            reasons.append('no_actual_prefix_observations')
        row = {'trip_id': trip.trip_id, 'mmsi': trip.mmsi, 'prefix_end_utc': cutoff,
               'raw_point_count': raw_count, 'excluded_prefix_points': len(window)-len(accepted),
               'unknown_availability_points': int(window.available_at_utc.isna().sum()),
               'future_dependent_points': int(window.available_at_utc.gt(cutoff).sum()),
               'physical_berth_verification': trip.physical_berth_verification,
               'preparation_eligible': not reasons, 'reasons': '|'.join(sorted(set(reasons)))}
        if not accepted.empty:
            vector, sequence, mask = features(accepted, trip.departure_time_utc, 30)
            row.update({name: vector[name] for name in ('max_gap_seconds', 'occupied_minute_count', 'last_offset_seconds')})
        review.append(row)
        if reasons:
            continue
        tabular.append({'trip_id': trip.trip_id, 'origin_port_id': trip.origin_port_id, **vector})
        targets.append({'trip_id': trip.trip_id, 'destination_port_id': trip.destination_port_id,
                        'mmsi': trip.mmsi, 'departure_time_utc': trip.departure_time_utc,
                        'arrival_time_utc': trip.arrival_time_utc,
                        'physical_berth_verification': trip.physical_berth_verification})
        sequences.append(sequence)
        masks.append(mask)

    output.mkdir(parents=True, exist_ok=True)
    table = pd.DataFrame(tabular, columns=['trip_id', 'origin_port_id', *TABULAR_NUMERIC])
    labels = pd.DataFrame(targets, columns=['trip_id', 'destination_port_id', 'mmsi', 'departure_time_utc',
                                         'arrival_time_utc', 'physical_berth_verification'])
    table.to_parquet(output / 'X_tabular.parquet', index=False)
    labels.to_parquet(output / 'targets_and_groups.parquet', index=False)
    pd.DataFrame(review).to_csv(output / 'preparation_review.csv', index=False, encoding='utf-8-sig')
    np.savez_compressed(output / 'X_sequences.npz',
                        trip_ids=table.trip_id.to_numpy(dtype=str),
                        values=np.stack(sequences) if sequences else np.empty((0, 30, 5), dtype=np.float32),
                        valid_mask=np.stack(masks) if masks else np.empty((0, 30, 5), dtype=bool),
                        feature_names=np.array(SEQUENCE_FEATURES), step_end_seconds=np.arange(60, 1801, 60))
    report = {'run_id': manifest['run_id'], 'generated_at_utc': datetime.now(timezone.utc).isoformat(),
              'delivered_trips': len(trips), 'delivered_points': len(points), 'prepared_trips': len(table),
              'config': config, 'input_sha256': {name: file_sha256(path)
                                                for name, (_, path) in loaded.items()},
              'model_contract': {
                  'categorical_features': ['origin_port_id'], 'numeric_features': TABULAR_NUMERIC,
                  'excluded_from_X': ['trip_id', 'mmsi', 'destination_port_id', 'arrival_time_utc'],
                  'random_forest': 'Numeric imputation + missing indicators; one-hot origin_port_id; fit preprocessing on train only.',
                  'catboost': 'origin_port_id categorical; numeric NaN preserved; fit on train only.',
                  'lstm_gru': '30x5 sequences, valid_mask and step_end_seconds; train-fitted scaling and mask-aware handling required.',
              },
              'status': 'INPUTS_PREPARED_FOR_REVIEW_NOT_TRAINED',
              'evaluation': 'Time-based split with train arrival before test cutoff; separate unseen-MMSI test. Prefix quality thresholds pending.'}
    (output / 'preparation_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Delivered trips: {len(trips)}, prepared for review: {len(table)}. No model trained.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=BASE / 'input')
    parser.add_argument('--output', type=Path, default=BASE / 'prepared')
    parser.add_argument('--config', type=Path, default=BASE / 'config.json')
    args = parser.parse_args()
    prepare(args.input, args.output, args.config)
