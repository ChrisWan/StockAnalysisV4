import json
import os
import tempfile
import unittest
from datetime import date

import config
import db
import digest
import journal

RULES = dict(config.DIGEST_RULES)
TODAY = date(2026, 12, 8)


def row(label='BUY', score=7.0, prices=None, held=True, **kwargs):
    return digest.snapshot_row('Company', label, score, prices or {'MU': 100.0}, held=held,
                               watched=not held, **kwargs)


def snapshot(symbols, as_of='2026-12-08T09:00:00', total_value=1000.0):
    return {'as_of': as_of, 'symbols': symbols,
            'portfolio': {'total_value': total_value, 'base_currency': 'USD'}}


def types(events):
    return [(e['symbol'], e['type'], e['severity']) for e in events]


class CompareTests(unittest.TestCase):
    def test_no_previous_snapshot_means_no_changes(self):
        self.assertEqual(digest.compare(None, snapshot({'MU': row()}), RULES, TODAY), [])

    def test_one_step_label_change_is_medium_two_steps_high(self):
        before = snapshot({'MU': row('BUY', 7.0), 'NVDA': row('STRONG BUY', 8.2)}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row('HOLD', 6.1), 'NVDA': row('HOLD', 5.0)})
        events = digest.compare(before, now, RULES, TODAY)
        self.assertEqual(types(events), [('MU', 'label_change', 'medium'), ('NVDA', 'label_change', 'high')])
        self.assertEqual(events[0]['message'], 'BUY -> HOLD (score 7.0 -> 6.1).')
        self.assertEqual(events[1]['data']['steps'], -2)

    def test_held_stock_turning_bearish_is_high(self):
        before = snapshot({'MU': row('HOLD', 4.6)}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row('SELL', 4.4)})
        self.assertEqual(types(digest.compare(before, now, RULES, TODAY)), [('MU', 'label_change', 'high')])

    def test_score_change_only_reported_without_label_change(self):
        before = snapshot({'MU': row('BUY', 6.6), 'NVDA': row('BUY', 7.9)}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row('BUY', 7.6), 'NVDA': row('BUY', 7.0)})
        # 7.6 - 6.6 is 0.9999999999999996 in floats; scores are one-decimal values
        events = digest.compare(before, now, RULES, TODAY)
        # MU moved exactly the 1.0 threshold, NVDA only 0.9
        self.assertEqual(types(events), [('MU', 'score_change', 'medium')])

    def test_price_moves_against_threshold(self):
        before = snapshot({'MU': row(prices={'MU': 100.0}), 'NVDA': row(prices={'NVDA': 100.0}),
                           'TSM': row(prices={'TSM': 100.0})}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row(prices={'MU': 112.0}), 'NVDA': row(prices={'NVDA': 79.0}),
                        'TSM': row(prices={'TSM': 105.0})})
        events = digest.compare(before, now, RULES, TODAY)
        self.assertEqual(types(events), [('MU', 'price_move', 'medium'), ('NVDA', 'price_move', 'high')])
        self.assertEqual(events[0]['message'], 'MU +12.0% since the last digest (100.00 -> 112.00).')

    def test_new_and_resolved_warnings_ignore_info(self):
        old_warnings = [('C9F.DE', {'code': 'cost_far_above_price', 'severity': 'warning', 'message': 'cost'}),
                        ('C9F.DE', {'code': 'yahoo_only_fundamentals', 'severity': 'info', 'message': 'info'})]
        new_warnings = [('C9F.DE', {'code': 'no_price', 'severity': 'error', 'message': 'no price'})]
        before = snapshot({'C9F': row(warnings=old_warnings)}, '2026-12-01T09:00:00')
        now = snapshot({'C9F': row(warnings=new_warnings)})
        self.assertEqual(types(digest.compare(before, now, RULES, TODAY)),
                         [('C9F', 'warning_new', 'high'), ('C9F', 'warning_resolved', 'info')])

    def test_track_verdict_flip_to_contradicted_on_holding_is_high(self):
        before = snapshot({'MU': row(track_verdict='supported')}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row(track_verdict='contradicted')})
        self.assertEqual(types(digest.compare(before, now, RULES, TODAY)),
                         [('MU', 'track_verdict_change', 'high')])

    def test_earnings_date_passed_between_runs_is_reported(self):
        before = snapshot({'MU': row(next_earnings_date='2026-12-05'),
                           'NVDA': row(next_earnings_date='2026-11-20'),
                           'TSM': row(next_earnings_date='2026-12-10')}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row(next_earnings_date='2027-03-20'),
                        'NVDA': row(next_earnings_date='2027-02-25'),
                        'TSM': row(next_earnings_date='2026-12-10')})
        self.assertEqual(types(digest.compare(before, now, RULES, TODAY)),
                         [('MU', 'earnings_reported', 'medium')])

    def test_added_removed_and_closed_positions(self):
        before = snapshot({'MU': row(), 'OLD': row(), 'WATCH': row(held=False)}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row(), 'NEW': row(held=False), 'WATCH': row(held=True)})
        now['symbols']['OLD2'] = row(held=False)
        before['symbols']['OLD2'] = row(held=True)
        self.assertEqual(sorted(types(digest.compare(before, now, RULES, TODAY))), [
            ('NEW', 'added', 'info'), ('OLD', 'removed', 'info'),
            ('OLD2', 'removed', 'info'), ('WATCH', 'added', 'info'),
        ])


