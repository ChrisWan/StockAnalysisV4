"""Analyst consensus: how EPS estimates moved and where price targets sit.

Estimate revisions are the input behind paid ratings such as the Zacks Rank;
here they are reported next to the scorecard, not inside it - there is no
point-in-time estimate history, so a revision component could not be
backtested the way the other components are.
"""

from datetime import date, timedelta

PERIODS = {'0q': 'current quarter', '+1q': 'next quarter', '0y': 'current fiscal year',
           '+1y': 'next fiscal year'}
HORIZONS = (7, 30, 60, 90)
TREND_PCT = 3.0
ACTION_DAYS = 90


def _pct_change(current, before):
    if current is None or not before:
        return None
    # abs() keeps a loss estimate shrinking (-2.0 -> -1.0) a positive revision
    return round((current - before) / abs(before) * 100, 1)


def lead_period(eps):
    """The fiscal year the consensus is judged on: next year when covered, else this year."""
    for period in ('+1y', '0y'):
        if period in eps:
            return period
    return None


def revision_pct(entry, days):
    """% change of one period's consensus over the shortest horizon covering `days` (90 at most).

    Uses the estimate history of the same fiscal period, so a fiscal-year
    rollover (when '+1y' starts meaning a different year) can't pass for a
    revision.
    """
    horizon = next((h for h in HORIZONS if h >= days), HORIZONS[-1])
    return _pct_change(entry['current'], (entry.get('history') or {}).get(str(horizon))), horizon


def summarize(raw, current_price=None, today=None):
    """Condensed consensus view from a provider's get_analyst_view() payload."""
    today = today or date.today()
    trend = raw.get('eps_trend') or {}
    revisions = raw.get('eps_revisions') or {}
    eps = {}
    for period, label in PERIODS.items():
        row = trend.get(period)
        if not row or row.get('current') is None:
            continue
        counts = revisions.get(period) or {}
        eps[period] = {
            'label': label,
            'current': row['current'],
            'change_30d_pct': _pct_change(row['current'], row.get('30daysAgo')),
            'change_90d_pct': _pct_change(row['current'], row.get('90daysAgo')),
            'history': {str(h): row.get(f'{h}daysAgo') for h in HORIZONS},
            'up_30d': counts.get('upLast30days'),
            'down_30d': counts.get('downLast30days'),
        }

    lead = eps.get(lead_period(eps))
    change = lead['change_90d_pct'] if lead else None
    if change is None:
        direction = None
    elif change >= TREND_PCT:
        direction = 'rising'
    elif change <= -TREND_PCT:
        direction = 'falling'
    else:
        direction = 'flat'

    targets = raw.get('price_targets') or {}
    mean_target = targets.get('mean')
    cutoff = (today - timedelta(days=ACTION_DAYS)).isoformat()
    return {
        'available': bool(eps or mean_target),
        'eps': eps,
        'revision_trend': direction,
        'revision_basis': (f'{lead["label"]} EPS consensus over 90 days' if lead else None),
        'target_mean': mean_target,
        'target_low': targets.get('low'),
        'target_high': targets.get('high'),
        'target_upside_pct': (round((mean_target / current_price - 1) * 100, 1)
                              if mean_target and current_price else None),
        'analysts': raw.get('analysts'),
        'recent_actions': [a for a in raw.get('actions') or [] if a['date'] >= cutoff],
    }
