import json
import os
import tempfile
import unittest
from datetime import date

import pandas as pd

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
        before = snapshot({'MU': row('HOLD', 4.8)}, '2026-12-01T09:00:00')
        now = snapshot({'MU': row('SELL', 4.2)})
        self.assertEqual(types(digest.compare(before, now, RULES, TODAY)), [('MU', 'label_change', 'high')])

    def test_label_flip_on_a_tiny_score_move_is_one_severity_lower(self):
        before = snapshot({'EAT': row('HOLD', 6.4), 'UNFI': row('BUY', 6.5), 'MU': row('HOLD', 4.6),
                           'ZETA': row('BUY', 6.6)}, '2026-12-01T09:00:00')
        now = snapshot({'EAT': row('BUY', 6.6), 'UNFI': row('HOLD', 6.4), 'MU': row('SELL', 4.4),
                        'ZETA': row('HOLD', 6.3)})
        events = digest.compare(before, now, RULES, TODAY)
        # EAT +0.2, UNFI -0.1, MU -0.2 (held, into SELL: high -> medium); ZETA -0.3 is not marginal
        self.assertEqual(types(events), [('EAT', 'label_change', 'info'), ('UNFI', 'label_change', 'info'),
                                         ('MU', 'label_change', 'medium'), ('ZETA', 'label_change', 'medium')])
        self.assertEqual(events[0]['message'],
                         'HOLD -> BUY (score 6.4 -> 6.6). Marginal: the score only crossed a label threshold.')
        self.assertEqual([e['data']['marginal'] for e in events], [True, True, True, False])

    def test_largest_single_session_move_since_the_last_digest(self):
        before = snapshot({
            'CLS': row(daily_moves={'2026-12-17': 9.0, '2026-12-18': 1.0}),
            'MU': row(daily_moves={'2026-12-18': -6.2}),
            'OLD': row(),
        }, '2026-12-19T09:00:00')
        now = snapshot({
            # 12-17 was already reported by the previous run
            'CLS': row(daily_moves={'2026-12-17': 9.0, '2026-12-18': 1.0, '2026-12-21': 8.0,
                                    '2026-12-22': -14.0}),
            'MU': row(daily_moves={'2026-12-18': -6.2, '2026-12-22': -6.9}),
            # no daily moves in the previous snapshot (saved before this rule existed)
            'OLD': row(daily_moves={'2026-12-22': -20.0}),
        })
        events = digest.compare(before, now, RULES, TODAY)
        self.assertEqual(types(events), [('CLS', 'day_move', 'high')])
        self.assertEqual(events[0]['message'],
                         '-14.0% on 2026-12-22, the largest one-day move since the last digest '
                         '(2 sessions beyond +/-7%).')
        self.assertEqual(events[0]['data']['sessions'], ['2026-12-21', '2026-12-22'])

    def test_new_sec_filings_grouped_per_category(self):
        def filing(accession, form, filed, category, severity, description):
            return {'accession': accession, 'form': form, 'filed': filed, 'category': category,
                    'severity': severity, 'description': description}
        old = filing('a1', '425', '2026-11-02', 'deal', 'high', '425 (merger communication)')
        before = snapshot({'LITE': row(held=False, filings=[old]), 'APP': row(filings=[]),
                           'OLD': row()}, '2026-12-10T09:00:00')
        now = snapshot({
            'LITE': row(held=False, filings=[
                filing('a3', 'DEFM14A', '2026-12-22', 'deal', 'high', 'DEFM14A (definitive merger proxy)'),
                filing('a2', '425', '2026-12-11', 'deal', 'high', '425 (merger communication)'), old]),
            'APP': row(filings=[
                filing('b2', '8-K', '2026-12-16', 'agreement', 'medium', '8-K item 1.01 (material agreement)'),
                # filed before the previous run: missed by that lookup, not news now
                filing('b1', 'S-3ASR', '2026-12-01', 'offering', 'info', 'S-3ASR (automatic shelf registration)')]),
            'OLD': row(filings=[filing('c1', 'NT 10-K', '2026-12-20', 'distress', 'high', 'NT 10-K')]),
        })
        events = digest.compare(before, now, RULES, TODAY)
        # LITE is only watched, so its high deal filing is reported one level lower
        self.assertEqual(types(events), [('LITE', 'filing_new', 'medium'), ('APP', 'filing_new', 'medium')])
        lite = events[0]
        self.assertEqual(lite['message'],
                         'New SEC filing: DEFM14A (definitive merger proxy) on 2026-12-22 (+1 more).')
        self.assertEqual([f['accession'] for f in lite['data']['filings']], ['a3', 'a2'])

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

    def test_deal_filing_on_record_is_flagged_for_watched_and_held(self):
        deal = {'accession': 'a3', 'form': 'DEFM14A', 'filed': '2026-12-22', 'category': 'deal',
                'severity': 'high', 'description': 'DEFM14A (definitive merger proxy)'}
        agreement = {'accession': 'b2', 'form': '8-K', 'filed': '2026-12-23', 'category': 'agreement',
                     'severity': 'medium', 'description': '8-K item 1.01 (material agreement)'}
        now = snapshot({'LITE': row(held=False, filings=[agreement, deal]), 'APP': row(filings=[agreement]),
                        'OLD': row()})
        events = [e for e in digest.attention(now, {}, RULES, today=TODAY) if e['type'] == 'pending_deal']
        self.assertEqual(types(events), [('LITE', 'pending_deal', 'medium')])
        self.assertEqual(events[0]['message'],
                         'Merger/tender filings on record (latest: DEFM14A (definitive merger proxy) on '
                         '2026-12-22); the scorecard rates the company standalone.')

    def test_falling_estimates_flagged_for_held_companies_only(self):
        now = snapshot({'MU': row(estimates=view('+1y', 9.0, change_90d=-8.0)),
                        'SMALL': row(estimates=view('+1y', 9.0, change_90d=-4.9)),
                        'WATCH': row(held=False, estimates=view('+1y', 9.0, change_90d=-20.0)),
                        'NONE': row()})
        events = [e for e in digest.attention(now, {}, RULES, today=TODAY) if e['type'] == 'estimates_falling']
        self.assertEqual(types(events), [('MU', 'estimates_falling', 'medium')])
        self.assertEqual(events[0]['message'],
                         'Analysts cut the next fiscal year EPS consensus -8.0% over 90 days (now 9.00).')

    def test_correlated_cluster_above_combined_weight_or_risk_share_limit(self):
        now = snapshot({'MU': row()})
        now['portfolio']['clusters'] = [
            {'members': ['AMZN', 'GOOGL'], 'weight': 0.26, 'risk_share': 0.25, 'avg_correlation': 0.68},
            {'members': ['MU', 'NVDA', 'TTMI'], 'weight': 0.20, 'risk_share': 0.45, 'avg_correlation': 0.73},
            {'members': ['B', 'KGC'], 'weight': 0.02, 'risk_share': 0.01, 'avg_correlation': 0.87}]
        events = [e for e in digest.attention(now, {'MU': {}}, RULES, today=TODAY)
                  if e['type'] == 'correlated_cluster']
        self.assertEqual([e['data']['members'] for e in events], [['AMZN', 'GOOGL'], ['MU', 'NVDA', 'TTMI']])
        self.assertEqual(events[1]['message'],
                         'MU, NVDA, TTMI move together (average daily-return correlation 0.73): 20.0% of the '
                         'portfolio, 45% of its daily swings (limits 25% / 40%).')


