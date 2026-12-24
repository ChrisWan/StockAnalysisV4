import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import data_providers
import edgar_provider


def _q(end, value, days=91, filed=None):
    """Build a duration-typed XBRL fact entry ending on `end`."""
    end_d = date.fromisoformat(end)
    entry = {
        'start': (end_d - timedelta(days=days)).isoformat(),
        'end': end,
        'val': value,
    }
    if filed:
        entry['filed'] = filed
    return entry


def _i(end, value, filed=None):
    """Build an instant-typed XBRL fact entry."""
    entry = {'end': end, 'val': value}
    if filed:
        entry['filed'] = filed
    return entry


QUARTER_ENDS = [
    '2024-03-30', '2024-06-29', '2024-09-28', '2024-12-28',
    '2025-03-29', '2025-06-28', '2025-09-27', '2025-12-27',
    '2026-03-28',
]
REVENUES = [100.0, 110.0, 120.0, 130.0, 110.0, 121.0, 132.0, 143.0, 121.0]
NET_INCOMES = [10.0, 11.0, 12.0, 13.0, 11.0, 12.1, 13.2, 14.3, 12.1]


def build_company_facts():
    return {
        'entityName': 'Fixture Corp',
        'facts': {
            'us-gaap': {
                'Revenues': {'units': {'USD': [
                    _q(end, val) for end, val in zip(QUARTER_ENDS, REVENUES)]}},
                'NetIncomeLoss': {'units': {'USD': [
                    _q(end, val) for end, val in zip(QUARTER_ENDS, NET_INCOMES)]}},
                'NetCashProvidedByUsedInOperatingActivities': {'units': {'USD': [
                    _q(end, val + 5) for end, val in zip(QUARTER_ENDS, NET_INCOMES)]}},
                'EarningsPerShareDiluted': {'units': {'USD/shares': [
                    _q(end, 1.0) for end in QUARTER_ENDS]}},
                'StockholdersEquity': {'units': {'USD': [
                    _i(end, 200.0 + 10 * index)
                    for index, end in enumerate(QUARTER_ENDS)]}},
                'AssetsCurrent': {'units': {'USD': [_i(QUARTER_ENDS[-1], 200.0)]}},
                'LiabilitiesCurrent': {'units': {'USD': [_i(QUARTER_ENDS[-1], 100.0)]}},
            },
            'dei': {
                'EntityCommonStockSharesOutstanding': {'units': {'shares': [
                    _i(QUARTER_ENDS[-1], 1000.0)]}},
            },
        },
    }


