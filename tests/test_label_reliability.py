import os
import tempfile
import unittest
from datetime import datetime, timedelta

import db
from label_reliability import (
    TrackRecordRefresh, assess, baseline, get_track_records, is_fresh, save_track_record, track_record_for,
)


def perf(count, avg, win):
    return {'count': count, 'avg_forward_return': avg, 'win_rate': win}


class AssessTests(unittest.TestCase):
    def test_baseline_is_count_weighted(self):
        # (10 x 0.04 + 30 x 0.00) / 40 = 0.01
        self.assertAlmostEqual(baseline({'BUY': perf(10, 0.04, 0.7), 'HOLD': perf(30, 0.0, 0.5)}), 0.01)

    def test_bullish_label_beating_baseline_is_supported(self):
        result = assess('BUY', {'BUY': perf(12, 0.04, 0.67), 'HOLD': perf(36, 0.0, 0.5)})
        self.assertEqual(result['verdict'], 'supported')
        self.assertEqual(result['baseline_avg_forward_return'], 0.01)
        self.assertIn('67% of the time', result['message'])

    def test_bullish_label_with_negative_average_is_contradicted(self):
        result = assess('STRONG BUY', {'STRONG BUY': perf(10, -0.02, 0.6), 'HOLD': perf(10, 0.01, 0.5)})
        self.assertEqual(result['verdict'], 'contradicted')

    def test_bullish_label_not_beating_a_rising_stock_is_mixed(self):
        result = assess('BUY', {'BUY': perf(10, 0.02, 0.6), 'HOLD': perf(10, 0.05, 0.8)})
        self.assertEqual(result['verdict'], 'mixed')

    def test_bearish_labels(self):
        history = {'SELL': perf(10, -0.03, 0.3), 'HOLD': perf(10, 0.02, 0.6)}
        self.assertEqual(assess('SELL', history)['verdict'], 'supported')
        history = {'SELL': perf(10, 0.06, 0.7), 'HOLD': perf(10, 0.02, 0.6)}
        self.assertEqual(assess('SELL', history)['verdict'], 'contradicted')

    def test_hold_is_neutral_and_rare_labels_are_insufficient(self):
        history = {'HOLD': perf(40, 0.01, 0.55), 'BUY': perf(3, 0.10, 1.0)}
        self.assertEqual(assess('HOLD', history)['verdict'], 'neutral')
        result = assess('BUY', history)
        self.assertEqual((result['verdict'], result['count']), ('insufficient', 3))
        self.assertEqual(assess('STRONG BUY', history)['count'], 0)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self._original_db_file = db.DB_FILE
        self._temp_dir = tempfile.TemporaryDirectory()
        db.DB_FILE = os.path.join(self._temp_dir.name, 'test.db')

    def tearDown(self):
        db.DB_FILE = self._original_db_file
        self._temp_dir.cleanup()

    def report(self, label_performance):
        return {'symbol': 'MU', 'profile': 'balanced', 'start_date': '2024-12-08', 'end_date': '2026-12-08',
                'steps_evaluated': 96, 'fundamentals_available': True, 'label_performance': label_performance}

    def test_save_replaces_previous_record_and_assesses_current_label(self):
        save_track_record(self.report({'BUY': perf(5, 0.0, 0.4)}))
        save_track_record(self.report({'STRONG BUY': perf(20, 0.05, 0.7), 'HOLD': perf(76, 0.01, 0.5)}))

        records = get_track_records('balanced')
        self.assertEqual(list(records), ['MU'])
        self.assertTrue(records['MU']['fundamentals_available'])

        result = track_record_for('MU', 'STRONG BUY', records)
        self.assertEqual(result['verdict'], 'supported')
        self.assertTrue(result['fresh'])
        self.assertEqual(result['window'], '2024-12-08 to 2026-12-08')
        self.assertIsNone(track_record_for('NVDA', 'BUY', records))
        self.assertEqual(get_track_records('growth'), {})

    def test_freshness(self):
        now = datetime(2026, 12, 8, 12, 0)
        self.assertTrue(is_fresh({'computed_at': (now - timedelta(days=6)).isoformat()}, now=now))
        self.assertFalse(is_fresh({'computed_at': (now - timedelta(days=7)).isoformat()}, now=now))


class RefreshJobTests(unittest.TestCase):
    def test_run_records_progress_and_failures(self):
        computed = []

        def compute(symbol, profile):
            if symbol == 'BAD':
                raise ValueError('No price history')
            computed.append((symbol, profile))

        job = TrackRecordRefresh(compute=compute)
        job._state['running'] = True
        job.run(['MU', 'BAD', 'NVDA'], 'balanced')

        status = job.status()
        self.assertEqual(computed, [('MU', 'balanced'), ('NVDA', 'balanced')])
        self.assertEqual((status['running'], status['done'], status['current']), (False, 3, None))
        self.assertEqual(status['failed'], [{'symbol': 'BAD', 'error': 'No price history'}])

    def test_second_start_while_running_is_refused(self):
        job = TrackRecordRefresh(compute=lambda symbol, profile: None)
        job._state['running'] = True
        self.assertFalse(job.start(['MU'], 'balanced'))


if __name__ == '__main__':
    unittest.main()
