import unittest

import filings


def raw(form, filed='2026-12-16', items='', accession='0001'):
    return {'accession': accession, 'form': form, 'filed': filed, 'items': items}


class ClassifyTests(unittest.TestCase):
    def test_8k_takes_the_most_severe_item_and_lists_all_notable_ones(self):
        notable = filings.classify(raw('8-K', items='5.02,1.01,9.01'))
        self.assertEqual(notable, {
            'accession': '0001', 'form': '8-K', 'filed': '2026-12-16', 'category': 'agreement',
            'severity': 'medium',
            'description': '8-K item 5.02 (director or officer change); item 1.01 (material agreement)',
        })

    def test_amended_form_falls_back_to_its_base_form(self):
        notable = filings.classify(raw('SC 14D9/A'))
        self.assertEqual((notable['category'], notable['severity'], notable['description']),
                         ('deal', 'high', 'SC 14D9/A (response to a tender offer)'))

    def test_routine_filings_are_ignored(self):
        for form, items in [('10-Q', ''), ('4', ''), ('DEFA14A', ''), ('8-K', '2.02,9.01'),
                            ('8-K', '7.01,9.01'), ('8-K', '')]:
            self.assertIsNone(filings.classify(raw(form, items=items)), (form, items))


class NotableFilingsTests(unittest.TestCase):
    def test_keeps_only_notable_newest_first(self):
        result = filings.notable_filings([
            raw('425', '2026-11-02', accession='a'),
            raw('10-Q', '2026-11-05', accession='b'),
            raw('DEFM14A', '2026-12-22', accession='c'),
        ])
        self.assertEqual([(n['accession'], n['category']) for n in result], [('c', 'deal'), ('a', 'deal')])


if __name__ == '__main__':
    unittest.main()