class XbrlComputationTests(unittest.TestCase):
    def test_quarterly_series_extracts_direct_quarters(self):
        series = edgar_provider.quarterly_series(
            [_q(end, val) for end, val in zip(QUARTER_ENDS, REVENUES)])
        self.assertEqual(len(series), 9)
        self.assertEqual(series[-1][1], 121.0)

    def test_quarterly_series_derives_quarters_from_ytd_chains(self):
        # A company reporting cash flow only as fiscal-year-to-date values
        fy_start = '2025-01-01'
        entries = [
            {'start': fy_start, 'end': '2025-03-31', 'val': 50.0},
            {'start': fy_start, 'end': '2025-06-30', 'val': 105.0},
            {'start': fy_start, 'end': '2025-09-30', 'val': 165.0},
            {'start': fy_start, 'end': '2025-12-31', 'val': 230.0},
        ]
        series = dict(edgar_provider.quarterly_series(entries))
        self.assertEqual(series[date(2025, 3, 31)], 50.0)     # direct Q1
        self.assertEqual(series[date(2025, 6, 30)], 55.0)     # 105 - 50
        self.assertEqual(series[date(2025, 9, 30)], 60.0)     # 165 - 105
        self.assertEqual(series[date(2025, 12, 31)], 65.0)    # 230 - 165

    def test_quarterly_series_prefers_latest_filing_for_duplicates(self):
        entries = [
            _q('2025-03-29', 100.0, filed='2025-05-01'),
            _q('2025-03-29', 105.0, filed='2026-02-01'),  # restated later
        ]
        series = edgar_provider.quarterly_series(entries)
        self.assertEqual(series, [(date(2025, 3, 29), 105.0)])

    def test_compute_fundamentals_produces_expected_metrics(self):
        metrics = edgar_provider.compute_fundamentals(
            build_company_facts(), current_price=100.0)

        self.assertEqual(metrics['company_name'], 'Fixture Corp')
        # Latest quarter revenue 121 vs year-ago 110 -> +10%
        self.assertAlmostEqual(metrics['revenue_growth_yoy'], 0.10, places=6)
        # TTM margin: income (12.1+13.2+14.3+12.1) / revenue (121+132+143+121)
        self.assertAlmostEqual(metrics['profit_margin'], 51.7 / 517.0, places=6)
        # ROE: TTM income / latest equity (280)
        self.assertAlmostEqual(metrics['return_on_equity'], 51.7 / 280.0, places=6)
        # Earnings TTM growth: 51.7 vs 47.0 (prior four quarters: 11+12+13+11)
        self.assertAlmostEqual(metrics['earnings_growth'], (51.7 - 47.0) / 47.0, places=6)
        self.assertIn('roe_growth_yoy', metrics)
        self.assertAlmostEqual(metrics['current_ratio'], 2.0)
        # Market-based: market cap = 100 * 1000; P/E = market cap / TTM income (51.7)
        self.assertAlmostEqual(metrics['market_cap'], 100_000.0)
        self.assertAlmostEqual(metrics['pe_ratio'], 100_000.0 / 51.7, places=4)
        self.assertAlmostEqual(metrics['price_to_sales'], 100_000.0 / 517.0, places=4)
        self.assertAlmostEqual(metrics['price_to_book'], 100_000.0 / 280.0, places=4)

    def test_compute_fundamentals_without_price_skips_market_ratios(self):
        metrics = edgar_provider.compute_fundamentals(build_company_facts())
        self.assertNotIn('pe_ratio', metrics)
        self.assertNotIn('market_cap', metrics)
        self.assertIn('profit_margin', metrics)

    def test_pe_ratio_unaffected_by_split_between_filings(self):
        # Mirrors SNEX 2026: a 3-for-2 split lands after the first two quarters
        # were filed, so their EPS facts stay on the pre-split basis while later
        # quarters are reported post-split. Summing those EPS facts would give
        # 1.5 + 1.5 + 1.0 + 1.0 = 5.0 instead of the true post-split 4.0.
        ends = ['2025-03-29', '2025-06-28', '2025-09-27', '2025-12-27']
        filed = ['2025-05-01', '2025-08-01', '2025-11-01', '2026-02-01']
        facts = {
            'entityName': 'Split Corp',
            'facts': {
                'us-gaap': {
                    'NetIncomeLoss': {'units': {'USD': [
                        _q(end, 150.0, filed=f) for end, f in zip(ends, filed)]}},
                    'EarningsPerShareDiluted': {'units': {'USD/shares': [
                        _q(end, eps, filed=f)
                        for end, eps, f in zip(ends, [1.5, 1.5, 1.0, 1.0], filed)]}},
                },
                'dei': {
                    'EntityCommonStockSharesOutstanding': {'units': {'shares': [
                        _i('2025-04-30', 100.0, filed='2025-05-01'),
                        _i('2026-01-31', 150.0, filed='2026-02-01')]}},
                },
            },
        }

        metrics = edgar_provider.compute_fundamentals(facts, current_price=40.0)

        # Market cap 40 * 150 = 6000; TTM income 600 -> P/E 10 (= 40 / 4.0 post-split EPS)
        self.assertAlmostEqual(metrics['market_cap'], 6000.0)
        self.assertAlmostEqual(metrics['pe_ratio'], 10.0)

    def test_share_count_brought_onto_todays_split_basis(self):
        # SNEX: 50 shares counted 2026-02-02, then two 3-for-2 splits. A price
        # of 40 on today's basis means market cap 40 * 50 * 2.25 = 4500, not 2000.
        facts = build_company_facts()
        facts['facts']['dei']['EntityCommonStockSharesOutstanding'] = {'units': {'shares': [
            _i('2026-02-02', 50.0)]}}
        splits = [(date(2025, 3, 21), 1.5), (date(2026, 3, 20), 1.5), (date(2026, 7, 17), 1.5)]

        metrics = edgar_provider.compute_fundamentals(facts, current_price=40.0, splits=splits)

        self.assertAlmostEqual(metrics['shares_outstanding'], 112.5)
        self.assertAlmostEqual(metrics['market_cap'], 4500.0)
        self.assertAlmostEqual(metrics['pe_ratio'], 4500.0 / 51.7, places=4)

    def test_stale_share_count_skips_market_ratios(self):
        # BRK: the cover-page share count was last tagged in 2011 (Class A
        # units); pricing it at today's B-share price gave a P/E of 0.007.
        facts = build_company_facts()
        facts['facts']['dei']['EntityCommonStockSharesOutstanding'] = {'units': {'shares': [
            _i('2011-04-29', 941_481.0)]}}

        metrics = edgar_provider.compute_fundamentals(facts, current_price=582.0)

        for key in ('market_cap', 'pe_ratio', 'price_to_sales', 'price_to_book', 'shares_outstanding'):
            self.assertNotIn(key, metrics)
        self.assertAlmostEqual(metrics['profit_margin'], 51.7 / 517.0, places=6)

    def test_share_count_dated_after_latest_quarter_is_current(self):
        # Cover pages date the count weeks after the period end; that's current, not stale.
        facts = build_company_facts()
        facts['facts']['dei']['EntityCommonStockSharesOutstanding'] = {'units': {'shares': [
            _i('2026-04-24', 1000.0)]}}

        metrics = edgar_provider.compute_fundamentals(facts, current_price=100.0)

        self.assertAlmostEqual(metrics['market_cap'], 100_000.0)

    def test_split_factor_ignores_splits_on_or_before_share_count_date(self):
        splits = [(date(2026, 3, 20), 1.5), (date(2026, 7, 17), 2.0)]

        self.assertEqual(edgar_provider.split_factor_after(splits, date(2026, 3, 20)), 2.0)
        self.assertEqual(edgar_provider.split_factor_after(splits, date(2026, 8, 1)), 1.0)
        self.assertEqual(edgar_provider.split_factor_after(None, date(2026, 8, 1)), 1.0)

    def test_pe_ratio_negative_for_trailing_loss(self):
        facts = build_company_facts()
        facts['facts']['us-gaap']['NetIncomeLoss'] = {'units': {'USD': [
            _q(end, -10.0) for end in QUARTER_ENDS]}}

        metrics = edgar_provider.compute_fundamentals(facts, current_price=100.0)

        self.assertAlmostEqual(metrics['pe_ratio'], 100_000.0 / -40.0)

    def test_pick_concept_skips_concept_company_stopped_reporting(self):
        # AAPL/MU: 'Revenues' still holds facts from 2018, before ASC 606.
        us_gaap = {
            'Revenues': {'units': {'USD': [_q('2018-09-29', 62.9)]}},
            'RevenueFromContractWithCustomerExcludingAssessedTax': {'units': {'USD': [
                _q('2026-09-26', 114.5)]}},
        }

        picked = edgar_provider.pick_concept(us_gaap, edgar_provider.REVENUE_CONCEPTS, ['USD'])

        self.assertEqual(picked[0]['val'], 114.5)

    def test_pick_concept_prefers_total_revenues_when_both_current(self):
        # SNEX: the ASC 606 concept is only fee revenue, a small slice of the total.
        us_gaap = {
            'Revenues': {'units': {'USD': [_q('2026-06-30', 40193.0)]}},
            'RevenueFromContractWithCustomerExcludingAssessedTax': {'units': {'USD': [
                _q('2026-06-30', 815.0)]}},
        }

        picked = edgar_provider.pick_concept(us_gaap, edgar_provider.REVENUE_CONCEPTS, ['USD'])

        self.assertEqual(picked[0]['val'], 40193.0)

    def test_pick_concept_judges_freshness_as_of_filing_date(self):
        us_gaap = {
            'Revenues': {'units': {'USD': [_q('2018-09-29', 62.9, filed='2018-11-05')]}},
            'RevenueFromContractWithCustomerExcludingAssessedTax': {'units': {'USD': [
                _q('2019-12-28', 91.8, filed='2020-01-29')]}},
        }

        picked = edgar_provider.pick_concept(
            us_gaap, edgar_provider.REVENUE_CONCEPTS, ['USD'], as_of='2019-01-01')

        self.assertEqual(picked[0]['val'], 62.9)

    def test_stale_revenue_series_is_dropped(self):
        # JPM: its only matching revenue concept stopped in 2014, so revenue-
        # based metrics must be omitted (Yahoo's values then stay in place)
        # rather than computed from decade-old numbers.
        facts = build_company_facts()
        facts['facts']['us-gaap']['Revenues'] = {'units': {'USD': [
            _q(end, 100.0) for end in ['2014-03-31', '2014-06-30', '2014-09-30', '2014-12-31']]}}

        metrics = edgar_provider.compute_fundamentals(facts, current_price=100.0)

        self.assertNotIn('price_to_sales', metrics)
        self.assertNotIn('profit_margin', metrics)
        self.assertNotIn('revenue_growth_yoy', metrics)
        self.assertIn('return_on_equity', metrics)

    def test_compute_fundamentals_handles_empty_facts(self):
        self.assertEqual(edgar_provider.compute_fundamentals({'facts': {}}), {})


