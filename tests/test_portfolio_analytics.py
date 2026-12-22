import unittest

import pandas as pd

from portfolio_analytics import fx_rates_to_base, summarize


def holding(symbol, shares, cost, price, currency='USD', analysis=None, **extra):
    return {'symbol': symbol, 'analysis_symbol': analysis or symbol, 'shares': shares,
            'cost_basis_per_share': cost, 'current_price': price, 'currency': currency, **extra}


class FxProvider:
    def __init__(self, rates):
        self.rates = rates
        self.requested = []

    def get_price_history(self, symbol, days=300):
        self.requested.append(symbol)
        if symbol not in self.rates:
            raise ValueError('unknown pair')
        return pd.DataFrame({'Close': [0.0, self.rates[symbol]]})


class FxTests(unittest.TestCase):
    def test_rates_use_last_close_and_pence_is_hundredth_of_pound(self):
        provider = FxProvider({'EURUSD=X': 1.10, 'GBPUSD=X': 1.30})
        rates = fx_rates_to_base(['USD', 'EUR', 'GBp', 'XXX', None], provider)
        self.assertEqual(sorted(rates), ['EUR', 'GBp', 'USD'])
        self.assertEqual((rates['USD'], rates['EUR']), (1.0, 1.10))
        self.assertAlmostEqual(rates['GBp'], 0.013)
        self.assertNotIn('USDUSD=X', provider.requested)


class SummarizeTests(unittest.TestCase):
    def test_totals_weights_and_look_through_in_base_currency(self):
        holdings = [
            holding('NVDA', 10, 100.0, 150.0, sector='Technology', rating='BUY', company_name='NVIDIA'),
            # 10 x 100 EUR = 1000 EUR = 1100 USD, cost 10 x 50 EUR = 550 USD
            holding('NVD.DE', 10, 50.0, 100.0, currency='EUR', analysis='NVDA', sector='Technology', rating='BUY'),
            holding('KO', 20, 60.0, 50.0, sector='Consumer Defensive', rating='HOLD'),
        ]
        summary = summarize(holdings, {'USD': 1.0, 'EUR': 1.1})

        # values: NVDA 1500, NVD.DE 1100, KO 1000 -> 3600; costs 1000 + 550 + 1200 = 2750
        self.assertEqual(summary['total_value'], 3600.0)
        self.assertEqual(summary['total_cost'], 2750.0)
        self.assertEqual(summary['unrealized_pnl'], 850.0)
        self.assertEqual(summary['unrealized_pnl_pct'], round((3600 / 2750 - 1) * 100, 2))

        nvidia, coke = summary['companies']
        self.assertEqual(nvidia['analysis_symbol'], 'NVDA')
        self.assertEqual(nvidia['listings'], ['NVD.DE', 'NVDA'])
        self.assertEqual(nvidia['value'], 2600.0)
        self.assertEqual(nvidia['weight'], round(2600 / 3600, 4))
        self.assertEqual(coke['weight'], round(1000 / 3600, 4))

        currency = {row['name']: row['weight'] for row in summary['exposures']['currency']}
        self.assertEqual(currency, {'USD': round(2500 / 3600, 4), 'EUR': round(1100 / 3600, 4)})
        rating = {row['name']: row['value'] for row in summary['exposures']['rating']}
        self.assertEqual(rating, {'BUY': 2600.0, 'HOLD': 1000.0})

        concentration = summary['concentration']
        hhi = (2600 / 3600) ** 2 + (1000 / 3600) ** 2
        self.assertEqual(concentration['herfindahl'], round(hhi, 4))
        self.assertEqual(concentration['effective_positions'], round(1 / hhi, 1))
        self.assertEqual(concentration['largest'], 'NVDA')
        self.assertEqual(concentration['company_count'], 2)

    def test_unpriced_or_unconvertible_holdings_are_excluded_not_zeroed(self):
        holdings = [
            holding('AAPL', 1, 100.0, 200.0),
            holding('CM9.DE', 100, 3.0, None, currency='EUR'),
            holding('SAP.DE', 1, 100.0, 200.0, currency='EUR'),
        ]
        summary = summarize(holdings, {'USD': 1.0})
        self.assertEqual(summary['total_value'], 200.0)
        self.assertEqual(summary['excluded'], [
            {'symbol': 'CM9.DE', 'reason': 'no current price'},
            {'symbol': 'SAP.DE', 'reason': 'no FX rate for EUR'},
        ])

    def test_funds_get_their_own_sector_and_rating_bucket(self):
        holdings = [holding('SPY', 1, 100.0, 100.0, is_fund=True, sector=None, rating='SELL')]
        summary = summarize(holdings, {'USD': 1.0})
        self.assertEqual(summary['exposures']['sector'][0]['name'], 'Funds / ETFs')
        self.assertEqual(summary['exposures']['rating'][0]['name'], 'n/a (fund)')

    def test_empty_portfolio(self):
        summary = summarize([], {'USD': 1.0})
        self.assertEqual(summary['total_value'], 0.0)
        self.assertIsNone(summary['concentration'])


if __name__ == '__main__':
    unittest.main()
