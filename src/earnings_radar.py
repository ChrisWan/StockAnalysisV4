"""Upcoming earnings across the portfolio, sized by what they could move.

For each company reporting within the window: the date, how the stock
reacted to its past reports (from SEC 8-K item 2.02 filing dates), what the
options market prices in (ATM straddle), and that move times the company's
portfolio weight - the part of the whole portfolio riding on that report.
"""

import logging
from datetime import date

import pandas as pd

LOGGER = logging.getLogger(__name__)

DEFAULT_WINDOW_DAYS = 21
REACTION_HISTORY = 8
PRICE_HISTORY_DAYS = 3 * 365


def past_reactions(release_dates, close, limit=REACTION_HISTORY):
    """Close before the release day -> close after it, for the latest `limit` releases.

    The two-day window covers both before-the-open and after-the-close
    reporters without knowing which one a company is.
    """
    if close is None or close.empty:
        return []
    close = close.copy()
    index = pd.DatetimeIndex(close.index)
    close.index = (index.tz_localize(None) if index.tz is not None else index).normalize()

    reactions = []
    for release in release_dates:
        day = pd.Timestamp(release)
        before = close[close.index < day]
        after = close[close.index > day]
        if before.empty or after.empty:
            continue
        reactions.append({
            'date': release,
            'move_pct': round((float(after.iloc[0]) / float(before.iloc[-1]) - 1) * 100, 1),
        })
    return reactions[-limit:]


def reaction_stats(reactions):
    if not reactions:
        return None
    moves = [r['move_pct'] for r in reactions]
    return {
        'count': len(moves),
        'avg_abs_move_pct': round(sum(abs(m) for m in moves) / len(moves), 1),
        'max_abs_move_pct': round(max(abs(m) for m in moves), 1),
        'down_count': sum(1 for m in moves if m < 0),
    }


def _company_radar_entry(company, provider, window_days, today, calendar_for):
    symbol = company['analysis_symbol']
    calendar = calendar_for(symbol) or {}
    next_date = calendar.get('next_earnings_date')
    if not next_date:
        return None, 'no earnings date'
    days_until = (date.fromisoformat(next_date) - today).days
    if not 0 <= days_until <= window_days:
        return None, None

    entry = {
        'analysis_symbol': symbol,
        'name': company.get('name'),
        'listings': company.get('listings', [symbol]),
        'weight': company['weight'],
        'value': company.get('value'),
        'next_earnings_date': next_date,
        'days_until': days_until,
        'eps_estimate': calendar.get('eps_estimate'),
        'revenue_estimate': calendar.get('revenue_estimate'),
        'past_reactions': [],
        'past_reaction_stats': None,
        'implied_move': None,
    }

    try:
        releases = provider.get_earnings_release_dates(symbol)
        if releases:
            history = provider.get_price_history(symbol, days=PRICE_HISTORY_DAYS)
            entry['past_reactions'] = past_reactions(releases, history['Close'])
            entry['past_reaction_stats'] = reaction_stats(entry['past_reactions'])
    except Exception as error:
        LOGGER.info("No past earnings reactions for %s: %s", symbol, error)

    try:
        entry['implied_move'] = provider.get_implied_move(symbol, next_date)
    except Exception as error:
        LOGGER.info("No options-implied move for %s: %s", symbol, error)

    if entry['implied_move']:
        expected, basis = entry['implied_move']['implied_move_pct'], 'options'
    elif entry['past_reaction_stats']:
        expected, basis = entry['past_reaction_stats']['avg_abs_move_pct'], 'history'
    else:
        expected, basis = None, None
    entry['expected_move_pct'] = expected
    entry['expected_move_basis'] = basis
    entry['portfolio_impact_pct'] = round(expected * company['weight'], 2) if expected is not None else None
    return entry, None


def build_radar(companies, provider, window_days=DEFAULT_WINDOW_DAYS, today=None, calendar_for=None):
    """Radar for look-through companies (portfolio_analytics.summarize()['companies']).

    `calendar_for(symbol)` lets the caller supply cached earnings calendars.
    """
    today = today or date.today()
    calendar_for = calendar_for or provider.get_earnings_calendar
    upcoming = []
    unknown = []
    for company in companies:
        if company.get('is_fund'):
            continue
        try:
            entry, problem = _company_radar_entry(company, provider, window_days, today, calendar_for)
        except Exception as error:
            LOGGER.warning("Earnings radar failed for %s: %s", company['analysis_symbol'], error)
            entry, problem = None, str(error)
        if entry:
            upcoming.append(entry)
        elif problem:
            unknown.append({'analysis_symbol': company['analysis_symbol'], 'reason': problem})

    upcoming.sort(key=lambda e: (e['days_until'], -e['weight']))
    impacts = [e['portfolio_impact_pct'] for e in upcoming if e['portfolio_impact_pct'] is not None]
    return {
        'window_days': window_days,
        'as_of': today.isoformat(),
        'upcoming': upcoming,
        'weight_reporting': round(sum(e['weight'] for e in upcoming), 4),
        # Sum of each report's typical move x weight: a rough size of the
        # portfolio swing these reports could cause, not a forecast.
        'combined_impact_pct': round(sum(impacts), 2) if impacts else None,
        'no_date': unknown,
    }
