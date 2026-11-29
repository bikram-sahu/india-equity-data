"""Data accuracy checks for the clean NSE layer.

Every check takes a date window, so the same check runs two ways:

- **full**: the whole history (first run, weekly, after a rebuild);
- **incremental**: only recently appended days (the daily job), plus a few
  days of overlap so late corrections are caught.

A check returns ``pass`` / ``warn`` / ``fail``. ``fail`` means the data is
wrong or incomplete and the job fails; ``warn`` lists items to review.

Layers checked, raw to clean:

1. Raw completeness: every trading day loaded, no missing special sessions
   (NSE's previous close must chain to the close we hold), no failed loads,
   no short files.
2. Raw → clean reconciliation: every equity row published appears exactly
   once in ``eod_prices``.
3. Prices: impossible OHLC, value inconsistent with volume × price range,
   breaks in NSE's previous-close chain for single stocks, unexplained
   >40% moves.
4. Identity: one security per symbol and per ISIN at a time, prices only
   within a security's life and under its symbol on that date.
5. Corporate actions: factors in a plausible range; actions needing review.
6. Membership: intervals well formed and inside coverage; on every trading
   day the member count is near nominal and every member has a price;
   NIFTY 50 + Next 50 = NIFTY 100.
7. Cross-source: daily returns agree with the Yahoo history kept in
   ``raw_prices``.
8. History drift: monthly fingerprints of settled history must not change
   between runs unless a rebuild meant to change them.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from marketdata.db.session import SessionManager
from marketdata.nse.build import APPLIED_STATUSES
from marketdata.nse.membership import INDICES
from marketdata.nse.read import PRICE_KINDS

NOMINAL = {"NIFTY50": 50, "NIFTYNEXT50": 50, "NIFTY100": 100, "NIFTY200": 200, "NIFTY500": 500}
JUMP = math.log(1.4)  # >40% overnight move needs a corporate action to explain it
EQUITY_FILTER = (
    "series IN ('EQ','BE','BZ','RR','IV') AND isin ~ '^IN[E9]' "
    "AND (substr(isin, 8, 2) = '01' OR series IN ('RR', 'IV'))"
)
HISTORY_START = date(2016, 1, 1)
INCREMENTAL_DAYS = 10  # overlap so late corrections to recent days are re-checked
SETTLED_DAYS = 60  # history older than this should no longer change


@dataclass
class Check:
    name: str
    status: str  # pass | warn | fail
    message: str
    details: list = field(default_factory=list)
    seconds: float = 0.0


@dataclass(frozen=True)
class Scope:
    mode: str  # "full" | "incremental"
    since: date  # first date checked
    today: date

    @classmethod
    def full(cls, today: date | None = None) -> Scope:
        return cls("full", HISTORY_START, today or date.today())

    @classmethod
    def incremental(cls, today: date | None = None, days: int = INCREMENTAL_DAYS) -> Scope:
        today = today or date.today()
        return cls("incremental", today - timedelta(days=days), today)


def _read(sm, sql, **params) -> pd.DataFrame:
    with sm.session_scope() as s:
        r = s.execute(text(sql), params)
        return pd.DataFrame(r.fetchall(), columns=list(r.keys()))


def _records(df: pd.DataFrame, n: int = 25) -> list[dict]:
    return df.head(n).astype(str).to_dict("records")


def _last_weekday(on: date) -> date:
    d = on
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


# ── 1. raw completeness ──────────────────────────────────────────


def check_freshness(sm, sc: Scope) -> Check:
    last_loaded = _read(sm, "SELECT max(date) AS d FROM nse_bhavcopy")["d"].iloc[0]
    log = _read(
        sm,
        "SELECT date, status FROM nse_load_log WHERE dataset = 'bhavcopy' AND date > :d",
        d=last_loaded,
    )
    today = sc.today
    expected = (
        _last_weekday(today - timedelta(days=1)) if today.weekday() < 5 else _last_weekday(today)
    )
    handled = set(log.loc[log["status"].isin(["loaded", "not_published"]), "date"])
    missing = [
        d
        for d in pd.bdate_range(last_loaded + timedelta(days=1), expected).date
        if d not in handled
    ]
    if missing:
        return Check(
            "freshness", "fail", f"Bhavcopy not loaded for {missing}; latest {last_loaded}"
        )
    return Check("freshness", "pass", f"Latest trading day loaded: {last_loaded}")


def check_calendar(sm, sc: Scope) -> Check:
    """Every weekday in the window is either loaded or confirmed not published."""
    log = _read(
        sm,
        """SELECT date, status FROM nse_load_log WHERE dataset = 'bhavcopy'
           AND date BETWEEN :a AND :b""",
        a=sc.since,
        b=sc.today - timedelta(days=1),
    )
    ok = set(log.loc[log["status"].isin(["loaded", "not_published"]), "date"])
    first = _read(sm, "SELECT min(date) AS d FROM nse_bhavcopy")["d"].iloc[0]
    start = max(sc.since, first)
    gaps = [d for d in pd.bdate_range(start, sc.today - timedelta(days=1)).date if d not in ok]
    holidays = log[log["status"] == "not_published"]["date"]
    per_year = pd.Series([d.year for d in holidays if d.weekday() < 5]).value_counts()
    odd_years = {int(y): int(n) for y, n in per_year.items() if n > 25}
    if gaps:
        return Check(
            "calendar",
            "fail",
            f"{len(gaps)} weekdays neither loaded nor confirmed holidays",
            [str(d) for d in gaps[:25]],
        )
    if odd_years:
        return Check(
            "calendar", "warn", f"Implausibly many weekday holidays (NSE has ~15/yr): {odd_years}"
        )
    return Check("calendar", "pass", f"All weekdays since {start} accounted for")


def check_sessions(sm, sc: Scope) -> Check:
    """NSE's previous close must chain to the close we hold for the prior session."""
    from marketdata.nse.load import session_gaps

    gaps = session_gaps(sm, sc.since)
    if gaps.empty:
        return Check(
            "sessions", "pass", "No missing trading sessions (previous-close chain intact)"
        )
    return Check(
        "sessions",
        "fail",
        f"{len(gaps)} days whose previous close skips a session we don't hold",
        _records(gaps),
    )


