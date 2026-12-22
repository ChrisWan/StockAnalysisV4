"""Investment journal: a thesis per symbol and a dated timeline of entries.

The journal makes reviews cumulative. The user's reasons for holding or
watching a stock, Claude's reviews and the changes the digest detects land
on one timeline per symbol, so the next review starts from what was
concluded last time instead of from scratch.

Symbols are companies as the app analyzes them: a holding's analysis symbol
(its US listing when it has one), a watchlist entry's own symbol. Entries
with no symbol are portfolio-level.
"""

import json
from datetime import date, datetime

import db

AUTHORS = ('user', 'claude', 'app')
KINDS = ('note', 'review', 'thesis', 'change', 'digest')
THESIS_FIELDS = ('thesis', 'exit_criteria', 'review_date')


def _now():
    return datetime.now().isoformat(timespec='seconds')


def _symbol(symbol):
    return symbol.upper().strip() if symbol and symbol.strip() else None


def _entry_from_row(row):
    entry = dict(row)
    data_json = entry.pop('data_json')
    entry['data'] = json.loads(data_json) if data_json else None
    return entry


def add_entry(body, symbol=None, author='user', kind='note', data=None, run_id=None, connection=None):
    """Append an entry; returns it with its id. Pass `connection` to join a caller's transaction."""
    body = (body or '').strip()
    if not body:
        raise ValueError('Entry text is required')
    if author not in AUTHORS:
        raise ValueError(f'author must be one of {", ".join(AUTHORS)}')
    if kind not in KINDS:
        raise ValueError(f'kind must be one of {", ".join(KINDS)}')

    own_connection = connection is None
    connection = connection or db.get_connection()
    try:
        values = (_now(), _symbol(symbol), author, kind, body,
                  json.dumps(data) if data is not None else None, run_id)
        cursor = connection.execute(
            """
            INSERT INTO journal_entries (created_at, symbol, author, kind, body, data_json, run_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )
        if own_connection:
            connection.commit()
        entry_id = cursor.lastrowid
    finally:
        if own_connection:
            connection.close()

    created_at, symbol, author, kind, body, _, run_id = values
    return {'id': entry_id, 'created_at': created_at, 'symbol': symbol, 'author': author,
            'kind': kind, 'body': body, 'data': data, 'run_id': run_id}


def get_entries(symbol=None, limit=50, since=None, kinds=None, portfolio_only=False):
    """Newest first. `symbol` filters to one company; `portfolio_only` to entries without one."""
    clauses, params = [], []
    if portfolio_only:
        clauses.append('symbol IS NULL')
    elif symbol:
        clauses.append('symbol = ?')
        params.append(_symbol(symbol))
    if since:
        clauses.append('created_at >= ?')
        params.append(since)
    if kinds:
        clauses.append(f'kind IN ({", ".join("?" for _ in kinds)})')
        params.extend(kinds)
    where = f'WHERE {" AND ".join(clauses)}' if clauses else ''

    connection = db.get_connection()
    try:
        rows = connection.execute(
            f'SELECT * FROM journal_entries {where} ORDER BY created_at DESC, id DESC LIMIT ?',
            (*params, limit),
        ).fetchall()
    finally:
        connection.close()
    return [_entry_from_row(row) for row in rows]


def delete_entry(entry_id, author='user'):
    """Delete a note or review written by `author`; thesis history and detected changes stay."""
    connection = db.get_connection()
    try:
        cursor = connection.execute(
            "DELETE FROM journal_entries WHERE id = ? AND author = ? AND kind IN ('note', 'review')",
            (entry_id, author))
        connection.commit()
        return cursor.rowcount > 0
    finally:
        connection.close()


def get_thesis(symbol):
    connection = db.get_connection()
    try:
        row = connection.execute('SELECT * FROM theses WHERE symbol = ?', (_symbol(symbol),)).fetchone()
    finally:
        connection.close()
    return dict(row) if row else None


def get_theses():
    """{symbol: thesis} for every stored thesis."""
    connection = db.get_connection()
    try:
        rows = connection.execute('SELECT * FROM theses ORDER BY symbol').fetchall()
    finally:
        connection.close()
    return {row['symbol']: dict(row) for row in rows}


def _describe_thesis_change(before, after):
    if after is None:
        return 'Thesis cleared.'
    if before is None:
        return 'Thesis written.'
    labels = {'thesis': 'thesis', 'exit_criteria': 'exit criteria', 'review_date': 'review date'}
    changed = [labels[f] for f in THESIS_FIELDS if (before.get(f) or None) != (after.get(f) or None)]
    return f'Updated {", ".join(changed)}.'


def set_thesis(symbol, thesis=None, exit_criteria=None, review_date=None, author='user'):
    """Write (or with every field empty, clear) a symbol's thesis.

    Each change is also logged on the timeline with the previous version, so
    the thesis history stays readable after it is rewritten. Returns the new
    thesis, or None when cleared.
    """
    symbol = _symbol(symbol)
    if not symbol:
        raise ValueError('Symbol is required')
    fields = {
        'thesis': (thesis or '').strip() or None,
        'exit_criteria': (exit_criteria or '').strip() or None,
        'review_date': (review_date or '').strip() or None,
    }
    if fields['review_date']:
        try:
            date.fromisoformat(fields['review_date'])
        except ValueError:
            raise ValueError('review_date must be YYYY-MM-DD') from None

    before = get_thesis(symbol)
    previous = {f: before[f] for f in THESIS_FIELDS} if before else None
    cleared = not any(fields.values())
    after = None if cleared else fields
    if previous == after or (previous is None and cleared):
        return before

    connection = db.get_connection()
    try:
        if cleared:
            connection.execute('DELETE FROM theses WHERE symbol = ?', (symbol,))
        else:
            connection.execute(
                """
                INSERT INTO theses (symbol, thesis, exit_criteria, review_date, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    thesis = excluded.thesis,
                    exit_criteria = excluded.exit_criteria,
                    review_date = excluded.review_date,
                    updated_at = excluded.updated_at
                """,
                (symbol, fields['thesis'], fields['exit_criteria'], fields['review_date'], _now()),
            )
        add_entry(_describe_thesis_change(previous, after), symbol=symbol, author=author,
                  kind='thesis', data={'before': previous, 'after': after}, connection=connection)
        connection.commit()
    finally:
        connection.close()
    return get_thesis(symbol)


def reviews_due(theses, today=None):
    """Symbols whose thesis review date has arrived, oldest first."""
    today = (today or date.today()).isoformat()
    due = [(t['review_date'], s) for s, t in theses.items() if t.get('review_date') and t['review_date'] <= today]
    return [symbol for _, symbol in sorted(due)]