class FakeEdgar:
    name = 'edgar'

    def __init__(self, result=None, error=None):
        self.result, self.error = result, error
        self.received_price = 'unset'

    def get_fundamentals(self, symbol, current_price=None, splits=None):
        self.received_price = current_price
        self.received_splits = splits
        if self.error:
            raise self.error
        return dict(self.result)


class FakeMarket:
    name = 'yahoo'

    def __init__(self, fundamentals=None, error=None):
        self.fundamentals, self.error = fundamentals, error

    def get_fundamentals(self, symbol):
        if self.error:
            raise self.error
        return dict(self.fundamentals)


class CompositeProviderTests(unittest.TestCase):
    def test_edgar_metrics_overlay_market_base(self):
        market = FakeMarket({'pe_ratio': 99.0, 'sector': 'Technology', 'current_price': 50.0})
        edgar = FakeEdgar({'pe_ratio': 25.0, 'profit_margin': 0.1})
        provider = data_providers.CompositeProvider(edgar, market)

        merged = provider.get_fundamentals('AAPL')

        self.assertEqual(merged['pe_ratio'], 25.0)        # EDGAR wins
        self.assertEqual(merged['sector'], 'Technology')  # Yahoo-only field kept
        self.assertEqual(edgar.received_price, 50.0)      # price handed to EDGAR
        self.assertIn('edgar', merged['fundamentals_source'])
        self.assertEqual(provider.name, 'edgar+yahoo')

    def test_passes_market_split_history_to_edgar(self):
        splits = [(date(2026, 3, 20), 1.5)]
        market = FakeMarket({'current_price': 50.0})
        market.get_splits = lambda symbol: splits
        edgar = FakeEdgar({'profit_margin': 0.1})

        data_providers.CompositeProvider(edgar, market).get_fundamentals('SNEX')

        self.assertEqual(edgar.received_splits, splits)

    def test_missing_split_history_degrades_to_no_adjustment(self):
        edgar = FakeEdgar({'profit_margin': 0.1})

        data_providers.CompositeProvider(edgar, FakeMarket({'current_price': 50.0})).get_fundamentals('AAPL')

        self.assertEqual(edgar.received_splits, [])

    def test_falls_back_to_market_when_edgar_unavailable(self):
        market = FakeMarket({'pe_ratio': 99.0, 'sector': 'Technology'})
        edgar = FakeEdgar(error=LookupError('not US-listed'))
        provider = data_providers.CompositeProvider(edgar, market)

        merged = provider.get_fundamentals('SAP.DE')

        self.assertEqual(merged['pe_ratio'], 99.0)
        self.assertNotIn('fundamentals_source', merged)

    def test_edgar_only_when_market_fails(self):
        market = FakeMarket(error=RuntimeError('rate limited'))
        edgar = FakeEdgar({'profit_margin': 0.2})
        provider = data_providers.CompositeProvider(edgar, market)

        merged = provider.get_fundamentals('AAPL')

        self.assertEqual(merged['profit_margin'], 0.2)