def check_load_failures(sm, sc: Scope) -> Check:
    bad = _read(
        sm,
        """SELECT dataset, date, message FROM nse_load_log
           WHERE status = 'failed' AND date >= :d ORDER BY date""",
        d=sc.since,
    )
    if bad.empty:
        return Check("load_failures", "pass", f"No failed loads since {sc.since}")
    return Check("load_failures", "fail", f"{len(bad)} failed loads", _records(bad))


def check_row_counts(sm, sc: Scope) -> Check:
    """Each day's file has at least 80% of the rows of the 20 sessions before it."""
    rows = _read(
        sm,
        """SELECT date, count(*) AS n FROM nse_bhavcopy WHERE date >= CAST(:d AS date) - 40
           GROUP BY date ORDER BY date""",
        d=sc.since,
    )
    if len(rows) < 5:
        return Check("row_counts", "warn", "Not enough days to compare")
    rows["median"] = rows["n"].shift().rolling(20, min_periods=5).median()
    # weekend sessions (Muhurat, Budget day) legitimately trade fewer stocks
    weekday = pd.to_datetime(rows["date"]).dt.weekday < 5
    short = rows[(rows["date"] >= sc.since) & weekday & (rows["n"] < 0.8 * rows["median"])]
    if not short.empty:
        return Check(
            "row_counts", "fail", f"{len(short)} days with <80% of usual rows", _records(short)
        )
    last = rows.iloc[-1]
    return Check(
        "row_counts", "pass", f"{last['date']}: {last['n']} rows (median {last['median']:.0f})"
    )


# ── 2. raw → clean reconciliation ────────────────────────────────


def check_reconciliation(sm, sc: Scope) -> Check:
    diff = _read(
        sm,
        f"""SELECT date, coalesce(r.n, 0) AS raw_isins, coalesce(c.m, 0) AS clean_rows FROM
              (SELECT date, count(DISTINCT isin) n FROM nse_bhavcopy
               WHERE date >= :d AND {EQUITY_FILTER} GROUP BY date) r
            FULL JOIN (SELECT date, count(*) m FROM eod_prices WHERE date >= :d GROUP BY date) c
            USING (date) WHERE r.n IS DISTINCT FROM c.m ORDER BY date""",
        d=sc.since,
    )
    dup = _read(
        sm,
        """SELECT date, isin, count(*) AS n FROM eod_prices WHERE date >= :d
           GROUP BY 1, 2 HAVING count(*) > 1""",
        d=sc.since,
    )
    if not diff.empty or not dup.empty:
        return Check(
            "reconciliation",
            "fail",
            f"{len(diff)} days where raw equity ISINs != clean rows; {len(dup)} duplicated ISIN-days",
            _records(diff) + _records(dup),
        )
    return Check(
        "reconciliation", "pass", "Every published equity row is in eod_prices exactly once"
    )


