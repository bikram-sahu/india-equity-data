# Clean, point-in-time NSE data

`marketdata.nse` builds the data the backtester trusts. It is a separate layer: backtests and apps only **read** it, through `MarketData.eod()`, `members()`, `membership_history()` and `index_coverage()`.

```
NSE / niftyindices public files ──► RAW tables (as published, never edited)
  daily bhavcopy                     nse_bhavcopy        traded OHLC + ISIN, EQ/BE/BZ/RR/IV
  PR archive "Bc" file               nse_corp_actions    ex-date + purpose text, first/last seen
  symbolchange.csv                   nse_symbol_changes
  ind_*list.csv, monthly ZIPs        nse_index_lists, constituent_snapshots
                    │  marketdata nse rebuild (deterministic)
                    ▼
CLEAN tables
  securities, security_symbols       stable id = ISIN issuer prefix (INE081A); renames linked
  eod_prices                         one row per security per day, as actually traded
  adjustment_events                  per corporate action: factor, method, status
  index_membership, index_coverage   PIT intervals + the dates each index is known for
                    │  read-only, adjusted on read "as of" a date
                    ▼
engine / backtests / dashboards
```

Every downloaded file is kept under `data/nse_archive/`, so the database can be rebuilt from originals with `marketdata nse rebuild`.

## Guarantees

- **Prices are as traded.** `adjust="none"` gives actual prices (for cost basis and tax); `"split"` adjusts for splits, bonuses, rights and demergers; `"total"` also reinvests dividends. Adjustment uses only actions with ex-date on or before `as_of` (default: the end of the range), so no future action leaks into the past.
- **Corporate actions are checked.** Split and bonus factors come from NSE's purpose text and must match the price move on the ex-date (combined, when both fall on one day) to be `verified`. Rights, demergers and capital reductions are `estimated` from prices. Actions that disappear from NSE's list before their ex-date are `withdrawn`. NSE's file misses some actions (e.g. SHRIRAMFIN's 1:5 split, Jan 2025): a >40% move within 6% of a standard face-value ratio, with a new ISIN within 5 days, is an `inferred` split; a ratio-like move without an ISIN change is `unconfirmed` and listed for review. Only `verified`, `estimated`, `ok` and `inferred` events are applied.
- **Every trading session is loaded,** including weekend ones (Muhurat, Budget day, special Saturdays). They are found through NSE's previous close: when most stocks' previous close skips the day we last hold, the days in between are fetched.
- **Identity survives renames and splits.** ZOMATO and ETERNAL are one security; Tata Steel keeps its id across the ISIN change after its 2022 split. Rights entitlements, ETFs and fund units are excluded.
- **Membership is point in time and never early.** Monthly lists are dated to the month end they describe, so a mid-month change is picked up late, never early. A stock that stops trading for good leaves the index on its last trading day. NIFTY 100 is derived as NIFTY 50 + Next 50 where its own list is missing (validated where all three exist). NIFTY 500 lists reconstructed from change notices are used only before official monthly lists begin (Oct 2015), since they drift and use stale symbols.
- **No silent fallback.** `members()` raises `IndexCoverageError` for dates outside `index_coverage`.

## Coverage (Nov 2026)

| Index | Known | Not known |
|---|---|---|
| NIFTY 50 | Oct 2015 → today | — |
| NIFTY Next 50, NIFTY 100 | to Mar 2022; Apr 2024 → today | Apr 2022 – Mar 2024 |
| NIFTY 200, NIFTY 500 | to Mar 2022; from 27 Nov 2026 | Apr 2022 – 26 Nov 2026 |

The gaps are periods with no public NSE list. From now on the daily job records every index daily.

## Daily job

`scripts/daily_job.sh` (installed with `scripts/install_daily_job.sh` as a launchd agent; weekdays 19:30 and Saturday 10:00 local time):

1. starts Docker / TimescaleDB if needed and applies migrations;
2. `marketdata nse daily`: loads every missing trading day and any special session, refreshes recent corporate actions, symbol changes, today's index lists and last month's weightage ZIP; rebuilds clean tables; runs checks;
3. writes `data/status/latest.json` (weekday, recent days) or `latest_full.json` (Saturday, whole history), a dated copy and `logs/daily_YYYYMMDD.log`, and sends a macOS notification on failure or when that mode's warnings change.

## Accuracy checks

`marketdata/nse/validate.py`. Each check takes a window: **full** = all history since 2016 (Saturdays, and after any fix: `marketdata nse validate --full`); **incremental** = the last 10 days (weekdays). A full run takes about 40 seconds. `fail` means wrong or missing data and fails the job; `warn` lists items to review. A check that crashes is reported as `fail`.

| Layer | Check | Fails when |
|---|---|---|
| Raw | `freshness` | the last weekday isn't loaded |
| | `calendar` | a weekday is neither loaded nor a confirmed holiday (warns at >25 holidays/yr) |
| | `sessions` | NSE's previous close skips a session we don't hold |
| | `load_failures`, `row_counts` | a load failed; a day has <80% of the usual rows |
| Raw → clean | `reconciliation` | raw equity ISINs per day != clean rows, or an ISIN appears twice |
| Prices | `price_sanity` | impossible OHLC, or traded value outside volume × [low, high] |
| | `prev_close_chain` | *warn*: NSE's previous close is >5% off our prior close for a stock |
| | `unexplained_jumps` | *warn*: >40% move (price ≥ Rs 2) with no applied action |
| Identity | `identity` | a symbol or ISIN maps to two securities at once; a price outside a security's life or under another symbol |
| Actions | `event_factors` | an applied factor is implausible |
| | `corporate_actions` | *warn*: mismatched, unpriced, suspicious or unconfirmed actions |
| Membership | `membership_integrity` | overlapping intervals, members outside coverage, members after delisting |
| | `index_*` | on any covered trading day the count is off nominal by >1% (min 2), or >1% of members unpriced |
| | `nifty100_derivation` | NIFTY 50 + Next 50 differs from NIFTY 100 by >2 names |
| Cross-source | `yahoo_returns` | *warn*: >1% of stock-days differ from Yahoo's return by >1% |
| History | `history_drift` | *warn*: a settled month (older than ~60 days) changed since the last run (`data/status/fingerprints.json`) |

## Commands

```bash
marketdata nse backfill --start 2016-01-01   # download + load a date range
marketdata nse rebuild                       # rebuild clean tables from raw
marketdata nse validate [--full] [--details]  # run checks (recent days, or all history)
marketdata nse daily                         # the scheduled job
```
