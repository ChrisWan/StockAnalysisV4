"""Holdings persistence (SQLite, single local user).

A holding is a simple aggregate position per symbol: total shares plus a
weighted-average cost basis, not lot-level tracking. Adding more shares to
an existing symbol recomputes the average cost; the original purchase_date
is kept (it represents when the position was first opened).
"""

import logging
from datetime import datetime

import db

LOGGER = logging.getLogger(__name__)


def get_holdings():
    """Return all holdings, sorted by symbol."""
    connection = db.get_connection()
    try:
        rows = connection.execute(
            "SELECT * FROM holdings ORDER BY symbol"
        ).fetchall()
    finally:
        connection.close()

    return [dict(row) for row in rows]


def get_holding(symbol):
    """Return a single holding, or None if not held."""
    connection = db.get_connection()
    try:
        row = connection.execute(
            "SELECT * FROM holdings WHERE symbol = ?", (symbol,)
        ).fetchone()
    finally:
        connection.close()

    return dict(row) if row else None


def upsert_holding(symbol, shares, cost_basis_per_share, purchase_date=None, notes=None):
    """Add a new holding or add shares to an existing one, recomputing the average cost."""
    if shares <= 0:
        raise ValueError('shares must be positive')
    if cost_basis_per_share <= 0:
        raise ValueError('cost_basis_per_share must be positive')

    connection = db.get_connection()
    try:
        existing = connection.execute(
            "SELECT * FROM holdings WHERE symbol = ?", (symbol,)
        ).fetchone()

        if existing is None:
            connection.execute(
                """
                INSERT INTO holdings
                    (symbol, shares, cost_basis_per_share, purchase_date, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (symbol, shares, cost_basis_per_share, purchase_date, notes,
                 datetime.now().isoformat()),
            )
        else:
            total_shares = existing['shares'] + shares
            weighted_cost = (
                existing['shares'] * existing['cost_basis_per_share'] +
                shares * cost_basis_per_share
            ) / total_shares
            connection.execute(
                """
                UPDATE holdings
                SET shares = ?, cost_basis_per_share = ?, notes = COALESCE(?, notes), updated_at = ?
                WHERE symbol = ?
                """,
                (total_shares, weighted_cost, notes, datetime.now().isoformat(), symbol),
            )
        connection.commit()
    finally:
        connection.close()

    return get_holding(symbol)


def set_holding(symbol, shares, cost_basis_per_share, notes=None):
    """Set a holding to exactly these shares and average cost (no averaging).

    Used by broker sync, where the broker's position is the source of truth.
    An existing purchase_date is kept because brokers report positions, not
    when they were opened.
    """
    if shares <= 0:
        raise ValueError('shares must be positive')
    if cost_basis_per_share <= 0:
        raise ValueError('cost_basis_per_share must be positive')

    connection = db.get_connection()
    try:
        connection.execute(
            """
            INSERT INTO holdings
                (symbol, shares, cost_basis_per_share, purchase_date, notes, updated_at)
            VALUES (?, ?, ?, NULL, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                shares = excluded.shares,
                cost_basis_per_share = excluded.cost_basis_per_share,
                notes = COALESCE(excluded.notes, holdings.notes),
                updated_at = excluded.updated_at
            """,
            (symbol, shares, cost_basis_per_share, notes, datetime.now().isoformat()),
        )
        connection.commit()
    finally:
        connection.close()

    return get_holding(symbol)


def set_underlying(symbol, underlying_symbol):
    """Record which (US) listing to analyze a holding by; None clears it.

    Used for foreign listings of US companies (e.g. NVD.DE -> NVDA): the
    holding is priced on its own listing but scored, and its earnings
    tracked, through the primary listing, where EDGAR fundamentals and
    options exist. Returns False if the symbol isn't held.
    """
    connection = db.get_connection()
    try:
        cursor = connection.execute(
            "UPDATE holdings SET underlying_symbol = ?, updated_at = ? WHERE symbol = ?",
            (underlying_symbol, datetime.now().isoformat(), symbol),
        )
        connection.commit()
        return cursor.rowcount > 0
    finally:
        connection.close()


def analysis_symbol(holding):
    """The symbol to score/research a holding by: its underlying, else itself."""
    return holding.get('underlying_symbol') or holding['symbol']


SYNC_SHARE_TOLERANCE = 1e-6
SYNC_COST_TOLERANCE = 0.005


def plan_broker_sync(current_holdings, broker_positions):
    """Compare stored holdings with broker positions, without changing anything.

    broker_positions: [{'symbol', 'shares', 'cost_basis_per_share', ...}].
    Returns {'add', 'update', 'unchanged', 'missing'}: positions to insert,
    positions whose shares/cost differ (with the stored values as
    previous_*), symbols that already match, and stored holdings the broker
    doesn't report.
    """
    stored = {holding['symbol']: holding for holding in current_holdings}
    plan = {'add': [], 'update': [], 'unchanged': [], 'missing': []}

    for position in sorted(broker_positions, key=lambda p: p['symbol']):
        existing = stored.get(position['symbol'])
        if existing is None:
            plan['add'].append(position)
        elif (abs(existing['shares'] - position['shares']) > SYNC_SHARE_TOLERANCE or
              abs(existing['cost_basis_per_share'] - position['cost_basis_per_share']) > SYNC_COST_TOLERANCE):
            plan['update'].append({
                **position,
                'previous_shares': existing['shares'],
                'previous_cost_basis_per_share': existing['cost_basis_per_share'],
            })
        else:
            plan['unchanged'].append(position['symbol'])

    broker_symbols = {position['symbol'] for position in broker_positions}
    plan['missing'] = sorted(symbol for symbol in stored if symbol not in broker_symbols)
    return plan


def apply_broker_sync(plan, remove_missing=False):
    """Write a plan from plan_broker_sync; returns the symbols removed."""
    for position in plan['add'] + plan['update']:
        set_holding(position['symbol'], position['shares'], position['cost_basis_per_share'])

    removed = []
    if remove_missing:
        for symbol in plan['missing']:
            if remove_holding(symbol):
                removed.append(symbol)
    return removed


def remove_holding(symbol, shares=None):
    """Remove a holding entirely, or reduce it by `shares` if given.

    Returns True if a holding existed and was changed/removed, False if the
    symbol wasn't held at all.
    """
    connection = db.get_connection()
    try:
        existing = connection.execute(
            "SELECT * FROM holdings WHERE symbol = ?", (symbol,)
        ).fetchone()
        if existing is None:
            return False

        if shares is None or shares >= existing['shares']:
            connection.execute("DELETE FROM holdings WHERE symbol = ?", (symbol,))
        else:
            if shares <= 0:
                raise ValueError('shares must be positive')
            remaining = existing['shares'] - shares
            connection.execute(
                "UPDATE holdings SET shares = ?, updated_at = ? WHERE symbol = ?",
                (remaining, datetime.now().isoformat(), symbol),
            )
        connection.commit()
        return True
    finally:
        connection.close()
