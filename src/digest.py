"""What changed since the last digest, and what needs attention now.

A digest run snapshots one row per held company (by analysis symbol) and
per watchlist symbol, compares it with the previously saved snapshot using
fixed thresholds (config.DIGEST_RULES, overridable in digest_rules.json),
and splits the result into
- changes: events between the two snapshots (label moved, score jumped,
  price moved, data-quality warnings appeared or cleared, track-record
  verdict flipped, a company reported earnings), and
- attention: conditions true now whatever the previous run said (earnings
  within N days, position above the weight limit, drawdown from cost,
  bearish label on a holding, thesis review due, holdings without a thesis).
Flagged symbols come with their thesis and latest journal entries, so a
scheduled agent can review only those instead of re-analysing everything.

Saving a run stores the snapshot and writes each change onto the journal
timeline of its symbol.
"""

import json
import os
from datetime import date, datetime

import config
import db
from journal import add_entry, get_entries, reviews_due

LABEL_ORDER = ('STRONG SELL', 'SELL', 'HOLD', 'BUY', 'STRONG BUY')
BEARISH_LABELS = ('SELL', 'STRONG SELL')
SEVERITY_ORDER = {'high': 0, 'medium': 1, 'info': 2}
CONTEXT_ENTRIES = 3


def load_rules(path=None):
    rules = dict(config.DIGEST_RULES)
    path = path or config.DIGEST_RULES_FILE
    if os.path.exists(path):
        with open(path, encoding='utf-8') as file:
            overrides = json.load(file)
        unknown = sorted(set(overrides) - set(rules))
        if unknown:
            raise ValueError(f'Unknown digest rules in {path}: {", ".join(unknown)}')
        rules.update(overrides)
    return rules


def snapshot_row(name, label, score, prices, warnings=(), held=False, watched=False, is_fund=False,
                 weight=None, pnl_pct=None, track_verdict=None, next_earnings_date=None):
    """One company's state. `warnings` is [(listing, warning)] from data_quality."""
    return {
        'name': name,
        'held': held,
        'watched': watched,
        'is_fund': is_fund,
        'label': label,
        'score': score,
        'weight': weight,
        'pnl_pct': pnl_pct,
        'prices': {listing: price for listing, price in prices.items() if price is not None},
        'warnings': {f'{listing}:{w["code"]}': {'severity': w['severity'], 'message': w['message']}
                     for listing, w in warnings},
        'track_verdict': track_verdict,
        'next_earnings_date': next_earnings_date,
    }


def build_snapshot(holding_rows, watchlist_rows, summary, now=None):
    now = now or datetime.now()
    symbols = {symbol: dict(row) for symbol, row in holding_rows.items()}
    for symbol, row in watchlist_rows.items():
        if symbol in symbols:
            symbols[symbol]['watched'] = True
        else:
            symbols[symbol] = dict(row)
    concentration = summary.get('concentration') or {}
    return {
        'as_of': now.isoformat(timespec='seconds'),
        'symbols': symbols,
        'portfolio': {
            'total_value': summary.get('total_value'),
            'base_currency': summary.get('base_currency'),
            'unrealized_pnl_pct': summary.get('unrealized_pnl_pct'),
            'effective_positions': concentration.get('effective_positions'),
            'top_n_weight': concentration.get('top_n_weight'),
        },
    }


def _event(symbol, kind, severity, message, **data):
    return {'symbol': symbol, 'type': kind, 'severity': severity, 'message': message, 'data': data}


def _membership(row):
    return 'held' if row['held'] else 'on the watchlist'


def _label_event(symbol, before, row):
    old, new = before.get('label'), row.get('label')
    if old == new or old not in LABEL_ORDER or new not in LABEL_ORDER:
        return None
    steps = LABEL_ORDER.index(new) - LABEL_ORDER.index(old)
    severe = abs(steps) >= 2 or (row['held'] and new in BEARISH_LABELS)
    return _event(symbol, 'label_change', 'high' if severe else 'medium',
                  f'{old} -> {new} (score {before.get("score")} -> {row.get("score")}).',
                  previous=old, current=new, steps=steps)


def _score_event(symbol, before, row, rules):
    old, new = before.get('score'), row.get('score')
    # Scores carry one decimal; rounding keeps 7.6 - 6.6 from landing at 0.9999.
    if old is None or new is None or round(abs(new - old), 2) < rules['score_change']:
        return None
    return _event(symbol, 'score_change', 'medium',
                  f'Score {old} -> {new}, label still {row.get("label")}.',
                  previous=old, current=new)


def _price_event(symbol, before, row, rules):
    moves = []
    for listing, price in row['prices'].items():
        old = before.get('prices', {}).get(listing)
        if old:
            moves.append((abs(price / old - 1) * 100, (price / old - 1) * 100, listing, old, price))
    if not moves:
        return None
    size, pct, listing, old, new = max(moves)
    if size < rules['price_move_pct']:
        return None
    return _event(symbol, 'price_move', 'high' if size >= 2 * rules['price_move_pct'] else 'medium',
                  f'{listing} {pct:+.1f}% since the last digest ({old:.2f} -> {new:.2f}).',
                  listing=listing, pct=round(pct, 1), previous=old, current=new)


