# Stock Analysis Application V4

Flask-based stock analysis dashboard that combines on-demand market data, peer-relative fundamental checks, and momentum indicators for a manually curated portfolio.

## What The App Does

- Loads stock data only when you select a symbol from the portfolio.
- Caches downloaded market and fundamental data in memory for one hour per symbol.
- Stores the last successful stock payload on disk so a recent snapshot can be reused if live fetches fail.
- Shows fundamental metrics such as valuation, profitability, growth, and financial health.
- Compares selected company metrics against sector benchmark medians stored in `sector_benchmarks.json`.
- Generates an interactive technical chart (candlesticks, moving averages, stochastic, MACD, buy/sell markers) rendered client-side.
- Produces an explicit recommendation scorecard by combining sector-relative fundamentals with recent technical signals.
- Shows the next earnings date and EPS/revenue estimates for the selected stock, cached for 24 hours since these rarely change day to day.
- Shows an **Analysts & Insiders** panel per stock: how the consensus EPS for this and next fiscal year moved over 30/90 days (rising / flat / falling, plus how many analysts revised up or down), the mean/low/high price target and its upside, recent rating actions, and open-market insider buys and sells over 90 days from SEC Form 4 filings (two or more different insiders buying = **cluster buy**; sales under 10b5-1 plans are shown separately). Reported next to the scorecard, not scored: there is no point-in-time estimate history to backtest a revision component with. Yahoo's rating-action feed can lag by weeks.
- Records each day's scorecard per symbol/profile and flags when a rating has changed since it was last checked - shown per stock when you open it, per position on the Holdings tab, and in-app for the whole Watchlist at once via a "Check for Changes" button (auto-run once on page load).
- Tracks a separate **Holdings** list (what you actually own - shares, average cost basis) alongside the **Watchlist**, with live unrealized P&L and current rating per position.
- Analyzes Holdings as a **portfolio**: total value and P&L in USD (EUR and other listings converted at Yahoo FX rates), look-through by company (NVD.DE and NVDA count as one NVIDIA position), sector / rating / currency exposure, top-5 weight and effective number of positions (1/HHI). Its **risk view** uses the last 120 sessions of daily returns: portfolio beta and annualized volatility against SPY, each company's beta and share of portfolio variance (a small but volatile position can carry far more risk than its weight), and groups of holdings that move together (average correlation of 0.6 or more). Foreign listings of US companies are found automatically by company name and **scored via the US listing** (EDGAR fundamentals, options, earnings history) while priced on the listing you hold; the link button per position overrides the mapping.
- Flags **data-quality problems** per position before you rely on a number: missing price, cost basis far from the price (split/currency mismatch?), a ticker whose Yahoo names disagree or look like a fund, foreign listings with Yahoo-only fundamentals, implausible P/E, extreme growth figures, stale prices and incomplete Yahoo data.
- Shows an **earnings radar** for Holdings: who reports in the next 14-90 days, how the stock moved after its past reports (SEC 8-K item 2.02 dates, close before -> close after), the move options price in (ATM straddle), and that move times the company's weight.
- Gives each position's current label a **track record**: a 2-year backtest per symbol shows how often and how much the stock rose after the same label, compared with its average across all labels (verdict: supported / mixed / contradicted / too few signals). Computed on demand in the background and stored per symbol.
- Keeps an investment **journal** (Journal tab): per company a thesis (why you own or watch it, what would change your mind, a review date) and one timeline of your notes, Claude's reviews and detected changes. Thesis edits keep the previous version on the timeline.
- Runs a **digest** of holdings and watchlist: what changed since the last saved run (label or score moves - a one-step label flip on a score move under 0.3 is marked marginal and reported one severity lower - price moves, the largest single-session move beyond 7%, new notable SEC filings such as merger proxies, 8-K material agreements, unregistered share sales or late-filing notices, consensus EPS revised by 5% or more, new open-market insider buys, new data warnings, track-record flips, earnings reported) and what needs attention now (earnings within 7 days, merger/tender filings on record, position above 15%, drawdown beyond 20% from cost, bearish label on a holding, a held company's EPS consensus down 5% or more over 90 days, a correlated group above 25% of the portfolio or 40% of its risk, thesis review due, holdings without a thesis). SEC filings are classified by form type and 8-K item code only, so news filed under the generic items 7.01/8.01 is not caught. Thresholds live in `config.DIGEST_RULES` and can be overridden in `digest_rules.json`. Saved runs write their changes onto each company's timeline. Built for recurring, partly automated reviews: `scripts/analyze.py digest --save` plus the `portfolio-digest` Claude skill.
- Charts your Holdings' value over time against a benchmark (default SPY) using a dollar-value "shadow portfolio" - the same dollars invested in the benchmark on each position's actual purchase date - so multiple positions bought on different dates don't distort the comparison.
- Lets you **backtest** the recommendation scorecard against history for a chosen symbol and date range, using point-in-time SEC EDGAR data (not today's restated numbers) to avoid lookahead bias, and reports win rate / average forward return per label plus an equity curve.
- For a stock currently rated BUY/STRONG BUY, shows liquid, near-the-money, near-term **cash-secured put candidates** (strike, premium, breakeven, annualized yield) you could sell to open - premium collected now, with the strike as your entry price if assigned. Premium, breakeven, and yield are net of a modeled $1.00 IBKR commission (IBKR Pro Fixed/Lite, 1 contract) for USD contracts, and candidates where the commission would eat more than 25% of the premium are filtered out.

## Current Project Structure

```text
Stock AnalysisV4/
├── src/
│   ├── app.py               # Flask routes + in-memory fetch orchestration
│   ├── config.py            # Paths, cache limits, scoring weights/profiles, backtest defaults
│   ├── data_providers.py    # DataProvider interface, Yahoo provider (incl. put options), composition + selection
│   ├── edgar_provider.py    # SEC EDGAR XBRL fundamentals (validated, default; supports point-in-time as_of queries)
│   ├── ibkr_portfolio.py    # Read-only Interactive Brokers position import for Holdings
│   ├── indicators.py        # Technical indicators and momentum scoring
│   ├── charts.py            # Chart data serialization (rendered client-side)
│   ├── benchmarks.py        # Sector benchmark calculation and persistence
│   ├── scoring.py           # Fundamental analysis + recommendation scorecard
│   ├── backtest.py          # Historical scorecard replay + persistence
│   ├── history.py           # Recommendation history + rating-change detection (SQLite)
│   ├── holdings.py          # Holdings (owned positions) persistence (SQLite)
│   ├── portfolio_analytics.py # Portfolio totals, look-through weights, exposures, concentration, beta/correlation risk (USD base)
│   ├── data_quality.py      # Plausibility warnings per holding
│   ├── earnings_radar.py    # Upcoming earnings, past reactions, implied moves, portfolio impact
│   ├── label_reliability.py # Per-symbol label track records (stored backtests) + background refresh
│   ├── journal.py           # Theses and the journal timeline (SQLite)
│   ├── digest.py            # Snapshots, change detection vs. the last run, attention rules
│   ├── filings.py           # Classifies recent SEC filings (form / 8-K item) into digest events
│   ├── estimates.py         # Consensus EPS revisions, price targets, rating actions
│   ├── insiders.py          # SEC Form 4 parsing + open-market insider buy/sell summary
│   ├── performance.py       # Holdings vs. benchmark (shadow-portfolio comparison)
│   ├── portfolio.py         # Watchlist JSON persistence
│   ├── storage.py           # On-disk stock snapshots
│   └── db.py                # SQLite connection + schema (holdings, recommendation_history, backtest_results)
├── portfolio.json           # (generated at runtime - the Watchlist)
├── sector_benchmarks.json   # (generated at runtime)
├── analysis.db              # (generated at runtime - SQLite)
├── pyproject.toml / uv.lock # Dependencies (uv-managed; see Quick Start)
├── README.md
├── docs/
│   ├── CALCULATION_REVIEW.md
│   ├── EXPANSION_BRAINSTORM.md
│   ├── EXPANSION_EXECUTIVE_SUMMARY.md
│   ├── FINAL_STATUS_REPORT.md
│   ├── PORTFOLIO_MANAGEMENT.md
│   ├── README.md
│   └── stock_analysis.ipynb
├── templates/
│   └── index.html        # Single-page app: Watchlist / Holdings / Benchmarks / Backtesting tabs
├── scripts/
│   └── screenshot.py     # Dev helper: headless-browser screenshot of the running app
└── tests/
    └── test_*.py          # One file per module (imports resolve into src/ via pytest's pythonpath)
```

Application source lives under `src/`; `templates/`, generated data files, and
`tests/` stay at the project root. `config.py`'s `BASE_DIR` resolves two
levels up from `config.py` itself (`src/config.py` → `src/` → repo root), so
`portfolio.json`, `sector_benchmarks.json`, `analysis.db`, and `cache/` always
land at the repo root regardless of where the app is run from. Flask's
`template_folder` is set explicitly (`../templates`) for the same reason.

The UI is a single page with four tabs: **Watchlist** (today's stock-picker/analysis view, unchanged from earlier versions), **Holdings** (positions you actually own, with live P&L and rating), **Benchmarks** (sector benchmark management), and **Backtesting** (run/review historical scorecard replays).

All market data access goes through the `DataProvider` interface in
`data_providers.py`. Two implementations exist - Yahoo Finance (`yfinance`)
and SEC EDGAR (`edgar_provider.py`, fundamentals only) - composed by
`CompositeProvider` (EDGAR overlaid on Yahoo, the default); see Data Sources
below. Interactive Brokers is not a data source: it is only used to import
your positions into Holdings (`ibkr_portfolio.py`). Yahoo also supplies
options-chain data (`get_put_options`) for the cash-secured put panel - free,
no separate account needed, same as the rest of Yahoo's market data.

## Data Sources

The active provider is selected with the `DATA_PROVIDER` environment variable:

| Value                     | Behavior                                                              |
|---------------------------|-----------------------------------------------------------------------|
| `auto` / `edgar` (default)| SEC EDGAR validated fundamentals overlaid on Yahoo market data        |
| `yahoo`                   | Yahoo Finance only                                                    |

The stock API's `fetch_status` shows which provider served each result, and
`fundamental_metrics.fundamentals_source` shows whether EDGAR data was applied.

### SEC EDGAR (default fundamentals source)

Fundamental metrics for US-listed companies are computed directly from XBRL
company facts filed with the SEC (`data.sec.gov`) - audited primary-source
numbers with no data vendor in between, free of charge. Growth rates
(revenue, operating cash flow, ROE), margins, ROE and current ratio come
from quarterly filings; valuation ratios (P/E, P/S, P/B) are computed from
filed EPS/revenue/equity combined with the current market price. Non-US
symbols and any missing metrics transparently keep their Yahoo values.

The SEC requires an identifying User-Agent: set `EDGAR_USER_AGENT` in `.env`
to `"AppName your-email@example.com"` (quotes required).

### Interactive Brokers holdings sync (optional)

**Sync from IBKR** on the Holdings tab (or `scripts/analyze.py sync-holdings`)
reads your current stock positions from TWS / IB Gateway and shows what would
change - new positions, changed share counts or average cost, and holdings
IBKR no longer reports - before you apply it. Applying sets each holding to
IBKR's shares and average cost (no averaging with what was stored) and keeps
any purchase date you entered; removing holdings IBKR doesn't report is a
separate opt-in. The connection is always read-only.

Not imported (listed as skipped instead): options, futures, cash/forex, short
positions, and non-USD listings on exchanges without a known Yahoo suffix
(currently XETRA/Frankfurt → `.DE`/`.F`, Paris `.PA`, Amsterdam `.AS`, SIX
`.SW`). Positions of one symbol across several accounts are combined.
Synced positions have no purchase date, so they're left out of the
performance chart until you add one. Average cost is in the listing's
currency (e.g. EUR for `.DE`); the holdings table still labels it `$`.

IBKR used to be an optional market-data provider too, but validated
fundamentals via `reqFundamentalData` need a paid research bundle, so that
part was removed.

1. Install and run **TWS** (Trader Workstation) or **IB Gateway**, logged in.
   Note: the newer "IBKR Desktop" app does **not** expose the API socket.
2. In TWS: File → Global Configuration → API → Settings:
   - Enable *ActiveX and Socket Clients*
   - Optionally enable *Read-Only API* (recommended; this app never trades)
   - Note the socket port (TWS paper: `7497`, TWS live: `7496`,
     Gateway paper: `4002`, Gateway live: `4001`)
3. Configure via environment variables if the defaults do not fit:
   - `IBKR_HOST` (default `127.0.0.1`)
   - `IBKR_PORT` (default `7497`)
   - `IBKR_CLIENT_ID` (default `11`; each API connection needs a unique id)

When the app runs in WSL, `127.0.0.1` reaches a Windows-side TWS only with
WSL mirrored networking (`networkingMode=mirrored` in `%USERPROFILE%\.wslconfig`);
otherwise set `IBKR_HOST` to the Windows host's IP and add it to TWS's
Trusted IPs.

No credentials are stored in this project: you authenticate by logging into
TWS/Gateway itself (username, password, two-factor via IBKR Mobile), and the
app connects to the already-authenticated TWS over a local socket. Copy
`.env.example` to `.env` for local settings and start the app with
`uv run --env-file .env python src/app.py`.

## Quick Start

### Prerequisites

- [uv](https://docs.astral.sh/uv/) - the only supported way to install and run this project. Dependencies are declared in `pyproject.toml` / pinned in `uv.lock`; there is no `requirements.txt`.
- Python 3.12+ (the project pins 3.13 via `.python-version`; `uv sync` installs it automatically - you don't need Python preinstalled)
- Internet access for market data requests

### Run Locally

```bash
uv sync                              # creates .venv and installs pinned dependencies
uv run python src/app.py             # or: uv run --env-file .env python src/app.py
```

Then open `http://localhost:5000`.

Run the tests with `uv run pytest`.

## How Analysis Works Today

### Fundamental View

- Raw metrics come from the active `DATA_PROVIDER` (see Data Sources above): by default, SEC EDGAR's audited XBRL filings overlaid on Yahoo Finance (`info` plus quarterly statements) for anything EDGAR doesn't cover.
- Growth metrics include quarterly year-over-year revenue growth, operating cash flow growth, and ROE growth.
- Sector comparison uses stored medians for P/E, P/B, P/S, ROE, and profit margin.
- Each sector metric receives a graded 0-10 score based on distance from the sector median (not just a better/worse boolean); the sector alignment component is the average of those scores.
- Negative values (negative P/E, negative ROE or margin) receive an explicit penalty score instead of being silently excluded, and are flagged with a note in the comparison.
- The UI shows raw comparisons plus a recommendation scorecard with weighted component scores.
- Scorecard weights can vary by sector instead of using a single global weighting scheme.

### Technical View

- Price history uses 300 daily bars with adjusted prices.
- Indicators include a 30-day moving average, stochastic oscillator, and MACD.
- Technical recommendation is derived from recent buy and sell signal counts over the last 10 days.

### Recommendation Logic

- Overall recommendation is derived from an explicit scorecard.
- The current scorecard uses sector-specific weight profiles, with a default baseline of 45% sector alignment, 35% growth quality, and 20% technical momentum.
- Each component is exposed by the stock API so the UI can show how the final label was formed.

### Resilience Behavior

- Live requests to the active data provider are retried before the app gives up on a symbol.
- If all retries fail, the app attempts to load the last successful on-disk snapshot for that symbol.
- The UI surfaces whether the result came from a fresh fetch, in-memory cache, or disk snapshot, and which provider served it.

### Backtesting

- Runs on demand from the **Backtesting** tab (or `POST /api/backtest/run`) for a chosen symbol, date range, holding period, and scoring profile - not computed continuously.
- Evaluates the scorecard every `step_days` trading days (default 5) across the window, then measures the realized price return `holding_period_days` later (default 20).
- Technical indicators are computed once on the full price series and read per step by slicing - this is provably lookahead-safe since every indicator (rolling window, EWM, `.shift()`) only ever looks backward; see `tests/test_backtest.py`'s `NoLookaheadProofTests`.
- Fundamentals are point-in-time: `edgar_provider.py` filters XBRL facts to only those filed on or before each evaluation date, so a step never sees a restatement or later filing that hadn't happened yet. Symbols without EDGAR coverage (non-US-listed) still backtest, with the sector/growth component scored neutrally for every step.
- **Known simplification**: sector benchmark medians always use today's `sector_benchmarks.json`, not a historical snapshot (none exists) - this is the one part of the backtest that isn't truly point-in-time, and the approximation gets worse the further back the window goes.
- Reports win rate and average forward return per recommendation label, plus a "follow the signal" vs. buy-and-hold equity curve. Follow-the-signal holds one position at a time: a BUY/STRONG BUY step opens it for one holding period, and signals before its exit are ignored, so overlapping 20-day windows on a 5-day step are never counted twice. Runs saved before this fix overstated follow-the-signal returns; re-run them to compare. Every run is persisted in `analysis.db` for later review.

## Data Files

### `portfolio.json`

- Stores portfolio entries with `symbol`, `name`, and `date_added`.
- Changes made in the UI are written directly back to this file.

### `sector_benchmarks.json`

- Stores precomputed sector medians and metadata.
- Can be refreshed from the UI with the benchmark management controls.
- The app falls back to static defaults if the file is missing or unreadable.
- Refresh requests are throttled between symbols (default 1.0s, configurable via the `BENCHMARK_FETCH_DELAY` environment variable) to avoid provider rate limits.
- Valuation medians (P/E, P/B, P/S) exclude negative values; profitability medians (ROE, profit margin) include them so weak sectors are represented honestly.

### `analysis.db`

- SQLite database (stdlib `sqlite3`, no separate server) holding seven tables: `holdings` (owned positions, incl. the US listing each is scored by), `recommendation_history` (one row per symbol/day/profile, used for rating-change detection), `backtest_results` (persisted backtest reports from the Backtesting tab), `label_track_records` (latest 2-year label statistics per symbol/profile), `theses` (one per company), `journal_entries` (the timeline: notes, reviews, thesis changes, detected changes) and `digest_runs` (each saved digest's snapshot and result, the baseline for the next one).
- Created automatically on first run; schema creation is idempotent, no migration framework. Columns added later (`db.ADDED_COLUMNS`) are added to existing databases with `ALTER TABLE` on connect.

## Important Limitations

- Cache state is held in process memory, so it is not shared across workers or restarts.
- Portfolio/holdings persistence is file- and SQLite-based and assumes a single local user.
- Holdings track a simple aggregate position per symbol (total shares + weighted-average cost basis), not lot-level tax accounting.
- Benchmarks depend on a hard-coded representative stock list rather than a dynamic market universe.
- Backtests use today's sector benchmarks for every historical evaluation date - see the Backtesting section above.
- Yahoo calls are serialized process-wide (yfinance's shared crumb breaks under concurrency), so loading Holdings is bounded by Yahoo round trips: about a minute for ~40 positions uncached, near-instant within the 1-hour cache.
- Earnings-reaction history needs 8-K filings, so foreign private issuers (TSM, NVO - they file 6-K) show the options-implied move only.
- Automated tests (250, one file per module under `tests/`) cover benchmark math, the recommendation scorecard, JSON error responses, provider fallback/composition, SQLite-backed holdings/history/backtest persistence, and the no-lookahead-bias guarantee for both technical indicators and point-in-time EDGAR fundamentals.
- Flask now defaults to `127.0.0.1:5000` with debug mode off unless `FLASK_HOST`, `FLASK_PORT`, or `FLASK_DEBUG` are set.

## Dependencies

- Flask
- yfinance
- pandas
- numpy
- requests (SEC EDGAR access)
- ib_async (Interactive Brokers API client)

The technical chart is rendered client-side with [Lightweight Charts](https://tradingview.github.io/lightweight-charts/) (loaded via CDN, no build step) instead of a Python plotting library - `/api/chart-data/<symbol>` serves the indicator arrays as JSON.

## Suggested Next Improvements

1. Persist a historical sector-benchmarks snapshot so backtests can compare against the sector median as it actually stood on each evaluation date, instead of today's medians (see the Backtesting known simplification above).
2. Move the watchlist (`portfolio.json`) and the in-memory fetch caches (`data_cache`, `fundamental_cache`, `earnings_cache` - per-process, lost on restart) to the same SQLite store used for holdings/history/backtests; needed for multi-user or hosted use. Consider a lot-level option for holdings if accurate realized-gain accounting matters to you.
3. Add a request-cancellation guard (e.g. `AbortController`) in the frontend for rapid stock/profile switching - confirmed harmless today under real usage pacing, but there's no defense if two `loadStockData()` calls ever overlap.
4. Investigate the "STRONG BUY may be a momentum-chasing/overbought signal rather than an early one" pattern surfaced by backtesting NVDA (2024-08 to 2026-07): its 6 STRONG BUY steps had only a 16.7% forward win rate versus 61.5% for plain BUY.

## Status

- Version: 4.0 (Watchlist/Holdings/Benchmarks/Backtesting tabs, SEC EDGAR point-in-time data, SQLite-backed history/holdings/backtests, `src/` layout, in-app watchlist-wide rating-change alerts, cash-secured put candidates for BUY-rated stocks)
- Last verified: 2026-08-07
- Intended use: local analysis workflow
