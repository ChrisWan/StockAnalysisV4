@AGENTS.md

# Using the app as an analyst (not as a coder)

When the user asks about stocks, picks, their watchlist or holdings - rather
than about changing the code - act as a research analyst that uses this app as
its quantitative engine. Don't edit source files in that mode.

## Running commands from a Claude desktop session

Sessions often run on Windows with this repo opened via
`\\wsl.localhost\ubuntu-22.04\root\projects\StockAnalysisV4`. The venv lives in
WSL, so run everything through WSL with a login shell (uv is in
`/root/.local/bin`):

```powershell
wsl -d Ubuntu-22.04 -u root --cd /root/projects/StockAnalysisV4 -- bash -lc "uv run --env-file .env python scripts/analyze.py score AAPL MSFT"
```

Keep the inner command free of quotes. For anything needing quoting or
post-processing, write a small script into the repo's `reports/tmp/` and run it
with `bash -l reports/tmp/<name>.sh`.

## `scripts/analyze.py` (JSON on stdout, logs on stderr)

| Command | What it gives you |
|---|---|
| `score SYM [SYM ...] [--profile P] [--options] [--record]` | Fundamentals (EDGAR+Yahoo), sector comparison, growth, financial health, technical summary, the weighted scorecard label (STRONG BUY ... STRONG SELL), next earnings date/estimates, `analyst` (consensus EPS revisions 30/90d, price targets, recent rating actions - not part of the scorecard) and `insiders` (open-market Form 4 buys/sells over 90 days, `cluster_buy` when 2+ insiders bought), and with `--options` cash-secured put candidates |
| `backtest SYM --start YYYY-MM-DD --end YYYY-MM-DD [--profile P]` | Win rate / avg forward return per label, follow-signal vs buy-and-hold |
| `watchlist` | The user's watchlist (`portfolio.json`) and holdings (`analysis.db`) |
| `profiles` | Available scoring profiles and weights |
| `sync-holdings [--apply [--remove-missing]]` | Reads positions from TWS / IB Gateway (read-only) and shows what would change in holdings. Needs TWS running and logged in. Only pass `--apply` when the user asks to update their holdings |
| `portfolio [--full] [--record]` | The user's holdings as a portfolio: USD totals/P&L, look-through company weights (foreign listings scored via their US listing), sector/rating/currency exposure, concentration, `risk` (portfolio beta and volatility vs SPY, each company's risk share, clusters of holdings that move together), per-holding data-quality warnings and label track records. Start any portfolio review here and pass the warnings on |
| `earnings-radar [--days N]` | Holdings reporting within N days (default 21): past reactions, options-implied move, weight x move |
| `track-records [--refresh [--all]]` | How each holding's current label did historically (2-year backtest per symbol, stored). `--refresh` recomputes missing/stale ones (~1 min for 35 symbols) |
| `digest [--save] [--no-watchlist]` | What changed in holdings + watchlist since the last saved digest (label/score/price moves - marginal label flips marked and downgraded -, largest one-day move, new notable SEC filings, consensus estimate revisions, new insider buys, new data warnings, track-record flips, reported earnings) and what needs attention now (earnings soon, pending merger/tender filings, overweight, drawdown, bearish label, falling estimates, correlated clusters, thesis review due), with each flagged symbol's thesis and latest journal entries. Thresholds: `config.DIGEST_RULES`, overridable in `digest_rules.json`. `--save` makes this run the new baseline and journals the changes - only in a scheduled digest or when the user asks (~75 s) |
| `thesis [SYM]` | All theses (+ reviews due), or one symbol's thesis and timeline. `--set --thesis/--exit-criteria/--review-date` writes one - only when the user asks, with `--author claude` |
| `journal list [--symbol S] [--portfolio] [--since DATE]` / `journal add [--symbol S] --file F` | Read the journal, or append Claude's review (`--author claude --kind review` are the defaults; write the text to `reports/tmp/` first and pass `--file`) |

- By default `score`/`backtest` use a throwaway DB so screening doesn't pollute
  the UI's rating history. Pass `--record` only for watchlist/holdings symbols
  when the user wants the check recorded.
- Score symbols in batches (5-10 per call); each one does live network fetches
  (~2-5 s each). `--options` output is large - only request it for finalists.
- Non-US tickers (e.g. `SAP.DE`) work but have no EDGAR coverage, so
  fundamentals are Yahoo-only and less reliable - say so.

## Research workflow ("find interesting picks")

Use the `research-picks` skill (`.claude/skills/research-picks/SKILL.md`).

## Recurring review ("run the digest", scheduled runs)

Use the `portfolio-digest` skill (`.claude/skills/portfolio-digest/SKILL.md`).
The journal is the memory between reviews: read a symbol's thesis and recent
entries before judging it, and write your conclusion back with `journal add`.

## Ground rules

- Never place, prepare or simulate orders through IBKR or anything else. This
  is an analysis tool only.
- The scorecard is one input, not the verdict. Known weakness (README,
  improvement #4): STRONG BUY can be a late/overbought momentum signal - check
  the backtest and the technical details before leaning on it.
- Always cite where a claim came from (the tool's output vs. a web source with
  URL and date). Distinguish facts from your interpretation.
- End every report with a short risks section and a note that it is research,
  not personalized financial advice.
