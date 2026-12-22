"""Plausibility checks on the data behind a holding's numbers and rating.

Each check returns warnings ({'code', 'severity', 'message'}) instead of
fixing anything: the point is to tell the user which numbers not to trust
(a wrong ticker mapping, a Yahoo-only P/E, a cost basis in the wrong
currency) before they act on them. Severity is 'error' (the number shown is
missing or meaningless), 'warning' (likely wrong, check it) or 'info'.
"""

import re
from datetime import date

FUND_QUOTE_TYPES = {'ETF', 'MUTUALFUND', 'INDEX', 'MONEYMARKET'}
FUND_NAME_PATTERN = re.compile(r'\b(ETF|UCITS|FUND|ETC|INDEX)\b', re.IGNORECASE)

# Cost far above the current price is either a real large loss or a cost
# recorded on another split/currency basis; far below is a real multi-bagger
# or the same mistake in the other direction. Bounds are loose on purpose.
COST_ABOVE_PRICE_RATIO = 3.0
COST_BELOW_PRICE_RATIO = 1 / 50

PE_MIN_PLAUSIBLE = 1.0
PE_MAX_PLAUSIBLE = 500.0
EXTREME_GROWTH = 2.0
STALE_PRICE_DAYS = 5


def is_us_symbol(symbol):
    """Yahoo marks non-US listings with an exchange suffix (NVD.DE, NOVO-B.CO)."""
    return '.' not in symbol


def _warning(code, severity, message):
    return {'code': code, 'severity': severity, 'message': message}


def _name_words(name):
    return {word for word in re.findall(r'[a-z0-9]+', (name or '').lower()) if len(word) > 2}


def check_listing(symbol, listing_metrics, underlying_symbol=None):
    """Checks on the held listing itself: identity, type, mapping."""
    warnings = []
    quote_type = (listing_metrics.get('quote_type') or '').upper()
    long_name = listing_metrics.get('company_name') or ''
    short_name = listing_metrics.get('short_name') or ''

    if quote_type in FUND_QUOTE_TYPES:
        warnings.append(_warning(
            'fund', 'info',
            f'{symbol} is a {quote_type.lower()}: the scorecard is built for single stocks, '
            'so its label and fundamentals do not apply.'))
    elif FUND_NAME_PATTERN.search(long_name) or FUND_NAME_PATTERN.search(short_name):
        warnings.append(_warning(
            'fund_name_on_equity', 'warning',
            f'Yahoo lists {symbol} as a stock but its name ("{long_name or short_name}") looks like a fund. '
            'Check that the ticker maps to the instrument you hold.'))

    if long_name and short_name and not _name_words(long_name) & _name_words(short_name):
        warnings.append(_warning(
            'name_mismatch', 'warning',
            f'Yahoo has two unrelated names for {symbol}: "{long_name}" and "{short_name}". '
            'The ticker may have been reassigned; verify the price is for your instrument.'))

    if not is_us_symbol(symbol) and quote_type not in FUND_QUOTE_TYPES:
        if underlying_symbol:
            warnings.append(_warning(
                'scored_via_underlying', 'info',
                f'Priced on {symbol}, scored via the US listing {underlying_symbol} '
                '(EDGAR fundamentals, options, earnings history).'))
        else:
            warnings.append(_warning(
                'foreign_listing_unmapped', 'warning',
                f'No US listing found for {symbol}: fundamentals are Yahoo-only and may mix '
                f'currencies ({listing_metrics.get("currency") or "?"} price vs '
                f'{listing_metrics.get("financial_currency") or "?"} financials). '
                'Set the underlying symbol if the company is US-listed.'))
    return warnings


def check_position(holding, current_price, last_price_date=None, today=None):
    """Checks on the stored position: price and cost basis."""
    warnings = []
    today = today or date.today()
    symbol = holding['symbol']
    cost = holding['cost_basis_per_share']

    if current_price is None:
        warnings.append(_warning(
            'no_price', 'error',
            f'No current price for {symbol}: market value, P&L and weights leave it out.'))
    else:
        ratio = cost / current_price if current_price else None
        if ratio is not None and ratio > COST_ABOVE_PRICE_RATIO:
            warnings.append(_warning(
                'cost_far_above_price', 'warning',
                f'Cost basis {cost:,.2f} is {ratio:.1f}x the current price {current_price:,.2f}. '
                'Either a real loss of '
                f'{(1 - 1 / ratio) * 100:.0f}%, or the cost is on another split or currency basis.'))
        elif ratio is not None and ratio < COST_BELOW_PRICE_RATIO:
            warnings.append(_warning(
                'cost_far_below_price', 'warning',
                f'Cost basis {cost:,.2f} is under 1/50 of the current price {current_price:,.2f}. '
                'Check for a split or currency mismatch in the cost.'))

    if last_price_date is not None and (today - last_price_date).days > STALE_PRICE_DAYS:
        warnings.append(_warning(
            'stale_price', 'warning',
            f'Latest price bar for {symbol} is from {last_price_date.isoformat()}.'))
    return warnings


def check_fundamentals(analysis_symbol, metrics, is_fund=False):
    """Checks on the fundamentals the scorecard used."""
    if is_fund or not metrics:
        return []
    warnings = []

    if not metrics.get('sector') or not metrics.get('quote_type'):
        warnings.append(_warning(
            'incomplete_market_data', 'warning',
            f'Yahoo returned incomplete data for {analysis_symbol} (no sector or instrument type); '
            'the sector comparison and rating may be off. Refresh to retry.'))

    source = metrics.get('fundamentals_source') or ''
    if 'edgar' not in source:
        warnings.append(_warning(
            'yahoo_only_fundamentals', 'info',
            f'Fundamentals for {analysis_symbol} are Yahoo-only (no SEC EDGAR filing data).'))

    pe = metrics.get('pe_ratio')
    # A negative P/E is a real loss, not a data error.
    if pe is not None and pe > 0 and not PE_MIN_PLAUSIBLE <= pe <= PE_MAX_PLAUSIBLE:
        warnings.append(_warning(
            'implausible_pe', 'warning',
            f'P/E of {pe:,.2f} for {analysis_symbol} is implausible; likely a share-count or '
            'currency error, so the valuation part of the score is unreliable.'))

    for key, label in (('revenue_growth_yoy', 'Revenue'), ('ocf_growth_yoy', 'Operating cash flow')):
        growth = metrics.get(key)
        if growth is not None and abs(growth) > EXTREME_GROWTH:
            warnings.append(_warning(
                f'extreme_{key}', 'info',
                f'{label} growth of {growth * 100:+,.0f}% for {analysis_symbol}: real, or a '
                'one-off/restated quarter? It weighs on the growth score either way.'))
    return warnings
