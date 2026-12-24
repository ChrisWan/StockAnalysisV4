"""Command-line access to the app's analysis pipeline, emitting JSON.

Meant for scripted/agent use: the same fetch -> score path the web UI uses
(`app._fetch_and_score_symbol`), without starting Flask and without the
watchlist-membership check the HTTP routes enforce, so any ticker can be
screened.

    uv run --env-file .env python scripts/analyze.py score AAPL MSFT --options
    uv run --env-file .env python scripts/analyze.py backtest NVDA --start 2024-08-01 --end 2026-06-30
    uv run --env-file .env python scripts/analyze.py watchlist
    uv run --env-file .env python scripts/analyze.py profiles
    uv run --env-file .env python scripts/analyze.py sync-holdings [--apply [--remove-missing]]
    uv run --env-file .env python scripts/analyze.py portfolio [--full]
    uv run --env-file .env python scripts/analyze.py earnings-radar [--days 21]
    uv run --env-file .env python scripts/analyze.py track-records [--refresh [--all]]
    uv run --env-file .env python scripts/analyze.py digest [--save] [--no-watchlist]
    uv run --env-file .env python scripts/analyze.py journal list [--symbol MU] | add --symbol MU --file note.md
    uv run --env-file .env python scripts/analyze.py thesis [SYM [--set --thesis ... --exit-criteria ... --review-date ...]]

JSON goes to stdout; logging goes to stderr.
"""

import argparse
import json
import math
import os
import sys
import tempfile
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

import numpy as np
import pandas as pd

import app as stock_app
import db
import journal
from backtest import run_backtest, save_backtest_result
from config import SCORING_PROFILES
from holdings import get_holdings
from ibkr_portfolio import IBKRConnectionError, sync_holdings_from_ibkr
from portfolio import load_portfolio


def _clean(value):
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, (pd.DataFrame, pd.Series)):
        return None
    return value


def _isolate_db():
    # Screening dozens of research candidates shouldn't flood the real
    # recommendation_history table (it drives the UI's rating-change alerts).
    tmp_dir = tempfile.mkdtemp(prefix='analyze_')
    db.DB_FILE = os.path.join(tmp_dir, 'analysis.db')


def _score_one(symbol, profile, with_options):
    result = stock_app._fetch_and_score_symbol(symbol, profile)
    payload = {'symbol': symbol, 'profile': profile, **result}

    try:
        payload['earnings'] = stock_app.get_provider().get_earnings_calendar(symbol)
    except Exception as error:
        payload['earnings'] = {'error': str(error)}
    payload['analyst'] = stock_app._analyst_view(symbol)
    payload['insiders'] = stock_app._insider_activity(symbol)

    if with_options:
        current_price = result['fundamental_metrics'].get('current_price')
        try:
            payload['put_candidates'] = (
                stock_app.get_provider().get_put_options(symbol, current_price=current_price)
                if current_price else []
            )
        except Exception as error:
            payload['put_candidates'] = {'error': str(error)}
    return payload


def cmd_score(args):
    if not args.record:
        _isolate_db()
    results = []
    for symbol in args.symbols:
        symbol = symbol.upper().strip()
        try:
            results.append(_score_one(symbol, args.profile, args.options))
        except Exception as error:
            results.append({'symbol': symbol, 'error': f'{type(error).__name__}: {error}'})
    return results


def cmd_backtest(args):
    if not args.record:
        _isolate_db()
    report = run_backtest(
        args.symbol.upper().strip(), args.start, args.end, profile=args.profile,
        holding_period_days=args.holding_period_days, step_days=args.step_days,
    )
    if args.record:
        report['id'] = save_backtest_result(report)
    if not args.full:
        report = {k: v for k, v in report.items() if k not in ('steps', 'equity_curve')}
    return report


def cmd_watchlist(_args):
    return {'watchlist': load_portfolio(), 'holdings': get_holdings()}


def cmd_profiles(_args):
    return {key: value for key, value in SCORING_PROFILES.items()}


