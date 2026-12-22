import os
import tempfile
import unittest

import db
import holdings


class HoldingsTests(unittest.TestCase):
    def setUp(self):
        self._original_db_file = db.DB_FILE
        self._temp_dir = tempfile.TemporaryDirectory()
        db.DB_FILE = os.path.join(self._temp_dir.name, 'test.db')

    def tearDown(self):
        db.DB_FILE = self._original_db_file
        self._temp_dir.cleanup()

    def test_set_underlying_survives_broker_sync_and_drives_analysis_symbol(self):
        holdings.upsert_holding('NVD.DE', 10, 100.0)
        self.assertEqual(holdings.analysis_symbol(holdings.get_holding('NVD.DE')), 'NVD.DE')

        self.assertTrue(holdings.set_underlying('NVD.DE', 'NVDA'))
        holdings.set_holding('NVD.DE', 12, 105.0)
        holding = holdings.get_holding('NVD.DE')
        self.assertEqual((holding['underlying_symbol'], holding['shares']), ('NVDA', 12))
        self.assertEqual(holdings.analysis_symbol(holding), 'NVDA')

        self.assertTrue(holdings.set_underlying('NVD.DE', None))
        self.assertIsNone(holdings.get_holding('NVD.DE')['underlying_symbol'])
        self.assertFalse(holdings.set_underlying('NOPE.DE', 'X'))

    def test_upsert_creates_new_holding(self):
        result = holdings.upsert_holding('AAPL', 10, 150.0, purchase_date='2026-01-01')

        self.assertEqual(result['shares'], 10)
        self.assertEqual(result['cost_basis_per_share'], 150.0)
        self.assertEqual(result['purchase_date'], '2026-01-01')

    def test_upsert_recomputes_weighted_average_cost(self):
        holdings.upsert_holding('AAPL', 10, 100.0, purchase_date='2026-01-01')
        result = holdings.upsert_holding('AAPL', 10, 200.0)

        # (10*100 + 10*200) / 20 = 150
        self.assertEqual(result['shares'], 20)
        self.assertEqual(result['cost_basis_per_share'], 150.0)

    def test_upsert_keeps_original_purchase_date_on_topup(self):
        holdings.upsert_holding('AAPL', 10, 100.0, purchase_date='2026-01-01')
        result = holdings.upsert_holding('AAPL', 5, 120.0, purchase_date='2026-06-01')

        self.assertEqual(result['purchase_date'], '2026-01-01')

    def test_upsert_rejects_non_positive_values(self):
        with self.assertRaises(ValueError):
            holdings.upsert_holding('AAPL', 0, 100.0)
        with self.assertRaises(ValueError):
            holdings.upsert_holding('AAPL', 10, 0)

    def test_get_holdings_sorted_by_symbol(self):
        holdings.upsert_holding('MSFT', 5, 300.0)
        holdings.upsert_holding('AAPL', 10, 150.0)

        rows = holdings.get_holdings()

        self.assertEqual([row['symbol'] for row in rows], ['AAPL', 'MSFT'])

    def test_remove_holding_full(self):
        holdings.upsert_holding('AAPL', 10, 150.0)

        removed = holdings.remove_holding('AAPL')

        self.assertTrue(removed)
        self.assertIsNone(holdings.get_holding('AAPL'))

    def test_remove_holding_partial(self):
        holdings.upsert_holding('AAPL', 10, 150.0)

        holdings.remove_holding('AAPL', shares=4)

        remaining = holdings.get_holding('AAPL')
        self.assertEqual(remaining['shares'], 6)
        self.assertEqual(remaining['cost_basis_per_share'], 150.0)

    def test_remove_holding_shares_exceeding_position_removes_entirely(self):
        holdings.upsert_holding('AAPL', 10, 150.0)

        holdings.remove_holding('AAPL', shares=999)

        self.assertIsNone(holdings.get_holding('AAPL'))

    def test_remove_holding_missing_symbol_returns_false(self):
        self.assertFalse(holdings.remove_holding('NOPE'))

    def test_set_holding_overwrites_instead_of_averaging(self):
        holdings.upsert_holding('AAPL', 10, 100.0, purchase_date='2026-01-01', notes='core')

        result = holdings.set_holding('AAPL', 4, 180.0)

        self.assertEqual(result['shares'], 4)
        self.assertEqual(result['cost_basis_per_share'], 180.0)
        self.assertEqual(result['purchase_date'], '2026-01-01')
        self.assertEqual(result['notes'], 'core')

    def test_set_holding_creates_without_purchase_date(self):
        result = holdings.set_holding('MSFT', 2, 400.0)

        self.assertEqual(result['shares'], 2)
        self.assertIsNone(result['purchase_date'])

    def test_set_holding_rejects_non_positive_values(self):
        with self.assertRaises(ValueError):
            holdings.set_holding('AAPL', 0, 100.0)
        with self.assertRaises(ValueError):
            holdings.set_holding('AAPL', 1, -1.0)

    def test_plan_broker_sync_classifies_positions(self):
        current = [
            {'symbol': 'AAPL', 'shares': 10, 'cost_basis_per_share': 150.0},
            {'symbol': 'MSFT', 'shares': 5, 'cost_basis_per_share': 300.0},
            {'symbol': 'ULTA', 'shares': 2, 'cost_basis_per_share': 400.0},
        ]
        broker = [
            {'symbol': 'AAPL', 'shares': 10, 'cost_basis_per_share': 150.004},
            {'symbol': 'MSFT', 'shares': 6, 'cost_basis_per_share': 300.0},
            {'symbol': 'NVDA', 'shares': 3, 'cost_basis_per_share': 120.0},
        ]

        plan = holdings.plan_broker_sync(current, broker)

        # 0.004 cost drift is inside the 0.005 tolerance, so AAPL counts as unchanged
        self.assertEqual(plan['unchanged'], ['AAPL'])
        self.assertEqual([p['symbol'] for p in plan['update']], ['MSFT'])
        self.assertEqual(plan['update'][0]['previous_shares'], 5)
        self.assertEqual([p['symbol'] for p in plan['add']], ['NVDA'])
        self.assertEqual(plan['missing'], ['ULTA'])


if __name__ == '__main__':
    unittest.main()
