import unittest
from datetime import date

from insiders import parse_form4, summarize

FORM4 = """<?xml version="1.0"?>
<ownershipDocument>
    <issuer><issuerCik>0001116942</issuerCik><issuerTradingSymbol>TTMI</issuerTradingSymbol></issuer>
    <reportingOwner>
        <reportingOwnerId><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
        <reportingOwnerRelationship>
            <isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>CEO</officerTitle>
        </reportingOwnerRelationship>
    </reportingOwner>
    <aff10b5One>0</aff10b5One>
    <nonDerivativeTable>
        <nonDerivativeTransaction>
            <transactionDate><value>2026-12-03</value></transactionDate>
            <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
            <transactionAmounts>
                <transactionShares><value>10000</value></transactionShares>
                <transactionPricePerShare><value>68.50</value></transactionPricePerShare>
                <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
            </transactionAmounts>
            <postTransactionAmounts><sharesOwnedFollowingTransaction><value>250000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
        </nonDerivativeTransaction>
        <nonDerivativeTransaction>
            <transactionDate><value>2026-12-03</value></transactionDate>
            <transactionCoding><transactionCode>F</transactionCode></transactionCoding>
            <transactionAmounts>
                <transactionShares><value>500</value></transactionShares>
                <transactionPricePerShare><value>68.50</value></transactionPricePerShare>
                <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
            </transactionAmounts>
        </nonDerivativeTransaction>
    </nonDerivativeTable>
</ownershipDocument>"""


def filing(accession, owner, transactions, plan=False, role='Director', filed='2026-12-05'):
    return {'accession': accession, 'filed': filed, 'owner': owner, 'role': role, 'plan_10b5_1': plan,
            'issuer_cik': 1, 'transactions': transactions}


def tx(code, shares, price, when='2026-12-01', acquired=None):
    return {'date': when, 'code': code, 'shares': shares, 'price': price,
            'acquired': code in ('P', 'A', 'M') if acquired is None else acquired, 'owned_after': None}


class ParseTests(unittest.TestCase):
    def test_parses_issuer_owner_role_and_transactions(self):
        parsed = parse_form4(FORM4)
        self.assertEqual((parsed['issuer_cik'], parsed['owner'], parsed['role'], parsed['plan_10b5_1']),
                         (1116942, 'Doe Jane', 'CEO', False))
        self.assertEqual(parsed['transactions'][0], {'date': '2026-12-03', 'code': 'P', 'shares': 10000.0,
                                                     'price': 68.5, 'acquired': True, 'owned_after': 250000.0})
        self.assertEqual([t['code'] for t in parsed['transactions']], ['P', 'F'])


class SummarizeTests(unittest.TestCase):
    def test_only_open_market_trades_in_the_window_count(self):
        filings = [
            filing('a1', 'Doe Jane', [tx('P', 10000, 68.5), tx('F', 500, 68.5)], role='CEO'),
            filing('a2', 'Roe John', [tx('P', 1000, 70.0, when='2026-12-02')]),
            filing('a3', 'Seller Sam', [tx('S', 2000, 75.0)]),
            filing('a4', 'Plan Pat', [tx('S', 1000, 80.0)], plan=True),
            filing('a5', 'Grant Gus', [tx('A', 5000, 0.0), tx('M', 100, 10.0)]),
            filing('a6', 'Early Ed', [tx('P', 1000, 50.0, when='2026-09-01')]),
        ]
        result = summarize(filings, today=date(2026, 12, 23))
        self.assertEqual([(b['owner'], b['value']) for b in result['buys']],
                         [('Roe John', 70000.0), ('Doe Jane', 685000.0)])
        self.assertEqual(result['buy_value'], 755000.0)
        self.assertEqual(result['buyers'], ['Doe Jane', 'Roe John'])
        self.assertTrue(result['cluster_buy'])
        self.assertEqual((result['sale_value'], result['planned_sale_value'], result['sellers']),
                         (150000.0, 80000.0, 2))

    def test_single_buyer_is_not_a_cluster(self):
        result = summarize([filing('a1', 'Doe Jane', [tx('P', 100, 10.0), tx('P', 100, 11.0)])],
                           today=date(2026, 12, 23))
        self.assertEqual((result['buy_value'], result['cluster_buy']), (2100.0, False))


if __name__ == '__main__':
    unittest.main()
