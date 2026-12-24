import unittest
from datetime import date

from estimates import revision_pct, summarize


def trend(current, d7, d30, d60, d90):
    return {'current': current, '7daysAgo': d7, '30daysAgo': d30, '60daysAgo': d60, '90daysAgo': d90}


RAW = {
    'eps_trend': {
        '0q': trend(1.20, 1.20, 1.10, 1.00, 1.00),
        '0y': trend(5.00, 5.00, 5.00, 4.80, 4.00),
        '+1y': trend(8.336, 8.336, 8.336, 6.8925, 6.8925),
    },
    'eps_revisions': {'+1y': {'upLast7days': 0, 'upLast30days': 2, 'downLast30days': 1, 'downLast7Days': 0}},
    'price_targets': {'current': 69.85, 'high': 236.0, 'low': 122.0, 'mean': 176.2, 'median': 165.0},
    'analysts': 5,
    'actions': [
        {'date': '2026-12-01', 'firm': 'Truist', 'action': 'main', 'to_grade': 'Buy'},
        {'date': '2026-08-01', 'firm': 'Old', 'action': 'init', 'to_grade': 'Hold'},
    ],
}


class SummarizeTests(unittest.TestCase):
    def test_next_year_consensus_drives_the_trend(self):
        view = summarize(RAW, current_price=69.85, today=date(2026, 12, 23))
        nxt = view['eps']['+1y']
        # 8.336 / 6.8925 - 1 = 20.94%
        self.assertEqual((nxt['change_30d_pct'], nxt['change_90d_pct']), (0.0, 20.9))
        self.assertEqual((nxt['up_30d'], nxt['down_30d']), (2, 1))
        self.assertEqual(view['revision_trend'], 'rising')
        self.assertEqual(view['revision_basis'], 'next fiscal year EPS consensus over 90 days')
        # 176.2 / 69.85 - 1 = 152.25%
        self.assertEqual(view['target_upside_pct'], 152.3)
        self.assertEqual([a['firm'] for a in view['recent_actions']], ['Truist'])

    def test_falls_back_to_this_year_and_uses_abs_for_losses(self):
        raw = {'eps_trend': {'0y': trend(-1.0, -1.0, -1.5, -2.0, -2.0)}}
        view = summarize(raw)
        # a loss shrinking from -2.00 to -1.00 is an upward revision of +50%
        self.assertEqual(view['eps']['0y']['change_90d_pct'], 50.0)
        self.assertEqual(view['revision_trend'], 'rising')
        self.assertIsNone(view['target_upside_pct'])

    def test_small_moves_are_flat_and_missing_data_is_unavailable(self):
        flat = summarize({'eps_trend': {'+1y': trend(10.2, 10.2, 10.1, 10.0, 10.0)}})
        self.assertEqual(flat['revision_trend'], 'flat')
        empty = summarize({})
        self.assertEqual((empty['available'], empty['revision_trend'], empty['eps']), (False, None, {}))

    def test_revision_uses_the_shortest_horizon_covering_the_gap(self):
        entry = summarize(RAW)['eps']['0y']
        self.assertEqual(revision_pct(entry, 7), (0.0, 7))
        self.assertEqual(revision_pct(entry, 8), (0.0, 30))
        # 5.00 / 4.80 - 1 = 4.17%
        self.assertEqual(revision_pct(entry, 45), (4.2, 60))
        self.assertEqual(revision_pct(entry, 400), (25.0, 90))


if __name__ == '__main__':
    unittest.main()
