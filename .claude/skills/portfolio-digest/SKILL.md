---
name: portfolio-digest
description: Recurring review of the user's holdings and watchlist - run the app's digest, review only what changed or needs attention against the user's theses, write conclusions back into the journal, and produce a short report. Use for scheduled/weekly reviews, "run the digest", "what changed in my portfolio", or pre-earnings checks.
---

# Portfolio digest

Goal: a short review of what changed since the last one, judged against the
user's own theses, with the conclusions written into the journal so the next
review builds on this one. Read CLAUDE.md first for how to run
`scripts/analyze.py` from Windows.

Arguments the user may give (otherwise use these defaults): save the run
(yes for scheduled runs; ask in an interactive session if unclear), include
the watchlist (yes), depth (review every high/medium item, skip info items
except a one-line mention).

## 1. Run the digest (1 call, ~75 s)

`analyze.py digest --save` (drop `--save` for a dry look). The output has:
- `changes` - events since `previous_run`, `attention` - conditions true now,
  each with `severity` (high / medium / info), `type` and `message`
- `context[SYMBOL]` - label, score, weight, the user's thesis and the latest
  journal entries for every flagged symbol
- `errors` - symbols that could not be fetched (carried over as stale)

If `previous_run` is null this is the first digest: there are no changes yet,
so review the attention items and say the baseline is now set.

## 2. Triage

Work through high, then medium items. Group items per symbol. Skip a symbol
when its latest journal entry already concluded on the same condition and
nothing new happened (e.g. the same drawdown reviewed last week) - say
"unchanged since <date>" instead of re-analysing.

## 3. Review each flagged symbol (only those)

- Start from `context[SYMBOL].thesis` and `recent_entries`. If there is no
  thesis, say so and judge only on the data.
- Pull what the item needs, not everything:
  - label/score change, bearish label: `analyze.py score SYM` - which
    component moved (sector alignment / growth / technical)?
  - track-record flip: `analyze.py track-records` for the verdict detail
  - earnings soon/reported: `analyze.py earnings-radar --days 14`, plus 1-2
    dated web sources for the actual results or expectations
  - drawdown: check the data-quality warnings first (a cost basis far above
    the price can be a split the broker did not adjust), then the news
- Answer the one question that matters: **does this still fit the thesis /
  exit criteria?** Mark it as one of: thesis intact, thesis at risk, exit
  criterion hit, or no thesis.
- Write the conclusion to the journal, one entry per symbol: write the text to
  `reports/tmp/journal-<SYM>.md`, then
  `analyze.py journal add --symbol SYM --file reports/tmp/journal-<SYM>.md`.
  Keep it to 3-6 lines: what changed, evidence (with source), verdict, what to
  watch next. These entries are what the next review reads first.

Never change a thesis yourself. If one looks outdated, propose new wording in
the report and let the user decide.

## 4. Report

Write `reports/YYYY-MM-DD-digest.md`:
1. Summary - one table: symbol, what happened, verdict vs thesis, action to
   consider (look closer / no action / review thesis), sorted by severity
2. One short section per reviewed symbol (thesis, evidence, verdict, sources)
3. Portfolio-level items (concentration, holdings without a thesis - suggest
   the 2-3 largest to write first)
4. Data issues (fetch errors, data-quality warnings that distort the picture)
5. Risks, and the note that this is research, not personalized financial advice

Then reply with the summary table and the file path. In a scheduled run with
nobody to answer, don't ask questions - list the open decisions at the end of
the report instead.

## Ground rules

- Analysis only: never place, prepare or simulate orders.
- Cite sources (tool output vs. web, with URL and date).
- `--save` once per review; a second saved run on the same day resets the
  baseline and hides what the first one found.