def _warning_events(symbol, before, row):
    events = []
    old, new = before.get('warnings', {}), row.get('warnings', {})
    for key in sorted(set(new) - set(old)):
        warning = new[key]
        if warning['severity'] != 'info':
            events.append(_event(symbol, 'warning_new', 'high' if warning['severity'] == 'error' else 'medium',
                                 f'New data warning: {warning["message"]}', key=key))
    for key in sorted(set(old) - set(new)):
        if old[key]['severity'] != 'info':
            events.append(_event(symbol, 'warning_resolved', 'info',
                                 f'Data warning cleared: {old[key]["message"]}', key=key))
    return events


def _track_event(symbol, before, row):
    old, new = before.get('track_verdict'), row.get('track_verdict')
    if old is None or new is None or old == new:
        return None
    severity = 'high' if new == 'contradicted' and row['held'] else 'medium'
    return _event(symbol, 'track_verdict_change', severity,
                  f'Track record of the current label: {old} -> {new}.', previous=old, current=new)


def _reported_event(symbol, before, row, previous_date, today):
    reported = before.get('next_earnings_date')
    if not reported or not previous_date <= reported <= today.isoformat():
        return None
    return _event(symbol, 'earnings_reported', 'medium' if row['held'] else 'info',
                  f'Reported on {reported}; label now {row.get("label")}. '
                  'Check the results against the thesis.', date=reported)


def compare(previous, current, rules, today=None):
    """Events between two snapshots; empty when there is no previous snapshot."""
    if not previous:
        return []
    today = today or date.today()
    previous_date = previous['as_of'][:10]
    before_rows = previous['symbols']
    changes = []

    for symbol, row in current['symbols'].items():
        before = before_rows.get(symbol)
        if before is None:
            changes.append(_event(symbol, 'added', 'info', f'Now {_membership(row)}.'))
            continue
        if row['held'] and not before['held']:
            changes.append(_event(symbol, 'added', 'info', 'Now held.'))
        label_event = _label_event(symbol, before, row)
        changes.extend(e for e in (
            label_event,
            None if label_event else _score_event(symbol, before, row, rules),
            _price_event(symbol, before, row, rules),
            _track_event(symbol, before, row),
            _reported_event(symbol, before, row, previous_date, today),
        ) if e)
        changes.extend(_warning_events(symbol, before, row))

    for symbol, before in before_rows.items():
        row = current['symbols'].get(symbol)
        if row is None:
            what = 'Position closed' if before['held'] else 'Removed from the watchlist'
            changes.append(_event(symbol, 'removed', 'info', f'{what}.'))
        elif before['held'] and not row['held']:
            changes.append(_event(symbol, 'removed', 'info', 'Position closed; still on the watchlist.'))
    return changes


def attention(snapshot, theses, rules, implied_moves=None, today=None):
    """Conditions that hold now, whatever the previous run said."""
    today = today or date.today()
    implied_moves = implied_moves or {}
    items = []
    missing_thesis = []

    for symbol, row in snapshot['symbols'].items():
        next_date = row.get('next_earnings_date')
        if next_date:
            days = (date.fromisoformat(next_date) - today).days
            if 0 <= days <= rules['earnings_days']:
                move = implied_moves.get(symbol)
                suffix = f', options imply +/-{move:.1f}%' if move is not None else ''
                items.append(_event(symbol, 'earnings_soon', 'medium' if row['held'] else 'info',
                                    f'Reports on {next_date} (in {days} days{suffix}).',
                                    date=next_date, days=days, implied_move_pct=move))
        if not row['held']:
            continue
        if row.get('weight') is not None and row['weight'] >= rules['max_weight']:
            items.append(_event(symbol, 'overweight', 'medium',
                                f'{row["weight"]:.1%} of the portfolio (limit {rules["max_weight"]:.0%}).',
                                weight=row['weight']))
        if row.get('pnl_pct') is not None and row['pnl_pct'] <= -rules['drawdown_pct']:
            items.append(_event(symbol, 'drawdown', 'medium',
                                f'{row["pnl_pct"]:+.1f}% from cost (limit -{rules["drawdown_pct"]:.0f}%).',
                                pnl_pct=row['pnl_pct']))
        if not row['is_fund'] and row.get('label') in BEARISH_LABELS:
            items.append(_event(symbol, 'bearish_label', 'medium', f'Held but rated {row["label"]}.'))
        if not row['is_fund'] and symbol not in theses:
            missing_thesis.append(symbol)

    for symbol in reviews_due(theses, today):
        items.append(_event(symbol, 'review_due', 'medium',
                            f'Thesis review was due on {theses[symbol]["review_date"]}.'))
    if missing_thesis:
        weights = {s: snapshot['symbols'][s].get('weight') or 0 for s in missing_thesis}
        ordered = sorted(missing_thesis, key=lambda s: -weights[s])
        items.append(_event(None, 'missing_theses', 'info',
                            f'{len(ordered)} holdings have no thesis yet, largest first: {", ".join(ordered[:5])}.',
                            symbols=ordered))
    return items


