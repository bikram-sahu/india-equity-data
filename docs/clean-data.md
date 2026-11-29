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
- **Corporate actions are checked.** Split and bonus factors come from NSE's purpose text and must match the price move on the ex-date (combined, when both fall on one day) to be `verified`. Rights, demergers and capital reductions are `estimated` from prices. Actions that disappear from NSE's list before their ex-date are `withdrawn`. Only `verified`, `estimated` and `ok` events are applied.
- **Identity survives renames and splits.** ZOMATO and ETERNAL are one security; Tata Steel keeps its id across the ISIN change after its 2022 split. Rights entitlements, ETFs and fund units are excluded.
- **Membership is point in time and never early.** Monthly lists are dated to the month end they describe, so a mid-month change is picked up late, never early. NIFTY 100 is derived as NIFTY 50 + Next 50 where its own list is missing (validated where all three exist).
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
2. `marketdata nse daily`: loads every missing trading day, refreshes recent corporate actions, symbol changes, today's index lists and last month's weightage ZIP; rebuilds clean tables; runs checks;
3. writes `data/status/latest.json` and `logs/daily_YYYYMMDD.log`, and sends a macOS notification on failure or when warnings change.

Checks: freshness, load failures, row counts, price sanity, unexplained >40% moves, corporate actions needing review, NIFTY 100 derivation, and per-index member count / pricing.

## Commands

```bash
marketdata nse backfill --start 2016-01-01   # download + load a date range
marketdata nse rebuild                       # rebuild clean tables from raw
marketdata nse validate                      # run checks
marketdata nse daily                         # the scheduled job
```