def cmd_sync_holdings(args):
    try:
        return sync_holdings_from_ibkr(apply=args.apply, remove_missing=args.remove_missing)
    except IBKRConnectionError as error:
        return {'error': str(error)}


def cmd_portfolio(args):
    holdings, summary = stock_app.build_portfolio_view(record=args.record)
    if not args.full:
        keep = ('symbol', 'analysis_symbol', 'company_name', 'shares', 'cost_basis_per_share',
                'currency', 'current_price', 'unrealized_pnl_pct', 'rating', 'total_score',
                'is_fund', 'warnings', 'track_record')
        holdings = [{k: h.get(k) for k in keep} for h in holdings]
    return {'analytics': summary, 'holdings': holdings}


def cmd_earnings_radar(args):
    return stock_app.build_earnings_radar(args.days, record=args.record)


def cmd_track_records(args):
    if args.refresh:
        symbols = stock_app.track_record_symbols(only_stale=not args.all)
        refresh = stock_app.TrackRecordRefresh()
        refresh.run(symbols, stock_app.HOLDINGS_PROFILE)
        status = refresh.status()
    else:
        status = None
    holdings, _ = stock_app.build_portfolio_view(record=False)
    return {
        'refresh': status,
        'track_records': [
            {'symbol': h['symbol'], 'analysis_symbol': h['analysis_symbol'],
             'rating': h['rating'], 'track_record': h['track_record']}
            for h in holdings if not h['is_fund']
        ],
    }


def cmd_digest(args):
    result = stock_app.build_digest(save=args.save, include_watchlist=False if args.no_watchlist else None)
    if not args.full:
        result = {k: v for k, v in result.items() if k != 'rules'}
    return result


def _read_body(args):
    if args.file:
        with open(args.file, encoding='utf-8') as file:
            return file.read()
    return args.text


def cmd_journal(args):
    if args.journal_command == 'add':
        return journal.add_entry(_read_body(args), symbol=args.symbol, author=args.author, kind=args.kind)
    return {'entries': journal.get_entries(symbol=args.symbol, limit=args.limit, since=args.since,
                                           portfolio_only=args.portfolio)}


