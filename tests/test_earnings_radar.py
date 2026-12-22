import unittest
from datetime import date

import pandas as pd

from earnings_radar import build_radar, past_reactions, reaction_stats


def closes(values_by_day):
    return pd.Series(list(values_by_day.values()), index=pd.to_datetime(list(values_by_day)))


class PastReactionsTests(unittest.TestCase):
    def test_move_is_close_before_release_day_to_close_after_it(self):
        close = closes({
            '2026-03-16': 100.0, '2026-03-17': 102.0,   # last close before the 03-18 release
            '2026-03-18': 90.0,                          # release day itself is skipped
            '2026-03-19': 91.8,                          # first close after: 91.8 / 102 - 1 = -10%
        })
        self.assertEqual(past_reactions(['2026-03-18'], close), [{'date': '2026-03-18', 'move_pct': -10.0}])

    def test_releases_outside_the_price_history_are_skipped_and_limit_keeps_latest(self):
        close = closes({'2026-01-05': 10.0, '2026-01-07': 11.0, '2026-01-09': 12.1, '2026-01-12': 12.1})
        reactions = past_reactions(['2025-06-01', '2026-01-06', '2026-01-08', '2026-01-12'], close, limit=1)
        self.assertEqual(reactions, [{'date': '2026-01-08', 'move_pct': 10.0}])

    def test_timezone_aware_index(self):
        close = closes({'2026-03-17': 100.0, '2026-03-19': 105.0})
        close.index = close.index.tz_localize('America/New_York')
        self.assertEqual(past_reactions(['2026-03-18'], close)[0]['move_pct'], 5.0)

    def test_stats(self):
        stats = reaction_stats([{'move_pct': -10.0}, {'move_pct': 4.0}, {'move_pct': 1.0}])
        self.assertEqual(stats, {'count': 3, 'avg_abs_move_pct': 5.0, 'max_abs_move_pct': 10.0, 'down_count': 1})
        self.assertIsNone(reaction_stats([]))


class RadarProvider:
    def __init__(self, calendars, implied=None, releases=None, history=None):
        self.calendars = calendars
        self.implied = implied or {}
        self.releases = releases or {}
        self.history = history

    def get_earnings_calendar(self, symbol):
        return self.calendars.get(symbol, {})

    def get_implied_move(self, symbol, after_date):
        return self.implied.get(symbol)

    def get_earnings_release_dates(self, symbol):
        return self.releases.get(symbol, [])

    def get_price_history(self, symbol, days=300):
        return pd.DataFrame({'Close': self.history})


class BuildRadarTests(unittest.TestCase):
    def test_window_impact_and_fallback_to_historical_moves(self):
        companies = [
            {'analysis_symbol': 'MU', 'weight': 0.10, 'listings': ['MU']},
            {'analysis_symbol': 'CCL', 'weight': 0.02, 'listings': ['CCL']},
            {'analysis_symbol': 'AAPL', 'weight': 0.30, 'listings': ['APC.DE']},   # outside window
            {'analysis_symbol': 'ANT', 'weight': 0.05, 'listings': ['ANT']},       # no date
            {'analysis_symbol': 'SPY', 'weight': 0.20, 'is_fund': True},
        ]
        provider = RadarProvider(
            calendars={
                'MU': {'next_earnings_date': '2026-12-17'},
                'CCL': {'next_earnings_date': '2026-12-18'},
                'AAPL': {'next_earnings_date': '2027-01-29'},
            },
            implied={'MU': {'implied_move_pct': 15.0}},
            releases={'CCL': ['2026-09-29']},
            history=closes({'2026-09-26': 100.0, '2026-09-30': 108.0}),
        )
        radar = build_radar(companies, provider, window_days=21, today=date(2026, 12, 8))

        self.assertEqual([e['analysis_symbol'] for e in radar['upcoming']], ['MU', 'CCL'])
        mu, ccl = radar['upcoming']
        self.assertEqual((mu['days_until'], mu['expected_move_basis'], mu['portfolio_impact_pct']), (9, 'options', 1.5))
        self.assertEqual((ccl['expected_move_basis'], ccl['expected_move_pct'], ccl['portfolio_impact_pct']),
                         ('history', 8.0, 0.16))
        self.assertEqual(radar['weight_reporting'], 0.12)
        self.assertEqual(radar['combined_impact_pct'], 1.66)
        self.assertEqual(radar['no_date'], [{'analysis_symbol': 'ANT', 'reason': 'no earnings date'}])


if __name__ == '__main__':
    unittest.main()