class EarningsReleaseDatesTests(unittest.TestCase):
    def test_only_8k_item_2_02_filings_count(self):
        provider = edgar_provider.EdgarFundamentalsProvider()
        provider._ticker_map = {'MU': 723125}
        submissions = {'filings': {'recent': {
            'filingDate': ['2026-09-30', '2026-09-30', '2026-08-01', '2026-06-24', '2026-05-01'],
            'form': ['8-K', '10-K', '8-K', '8-K', '8-K/A'],
            'items': ['2.02,9.01', '', '5.02', '2.02', '2.02'],
        }}}
        requested = []
        provider._get_json = lambda url: requested.append(url) or submissions

        self.assertEqual(provider.get_earnings_release_dates('mu'), ['2026-06-24', '2026-09-30'])
        self.assertEqual(requested, ['https://data.sec.gov/submissions/CIK0000723125.json'])

    def test_composite_falls_back_to_market_when_not_in_edgar(self):
        market = FakeMarket()
        market.get_earnings_release_dates = lambda symbol: []
        edgar = FakeEdgar()
        edgar.get_earnings_release_dates = mock.Mock(side_effect=LookupError('not US-listed'))
        provider = data_providers.CompositeProvider(edgar, market)
        self.assertEqual(provider.get_earnings_release_dates('NOVO-B.CO'), [])