# ── 3. prices ────────────────────────────────────────────────────


def check_price_sanity(sm, sc: Scope) -> Check:
    bad = _read(
        sm,
        """SELECT date, symbol, open, high, low, close, volume, value FROM eod_prices
           WHERE date >= :d AND (
                 close <= 0 OR open <= 0 OR low > high
              OR open > high * 1.0001 OR open < low * 0.9999
              OR close > high * 1.0001 OR close < low * 0.9999
              OR volume < 0 OR value < 0
              OR (volume > 0 AND (value < low * volume * 0.99 OR value > high * volume * 1.01)))
           ORDER BY date LIMIT 100""",
        d=sc.since,
    )
    if bad.empty:
        return Check(
            "price_sanity", "pass", "OHLC within range and traded value = volume x price range"
        )
    return Check("price_sanity", "fail", f"{len(bad)}+ rows with impossible values", _records(bad))


def prev_close_breaks(sm, since: date) -> pd.DataFrame:
    """Stock-days where NSE's previous close differs from the close we hold by >5%.

    NSE's PREVCLOSE is not adjusted for corporate actions, so for a stock that
    traded on consecutive sessions it equals our previous close. A break means
    a wrong price, a wrong security mapping, or (rarely) an NSE-side revision.
    """
    return _read(
        sm,
        """WITH x AS (
               SELECT security_id, symbol, date, close, prev_close,
                      lag(close) OVER w AS our_prev, lag(date) OVER w AS prev_date
               FROM eod_prices WHERE date >= CAST(:d AS date) - 15
               WINDOW w AS (PARTITION BY security_id ORDER BY date))
           SELECT symbol, prev_date, date, our_prev, prev_close AS nse_prev, close FROM x
           WHERE date >= :d AND our_prev > 0 AND prev_close > 0 AND date - prev_date <= 5
             AND abs(ln(prev_close / our_prev)) > 0.05
           ORDER BY date""",
        d=since,
    )


def check_prev_close_chain(sm, sc: Scope) -> Check:
    breaks = prev_close_breaks(sm, sc.since)
    if breaks.empty:
        return Check("prev_close_chain", "pass", "NSE previous close matches our prior close")
    return Check(
        "prev_close_chain",
        "warn",
        f"{len(breaks)} stock-days where NSE's previous close differs >5% from ours",
        _records(breaks.sort_values("date", ascending=False)),
    )


def unexplained_jumps(sm, since: date) -> pd.DataFrame:
    """Overnight moves beyond 40% with no applied price event between the two days."""
    px = _read(
        sm,
        """SELECT security_id, symbol, date, close FROM eod_prices WHERE date >= :d
           ORDER BY security_id, date""",
        d=since - timedelta(days=10),
    )
    if px.empty:
        return px
    px["close"] = px["close"].astype(float)
    px["prev_date"] = px.groupby("security_id")["date"].shift()
    px["prev_close"] = px.groupby("security_id")["close"].shift()
    px = px.dropna(subset=["prev_close"])
    # below Rs 2 one tick (5 paise) is several percent: those moves are noise
    px = px[px[["prev_close", "close"]].min(axis=1) >= 2]
    px["move"] = (px["close"] / px["prev_close"]).apply(math.log)
    jumps = px[(px["move"].abs() > JUMP) & (px["date"] >= since)]
    if jumps.empty:
        return jumps
    ev = _read(
        sm,
        """SELECT security_id, ex_date, kind, price_factor, status FROM adjustment_events
           WHERE kind = ANY(:k)""",
        k=list(PRICE_KINDS),
    )
    applied = ev[ev["status"].isin(APPLIED_STATUSES)]
    keep = []
    for j in jumps.itertuples(index=False):
        e = applied[
            (applied["security_id"] == j.security_id)
            & (applied["ex_date"] > j.prev_date)
            & (applied["ex_date"] <= j.date)
        ]
        if e.empty:
            keep.append(j)
            continue
        factor = math.prod(e["price_factor"])
        if abs(j.move - math.log(factor)) > JUMP:  # event doesn't explain the move
            keep.append(j)
    return pd.DataFrame(keep)


