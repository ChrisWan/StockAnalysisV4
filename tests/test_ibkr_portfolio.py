import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import db
import holdings
import ibkr_portfolio


def contract(symbol, currency='USD', sec_type='STK', exchange='NASDAQ', primary_exchange='', local_symbol=None):
    return SimpleNamespace(
        symbol=symbol, currency=currency, secType=sec_type, exchange=exchange,
        primaryExchange=primary_exchange, localSymbol=local_symbol or symbol,
    )


def position(con, shares, avg_cost, account='U1234567'):
    return SimpleNamespace(account=account, contract=con, position=shares, avgCost=avg_cost)


class ContractMappingTests(unittest.TestCase):
    def test_us_stock_keeps_symbol(self):
        self.assertEqual(ibkr_portfolio.contract_to_symbol(contract('AAPL')), ('AAPL', None))

    def test_share_class_space_becomes_yahoo_dash(self):
        self.assertEqual(ibkr_portfolio.contract_to_symbol(contract('BRK B', exchange='NYSE')), ('BRK-B', None))

    def test_xetra_listing_gets_de_suffix(self):
        con = contract('SAP', currency='EUR', exchange='IBIS')
        self.assertEqual(ibkr_portfolio.contract_to_symbol(con), ('SAP.DE', None))

    def test_non_usd_listing_uses_exchange_ticker_not_ibkr_symbol(self):
        con = contract('XYZ1', currency='EUR', exchange='IBIS', local_symbol='XYZ')
        self.assertEqual(ibkr_portfolio.contract_to_symbol(con), ('XYZ.DE', None))

    def test_primary_exchange_takes_precedence(self):
        con = contract('OR', currency='EUR', exchange='SMART', primary_exchange='SBF')
        self.assertEqual(ibkr_portfolio.contract_to_symbol(con), ('OR.PA', None))

    def test_unknown_non_usd_exchange_is_skipped_not_guessed(self):
        symbol, reason = ibkr_portfolio.contract_to_symbol(contract('VOD', currency='GBP', exchange='LSE'))
        self.assertIsNone(symbol)
        self.assertIn('LSE', reason)

    def test_options_are_skipped(self):
        symbol, reason = ibkr_portfolio.contract_to_symbol(contract('AAPL', sec_type='OPT'))
        self.assertIsNone(symbol)
        self.assertIn('OPT', reason)


class PositionsToHoldingsTests(unittest.TestCase):
    def test_aggregates_same_symbol_across_accounts_with_weighted_cost(self):
        positions = [
            position(contract('SNEX'), 10, 50.0, account='U1'),
            position(contract('SNEX'), 30, 70.0, account='U2'),
        ]

        result, skipped = ibkr_portfolio.positions_to_holdings(positions)

        # (10*50 + 30*70) / 40 = 65
        self.assertEqual(result, [{
            'symbol': 'SNEX', 'shares': 40, 'cost_basis_per_share': 65.0, 'currency': 'USD',
        }])
        self.assertNotIn('U1', str(result))
        self.assertEqual(skipped, [])

    def test_skips_short_zero_and_costless_positions(self):
        positions = [
            position(contract('TSLA'), -5, 200.0),
            position(contract('MSFT'), 0, 300.0),
            position(contract('GIFT'), 3, 0.0),
            position(contract('AAPL 260116C00200000', sec_type='OPT'), 1, 550.0),
            position(contract('APP'), 4, 312.5),
        ]

        result, skipped = ibkr_portfolio.positions_to_holdings(positions)

        self.assertEqual([h['symbol'] for h in result], ['APP'])
        self.assertEqual([s['reason'] for s in skipped], [
            'short position', 'zero position', 'no average cost reported', 'OPT positions are not tracked',
        ])


class FakeClient:
    def __init__(self, positions):
        self.positions = positions

    def fetch_positions(self):
        return self.positions


class SyncHoldingsTests(unittest.TestCase):
    def setUp(self):
        self._original_db_file = db.DB_FILE
        self._temp_dir = tempfile.TemporaryDirectory()
        db.DB_FILE = os.path.join(self._temp_dir.name, 'test.db')

    def tearDown(self):
        db.DB_FILE = self._original_db_file
        self._temp_dir.cleanup()

    def _client(self):
        return FakeClient([
            position(contract('APP'), 10, 300.0),
            position(contract('SNEX'), 20, 60.0),
            position(contract('SAP', currency='EUR', exchange='IBIS'), 5, 210.0),
        ])

    def test_preview_does_not_write(self):
        holdings.upsert_holding('SNEX', 15, 55.0, purchase_date='2025-03-01')

        result = ibkr_portfolio.sync_holdings_from_ibkr(apply=False, client=self._client())

        self.assertFalse(result['applied'])
        self.assertEqual([p['symbol'] for p in result['add']], ['APP', 'SAP.DE'])
        self.assertEqual(result['update'][0]['symbol'], 'SNEX')
        self.assertEqual(result['update'][0]['previous_shares'], 15)
        self.assertEqual(holdings.get_holding('SNEX')['shares'], 15)
        self.assertIsNone(holdings.get_holding('APP'))

    def test_apply_sets_broker_values_and_keeps_purchase_date(self):
        holdings.upsert_holding('SNEX', 15, 55.0, purchase_date='2025-03-01')

        ibkr_portfolio.sync_holdings_from_ibkr(apply=True, client=self._client())

        snex = holdings.get_holding('SNEX')
        self.assertEqual(snex['shares'], 20)
        self.assertEqual(snex['cost_basis_per_share'], 60.0)
        self.assertEqual(snex['purchase_date'], '2025-03-01')
        self.assertEqual(holdings.get_holding('SAP.DE')['cost_basis_per_share'], 210.0)

    def test_missing_holdings_kept_unless_remove_missing(self):
        holdings.upsert_holding('ULTA', 2, 400.0)

        kept = ibkr_portfolio.sync_holdings_from_ibkr(apply=True, client=self._client())
        self.assertEqual(kept['missing'], ['ULTA'])
        self.assertEqual(kept['removed'], [])
        self.assertIsNotNone(holdings.get_holding('ULTA'))

        removed = ibkr_portfolio.sync_holdings_from_ibkr(apply=True, remove_missing=True, client=self._client())
        self.assertEqual(removed['removed'], ['ULTA'])
        self.assertIsNone(holdings.get_holding('ULTA'))

    def test_second_sync_reports_everything_unchanged(self):
        ibkr_portfolio.sync_holdings_from_ibkr(apply=True, client=self._client())

        result = ibkr_portfolio.sync_holdings_from_ibkr(apply=False, client=self._client())

        self.assertEqual(result['add'], [])
        self.assertEqual(result['update'], [])
        self.assertEqual(result['unchanged'], ['APP', 'SAP.DE', 'SNEX'])


class ConnectionErrorTests(unittest.TestCase):
    def test_unreachable_tws_raises_clear_error(self):
        client = ibkr_portfolio.IBKRPortfolioClient(host='127.0.0.1', port=1, client_id=99)

        # ib_async waits out the full connect timeout even on a refused port
        with mock.patch.object(ibkr_portfolio, 'CONNECT_TIMEOUT_SECONDS', 0.2), \
                self.assertRaises(ibkr_portfolio.IBKRConnectionError) as ctx:
            client.fetch_positions()

        self.assertIn('127.0.0.1:1', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
