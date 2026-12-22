"""Portfolio-level view of the enriched holdings: totals, weights, exposures.

Everything is converted to one base currency (USD) first, since holdings
can be quoted in several (EUR German listings next to US stocks). Several
listings of the same company (NVD.DE and NVDA) are combined into one
look-through position keyed by the analysis symbol.
"""

import logging
from collections import defaultdict

LOGGER = logging.getLogger(__name__)

BASE_CURRENCY = 'USD'
TOP_N = 5


def fx_rates_to_base(currencies, provider):
    """{currency: base-currency units per 1 unit}; unknown currencies are left out.

    Yahoo quotes London listings in pence ('GBp'), so that one is the GBP
    rate divided by 100.
    """
    rates = {}
    for currency in sorted({c for c in currencies if c}):
        if currency == BASE_CURRENCY:
            rates[currency] = 1.0
            continue
        pair_currency, divisor = ('GBP', 100.0) if currency == 'GBp' else (currency, 1.0)
        try:
            history = provider.get_price_history(f'{pair_currency}{BASE_CURRENCY}=X', days=7)
            rates[currency] = float(history['Close'].iloc[-1]) / divisor
        except Exception as error:
            LOGGER.warning("No FX rate for %s -> %s: %s", currency, BASE_CURRENCY, error)
    return rates


def _exposure(groups, total):
    rows = [
        {'name': name, 'value': round(value, 2), 'weight': round(value / total, 4)}
        for name, value in groups.items()
    ]
    return sorted(rows, key=lambda row: -row['value'])


def summarize(holdings, fx_rates):
    """Portfolio summary from enriched holdings.

    Each holding needs symbol, analysis_symbol, shares, cost_basis_per_share,
    current_price, currency and optionally company_name, sector, industry,
    rating, is_fund. Holdings without a price or FX rate are listed in
    `excluded` rather than silently valued at zero.
    """
    positions = []
    excluded = []
    for holding in holdings:
        currency = holding.get('currency') or BASE_CURRENCY
        rate = fx_rates.get(currency)
        if holding.get('current_price') is None or rate is None:
            reason = 'no current price' if holding.get('current_price') is None else f'no FX rate for {currency}'
            excluded.append({'symbol': holding['symbol'], 'reason': reason})
            continue
        value = holding['shares'] * holding['current_price'] * rate
        cost = holding['shares'] * holding['cost_basis_per_share'] * rate
        positions.append({**holding, 'value_base': value, 'cost_base': cost})

    total_value = sum(p['value_base'] for p in positions)
    total_cost = sum(p['cost_base'] for p in positions)
    if total_value <= 0:
        return {
            'base_currency': BASE_CURRENCY, 'fx_rates': fx_rates, 'total_value': 0.0,
            'total_cost': 0.0, 'unrealized_pnl': 0.0, 'unrealized_pnl_pct': None,
            'positions': [], 'companies': [], 'exposures': {}, 'concentration': None,
            'excluded': excluded,
        }

    companies = defaultdict(lambda: {'value': 0.0, 'cost': 0.0, 'listings': []})
    for position in positions:
        key = position.get('analysis_symbol') or position['symbol']
        company = companies[key]
        company['value'] += position['value_base']
        company['cost'] += position['cost_base']
        company['listings'].append(position['symbol'])
        company.setdefault('name', position.get('company_name') or key)
        company.setdefault('rating', position.get('rating'))
        company.setdefault('is_fund', bool(position.get('is_fund')))

    company_rows = sorted((
        {
            'analysis_symbol': key,
            'name': data['name'],
            'listings': sorted(data['listings']),
            'value': round(data['value'], 2),
            'weight': round(data['value'] / total_value, 4),
            'unrealized_pnl_pct': round((data['value'] / data['cost'] - 1) * 100, 2) if data['cost'] else None,
            'rating': data['rating'],
            'is_fund': data['is_fund'],
        }
        for key, data in companies.items()
    ), key=lambda row: -row['value'])

    by_sector, by_industry, by_currency, by_rating = (defaultdict(float) for _ in range(4))
    for position in positions:
        is_fund = position.get('is_fund')
        by_sector['Funds / ETFs' if is_fund else (position.get('sector') or 'Unknown')] += position['value_base']
        by_industry['Funds / ETFs' if is_fund else (position.get('industry') or 'Unknown')] += position['value_base']
        by_currency[position.get('currency') or BASE_CURRENCY] += position['value_base']
        by_rating['n/a (fund)' if is_fund else (position.get('rating') or 'Unrated')] += position['value_base']

    weights = sorted((data['value'] / total_value for data in companies.values()), reverse=True)
    herfindahl = sum(w * w for w in weights)
    return {
        'base_currency': BASE_CURRENCY,
        'fx_rates': fx_rates,
        'total_value': round(total_value, 2),
        'total_cost': round(total_cost, 2),
        'unrealized_pnl': round(total_value - total_cost, 2),
        'unrealized_pnl_pct': round((total_value / total_cost - 1) * 100, 2) if total_cost else None,
        'positions': sorted((
            {
                'symbol': p['symbol'],
                'analysis_symbol': p.get('analysis_symbol') or p['symbol'],
                'value': round(p['value_base'], 2),
                'weight': round(p['value_base'] / total_value, 4),
            } for p in positions), key=lambda row: -row['value']),
        'companies': company_rows,
        'exposures': {
            'sector': _exposure(by_sector, total_value),
            'industry': _exposure(by_industry, total_value),
            'currency': _exposure(by_currency, total_value),
            'rating': _exposure(by_rating, total_value),
        },
        'concentration': {
            'top_n': TOP_N,
            'top_n_weight': round(sum(weights[:TOP_N]), 4),
            'largest': company_rows[0]['analysis_symbol'],
            'largest_weight': company_rows[0]['weight'],
            'herfindahl': round(herfindahl, 4),
            # 1/HHI: how many equal-sized positions would be as diversified.
            'effective_positions': round(1 / herfindahl, 1),
            'company_count': len(company_rows),
        },
        'excluded': excluded,
    }
