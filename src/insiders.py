"""Insider trading from SEC Form 4: open-market buys and sells by officers and directors.

Only transaction codes P (open-market purchase) and S (open-market sale)
count. Grants, option exercises, tax withholding and gifts (A, M, F, G, ...)
say nothing about what insiders think the shares are worth. Buys are the
signal - insiders sell for many reasons - and several insiders buying in
the same window ("cluster buy") is the strongest form of it. Sales under a
pre-arranged Rule 10b5-1 plan are reported separately since they were
scheduled months ahead.
"""

import xml.etree.ElementTree as ET
from datetime import date, timedelta

WINDOW_DAYS = 90
CLUSTER_BUYERS = 2


def _text(node, path):
    found = node.find(path)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


def _number(node, path):
    value = _text(node, path)
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _role(owner):
    relation = owner.find('reportingOwnerRelationship')
    if relation is None:
        return None
    if (_text(relation, 'isOfficer') or '').lower() in ('1', 'true'):
        return _text(relation, 'officerTitle') or 'Officer'
    if (_text(relation, 'isDirector') or '').lower() in ('1', 'true'):
        return 'Director'
    if (_text(relation, 'isTenPercentOwner') or '').lower() in ('1', 'true'):
        return '10% owner'
    return _text(relation, 'otherText') or 'Other'


def parse_form4(xml_text):
    """Issuer, reporting owner(s) and non-derivative transactions of one Form 4 XML document."""
    root = ET.fromstring(xml_text)
    owners = root.findall('reportingOwner')
    transactions = []
    for row in root.findall('nonDerivativeTable/nonDerivativeTransaction'):
        transactions.append({
            'date': _text(row, 'transactionDate/value'),
            'code': _text(row, 'transactionCoding/transactionCode'),
            'shares': _number(row, 'transactionAmounts/transactionShares/value'),
            'price': _number(row, 'transactionAmounts/transactionPricePerShare/value'),
            'acquired': _text(row, 'transactionAmounts/transactionAcquiredDisposedCode/value') == 'A',
            'owned_after': _number(row, 'postTransactionAmounts/sharesOwnedFollowingTransaction/value'),
        })
    issuer_cik = _text(root, 'issuer/issuerCik')
    return {
        'issuer_cik': int(issuer_cik) if issuer_cik else None,
        'owner': '; '.join(filter(None, (_text(o, 'reportingOwnerId/rptOwnerName') for o in owners))),
        'role': _role(owners[0]) if owners else None,
        'plan_10b5_1': (_text(root, 'aff10b5One') or '').lower() in ('1', 'true'),
        'transactions': transactions,
    }


def summarize(filings, today=None, window_days=WINDOW_DAYS):
    """Open-market buys and sells in the window from parsed filings (each with accession and filed)."""
    today = today or date.today()
    cutoff = (today - timedelta(days=window_days)).isoformat()
    buys, sale_value, planned_sale_value, sellers = [], 0.0, 0.0, set()
    for filing in filings:
        for tx in filing['transactions']:
            if not tx['date'] or tx['date'] < cutoff or not tx['shares'] or not tx['price']:
                continue
            value = tx['shares'] * tx['price']
            if tx['code'] == 'P' and tx['acquired']:
                buys.append({'accession': filing['accession'], 'filed': filing['filed'],
                             'owner': filing['owner'], 'role': filing['role'], 'date': tx['date'],
                             'shares': tx['shares'], 'price': tx['price'], 'value': round(value, 2)})
            elif tx['code'] == 'S' and not tx['acquired']:
                sellers.add(filing['owner'])
                if filing['plan_10b5_1']:
                    planned_sale_value += value
                else:
                    sale_value += value
    buyers = sorted({b['owner'] for b in buys})
    return {
        'window_days': window_days,
        'buys': sorted(buys, key=lambda b: (b['date'], b['accession']), reverse=True),
        'buy_value': round(sum(b['value'] for b in buys), 2),
        'buyers': buyers,
        'cluster_buy': len(buyers) >= CLUSTER_BUYERS,
        'sale_value': round(sale_value, 2),
        'planned_sale_value': round(planned_sale_value, 2),
        'sellers': len(sellers),
    }