def check_unexplained_jumps(sm, sc: Scope) -> Check:
    # the daily run still reviews a year, so open items stay visible
    since = sc.since if sc.mode == "full" else sc.today - timedelta(days=400)
    jumps = unexplained_jumps(sm, since)
    if jumps.empty:
        return Check("unexplained_jumps", "pass", f"No unexplained >40% moves since {since}")
    return Check(
        "unexplained_jumps",
        "warn",
        f"{len(jumps)} overnight moves >40% without a matching corporate action",
        _records(jumps[["symbol", "prev_date", "date", "prev_close", "close"]], 50),
    )


# ── 4. identity ──────────────────────────────────────────────────


def check_identity(sm, sc: Scope) -> Check:
    problems = {
        "symbol held by two securities at once": """
            SELECT a.symbol, a.security_id AS a, b.security_id AS b FROM security_symbols a
            JOIN security_symbols b ON a.symbol = b.symbol AND a.security_id < b.security_id
             AND a.valid_from <= b.valid_to AND b.valid_from <= a.valid_to LIMIT 20""",
        "security with two symbols at once": """
            SELECT a.security_id, a.symbol AS a, b.symbol AS b FROM security_symbols a
            JOIN security_symbols b ON a.security_id = b.security_id
             AND (a.symbol, a.valid_from) < (b.symbol, b.valid_from)
             AND a.valid_from <= b.valid_to AND b.valid_from <= a.valid_to LIMIT 20""",
        "ISIN mapped to two securities": """
            SELECT isin, array_agg(DISTINCT security_id) AS ids FROM eod_prices
            GROUP BY isin HAVING count(DISTINCT security_id) > 1 LIMIT 20""",
        "price outside the security's life": """
            SELECT e.security_id, e.date FROM eod_prices e JOIN securities s USING (security_id)
            WHERE e.date >= :d AND (e.date < s.first_date OR e.date > s.last_date) LIMIT 20""",
        "price under a symbol the security didn't have that day": """
            SELECT e.security_id, e.symbol, e.date FROM eod_prices e WHERE e.date >= :d
            AND NOT EXISTS (SELECT 1 FROM security_symbols s WHERE s.security_id = e.security_id
                AND s.symbol = e.symbol AND e.date BETWEEN s.valid_from AND s.valid_to) LIMIT 20""",
    }
    found = []
    for label, sql in problems.items():
        df = _read(sm, sql, d=sc.since)
        if not df.empty:
            found.append({"problem": label, "examples": _records(df, 5)})
    if found:
        return Check("identity", "fail", "; ".join(f["problem"] for f in found), found)
    return Check(
        "identity", "pass", "One security per symbol and ISIN at a time; prices match mappings"
    )


# ── 5. corporate actions ─────────────────────────────────────────


def check_event_factors(sm, sc: Scope) -> Check:
    bad = _read(
        sm,
        """SELECT e.security_id, e.ex_date, e.kind, e.price_factor, e.cash, e.status, e.purpose,
                  p.close AS prior_close
           FROM adjustment_events e
           LEFT JOIN LATERAL (SELECT close FROM eod_prices q WHERE q.security_id = e.security_id
                              AND q.date < e.ex_date ORDER BY date DESC LIMIT 1) p ON true
           WHERE e.ex_date >= :d AND e.status = ANY(:applied) AND (
                 (e.kind = 'bonus' AND NOT (e.price_factor > 0 AND e.price_factor < 1))
              OR (e.kind = 'split' AND e.price_factor = 1)  -- consolidations are > 1
              OR (e.kind IN ('rights', 'demerger') AND NOT (e.price_factor > 0.05 AND e.price_factor <= 1))
              OR (e.price_factor <= 0 OR e.price_factor > 20)
              OR (e.kind = 'dividend' AND (e.cash < 0 OR e.cash > 0.5 * p.close)))
           ORDER BY e.ex_date""",
        d=sc.since,
        applied=list(APPLIED_STATUSES),
    )
    if bad.empty:
        return Check(
            "event_factors", "pass", "Applied corporate-action factors in plausible ranges"
        )
    return Check(
        "event_factors",
        "fail",
        f"{len(bad)} applied events with implausible factors",
        _records(bad),
    )


