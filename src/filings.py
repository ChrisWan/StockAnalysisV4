"""Which SEC filings deserve a digest line.

Classifies a company's recent EDGAR filings by form type and 8-K item code
into a few event categories (deal, agreement, dilution, distress, ...).
Routine filings are ignored on purpose: 10-K/10-Q, proxies, Form 4/144, and
8-K items 2.02 (earnings, covered by the earnings radar), 7.01, 8.01 and 9.01.
The generic items say nothing without reading the document, so an event
announced only under them - e.g. EZPW's 2026-12-21 convertible-note
redemption, filed as 7.01 - is not caught here.
"""

SEVERITY_RANK = {'info': 0, 'medium': 1, 'high': 2}

FORM_EVENTS = {
    'DEFM14A': ('deal', 'high', 'definitive merger proxy'),
    'PREM14A': ('deal', 'high', 'preliminary merger proxy'),
    'DEFM14C': ('deal', 'high', 'merger information statement'),
    'PREM14C': ('deal', 'high', 'preliminary merger information statement'),
    'S-4': ('deal', 'high', 'registration of shares for a merger'),
    '425': ('deal', 'high', 'merger communication'),
    'SC TO-T': ('deal', 'high', 'third-party tender offer'),
    'SC 14D9': ('deal', 'high', 'response to a tender offer'),
    'SC 13E3': ('deal', 'high', 'going-private transaction'),
    'SC 13D': ('activist_stake', 'medium', 'active >5% stake'),
    'SCHEDULE 13D': ('activist_stake', 'medium', 'active >5% stake'),
    'NT 10-K': ('distress', 'high', 'late annual report'),
    'NT 10-Q': ('distress', 'high', 'late quarterly report'),
    'NT 20-F': ('distress', 'high', 'late annual report'),
    'S-1': ('offering', 'info', 'registration of new securities'),
    'S-3': ('offering', 'info', 'shelf registration'),
    'S-3ASR': ('offering', 'info', 'automatic shelf registration'),
    'F-3': ('offering', 'info', 'shelf registration'),
    '424B5': ('offering', 'info', 'prospectus supplement for an offering'),
    '424B7': ('offering', 'info', 'resale prospectus for selling holders'),
    '10-K/A': ('amended_report', 'info', 'amended annual report'),
    '10-Q/A': ('amended_report', 'info', 'amended quarterly report'),
}

ITEM_EVENTS = {
    '1.01': ('agreement', 'medium', 'material agreement'),
    '1.02': ('agreement', 'medium', 'material agreement terminated'),
    '1.03': ('distress', 'high', 'bankruptcy or receivership'),
    '2.01': ('agreement', 'medium', 'acquisition or disposal completed'),
    '2.03': ('financing', 'info', 'new debt obligation'),
    '2.04': ('distress', 'high', 'debt acceleration triggered'),
    '2.06': ('impairment', 'medium', 'material impairment'),
    '3.01': ('distress', 'high', 'delisting notice'),
    '3.02': ('dilution', 'medium', 'unregistered sale of shares'),
    '3.03': ('dilution', 'medium', 'shareholder rights modified'),
    '4.01': ('audit', 'medium', 'auditor change'),
    '4.02': ('audit', 'high', 'prior financials no longer reliable'),
    '5.01': ('deal', 'high', 'change in control'),
    '5.02': ('management', 'info', 'director or officer change'),
}


def _form_event(form):
    if form in FORM_EVENTS:
        return FORM_EVENTS[form]
    if form.endswith('/A'):
        return FORM_EVENTS.get(form[:-2])
    return None


def classify(filing):
    """One raw filing ({accession, form, filed, items}) -> notable filing, or None."""
    form = filing['form']
    events = []
    if form in ('8-K', '8-K/A'):
        items = [item.strip() for item in (filing.get('items') or '').split(',')]
        events = [(ITEM_EVENTS[item], f'item {item}') for item in items if item in ITEM_EVENTS]
    else:
        event = _form_event(form)
        if event:
            events = [(event, None)]
    if not events:
        return None
    (category, severity, _), _ = max(events, key=lambda e: SEVERITY_RANK[e[0][1]])
    details = '; '.join(f'{label} ({event[2]})' if label else event[2] for event, label in events)
    return {
        'accession': filing['accession'],
        'form': form,
        'filed': filing['filed'],
        'category': category,
        'severity': severity,
        'description': f'{form} {details}' if form.startswith('8-K') else f'{form} ({details})',
    }


def notable_filings(filings):
    """The notable ones among raw filings, newest first."""
    notable = [n for n in (classify(f) for f in filings) if n]
    return sorted(notable, key=lambda n: n['filed'], reverse=True)
