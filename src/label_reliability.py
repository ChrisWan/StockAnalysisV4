"""How much a symbol's current label has meant in the past ("track record").

A 2-year backtest per symbol gives, for each label, how often and how much
the stock rose over the following holding period when the scorecard showed
that label. The current label is then judged against the stock's own
baseline (its average forward return across all steps), because a BUY that
beat a stock rising anyway says less than its raw win rate suggests.

Backtests take a few seconds each, so results are stored per
(symbol, profile) and refreshed on demand (in a background thread from the
web UI), not computed on page load.
"""

import json
import logging
import threading
from datetime import date, datetime, timedelta

import db
from backtest import run_backtest

LOGGER = logging.getLogger(__name__)

TRACK_RECORD_YEARS = 2
TRACK_RECORD_MAX_AGE_DAYS = 7
MIN_OBSERVATIONS = 8
BULLISH = ('BUY', 'STRONG BUY')
BEARISH = ('SELL', 'STRONG SELL')


def baseline(label_performance):
    """Average forward return over every step, whatever the label."""
    total = sum(p['count'] for p in label_performance.values())
    if not total:
        return None
    return sum(p['avg_forward_return'] * p['count'] for p in label_performance.values()) / total


def assess(label, label_performance):
    """Judge the current label against its own history on this stock.

    Verdicts: 'supported', 'mixed', 'contradicted', 'insufficient' (too few
    past steps with this label), 'neutral' (HOLD - no directional claim).
    """
    stats = (label_performance or {}).get(label)
    base = baseline(label_performance or {})
    result = {
        'label': label,
        'count': stats['count'] if stats else 0,
        'win_rate': stats['win_rate'] if stats else None,
        'avg_forward_return': stats['avg_forward_return'] if stats else None,
        'baseline_avg_forward_return': round(base, 4) if base is not None else None,
    }

    if not stats or stats['count'] < MIN_OBSERVATIONS:
        result['verdict'] = 'insufficient'
        result['message'] = (f'{label} appeared {result["count"]} times in the backtest window; '
                             f'too few (< {MIN_OBSERVATIONS}) to say anything.')
        return result

    win, avg = stats['win_rate'], stats['avg_forward_return']
    detail = (f'after {label} the stock rose {win:.0%} of the time, avg {avg:+.1%} '
              f'vs {base:+.1%} for all signals ({stats["count"]} signals)')
    if label in BULLISH:
        if avg <= 0 or win < 0.45:
            verdict = 'contradicted'
        elif win >= 0.55 and avg > base:
            verdict = 'supported'
        else:
            verdict = 'mixed'
    elif label in BEARISH:
        if avg > base and win > 0.55:
            verdict = 'contradicted'
        elif avg < base and win <= 0.5:
            verdict = 'supported'
        else:
            verdict = 'mixed'
    else:
        verdict = 'neutral'
    result['verdict'] = verdict
    result['message'] = detail[0].upper() + detail[1:] + '.'
    return result


def save_track_record(report):
    connection = db.get_connection()
    try:
        connection.execute(
            """
            INSERT INTO label_track_records
                (symbol, profile, computed_at, start_date, end_date, steps_evaluated,
                 fundamentals_available, label_performance_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, profile) DO UPDATE SET
                computed_at = excluded.computed_at,
                start_date = excluded.start_date,
                end_date = excluded.end_date,
                steps_evaluated = excluded.steps_evaluated,
                fundamentals_available = excluded.fundamentals_available,
                label_performance_json = excluded.label_performance_json
            """,
            (report['symbol'], report['profile'], datetime.now().isoformat(),
             report['start_date'], report['end_date'], report['steps_evaluated'],
             int(bool(report['fundamentals_available'])), json.dumps(report['label_performance'])),
        )
        connection.commit()
    finally:
        connection.close()


def get_track_records(profile):
    """{symbol: record} for every stored track record of a profile."""
    connection = db.get_connection()
    try:
        rows = connection.execute(
            "SELECT * FROM label_track_records WHERE profile = ?", (profile,)
        ).fetchall()
    finally:
        connection.close()

    records = {}
    for row in rows:
        record = dict(row)
        record['label_performance'] = json.loads(record.pop('label_performance_json'))
        record['fundamentals_available'] = bool(record['fundamentals_available'])
        records[record['symbol']] = record
    return records


def is_fresh(record, now=None, max_age_days=TRACK_RECORD_MAX_AGE_DAYS):
    now = now or datetime.now()
    return now - datetime.fromisoformat(record['computed_at']) < timedelta(days=max_age_days)


def track_record_for(symbol, label, records):
    """The assessment for one symbol's current label, or None if never computed."""
    record = records.get(symbol)
    if record is None:
        return None
    return {
        **assess(label, record['label_performance']),
        'computed_at': record['computed_at'],
        'window': f'{record["start_date"]} to {record["end_date"]}',
        'fresh': is_fresh(record),
        'fundamentals_available': record['fundamentals_available'],
    }


def compute_track_record(symbol, profile, today=None):
    today = today or date.today()
    start = today - timedelta(days=round(365.25 * TRACK_RECORD_YEARS))
    report = run_backtest(symbol, start.isoformat(), today.isoformat(), profile=profile)
    save_track_record(report)
    return report


class TrackRecordRefresh:
    """One background refresh at a time; status() is polled by the UI."""

    def __init__(self, compute=compute_track_record):
        self._compute = compute
        self._lock = threading.Lock()
        self._state = {'running': False, 'total': 0, 'done': 0, 'current': None,
                       'failed': [], 'started_at': None, 'finished_at': None}

    def status(self):
        with self._lock:
            return {**self._state, 'failed': list(self._state['failed'])}

    def start(self, symbols, profile):
        """Start refreshing; returns False if a refresh is already running."""
        with self._lock:
            if self._state['running']:
                return False
            self._state = {'running': True, 'total': len(symbols), 'done': 0, 'current': None,
                           'failed': [], 'started_at': datetime.now().isoformat(), 'finished_at': None}
        thread = threading.Thread(target=self.run, args=(symbols, profile), daemon=True)
        thread.start()
        return True

    def run(self, symbols, profile):
        """Refresh in the calling thread (the CLI); start() runs this in a thread."""
        with self._lock:
            self._state.update(running=True, total=len(symbols),
                               started_at=self._state['started_at'] or datetime.now().isoformat())
        try:
            for symbol in symbols:
                with self._lock:
                    self._state['current'] = symbol
                try:
                    self._compute(symbol, profile)
                except Exception as error:
                    LOGGER.warning("Track record for %s failed: %s", symbol, error)
                    with self._lock:
                        self._state['failed'].append({'symbol': symbol, 'error': str(error)})
                with self._lock:
                    self._state['done'] += 1
        finally:
            with self._lock:
                self._state.update(running=False, current=None, finished_at=datetime.now().isoformat())