def check_corporate_actions(sm, sc: Scope) -> Check:
    since = sc.since if sc.mode == "full" else sc.today - timedelta(days=400)
    ev = _read(
        sm,
        """SELECT e.security_id, s.symbol, e.ex_date, e.kind, e.price_factor, e.observed_ratio,
                  e.status, e.note, e.purpose
           FROM adjustment_events e
           LEFT JOIN LATERAL (SELECT symbol FROM security_symbols ss WHERE ss.security_id = e.security_id
                              ORDER BY valid_from DESC LIMIT 1) s ON true
           WHERE e.ex_date >= :d
             AND ((e.kind <> 'dividend' AND e.status IN ('mismatch', 'unpriced'))
                  OR e.status IN ('suspicious', 'unconfirmed'))
           ORDER BY e.ex_date""",
        d=since,
    )
    if ev.empty:
        return Check(
            "corporate_actions",
            "pass",
            f"All price-affecting actions since {since} verified or estimated",
        )
    return Check(
        "corporate_actions", "warn", f"{len(ev)} corporate actions need review", _records(ev, 50)
    )


# ── 6. membership ────────────────────────────────────────────────


def check_membership_integrity(sm, sc: Scope) -> Check:
    problems = {
        "overlapping intervals": """
            SELECT a.index_name, a.security_id, a.valid_from, b.valid_from AS overlaps FROM index_membership a
            JOIN index_membership b ON a.index_name = b.index_name AND a.security_id = b.security_id
             AND a.valid_from < b.valid_from AND coalesce(a.valid_to, '9999-12-31') >= b.valid_from LIMIT 20""",
        "interval ends before it starts": """
            SELECT * FROM index_membership WHERE valid_to < valid_from LIMIT 20""",
        "member starts outside known coverage": """
            SELECT m.index_name, m.symbol, m.valid_from FROM index_membership m
            WHERE NOT EXISTS (SELECT 1 FROM index_coverage c WHERE c.index_name = m.index_name
                  AND m.valid_from BETWEEN c.covered_from AND c.covered_to) LIMIT 20""",
        "member is not a known security": """
            SELECT m.index_name, m.security_id FROM index_membership m
            LEFT JOIN securities s USING (security_id) WHERE s.security_id IS NULL LIMIT 20""",
        "member after the security stopped trading": """
            SELECT m.index_name, m.symbol, m.valid_to, s.last_date FROM index_membership m
            JOIN securities s USING (security_id)
            WHERE s.last_date < (SELECT max(date) FROM eod_prices) - 30
              AND coalesce(m.valid_to, '9999-12-31') > s.last_date LIMIT 20""",
    }
    found = []
    for label, sql in problems.items():
        df = _read(sm, sql)
        if not df.empty:
            found.append({"problem": label, "examples": _records(df, 5)})
    if found:
        return Check("membership_integrity", "fail", "; ".join(f["problem"] for f in found), found)
    return Check(
        "membership_integrity", "pass", "Membership intervals well formed and inside coverage"
    )


def membership_by_day(sm, since: date, until: date) -> pd.DataFrame:
    """Per index and trading day in coverage: members, and members without a price."""
    return _read(
        sm,
        """WITH d AS (SELECT DISTINCT date FROM eod_prices WHERE date BETWEEN :a AND :b
                      AND extract(isodow FROM date) < 6),
                cov AS (SELECT c.index_name, d.date FROM index_coverage c
                        JOIN d ON d.date BETWEEN c.covered_from AND c.covered_to)
           SELECT cov.index_name, cov.date, count(m.security_id) AS members,
                  count(m.security_id) - count(e.security_id) AS unpriced,
                  array_remove(array_agg(CASE WHEN e.security_id IS NULL THEN m.symbol END), NULL)
                      AS unpriced_symbols
           FROM cov
           LEFT JOIN index_membership m ON m.index_name = cov.index_name
                AND cov.date >= m.valid_from AND (m.valid_to IS NULL OR cov.date <= m.valid_to)
           LEFT JOIN eod_prices e ON e.security_id = m.security_id AND e.date = cov.date
           GROUP BY 1, 2 ORDER BY 1, 2""",
        a=since,
        b=until,
    )


