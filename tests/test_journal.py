import os
import tempfile
import unittest
from datetime import date

import db
import journal


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_db = db.DB_FILE
        db.DB_FILE = os.path.join(self.tmp.name, 'test.db')

    def tearDown(self):
        db.DB_FILE = self.original_db
        self.tmp.cleanup()

    def test_entries_are_filtered_and_newest_first(self):
        first = journal.add_entry('Bought on the dip', symbol=' mu ')
        second = journal.add_entry('Margins holding up', symbol='MU', author='claude', kind='review')
        journal.add_entry('Rebalanced', symbol=None)
        journal.add_entry('Other company', symbol='NVDA')

        self.assertEqual(first['symbol'], 'MU')
        mu = journal.get_entries('MU')
        self.assertEqual([e['id'] for e in mu], [second['id'], first['id']])
        self.assertEqual([e['body'] for e in journal.get_entries(portfolio_only=True)], ['Rebalanced'])
        self.assertEqual(len(journal.get_entries()), 4)
        self.assertEqual([e['kind'] for e in journal.get_entries(kinds=['review'])], ['review'])

    def test_entry_data_round_trips_as_json(self):
        journal.add_entry('Label moved', symbol='MU', author='app', kind='change', data={'steps': -1})
        self.assertEqual(journal.get_entries('MU')[0]['data'], {'steps': -1})

    def test_invalid_entries_are_rejected(self):
        with self.assertRaises(ValueError):
            journal.add_entry('   ')
        with self.assertRaises(ValueError):
            journal.add_entry('text', author='robot')
        with self.assertRaises(ValueError):
            journal.add_entry('text', kind='rumor')

    def test_only_entries_of_the_given_author_can_be_deleted(self):
        mine = journal.add_entry('mine', symbol='MU')
        app_entry = journal.add_entry('detected', symbol='MU', author='app', kind='change')
        journal.set_thesis('MU', 'HBM demand')
        thesis_entry = journal.get_entries('MU', kinds=['thesis'])[0]
        self.assertTrue(journal.delete_entry(mine['id']))
        self.assertFalse(journal.delete_entry(app_entry['id']))
        self.assertFalse(journal.delete_entry(thesis_entry['id']))
        self.assertEqual({e['id'] for e in journal.get_entries('MU')}, {app_entry['id'], thesis_entry['id']})

    def test_thesis_changes_are_logged_with_the_previous_version(self):
        journal.set_thesis('mu', 'HBM demand', 'Gross margin < 35%', '2027-01-15')
        journal.set_thesis('MU', 'HBM demand', 'Gross margin < 30%', '2027-01-15')

        self.assertEqual(journal.get_thesis('MU')['exit_criteria'], 'Gross margin < 30%')
        entries = journal.get_entries('MU', kinds=['thesis'])
        self.assertEqual([e['body'] for e in entries], ['Updated exit criteria.', 'Thesis written.'])
        self.assertEqual(entries[0]['data']['before']['exit_criteria'], 'Gross margin < 35%')
        self.assertEqual(entries[0]['data']['after']['exit_criteria'], 'Gross margin < 30%')

    def test_unchanged_thesis_is_not_logged_again(self):
        journal.set_thesis('MU', 'HBM demand')
        journal.set_thesis('MU', ' HBM demand ')
        self.assertEqual(len(journal.get_entries('MU')), 1)

    def test_empty_fields_clear_the_thesis(self):
        journal.set_thesis('MU', 'HBM demand')
        self.assertIsNone(journal.set_thesis('MU', '', None, ''))
        self.assertEqual(journal.get_theses(), {})
        self.assertEqual(journal.get_entries('MU')[0]['body'], 'Thesis cleared.')

    def test_invalid_review_date_is_rejected(self):
        with self.assertRaises(ValueError):
            journal.set_thesis('MU', 'x', review_date='15.01.2027')

    def test_reviews_due_oldest_first(self):
        theses = {
            'MU': {'review_date': '2026-12-01'},
            'NVDA': {'review_date': '2026-11-01'},
            'TSM': {'review_date': '2027-01-01'},
            'AMZN': {'review_date': None},
        }
        self.assertEqual(journal.reviews_due(theses, today=date(2026, 12, 8)), ['NVDA', 'MU'])


if __name__ == '__main__':
    unittest.main()
