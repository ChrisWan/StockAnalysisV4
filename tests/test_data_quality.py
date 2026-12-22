import unittest
from datetime import date

from data_quality import check_fundamentals, check_listing, check_position, is_us_symbol


def codes(warnings):
    return [w['code'] for w in warnings]


class ListingChecksTests(unittest.TestCase):
    def test_us_symbols_have_no_exchange_suffix(self):
        self.assertTrue(is_us_symbol('BRK-B'))
        self.assertFalse(is_us_symbol('NVD.DE'))
        self.assertFalse(is_us_symbol('NOVO-B.CO'))

    def test_etf_is_flagged_as_fund(self):
        warnings = check_listing('SPY', {'quote_type': 'ETF', 'company_name': 'SPDR S&P 500 ETF Trust'})
        self.assertEqual(codes(warnings), ['fund'])

    def test_fund_name_on_equity_and_unrelated_names(self):
        # Yahoo's CM9.DE: longName of an ETF, shortName of an unrelated company, quoteType EQUITY.
        warnings = check_listing('CM9.DE', {
            'quote_type': 'EQUITY', 'company_name': 'Amundi ETF MSCI World ex EMU UCITS ETF',
            'short_name': 'Vistance Networks', 'currency': 'EUR', 'financial_currency': 'USD',
        })
        self.assertEqual(codes(warnings), ['fund_name_on_equity', 'name_mismatch', 'foreign_listing_unmapped'])
        self.assertIn('EUR price vs USD financials', warnings[2]['message'])

    def test_related_names_are_not_a_mismatch(self):
        warnings = check_listing('NVDA', {
            'quote_type': 'EQUITY', 'company_name': 'NVIDIA Corporation', 'short_name': 'NVIDIA Corp'})
        self.assertEqual(warnings, [])

    def test_mapped_foreign_listing_is_info_only(self):
        warnings = check_listing('NVD.DE', {'quote_type': 'EQUITY', 'company_name': 'NVIDIA Corporation'},
                                 underlying_symbol='NVDA')
        self.assertEqual(codes(warnings), ['scored_via_underlying'])
        self.assertEqual(warnings[0]['severity'], 'info')


class PositionChecksTests(unittest.TestCase):
    def holding(self, cost):
        return {'symbol': 'C9F.DE', 'cost_basis_per_share': cost}

    def test_missing_price_is_an_error(self):
        warnings = check_position(self.holding(10.0), None)
        self.assertEqual(codes(warnings), ['no_price'])
        self.assertEqual(warnings[0]['severity'], 'error')

    def test_cost_far_above_price_reports_ratio_and_implied_loss(self):
        warnings = check_position(self.holding(136.90), 35.45)
        self.assertEqual(codes(warnings), ['cost_far_above_price'])
        self.assertIn('3.9x', warnings[0]['message'])   # 136.90 / 35.45 = 3.86
        self.assertIn('loss of 74%', warnings[0]['message'])

    def test_ordinary_gain_or_loss_is_fine(self):
        self.assertEqual(check_position(self.holding(100.0), 34.0), [])   # 2.9x: under the bound
        self.assertEqual(check_position(self.holding(100.0), 4000.0), [])  # 40x gain

    def test_cost_far_below_price(self):
        self.assertEqual(codes(check_position(self.holding(1.0), 60.0)), ['cost_far_below_price'])

    def test_stale_price(self):
        warnings = check_position(self.holding(10.0), 10.0, last_price_date=date(2026, 12, 1),
                                  today=date(2026, 12, 8))
        self.assertEqual(codes(warnings), ['stale_price'])
        self.assertEqual(check_position(self.holding(10.0), 10.0, last_price_date=date(2026, 12, 4),
                                        today=date(2026, 12, 8)), [])


class FundamentalsChecksTests(unittest.TestCase):
    COMPLETE = {'sector': 'Technology', 'quote_type': 'EQUITY'}

    def test_edgar_backed_plausible_metrics_pass(self):
        metrics = {**self.COMPLETE, 'fundamentals_source': 'edgar (validated, 9 metrics) + yahoo',
                   'pe_ratio': 25.0, 'revenue_growth_yoy': 0.4}
        self.assertEqual(check_fundamentals('AAPL', metrics), [])

    def test_yahoo_only_implausible_pe_and_extreme_growth(self):
        metrics = {**self.COMPLETE, 'pe_ratio': 0.007, 'revenue_growth_yoy': 2.5, 'ocf_growth_yoy': -0.5}
        self.assertEqual(codes(check_fundamentals('X', metrics)),
                         ['yahoo_only_fundamentals', 'implausible_pe', 'extreme_revenue_growth_yoy'])

    def test_negative_pe_from_losses_is_not_flagged(self):
        metrics = {**self.COMPLETE, 'fundamentals_source': 'edgar', 'pe_ratio': -131.98}
        self.assertEqual(check_fundamentals('MXL', metrics), [])

    def test_partial_yahoo_info_is_flagged(self):
        # What a 401 "Invalid Crumb" left behind: price and short name, no sector/type.
        metrics = {'company_name': 'MICROSOFT CORP', 'fundamentals_source': 'edgar (validated) + yahoo'}
        self.assertEqual(codes(check_fundamentals('MSFT', metrics)), ['incomplete_market_data'])

    def test_funds_and_missing_metrics_are_skipped(self):
        self.assertEqual(check_fundamentals('SPY', {'pe_ratio': 0.001}, is_fund=True), [])
        self.assertEqual(check_fundamentals('X', {}), [])


if __name__ == '__main__':
    unittest.main()