def check_membership_daily(sm, sc: Scope) -> list[Check]:
    """On every covered trading day: member count near nominal, every member priced."""
    df = membership_by_day(sm, sc.since, sc.today)
    checks = []
    for idx in INDICES:
        g = df[df["index_name"] == idx]
        nominal = NOMINAL[idx]
        if g.empty:
            checks.append(
                Check(f"index_{idx}", "warn", f"No covered trading days since {sc.since}")
            )
            continue
        tol = max(2, round(nominal * 0.01))
        off = g[(g["members"] < nominal - tol) | (g["members"] > nominal + tol + 1)]
        unpriced = g[g["unpriced"] > 0]
        many_unpriced = g[g["unpriced"] > max(2, nominal // 100)]
        msgs = [
            f"{len(g)} days, {g['members'].min()}-{g['members'].max()} members "
            f"(latest {g['members'].iloc[-1]} on {g['date'].iloc[-1]})"
        ]
        status, details = "pass", []
        if not off.empty:
            status = "fail"
            msgs.append(f"{len(off)} days outside {nominal - tol}-{nominal + tol + 1}")
            details += _records(off[["date", "members"]], 10)
        if not many_unpriced.empty:
            status = "fail"
        if not unpriced.empty:
            status = status if status == "fail" else "warn"
            msgs.append(f"{int(unpriced['unpriced'].sum())} member-days without a price")
            details += _records(unpriced[["date", "unpriced", "unpriced_symbols"]], 10)
        checks.append(Check(f"index_{idx}", status, "; ".join(msgs), details))
    return checks


def check_derivation(sm, sc: Scope) -> Check:
    from marketdata.nse.membership import check_derivation as derive
    from marketdata.nse.membership import collect_lists

    res = derive(collect_lists(sm))
    # TATAMTRDVR (Tata Motors DVR) sat in NIFTY 100 but in neither part until
    # 2024; differences of one or two names are such exceptions, not errors.
    big = [m for m in res["mismatches"] if m[1] > 2]
    if big:
        return Check(
            "nifty100_derivation",
            "fail",
            f"NIFTY 50 + Next 50 != NIFTY 100 on {len(big)} of {res['dates_checked']} dates",
            [{"date": str(d), "difference": n} for d, n in big[:20]],
        )
    extra = (
        f" (within 2 names on {len(res['mismatches'])}: share-class exceptions)"
        if res["mismatches"]
        else ""
    )
    return Check(
        "nifty100_derivation",
        "pass",
        f"NIFTY 50 + Next 50 matches NIFTY 100 on {res['dates_checked']} dates{extra}",
    )


# ── 7. cross-source ──────────────────────────────────────────────


def check_yahoo_returns(sm, sc: Scope, tolerance: float = 0.01) -> Check:
    """Daily returns vs Yahoo (raw_prices) for the stocks it has, away from ex-dates."""
    df = _read(
        sm,
        """WITH ours AS (
               SELECT e.security_id, e.symbol, e.date, e.close,
                      lag(e.close) OVER w AS pc, lag(e.date) OVER w AS pd
               FROM eod_prices e
               WHERE e.date >= CAST(:d AS date) - 10
                 AND e.security_id IN (SELECT ss.security_id FROM security_symbols ss
                                       JOIN (SELECT DISTINCT symbol FROM raw_prices) y USING (symbol))
               WINDOW w AS (PARTITION BY e.security_id ORDER BY e.date)),
           yh AS (
               SELECT symbol, date, close, lag(close) OVER (PARTITION BY symbol ORDER BY date) AS pc,
                      lag(date) OVER (PARTITION BY symbol ORDER BY date) AS pd
               FROM raw_prices WHERE provider = 'yahoo' AND date >= CAST(:d AS date) - 10)
           SELECT o.symbol, o.date, o.close / o.pc - 1 AS ours, y.close / y.pc - 1 AS yahoo
           FROM ours o JOIN yh y ON y.symbol = o.symbol AND y.date = o.date AND y.pd = o.pd
           WHERE o.date >= :d AND o.pc > 0 AND y.pc > 0
             AND NOT EXISTS (SELECT 1 FROM adjustment_events a WHERE a.security_id = o.security_id
                             AND a.ex_date > o.pd AND a.ex_date <= o.date)""",
        d=max(sc.since, date(2020, 1, 1)),
    )
    if df.empty:
        return Check("yahoo_returns", "pass", "No overlapping Yahoo prices in the window")
    df["diff"] = (df["ours"].astype(float) - df["yahoo"].astype(float)).abs()
    bad = df[df["diff"] > tolerance]
    share = len(bad) / len(df)
    msg = (
        f"{len(df)} stock-days vs Yahoo ({df['symbol'].nunique()} stocks): "
        f"median diff {df['diff'].median():.4%}, {share:.2%} differ >{tolerance:.0%}"
    )
    if share > 0.01:
        worst = bad.sort_values("diff", ascending=False)
        return Check("yahoo_returns", "warn", msg, _records(worst, 25))
    return Check("yahoo_returns", "pass", msg)


# ── 8. history drift ─────────────────────────────────────────────


def fingerprints(sm, before: date) -> dict[str, str]:
    """A hash per table and month of settled history."""
    queries = {
        "eod_prices": """SELECT to_char(date, 'YYYY-MM') m, count(*), sum(close), sum(volume),
                                md5(string_agg(security_id || date::text || close::text, ',' ORDER BY security_id, date))
                         FROM eod_prices WHERE date < :b GROUP BY 1""",
        "adjustment_events": """SELECT to_char(ex_date, 'YYYY-MM') m,
                                md5(string_agg(security_id || kind || round(price_factor::numeric, 6)::text
                                               || round(cash::numeric, 4)::text || status, ','
                                               ORDER BY security_id, kind))
                         FROM adjustment_events WHERE ex_date < :b GROUP BY 1""",
        "index_membership": """SELECT to_char(valid_from, 'YYYY-MM') m,
                                md5(string_agg(index_name || security_id || coalesce(valid_to::text, 'open'), ','
                                               ORDER BY index_name, security_id))
                         FROM index_membership WHERE valid_from < :b GROUP BY 1""",
    }
    out = {}
    for table, sql in queries.items():
        for row in _read(sm, sql, b=before).itertuples(index=False):
            out[f"{table}:{row[0]}"] = hashlib.sha1(str(tuple(row[1:])).encode()).hexdigest()[:16]
    return out


def check_history_drift(sm, sc: Scope, path: Path | None) -> Check:
    """Settled history must not change between runs; changed months are listed."""
    if path is None:
        return Check("history_drift", "pass", "Skipped (no fingerprint file)")
    settled = sc.today - timedelta(days=SETTLED_DAYS)
    settled = settled.replace(day=1)  # whole months only
    now = fingerprints(sm, settled)
    previous = json.loads(path.read_text()) if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"settled_before": str(settled), "months": now}, indent=1))
    if previous is None:
        return Check(
            "history_drift", "pass", f"Baseline recorded: {len(now)} table-months before {settled}"
        )
    old = previous["months"]
    changed = sorted(k for k in now if k in old and old[k] != now[k])
    removed = sorted(k for k in old if k not in now)
    if changed or removed:
        return Check(
            "history_drift",
            "warn",
            f"Settled history changed since last run: {len(changed)} table-months changed, "
            f"{len(removed)} removed (expected only after a deliberate fix)",
            changed[:50] + [f"removed {k}" for k in removed[:20]],
        )
    return Check(
        "history_drift", "pass", f"{len(now)} settled table-months unchanged since last run"
    )