def cmd_thesis(args):
    if args.symbol and args.set:
        current = journal.get_thesis(args.symbol) or {}

        def pick(name):
            value = getattr(args, name)
            return current.get(name) if value is None else value

        thesis = journal.set_thesis(args.symbol, pick('thesis'), pick('exit_criteria'),
                                    pick('review_date'), author=args.author)
        return {'symbol': args.symbol.upper(), 'thesis': thesis}
    if args.symbol:
        return {'symbol': args.symbol.upper(), 'thesis': journal.get_thesis(args.symbol),
                'entries': journal.get_entries(args.symbol, limit=args.limit)}
    theses = journal.get_theses()
    return {'theses': theses, 'reviews_due': journal.reviews_due(theses)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)

    score = sub.add_parser('score', help='Fetch and score one or more tickers')
    score.add_argument('symbols', nargs='+')
    score.add_argument('--profile', default='balanced', choices=sorted(SCORING_PROFILES))
    score.add_argument('--options', action='store_true', help='Include cash-secured put candidates')
    score.add_argument('--record', action='store_true',
                       help="Write today's rating to analysis.db (as the web UI does)")
    score.set_defaults(func=cmd_score)

    bt = sub.add_parser('backtest', help='Replay the scorecard over a date range')
    bt.add_argument('symbol')
    bt.add_argument('--start', required=True)
    bt.add_argument('--end', required=True)
    bt.add_argument('--profile', default='balanced', choices=sorted(SCORING_PROFILES))
    bt.add_argument('--holding-period-days', type=int, default=stock_app.BACKTEST_HOLDING_PERIOD_DAYS)
    bt.add_argument('--step-days', type=int, default=stock_app.BACKTEST_STEP_DAYS)
    bt.add_argument('--full', action='store_true', help='Include per-step detail and equity curve')
    bt.add_argument('--record', action='store_true', help='Persist the run to analysis.db')
    bt.set_defaults(func=cmd_backtest)

    sub.add_parser('watchlist', help='Show the watchlist and holdings').set_defaults(func=cmd_watchlist)
    sub.add_parser('profiles', help='List scoring profiles').set_defaults(func=cmd_profiles)

    sync = sub.add_parser('sync-holdings',
                          help='Compare IBKR positions with holdings (read-only; --apply to write them)')
    sync.add_argument('--apply', action='store_true', help='Write the positions into analysis.db')
    sync.add_argument('--remove-missing', action='store_true',
                      help='With --apply, also delete holdings IBKR no longer reports')
    sync.set_defaults(func=cmd_sync_holdings)

    pf = sub.add_parser('portfolio', help='Holdings analytics: value, weights, exposures, warnings')
    pf.add_argument('--full', action='store_true', help='Include every enriched field per holding')
    pf.add_argument('--record', action='store_true', help="Write today's ratings to analysis.db")
    pf.set_defaults(func=cmd_portfolio)

    radar = sub.add_parser('earnings-radar', help='Holdings reporting soon, with past and implied moves')
    radar.add_argument('--days', type=int, default=21)
    radar.add_argument('--record', action='store_true', help="Write today's ratings to analysis.db")
    radar.set_defaults(func=cmd_earnings_radar)

    tr = sub.add_parser('track-records', help="How each holding's current label has done historically")
    tr.add_argument('--refresh', action='store_true', help='Backtest holdings whose record is missing/stale')
    tr.add_argument('--all', action='store_true', help='With --refresh, recompute every record')
    tr.set_defaults(func=cmd_track_records)

    dg = sub.add_parser('digest', help='What changed since the last saved digest and what needs attention')
    dg.add_argument('--save', action='store_true',
                    help="Store this run as the new baseline, journal its changes and record today's ratings")
    dg.add_argument('--no-watchlist', action='store_true', help='Holdings only')
    dg.add_argument('--full', action='store_true', help='Include the thresholds used')
    dg.set_defaults(func=cmd_digest)

    jr = sub.add_parser('journal', help='Read or append journal entries')
    jr_sub = jr.add_subparsers(dest='journal_command', required=True)
    jr_list = jr_sub.add_parser('list', help='Entries, newest first')
    jr_list.add_argument('--symbol')
    jr_list.add_argument('--portfolio', action='store_true', help='Only portfolio-level entries')
    jr_list.add_argument('--since', help='YYYY-MM-DD')
    jr_list.add_argument('--limit', type=int, default=30)
    jr_add = jr_sub.add_parser('add', help='Append an entry')
    jr_add.add_argument('--symbol', help='Omit for a portfolio-level entry')
    jr_add.add_argument('--author', default='claude', choices=journal.AUTHORS)
    jr_add.add_argument('--kind', default='review', choices=('note', 'review'))
    body = jr_add.add_mutually_exclusive_group(required=True)
    body.add_argument('--text')
    body.add_argument('--file', help='Read the entry text (markdown) from a file')
    jr.set_defaults(func=cmd_journal)

    th = sub.add_parser('thesis', help='Show theses, or one symbol with its timeline; --set to write')
    th.add_argument('symbol', nargs='?')
    th.add_argument('--set', action='store_true', help='Write the given fields (others keep their value)')
    th.add_argument('--thesis')
    th.add_argument('--exit-criteria', dest='exit_criteria')
    th.add_argument('--review-date', dest='review_date', help='YYYY-MM-DD')
    th.add_argument('--author', default='user', choices=('user', 'claude'))
    th.add_argument('--limit', type=int, default=20)
    th.set_defaults(func=cmd_thesis)

    args = parser.parse_args()
    print(json.dumps(_clean(args.func(args)), indent=2, default=str))


if __name__ == '__main__':
    main()
