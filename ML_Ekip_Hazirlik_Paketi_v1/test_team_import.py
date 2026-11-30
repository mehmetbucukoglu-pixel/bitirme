"""Checks for the native team contract and temporal endpoint provenance."""

import unittest
from unittest.mock import patch
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from import_team import BASE, ROOT, make_preview, normalize_points, run


class TeamContractChecks(unittest.TestCase):
    def fixture(self):
        start = pd.Timestamp('2024-07-01T10:00:00Z')
        summary = pd.DataFrame([{
            'global_segment_id': '17', 'mmsi': '271000001', 'segment_category': 'PORT_TO_PORT',
            'origin_type': 'PORT', 'dest_type': 'PORT', 'origin_port_code': 'A', 'dest_port_code': 'B',
            'start_time_utc': start, 'end_time_utc': start+pd.Timedelta(hours=1),
            'duration_min': 60, 'pure_sailing_min': 60, 'anchorage_wait_min': 0}])
        points = pd.DataFrame([{
            'segment_id': '17', 'mmsi': '271000001', 'timestamp': start+pd.Timedelta(minutes=minute),
            'latitude': 40.8, 'longitude': 28.7+minute*.001, 'speed': 10, 'course': 359,
            'is_interpolated': int(minute==29), 'alpha_outlier_flag': True,
            'source_end_time_utc': start+pd.Timedelta(minutes=35 if minute==29 else minute),
        } for minute in (0, 10, 20, 29, 30, 35)])
        return summary, points

    def test_prefix_provenance_and_label_alignment(self):
        summary, points = self.fixture()
        x, y, review, sequences, masks = make_preview(summary, points, False)
        self.assertEqual(x.trip_id.tolist(), y.trip_id.tolist())
        self.assertEqual(x.point_count.iloc[0], 4)
        self.assertEqual(review.future_endpoint_points.iloc[0], 1)
        self.assertEqual(review.cleaning_causality.iloc[0], 'NOT_CERTIFIED')
        self.assertEqual(sequences[0].shape, (30, 5))
        self.assertTrue(np.isnan(sequences[0][1]).all())
        self.assertFalse(masks[0][1].any())
        self.assertFalse({'destination_port_id', 'duration_min', 'anchorage_wait_min', 'mmsi'} & set(x.columns))

    def test_mmsi_join_is_checked(self):
        summary, points = self.fixture()
        points.loc[0, 'mmsi'] = '271000002'
        with self.assertRaisesRegex(ValueError, 'MMSI mismatch'):
            make_preview(summary, points, False)

    def test_port_arrivals_by_cutoff_are_separate(self):
        summary, points = self.fixture()
        summary['end_time_utc'] = summary.start_time_utc+pd.Timedelta(minutes=30)
        x, _, review, _, _ = make_preview(summary, points, False)
        self.assertTrue(x.empty)
        self.assertIn('arrival_by_30m', review.reason.iloc[0])

    def test_unknown_provenance_and_observed_only_assertion(self):
        _, points = self.fixture()
        unknown = points.drop(columns=['is_interpolated', 'source_end_time_utc'])
        self.assertTrue(normalize_points(unknown, False)._preview_available_at.isna().all())
        self.assertTrue(normalize_points(unknown, True)._preview_available_at.notna().all())
        with self.assertRaisesRegex(ValueError, 'interpolated file'):
            normalize_points(points, True)

    def test_native_delivery_exports_align(self):
        summary, points = self.fixture()
        (ROOT / '.tmp-pipeline').mkdir(exist_ok=True)
        with TemporaryDirectory(prefix='team-import-', dir=ROOT / '.tmp-pipeline') as folder:
            folder = Path(folder)
            summary.to_csv(folder / 'marmara_segment_summary.csv', index=False)
            points.to_csv(folder / 'marmara_interpolated_trajectories.csv', index=False)
            pd.DataFrame({'port_code': ['A', 'B']}).to_csv(folder / 'Marmara_Liman_Listesi_v2.csv', index=False)
            # Synthetic repo metadata makes the export check portable.
            (folder / 'segmentasyon_ozeti.json').write_text(json.dumps({
                'toplam_gecerli_segment': 1, 'benzersiz_gemi_sayisi': 1,
                'kategori_dagilimi': {'PORT_TO_PORT': 1}}), encoding='utf-8')
            with patch('import_team.subprocess.check_output', return_value='SYNTHETIC_TEST_ONLY'):
                run(folder, folder, folder / 'out', None, False)
            x = pd.read_parquet(folder / 'out/X_tabular.parquet')
            y = pd.read_parquet(folder / 'out/targets_and_groups.parquet')
            self.assertEqual(x.trip_id.tolist(), y.trip_id.tolist())
            self.assertEqual(len(x), 1)
            report = json.loads((folder / 'out/integration_report.json').read_text(encoding='utf-8'))
            self.assertEqual(report['status'], 'RETROSPECTIVE_PREVIEW_READY')
            with np.load(folder / 'out/X_sequences.npz', allow_pickle=False) as archive:
                self.assertEqual(archive['trip_ids'].tolist(), x.trip_id.tolist())


if __name__ == '__main__':
    unittest.main()