def view(period, current, ago=None, change_90d=None, up=None, down=None):
    """An estimates.summarize() result with one fiscal period; `ago` is {days: consensus then}."""
    label = {'0y': 'current fiscal year', '+1y': 'next fiscal year'}[period]
    return {'available': True, 'target_mean': None, 'analysts': 10, 'eps': {period: {
        'label': label, 'current': current, 'change_90d_pct': change_90d,
        'history': {str(h): (ago or {}).get(h) for h in (7, 30, 60, 90)}, 'up_30d': up, 'down_30d': down}}}


def buy(accession, owner, filed, value, role='Director'):
    return {'accession': accession, 'owner': owner, 'role': role, 'filed': filed, 'date': filed,
            'shares': 100.0, 'price': value / 100, 'value': value}


class AnalystAndInsiderEventTests(unittest.TestCase):
    def test_estimate_revision_over_the_horizon_since_last_run(self):
        before = snapshot({s: row(estimates=view('+1y', 10.0)) for s in ('MU', 'NVDA', 'AVGO', 'ROLL', 'APP')}
                          | {'TSM': row(held=False, estimates=view('+1y', 10.0)), 'NEW': row()},
                          '2026-12-01T09:00:00')
        now = snapshot({
            'MU': row(estimates=view('+1y', 9.0, {7: 10.0}, up=0, down=12)),
            'NVDA': row(estimates=view('+1y', 9.5, {7: 10.0})),
            'AVGO': row(estimates=view('+1y', 10.6, {7: 10.0})),
            # the fiscal year rolled over: '+1y' is a new year, its own 7-day history is flat
            'ROLL': row(estimates=view('+1y', 13.0, {7: 12.95})),
            'APP': row(estimates=view('0y', 9.6, {7: 10.0})),
            'TSM': row(held=False, estimates=view('+1y', 9.4, {7: 10.0})),
            # no estimates last run: unknown, so nothing to compare
            'NEW': row(estimates=view('+1y', 5.0, {7: 10.0})),
        })
        events = [e for e in digest.compare(before, now, RULES, TODAY) if e['type'] == 'estimates_change']
        self.assertEqual(sorted(types(events)), sorted([
            ('MU', 'estimates_change', 'high'), ('NVDA', 'estimates_change', 'medium'),
            ('AVGO', 'estimates_change', 'info'), ('TSM', 'estimates_change', 'info')]))
        mu = next(e for e in events if e['symbol'] == 'MU')
        self.assertEqual(mu['message'], 'Next fiscal year EPS consensus 9.00, -10.0% over the last 7 days; '
                                        '0 up / 12 down revisions in 30 days.')

    def test_estimate_horizon_widens_with_the_gap_between_runs(self):
        before = snapshot({'MU': row(estimates=view('+1y', 10.0))}, '2026-11-01T09:00:00')
        now = snapshot({'MU': row(estimates=view('+1y', 9.0, {7: 9.0, 30: 9.1, 60: 10.0}))})
        # 37 days since the last run -> the 60-day history
        [event] = [e for e in digest.compare(before, now, RULES, TODAY) if e['type'] == 'estimates_change']
        self.assertEqual((event['data']['horizon_days'], event['data']['pct']), (60, -10.0))

    def test_new_open_market_insider_buys(self):
        seen = buy('x1', 'Old Buyer', '2026-11-15', 50_000.0)
        before = snapshot({'MU': row(insiders={'buys': [seen]}), 'TSM': row(held=False, insiders={'buys': []}),
                           'OLD': row(insiders={'buys': []}), 'NEW': row()}, '2026-12-01T09:00:00')
        now = snapshot({
            'MU': row(insiders={'buys': [buy('x3', 'Jane Doe', '2026-12-05', 1_000_000.0, 'CEO'),
                                         buy('x2', 'John Roe', '2026-12-03', 250_000.0), seen]}),
            'TSM': row(held=False, insiders={'buys': [buy('y1', 'A Director', '2026-12-04', 80_000.0)]}),
            # filed before the last run, which missed it: not news now
            'OLD': row(insiders={'buys': [buy('z1', 'Late Filer', '2026-11-20', 90_000.0)]}),
            'NEW': row(insiders={'buys': [buy('n1', 'Someone', '2026-12-04', 90_000.0)]}),
        })
        events = [e for e in digest.compare(before, now, RULES, TODAY) if e['type'] == 'insider_buy']
        self.assertEqual(sorted(types(events)), [('MU', 'insider_buy', 'high'), ('TSM', 'insider_buy', 'info')])
        mu = next(e for e in events if e['symbol'] == 'MU')
        self.assertEqual(mu['message'], 'Open-market insider purchases of $1,250,000: Jane Doe (CEO), '
                                        'John Roe (Director) - several insiders buying.')
        self.assertEqual(mu['data']['accessions'], ['x2', 'x3'])


class DailyMovesTests(unittest.TestCase):
    def test_percent_change_per_session_keeps_only_the_last_n(self):
        closes = pd.Series([100.0, 110.0, None, 99.0, 99.0],
                           index=pd.to_datetime(['2026-12-15', '2026-12-16', '2026-12-17', '2026-12-18',
                                                 '2026-12-21']))
        # the missing close is skipped, so 12-18 compares with 12-16
        self.assertEqual(digest.daily_moves(closes, sessions=2), {'2026-12-18': -10.0, '2026-12-21': 0.0})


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
