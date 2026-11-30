"""Regression checks for prefix boundaries, row alignment and missing data."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from prepare import BASE, features, prepare, utc_column


class PreparationChecks(unittest.TestCase):
    def setUp(self):
        scratch = BASE / '.tmp-pipeline'
        scratch.mkdir(exist_ok=True)
        self.temp = TemporaryDirectory(prefix='ml-input-check-', dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.input = self.folder / 'input'
        self.input.mkdir()
        self.output = self.folder / 'prepared'
        self.contract = json.loads((BASE / 'schema.json').read_text(encoding='utf-8'))
        self.start = pd.Timestamp('2024-07-01T10:00:00Z')

    def frame(self, name, rows):
        columns = [field['name'] for field in self.contract['tables'][name]['fields']]
        return pd.DataFrame(rows).reindex(columns=columns)

    def deliver(self):
        trips, points = [], []
        for number, trip_id in enumerate(['good', 'unknown_availability']):
            trips.append(dict(trip_id=trip_id, mmsi=f'27100000{number}', origin_port_id='A', destination_port_id='B',
                              departure_time_utc=self.start, arrival_time_utc=self.start+pd.Timedelta(hours=2),
                              departure_available_at_utc=self.start, departure_observed=True, arrival_observed=True,
                              route_scope='MARMARA_INTERNAL', trip_status='COMPLETE', quality_flags=[],
                              physical_berth_verification='CANDIDATE', source_segment_ids=['segment-1']))
            for minute in (0, 10, 20, 29, 30, 35):
                time = self.start + pd.Timedelta(minutes=minute)
                points.append(dict(point_id=f'{trip_id}-{minute}', trip_id=trip_id, timestamp=time,
                                   latitude=40.9, longitude=28.7+minute*.001, speed=10., course=359.,
                                   is_interpolated=minute==29, quality_flags=[],
                                   source_before_id=f'{trip_id}-20' if minute==29 else None,
                                   source_after_id=f'{trip_id}-35' if minute==29 else None,
                                   available_at_utc=(self.start+pd.Timedelta(minutes=35) if minute==29 else time)
                                   if number==0 else pd.NaT))
        ports = [dict(port_id=port, port_name=port, entity_type='PORT', in_marmara_scope=True,
                      geometry_verification='CANDIDATE') for port in ('A', 'B')]
        for name, rows in [('trips', trips), ('points', points), ('port_registry', ports)]:
            self.frame(name, rows).to_parquet(self.input / f'{name}.parquet', index=False)
        manifest = {'schema_version': self.contract['schema_version'], 'delivery_ready': True,
                    'timezone': 'UTC', 'run_id': 'SYNTHETIC_TEST_ONLY', 'code_commit': 'synthetic',
                    'port_registry_version': 'synthetic', 'interpolation_parameters': {'method': 'linear'},
                    'cleaning_parameters': {'method': 'none'}}
        (self.input / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')

    def test_future_information_is_excluded_and_arrays_align(self):
        self.deliver()
        prepare(self.input, self.output, BASE / 'config.json')
        x = pd.read_parquet(self.output / 'X_tabular.parquet')
        labels = pd.read_parquet(self.output / 'targets_and_groups.parquet')
        audit = pd.read_csv(self.output / 'preparation_review.csv').set_index('trip_id')
        with np.load(self.output / 'X_sequences.npz', allow_pickle=False) as sequences:
            self.assertEqual(sequences['values'].shape, (1, 30, 5))
            self.assertEqual(sequences['trip_ids'].tolist(), x.trip_id.tolist())
            self.assertTrue(np.isnan(sequences['values'][0, 1]).all())
        self.assertEqual(x.trip_id.tolist(), ['good'])
        self.assertEqual(x.trip_id.tolist(), labels.trip_id.tolist())
        self.assertEqual(x.point_count.iloc[0], 4)
        self.assertEqual(x.last_offset_seconds.iloc[0], 1800)
        self.assertEqual(audit.loc['good', 'future_dependent_points'], 1)
        self.assertEqual(audit.loc['unknown_availability', 'preparation_eligible'], False)
        self.assertFalse(set(x.columns) & {'mmsi', 'destination_port_id', 'arrival_time_utc', 'anchorage_wait_min'})

    def test_sequence_does_not_take_speed_from_a_different_row(self):
        rows = pd.DataFrame({'timestamp': [self.start, self.start+pd.Timedelta(seconds=30)],
                             'latitude': [40.9, 40.91], 'longitude': [28.7, 28.71],
                             'speed': [10., np.nan], 'course': [359., 1.], 'is_interpolated': [False, False]})
        _, sequence, mask = features(rows, self.start, 30)
        self.assertTrue(np.isnan(sequence[0, 2]))
        self.assertFalse(mask[0, 2])
        self.assertGreater(sequence[0, 4], .99)

    def test_timezone_is_not_guessed(self):
        with self.assertRaisesRegex(ValueError, 'without a time zone'):
            utc_column(pd.Series(['2024-07-01T10:00:00']), 'timestamp')

    def test_duplicate_identity_is_rejected(self):
        self.deliver()
        path = self.input / 'points.parquet'
        points = pd.read_parquet(path)
        points.loc[1, 'point_id'] = points.loc[0, 'point_id']
        points.to_parquet(path, index=False)
        with self.assertRaisesRegex(ValueError, 'primary key'):
            prepare(self.input, self.output, BASE / 'config.json')


if __name__ == '__main__':
    unittest.main()