# ── runner ───────────────────────────────────────────────────────


def run_all(
    sm: SessionManager,
    today: date | None = None,
    mode: str = "incremental",
    status_dir: Path | None = None,
) -> list[Check]:
    sc = Scope.full(today) if mode == "full" else Scope.incremental(today)
    steps = [
        check_freshness,
        check_calendar,
        check_sessions,
        check_load_failures,
        check_row_counts,
        check_reconciliation,
        check_price_sanity,
        check_prev_close_chain,
        check_unexplained_jumps,
        check_identity,
        check_event_factors,
        check_corporate_actions,
        check_membership_integrity,
        check_membership_daily,
        check_derivation,
        check_yahoo_returns,
        lambda sm, sc: check_history_drift(
            sm, sc, status_dir / "fingerprints.json" if status_dir else None
        ),
    ]
    checks: list[Check] = []
    for step in steps:
        t0 = time.monotonic()
        try:
            res = step(sm, sc)
        except Exception as e:  # a broken check is a failure, not a crash
            name = getattr(step, "__name__", "check").removeprefix("check_")
            res = Check(name, "fail", f"Check crashed: {type(e).__name__}: {e}")
        for c in res if isinstance(res, list) else [res]:
            c.seconds = round(time.monotonic() - t0, 1)
            checks.append(c)
    return checks


def summary(checks: list[Check], mode: str = "incremental") -> dict:
    worst = (
        "fail"
        if any(c.status == "fail" for c in checks)
        else ("warn" if any(c.status == "warn" for c in checks) else "pass")
    )
    return {"status": worst, "mode": mode, "checks": [asdict(c) for c in checks]}