class RecentFilingsTests(unittest.TestCase):
    def test_filings_since_a_date_newest_first(self):
        provider = edgar_provider.EdgarFundamentalsProvider()
        provider._ticker_map = {'LITE': 1633978}
        submissions = {'filings': {'recent': {
            'accessionNumber': ['a1', 'a2', 'a3', 'a4'],
            'filingDate': ['2026-12-11', '2026-12-22', '2026-08-01', '2026-12-16'],
            'form': ['425', 'DEFM14A', '8-K', '8-K'],
            'items': ['', None, '1.01', '5.02,9.01'],
        }}}
        provider._get_json = lambda url: submissions

        self.assertEqual(provider.get_recent_filings('LITE', since='2026-12-11'), [
            {'accession': 'a2', 'form': 'DEFM14A', 'filed': '2026-12-22', 'items': ''},
            {'accession': 'a4', 'form': '8-K', 'filed': '2026-12-16', 'items': '5.02,9.01'},
            {'accession': 'a1', 'form': '425', 'filed': '2026-12-11', 'items': ''},
        ])

    def test_composite_falls_back_only_when_not_in_edgar(self):
        market = FakeMarket()
        market.get_recent_filings = lambda symbol, since=None: []
        edgar = FakeEdgar()
        edgar.get_recent_filings = mock.Mock(side_effect=LookupError('not US-listed'))
        provider = data_providers.CompositeProvider(edgar, market)
        self.assertEqual(provider.get_recent_filings('SAP.DE', since='2026-12-01'), [])

        # a network failure must surface so the digest records "unknown", not "no filings"
        edgar.get_recent_filings = mock.Mock(side_effect=ConnectionError('SEC down'))
        with self.assertRaises(ConnectionError):
            provider.get_recent_filings('LITE', since='2026-12-01')

    def test_insider_filings_keep_only_form4s_about_the_company_and_cache_them(self):
        provider = edgar_provider.EdgarFundamentalsProvider()
        provider._ticker_map = {'BRK-B': 1067983}
        submissions = {'filings': {'recent': {
            'accessionNumber': ['0001-26-1', '0001-26-2', '0001-26-3', '0001-26-4'],
            'filingDate': ['2026-12-10', '2026-12-11', '2026-12-12', '2026-08-01'],
            'form': ['4', '4', '8-K', '4'],
            'primaryDocument': ['xslF345X05/own.xml', 'xslF345X05/other.xml', 'k.htm', 'old.xml'],
            'items': ['', '', '2.02', ''],
        }}}
        provider._get_json = lambda url: submissions

        def form4(issuer_cik):
            return (f'<ownershipDocument><issuer><issuerCik>{issuer_cik:010d}</issuerCik></issuer>'
                    '<reportingOwner><reportingOwnerId><rptOwnerName>Buffett Warren</rptOwnerName>'
                    '</reportingOwnerId></reportingOwner></ownershipDocument>')

        # BRK-B's submissions also list its own Form 4s as the buyer of another company (issuer 1234)
        documents = {'own.xml': form4(1067983), 'other.xml': form4(1234)}
        fetched = []

        def fetch(url):
            fetched.append(url)
            return documents[url.rsplit('/', 1)[1]]

        provider._get_text_throttled = fetch
        with tempfile.TemporaryDirectory() as cache_dir, \
                mock.patch.object(edgar_provider.config, 'FORM4_CACHE_DIR', cache_dir):
            filings = provider.get_insider_filings('BRK-B', since='2026-12-01')
            again = provider.get_insider_filings('BRK-B', since='2026-12-01')

        self.assertEqual([(f['accession'], f['owner'], f['filed']) for f in filings],
                         [('0001-26-1', 'Buffett Warren', '2026-12-10')])
        self.assertEqual(again, filings)
        self.assertEqual(fetched, [
            'https://www.sec.gov/Archives/edgar/data/1067983/0001261/own.xml',
            'https://www.sec.gov/Archives/edgar/data/1067983/0001262/other.xml',
        ])