def _sorted(events):
    return sorted(events, key=lambda e: (SEVERITY_ORDER[e['severity']], e['symbol'] or '', e['type']))


def _portfolio_change(previous, current):
    now = current['portfolio']
    before = previous['portfolio'] if previous else {}
    old, new = before.get('total_value'), now.get('total_value')
    return {
        **now,
        'previous_total_value': old,
        'change_pct': round((new / old - 1) * 100, 2) if old and new else None,
    }


def _context(symbols, snapshot, theses, entries_for):
    context = {}
    for symbol in symbols:
        row = snapshot['symbols'].get(symbol, {})
        context[symbol] = {
            'name': row.get('name'),
            'held': row.get('held'),
            'watched': row.get('watched'),
            'label': row.get('label'),
            'score': row.get('score'),
            'weight': row.get('weight'),
            'thesis': theses.get(symbol),
            'recent_entries': [
                {k: e[k] for k in ('created_at', 'author', 'kind', 'body')}
                for e in entries_for(symbol)
            ],
        }
    return context


def run(snapshot, theses, rules, implied_moves=None, save=False, today=None, entries_for=None, errors=None):
    """Compare with the last saved run; with save=True store this one and journal its changes.

    `errors` lists symbols that could not be fetched. Their previous row is
    carried over (marked stale) so a failed fetch doesn't show up as the
    symbol being removed and then added again.
    """
    previous = latest_run()
    previous_snapshot = previous['snapshot'] if previous else None
    for error in errors or []:
        old_row = (previous_snapshot or {}).get('symbols', {}).get(error['symbol'])
        if old_row and error['symbol'] not in snapshot['symbols']:
            snapshot['symbols'][error['symbol']] = {**old_row, 'stale': True}
    changes = _sorted(compare(previous_snapshot, snapshot, rules, today))
    items = _sorted(attention(snapshot, theses, rules, implied_moves, today))
    flagged = sorted({e['symbol'] for e in changes + items if e['symbol']})
    entries_for = entries_for or (lambda symbol: get_entries(symbol, limit=CONTEXT_ENTRIES))

    result = {
        'as_of': snapshot['as_of'],
        'run_id': None,
        'previous_run': {'id': previous['id'], 'created_at': previous['created_at']} if previous else None,
        'rules': rules,
        'portfolio': _portfolio_change(previous_snapshot, snapshot),
        'counts': {
            'symbols': len(snapshot['symbols']),
            'changes': len(changes),
            'attention': len(items),
            'high': sum(1 for e in changes + items if e['severity'] == 'high'),
        },
        'changes': changes,
        'attention': items,
        'context': _context(flagged, snapshot, theses, entries_for),
        'errors': errors or [],
    }
    if save:
        result['run_id'] = save_run(snapshot, result)
    return result


def save_run(snapshot, result):
    connection = db.get_connection()
    try:
        cursor = connection.execute(
            'INSERT INTO digest_runs (created_at, snapshot_json, result_json) VALUES (?, ?, ?)',
            (snapshot['as_of'], json.dumps(snapshot), '{}'),
        )
        run_id = cursor.lastrowid
        result = {**result, 'run_id': run_id}
        connection.execute('UPDATE digest_runs SET result_json = ? WHERE id = ?', (json.dumps(result), run_id))
        for change in result['changes']:
            if change['symbol']:
                add_entry(change['message'], symbol=change['symbol'], author='app', kind='change',
                          data={'type': change['type'], 'severity': change['severity'], **change['data']},
                          run_id=run_id, connection=connection)
        counts = result['counts']
        add_entry(f'Digest: {counts["changes"]} changes, {counts["attention"]} items need attention '
                  f'({counts["high"]} high).', author='app', kind='digest', data=counts,
                  run_id=run_id, connection=connection)
        connection.commit()
    finally:
        connection.close()
    return run_id


def _run_from_row(row):
    return {'id': row['id'], 'created_at': row['created_at'],
            'snapshot': json.loads(row['snapshot_json']), 'result': json.loads(row['result_json'])}


def latest_run():
    connection = db.get_connection()
    try:
        row = connection.execute('SELECT * FROM digest_runs ORDER BY id DESC LIMIT 1').fetchone()
    finally:
        connection.close()
    return _run_from_row(row) if row else None


def list_runs(limit=20):
    connection = db.get_connection()
    try:
        rows = connection.execute(
            'SELECT id, created_at, result_json FROM digest_runs ORDER BY id DESC LIMIT ?', (limit,)
        ).fetchall()
    finally:
        connection.close()
    return [{'id': row['id'], 'created_at': row['created_at'],
             'counts': json.loads(row['result_json']).get('counts')} for row in rows]
