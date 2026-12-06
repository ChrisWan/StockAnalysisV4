"""Read current stock positions from Interactive Brokers (TWS / IB Gateway).

Used only to sync the Holdings table with the brokerage account. Market data
and fundamentals come from data_providers; this module never requests them.

The connection is always read-only: this app is an analysis tool and must
not be able to place or modify orders, so `readonly` is not configurable.
"""

import asyncio
import logging
import os

from holdings import apply_broker_sync, get_holdings, plan_broker_sync

LOGGER = logging.getLogger(__name__)
# ib_async logs every position (account number included) at INFO.
logging.getLogger('ib_async').setLevel(logging.WARNING)

CONNECT_TIMEOUT_SECONDS = 5
REQUEST_TIMEOUT_SECONDS = 20

# IBKR listing exchange -> Yahoo symbol suffix, for non-USD stock positions.
# Positions on exchanges missing here are reported as skipped rather than
# guessed, since a wrong suffix silently prices the position in the wrong
# currency or market.
EXCHANGE_SUFFIX_MAP = {
    'IBIS': '.DE',    # XETRA
    'IBIS2': '.DE',
    'FWB': '.F',      # Frankfurt
    'FWB2': '.F',
    'SBF': '.PA',     # Euronext Paris
    'AEB': '.AS',     # Euronext Amsterdam
    'EBS': '.SW',     # SIX Swiss
}


class IBKRConnectionError(RuntimeError):
    pass


def contract_to_symbol(contract):
    """Map an IBKR stock contract to the app's Yahoo-style symbol.

    Returns (symbol, None) or (None, reason) when it can't be mapped.
    """
    if contract.secType != 'STK':
        return None, f'{contract.secType} positions are not tracked'

    base = (contract.symbol or '').upper().replace(' ', '-')
    if not base:
        return None, 'contract has no symbol'

    if contract.currency == 'USD':
        return base, None

    exchange = contract.primaryExchange or contract.exchange
    suffix = EXCHANGE_SUFFIX_MAP.get(exchange)
    if suffix is None:
        return None, f'no Yahoo symbol mapping for {contract.currency} listing on {exchange or "unknown exchange"}'
    # IBKR's `symbol` can differ from the exchange's own ticker (some XETRA
    # listings get a digit appended); Yahoo uses the exchange ticker.
    local = (contract.localSymbol or '').upper().replace(' ', '-')
    return (local or base) + suffix, None


def positions_to_holdings(positions):
    """Turn IBKR Position tuples into holdings rows, one per symbol.

    Positions of the same symbol across several accounts are summed with a
    share-weighted average cost. Returns (holdings, skipped).
    """
    totals = {}
    skipped = []

    # Account numbers are deliberately not carried into the result: it is
    # returned to the browser/CLI and nothing downstream needs them.
    for position in positions:
        contract = position.contract
        label = contract.localSymbol or contract.symbol
        symbol, reason = contract_to_symbol(contract)
        if symbol is None:
            skipped.append({'contract': label, 'reason': reason})
            continue
        if position.position <= 0:
            reason = 'short position' if position.position < 0 else 'zero position'
            skipped.append({'contract': label, 'reason': reason})
            continue
        if position.avgCost <= 0:
            skipped.append({'contract': label, 'reason': 'no average cost reported'})
            continue

        entry = totals.setdefault(symbol, {
            'symbol': symbol, 'shares': 0.0, 'cost_total': 0.0, 'currency': contract.currency,
        })
        entry['shares'] += position.position
        entry['cost_total'] += position.position * position.avgCost

    holdings = []
    for entry in sorted(totals.values(), key=lambda e: e['symbol']):
        holdings.append({
            'symbol': entry['symbol'],
            'shares': entry['shares'],
            'cost_basis_per_share': round(entry['cost_total'] / entry['shares'], 4),
            'currency': entry['currency'],
        })
    return holdings, skipped


class IBKRPortfolioClient:
    def __init__(self, host='127.0.0.1', port=7497, client_id=11):
        self.host = host
        self.port = port
        self.client_id = client_id

    @classmethod
    def from_env(cls):
        return cls(
            host=os.getenv('IBKR_HOST', '127.0.0.1'),
            port=int(os.getenv('IBKR_PORT', '7497')),
            client_id=int(os.getenv('IBKR_CLIENT_ID', '11')),
        )

    def fetch_positions(self):
        # A fresh event loop and connection per call: syncs are rare and
        # user-triggered, so this avoids a long-lived connection thread
        # shared across Flask workers.
        return asyncio.run(self._fetch_positions_async())

    async def _fetch_positions_async(self):
        from ib_async import IB
        from ib_async.ib import StartupFetch

        ib = IB()
        try:
            try:
                await ib.connectAsync(
                    self.host, self.port, clientId=self.client_id,
                    timeout=CONNECT_TIMEOUT_SECONDS, readonly=True,
                    fetchFields=StartupFetch.POSITIONS,
                )
            except Exception as error:
                raise IBKRConnectionError(
                    f'Could not connect to TWS / IB Gateway at {self.host}:{self.port} '
                    f'({type(error).__name__}: {error}). Check that it is running and logged in, '
                    f'that the API socket is enabled, and that this host is a trusted IP.'
                ) from error
            LOGGER.info("Connected to IBKR at %s:%s (read-only) to read positions", self.host, self.port)
            return await asyncio.wait_for(ib.reqPositionsAsync(), REQUEST_TIMEOUT_SECONDS)
        finally:
            ib.disconnect()


def sync_holdings_from_ibkr(apply=False, remove_missing=False, client=None):
    """Compare (and with apply=True, write) IBKR positions into Holdings."""
    client = client or IBKRPortfolioClient.from_env()
    broker_holdings, skipped = positions_to_holdings(client.fetch_positions())
    plan = plan_broker_sync(get_holdings(), broker_holdings)

    removed = apply_broker_sync(plan, remove_missing=remove_missing) if apply else []
    return {
        'applied': apply,
        'add': plan['add'],
        'update': plan['update'],
        'unchanged': plan['unchanged'],
        'missing': plan['missing'],
        'removed': removed,
        'skipped': skipped,
    }