class AsOfFilteringTests(unittest.TestCase):
    """Point-in-time correctness: as_of must exclude facts filed later,
    including later *restatements* of a period that was already known.
    """

    def test_dedupe_latest_filed_excludes_facts_filed_after_as_of(self):
        entries = [
            _q('2025-03-29', 100.0, filed='2025-05-01'),
            _q('2025-06-28', 110.0, filed='2025-08-01'),
        ]

        result = edgar_provider._dedupe_latest_filed(entries, as_of='2025-06-01')

        self.assertEqual([e['end'] for e in result], ['2025-03-29'])

    def test_dedupe_latest_filed_excludes_entries_with_no_filed_date_when_as_of_given(self):
        entries = [_q('2025-03-29', 100.0, filed=None)]

        result = edgar_provider._dedupe_latest_filed(entries, as_of='2025-06-01')

        self.assertEqual(result, [])

    def test_dedupe_latest_filed_ignores_restatement_filed_after_as_of(self):
        # The original filing was known by as_of; a later restatement was not.
        entries = [
            _q('2025-03-29', 100.0, filed='2025-05-01'),
            _q('2025-03-29', 999.0, filed='2025-09-01'),  # restated later
        ]

        result = edgar_provider._dedupe_latest_filed(entries, as_of='2025-06-01')

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['val'], 100.0)

    def test_dedupe_latest_filed_without_as_of_uses_latest_restatement(self):
        entries = [
            _q('2025-03-29', 100.0, filed='2025-05-01'),
            _q('2025-03-29', 999.0, filed='2025-09-01'),
        ]

        result = edgar_provider._dedupe_latest_filed(entries)

        self.assertEqual(result[0]['val'], 999.0)

    def test_compute_fundamentals_as_of_hides_future_quarters(self):
        facts = build_company_facts_with_filed_dates()

        # As of right after the 2025-03-29 filing (filed ~2025-05-13), only
        # equity snapshots through that quarter exist (index 4: 200 + 10*4 = 240)
        # and TTM income is the sum of NET_INCOMES[1:5] = 11+12+13+11 = 47.
        metrics = edgar_provider.compute_fundamentals(facts, as_of='2025-05-15')
        self.assertAlmostEqual(metrics['return_on_equity'], 47.0 / 240.0, places=6)

        # The full (unrestricted) data reaches the last quarter (index 8:
        # 200 + 10*8 = 280) with TTM income NET_INCOMES[5:9] = 12.1+13.2+14.3+12.1 = 51.7 -
        # a different point-in-time answer, proving as_of actually changes the result
        # rather than just being ignored.
        full_metrics = edgar_provider.compute_fundamentals(facts)
        self.assertAlmostEqual(full_metrics['return_on_equity'], 51.7 / 280.0, places=6)
        self.assertNotAlmostEqual(metrics['return_on_equity'], full_metrics['return_on_equity'], places=3)

    def test_compute_fundamentals_as_of_accepts_date_object(self):
        from datetime import date as date_cls
        facts = build_company_facts_with_filed_dates()

        by_string = edgar_provider.compute_fundamentals(facts, as_of='2025-05-15')
        by_date = edgar_provider.compute_fundamentals(facts, as_of=date_cls(2025, 5, 15))

        self.assertEqual(by_string, by_date)

    def test_compute_fundamentals_as_of_far_in_past_returns_minimal_data(self):
        facts = build_company_facts_with_filed_dates()

        metrics = edgar_provider.compute_fundamentals(facts, as_of='2024-01-01')

        self.assertNotIn('revenue_growth_yoy', metrics)


