"""Load NSE archive files into the raw tables, exactly as published."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from marketdata.core.logging import get_logger
from marketdata.db.session import SessionManager
from marketdata.nse import parsers
from marketdata.nse.sources import INDEX_LIST_FILES, NotPublishedError, NSEArchive

logger = get_logger("nse.load")


def _records(df: pd.DataFrame) -> list[dict]:
    return df.astype(object).where(df.notna(), None).to_dict("records")


def _log(sm: SessionManager, dataset: str, d: date, status: str, rows: int, msg: str = "") -> None:
    with sm.session_scope() as s:
        s.execute(
            text("""
                INSERT INTO nse_load_log (dataset, date, status, rows, message)
                VALUES (:dataset, :date, :status, :rows, :msg)
                ON CONFLICT (dataset, date) DO UPDATE
                SET status = EXCLUDED.status, rows = EXCLUDED.rows,
                    message = EXCLUDED.message, loaded_at = now()
            """),
            {"dataset": dataset, "date": d, "status": status, "rows": rows, "msg": msg[:500]},
        )


def load_bhavcopy(sm: SessionManager, archive: NSEArchive, d: date) -> int:
    """Load one trading day's bhavcopy. Returns rows, or 0 for a holiday."""
    try:
        df = parsers.parse_bhavcopy(archive.bhavcopy(d))
    except NotPublishedError:
        _log(sm, "bhavcopy", d, "not_published", 0)
        return 0
    if df.empty:
        _log(sm, "bhavcopy", d, "empty", 0)
        return 0
    if (df["date"] != d).any():
        bad = sorted(set(df["date"]) - {d})
        raise ValueError(f"Bhavcopy for {d} contains other dates: {bad[:3]}")
    with sm.session_scope() as s:
        s.execute(text("DELETE FROM nse_bhavcopy WHERE date = :d"), {"d": d})
        s.execute(
            text("""
                INSERT INTO nse_bhavcopy (date, symbol, series, isin, open, high, low, close,
                    last, prev_close, volume, value, trades)
                VALUES (:date, :symbol, :series, :isin, :open, :high, :low, :close,
                    :last, :prev_close, :volume, :value, :trades)
            """),
            _records(df),
        )
    _log(sm, "bhavcopy", d, "loaded", len(df))
    return len(df)


def load_corporate_actions(sm: SessionManager, archive: NSEArchive, d: date) -> int:
    """Load the corporate actions announced in the day's PR archive."""
    try:
        df = parsers.parse_corporate_actions(archive.corporate_actions(d))
    except NotPublishedError:
        _log(sm, "corp_actions", d, "not_published", 0)
        return 0
    df["seen"] = d
    with sm.session_scope() as s:
        if not df.empty:
            s.execute(
                text("""
                    INSERT INTO nse_corp_actions (symbol, series, ex_date, record_date, purpose,
                        first_seen, last_seen)
                    VALUES (:symbol, :series, :ex_date, :record_date, :purpose, :seen, :seen)
                    ON CONFLICT (symbol, ex_date, purpose) DO UPDATE
                    SET first_seen = LEAST(nse_corp_actions.first_seen, EXCLUDED.first_seen),
                        last_seen = GREATEST(nse_corp_actions.last_seen, EXCLUDED.last_seen),
                        record_date = COALESCE(EXCLUDED.record_date, nse_corp_actions.record_date)
                """),
                _records(df),
            )
    _log(sm, "corp_actions", d, "loaded", len(df))
    return len(df)


def load_symbol_changes(sm: SessionManager, archive: NSEArchive) -> int:
    df = parsers.parse_symbol_changes(archive.symbol_changes())
    with sm.session_scope() as s:
        s.execute(
            text("""
                INSERT INTO nse_symbol_changes (old_symbol, new_symbol, effective_date, company)
                VALUES (:old_symbol, :new_symbol, :effective_date, :company)
                ON CONFLICT DO NOTHING
            """),
            _records(df),
        )
    _log(sm, "symbol_changes", date.today(), "loaded", len(df))
    return len(df)


def load_index_lists(
    sm: SessionManager,
    archive: NSEArchive,
    on: date | None = None,
    indices: list[str] | None = None,
) -> dict[str, int]:
    """Record the published constituent lists (one snapshot per index per day).

    Lists change only at the start of a trading day, so a list fetched on a
    weekend or holiday is dated to the last trading day loaded.
    """
    on = on or date.today()
    with sm.session_scope() as s:
        last_trading = s.execute(
            text("SELECT max(date) FROM nse_bhavcopy WHERE date <= :d"), {"d": on}
        ).scalar()
    if last_trading:
        on = last_trading
    counts = {}
    for index_name in indices or list(INDEX_LIST_FILES):
        df = parsers.parse_index_list(archive.index_list(index_name, on))
        df["index_name"], df["as_of"], df["source"] = index_name, on, "niftyindices_list"
        with sm.session_scope() as s:
            s.execute(
                text(
                    "DELETE FROM nse_index_lists WHERE index_name = :i AND as_of = :d AND source = 'niftyindices_list'"
                ),
                {"i": index_name, "d": on},
            )
            s.execute(
                text("""
                    INSERT INTO nse_index_lists (index_name, as_of, symbol, isin, company, industry, source)
                    VALUES (:index_name, :as_of, :symbol, :isin, :company, :industry, :source)
                """),
                _records(df),
            )
        counts[index_name] = len(df)
    _log(sm, "index_lists", on, "loaded", sum(counts.values()), str(counts))
    return counts


def weekdays(start: date, end: date):
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def loaded_dates(sm: SessionManager, dataset: str) -> set[date]:
    with sm.session_scope() as s:
        rows = s.execute(
            text(
                "SELECT date FROM nse_load_log WHERE dataset = :ds AND status IN ('loaded', 'not_published', 'empty')"
            ),
            {"ds": dataset},
        ).fetchall()
    return {r[0] for r in rows}


def backfill(
    sm: SessionManager,
    archive: NSEArchive,
    start: date,
    end: date,
    datasets: tuple[str, ...] = ("bhavcopy", "corp_actions"),
    skip_loaded: bool = True,
) -> dict[str, int]:
    """Load every weekday in [start, end]. Already-loaded days are skipped."""
    loaders = {"bhavcopy": load_bhavcopy, "corp_actions": load_corporate_actions}
    totals = {ds: 0 for ds in datasets}
    done = {ds: loaded_dates(sm, ds) if skip_loaded else set() for ds in datasets}
    days = list(weekdays(start, end))
    for i, d in enumerate(days, 1):
        for ds in datasets:
            if d in done[ds]:
                continue
            try:
                totals[ds] += loaders[ds](sm, archive, d)
            except Exception as e:  # keep going; the day is logged as failed
                logger.error("%s %s failed: %s", ds, d, e)
                _log(sm, ds, d, "failed", 0, str(e))
        if i % 50 == 0:
            logger.info("Backfill %d/%d days (%s)", i, len(days), d)
    return totals
