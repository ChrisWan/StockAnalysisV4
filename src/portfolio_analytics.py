"""Portfolio-level view of the enriched holdings: totals, weights, exposures.

Everything is converted to one base currency (USD) first, since holdings
can be quoted in several (EUR German listings next to US stocks). Several
listings of the same company (NVD.DE and NVDA) are combined into one
look-through position keyed by the analysis symbol.
"""

import logging
import math
from collections import defaultdict

import numpy as np
import pandas as pd

LOGGER = logging.getLogger(__name__)

BASE_CURRENCY = 'USD'
TOP_N = 5
CORRELATION_SESSIONS = 120
CLUSTER_CORRELATION = 0.6
TRADING_DAYS = 252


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


def _daily_closes(series):
    series = series.dropna()
    index = pd.DatetimeIndex(series.index)
    if index.tz is not None:
        index = index.tz_localize(None)
    return pd.Series(series.to_numpy(dtype=float), index=index.normalize()).groupby(level=0).last()


def _average_linkage_clusters(corr, threshold):
    clusters = [[symbol] for symbol in corr.columns]

    def linkage(a, b):
        return float(corr.loc[a, b].to_numpy().mean())

    while len(clusters) > 1:
        best, pair = None, None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                value = linkage(clusters[i], clusters[j])
                if best is None or value > best:
                    best, pair = value, (i, j)
        if best < threshold:
            break
        i, j = pair
        clusters[i] = clusters[i] + clusters.pop(j)
    return [sorted(c) for c in clusters if len(c) > 1]


def correlation_risk(closes_by_symbol, weights, benchmark_closes, benchmark='SPY',
                     sessions=CORRELATION_SESSIONS, threshold=CLUSTER_CORRELATION):
    """Beta, volatility and groups of holdings that move together, from daily closes.

    Sector labels miss that a memory maker, a PCB maker and an optics supplier
    all trade as one AI-hardware bet; return correlation catches it. Clusters
    use average linkage: groups merge while their mean pairwise correlation is
    at least `threshold`. `risk_share` is the part of the portfolio's daily
    variance a holding or cluster accounts for - a 20% weight of beta-3 stocks
    can carry half the swings. Portfolio figures cover only holdings with
    enough history, re-weighted to 100% (`covered_weight` says how much that is).
    """
    bench = _daily_closes(benchmark_closes)
    frame = pd.DataFrame({s: _daily_closes(c) for s, c in closes_by_symbol.items() if s in weights})
    # Foreign listings and funds trade on other holidays; align on the benchmark's sessions
    frame = frame.reindex(bench.index).ffill(limit=3).tail(sessions + 1)
    bench = bench.tail(sessions + 1)
    returns = frame.pct_change(fill_method=None).iloc[1:]
    bench_returns = bench.pct_change().iloc[1:]
    enough = [s for s in returns.columns if returns[s].notna().sum() >= sessions * 0.8]
    excluded = sorted(set(weights) - set(enough))
    if not enough:
        return {'benchmark': benchmark, 'sessions': len(bench_returns), 'covered_weight': 0.0,
                'portfolio_beta': None, 'portfolio_volatility_pct': None, 'companies': [],
                'clusters': [], 'top_pairs': [], 'excluded': excluded, 'threshold': threshold}
    returns = returns[enough].fillna(0.0)
    bench_variance = float(bench_returns.var())
    annualize = math.sqrt(TRADING_DAYS)

    companies = []
    for symbol in enough:
        beta = float(returns[symbol].cov(bench_returns) / bench_variance)
        companies.append({
            'symbol': symbol,
            'weight': weights[symbol],
            'beta': round(beta, 2),
            'correlation_to_benchmark': round(float(returns[symbol].corr(bench_returns)), 2),
            'volatility_pct': round(float(returns[symbol].std()) * annualize * 100, 1),
        })
    covered = sum(weights[s] for s in enough)
    portfolio_returns = sum(returns[s] * (weights[s] / covered) for s in enough)
    portfolio_variance = float(portfolio_returns.var())

    def risk_share(members):
        # Euler decomposition: each holding's share of portfolio variance is
        # its weight times its covariance with the portfolio, over the variance
        if not portfolio_variance:
            return None
        return round(sum(weights[s] / covered * float(returns[s].cov(portfolio_returns))
                         for s in members) / portfolio_variance, 4)

    for company in companies:
        company['risk_share'] = risk_share([company['symbol']])

    corr = returns.corr()
    pairs = sorted(
        ({'a': a, 'b': b, 'correlation': round(float(corr.loc[a, b]), 2)}
         for i, a in enumerate(enough) for b in enough[i + 1:]),
        key=lambda p: -p['correlation'])
    clusters = sorted((
        {
            'members': members,
            'weight': round(sum(weights[s] for s in members), 4),
            'risk_share': risk_share(members),
            'avg_correlation': round(float(
                corr.loc[members, members].to_numpy()[np.triu_indices(len(members), 1)].mean()), 2),
        } for members in _average_linkage_clusters(corr, threshold)), key=lambda c: -c['weight'])
    return {
        'benchmark': benchmark,
        'sessions': len(bench_returns),
        'covered_weight': round(covered, 4),
        'portfolio_beta': round(float(portfolio_returns.cov(bench_returns) / bench_variance), 2),
        'portfolio_volatility_pct': round(float(portfolio_returns.std()) * annualize * 100, 1),
        'benchmark_volatility_pct': round(float(bench_returns.std()) * annualize * 100, 1),
        'companies': sorted(companies, key=lambda c: -c['weight']),
        'clusters': clusters,
        'top_pairs': pairs[:TOP_N],
        'excluded': excluded,
        'threshold': threshold,
    }