def build_company_facts_with_filed_dates():
    """Same shape as build_company_facts(), but each quarter is 'filed'
    ~45 days after its period end, so as_of filtering has something to bite on.
    """
    def filed_for(end):
        end_d = date.fromisoformat(end)
        return (end_d + timedelta(days=45)).isoformat()

    return {
        'entityName': 'Fixture Corp',
        'facts': {
            'us-gaap': {
                'Revenues': {'units': {'USD': [
                    _q(end, val, filed=filed_for(end))
                    for end, val in zip(QUARTER_ENDS, REVENUES)]}},
                'NetIncomeLoss': {'units': {'USD': [
                    _q(end, val, filed=filed_for(end))
                    for end, val in zip(QUARTER_ENDS, NET_INCOMES)]}},
                'NetCashProvidedByUsedInOperatingActivities': {'units': {'USD': [
                    _q(end, val + 5, filed=filed_for(end))
                    for end, val in zip(QUARTER_ENDS, NET_INCOMES)]}},
                'EarningsPerShareDiluted': {'units': {'USD/shares': [
                    _q(end, 1.0, filed=filed_for(end)) for end in QUARTER_ENDS]}},
                'StockholdersEquity': {'units': {'USD': [
                    _i(end, 200.0 + 10 * index, filed=filed_for(end))
                    for index, end in enumerate(QUARTER_ENDS)]}},
                'AssetsCurrent': {'units': {'USD': [
                    _i(QUARTER_ENDS[-1], 200.0, filed=filed_for(QUARTER_ENDS[-1]))]}},
                'LiabilitiesCurrent': {'units': {'USD': [
                    _i(QUARTER_ENDS[-1], 100.0, filed=filed_for(QUARTER_ENDS[-1]))]}},
            },
            'dei': {
                'EntityCommonStockSharesOutstanding': {'units': {'shares': [
                    _i(QUARTER_ENDS[-1], 1000.0, filed=filed_for(QUARTER_ENDS[-1]))]}},
            },
        },
    }


if __name__ == '__main__':
    unittest.main()