class AttentionTests(unittest.TestCase):
    def test_standing_conditions(self):
        now = snapshot({
            'MU': row(next_earnings_date='2026-12-15', weight=0.15),
            'C9F': row('SELL', 4.0, pnl_pct=-74.0, weight=0.01),
            'WATCH': row(held=False, next_earnings_date='2026-12-09'),
            'FUND': row(None, None, is_fund=True, weight=0.02),
            'LATER': row(next_earnings_date='2026-12-16', weight=0.05),
        })
        theses = {'MU': {'review_date': '2026-12-08'}, 'LATER': {'review_date': None}}
        events = digest.attention(now, theses, RULES, implied_moves={'MU': 14.9}, today=TODAY)
        self.assertEqual(sorted(types(events), key=str), sorted([
            ('MU', 'earnings_soon', 'medium'),
            ('MU', 'overweight', 'medium'),
            ('C9F', 'drawdown', 'medium'),
            ('C9F', 'bearish_label', 'medium'),
            ('WATCH', 'earnings_soon', 'info'),
            ('MU', 'review_due', 'medium'),
            (None, 'missing_theses', 'info'),
        ], key=str))
        by_key = {(e['symbol'], e['type']): e for e in events}
        self.assertEqual(by_key[('MU', 'earnings_soon')]['message'],
                         'Reports on 2026-12-15 (in 7 days, options imply +/-14.9%).')
        self.assertEqual(by_key[(None, 'missing_theses')]['data']['symbols'], ['C9F'])


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_db = db.DB_FILE
        db.DB_FILE = os.path.join(self.tmp.name, 'test.db')

    def tearDown(self):
        db.DB_FILE = self.original_db
        self.tmp.cleanup()

    def test_first_run_has_no_changes_and_saving_sets_the_baseline(self):
        first = digest.run(snapshot({'MU': row('BUY', 7.0)}), {}, RULES, save=True, today=TODAY)
        self.assertEqual(first['changes'], [])
        self.assertIsNone(first['previous_run'])
        self.assertEqual(first['run_id'], 1)

        second = digest.run(snapshot({'MU': row('HOLD', 6.0)}, '2026-12-15T09:00:00', total_value=1100.0),
                            {}, RULES, save=False, today=date(2026, 12, 15))
        self.assertEqual(types(second['changes']), [('MU', 'label_change', 'medium')])
        self.assertEqual(second['previous_run']['id'], 1)
        self.assertEqual(second['portfolio']['change_pct'], 10.0)
        self.assertIsNone(second['run_id'])

    def test_saving_journals_changes_on_each_symbol(self):
        digest.run(snapshot({'MU': row('BUY', 7.0)}), {}, RULES, save=True, today=TODAY)
        result = digest.run(snapshot({'MU': row('HOLD', 6.0)}, '2026-12-15T09:00:00'), {}, RULES,
                            save=True, today=date(2026, 12, 15))

        mu = journal.get_entries('MU')
        self.assertEqual([(e['author'], e['kind'], e['body']) for e in mu],
                         [('app', 'change', 'BUY -> HOLD (score 7.0 -> 6.0).')])
        self.assertEqual(mu[0]['run_id'], result['run_id'])
        self.assertEqual(mu[0]['data']['type'], 'label_change')
        portfolio = journal.get_entries(portfolio_only=True)
        self.assertEqual(portfolio[0]['kind'], 'digest')
        self.assertEqual(digest.latest_run()['result']['run_id'], result['run_id'])
        self.assertEqual([r['id'] for r in digest.list_runs()], [2, 1])

    def test_context_carries_thesis_and_recent_entries_for_flagged_symbols(self):
        journal.set_thesis('MU', 'HBM demand', 'Gross margin < 35%')
        theses = journal.get_theses()
        result = digest.run(snapshot({'MU': row(next_earnings_date='2026-12-10'), 'NVDA': row()}),
                            theses, RULES, today=TODAY)
        # NVDA only appears in the portfolio-level "missing theses" item, which carries no context
        self.assertEqual(list(result['context']), ['MU'])
        self.assertEqual(result['context']['MU']['thesis']['exit_criteria'], 'Gross margin < 35%')
        self.assertEqual(result['context']['MU']['recent_entries'][0]['body'], 'Thesis written.')

    def test_failed_symbol_keeps_its_previous_row(self):
        digest.run(snapshot({'MU': row(), 'WATCH': row(held=False)}), {}, RULES, save=True, today=TODAY)
        result = digest.run(snapshot({'MU': row()}, '2026-12-15T09:00:00'), {}, RULES, save=True,
                            today=date(2026, 12, 15), errors=[{'symbol': 'WATCH', 'error': 'timeout'}])
        self.assertEqual(result['changes'], [])
        self.assertTrue(digest.latest_run()['snapshot']['symbols']['WATCH']['stale'])


class RulesTests(unittest.TestCase):
    def test_file_overrides_defaults_and_rejects_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'rules.json')
            with open(path, 'w') as file:
                json.dump({'max_weight': 0.2}, file)
            rules = digest.load_rules(path)
            self.assertEqual(rules['max_weight'], 0.2)
            self.assertEqual(rules['earnings_days'], config.DIGEST_RULES['earnings_days'])

            with open(path, 'w') as file:
                json.dump({'max_wieght': 0.2}, file)
            with self.assertRaises(ValueError):
                digest.load_rules(path)

    def test_missing_file_gives_defaults(self):
        self.assertEqual(digest.load_rules('/nonexistent/rules.json'), config.DIGEST_RULES)


if __name__ == '__main__':
    unittest.main()
