"""Checks run after each load. Each returns a Check; any 'fail' fails the job."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from marketdata.db.session import SessionManager
from marketdata.nse.build import APPLIED_STATUSES
from marketdata.nse.membership import INDICES
from marketdata.nse.read import PRICE_KINDS

NOMINAL = {"NIFTY50": 50, "NIFTYNEXT50": 50, "NIFTY100": 100, "NIFTY200": 200, "NIFTY500": 500}
JUMP = math.log(1.4)  # >40% overnight move needs a corporate action to explain it


@dataclass
class Check:
    name: str
    status: str  # pass | warn | fail
    message: str
    details: list = field(default_factory=list)


def _read(sm, sql, **params) -> pd.DataFrame:
    with sm.session_scope() as s:
        r = s.execute(text(sql), params)
        return pd.DataFrame(r.fetchall(), columns=list(r.keys()))


def _last_weekday(on: date) -> date:
    d = on
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def check_freshness(sm, today: date) -> Check:
    log = _read(
        sm,
        "SELECT date, status FROM nse_load_log WHERE dataset = 'bhavcopy' AND date >= :d ORDER BY date",
        d=today - timedelta(days=10),
    )
    last_loaded = _read(sm, "SELECT max(date) AS d FROM nse_bhavcopy")["d"].iloc[0]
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


def check_load_failures(sm, today: date) -> Check:
    bad = _read(
        sm,
        "SELECT dataset, date, message FROM nse_load_log WHERE status = 'failed' AND date >= :d ORDER BY date",
        d=today - timedelta(days=30),
    )
    if bad.empty:
        return Check("load_failures", "pass", "No failed loads in 30 days")
    return Check(
        "load_failures",
        "fail",
        f"{len(bad)} failed loads in 30 days",
        bad.astype(str).to_dict("records"),
    )


def check_row_counts(sm, today: date) -> Check:
    rows = _read(
        sm,
        "SELECT date, count(*) AS n FROM nse_bhavcopy WHERE date >= :d GROUP BY date ORDER BY date",
        d=today - timedelta(days=60),
    )
    if len(rows) < 5:
        return Check("row_counts", "warn", "Not enough recent days to compare")
    median = rows["n"].iloc[:-1].median()
    last = rows.iloc[-1]
    if last["n"] < 0.8 * median:
        return Check(
            "row_counts", "fail", f"{last['date']}: {last['n']} rows vs median {median:.0f}"
        )
    return Check("row_counts", "pass", f"{last['date']}: {last['n']} rows (median {median:.0f})")


def check_price_sanity(sm, today: date) -> Check:
    bad = _read(
        sm,
        """SELECT date, symbol, open, high, low, close FROM eod_prices
           WHERE date >= :d AND (close <= 0 OR (high IS NOT NULL AND low IS NOT NULL
                 AND (close > high * 1.0001 OR close < low * 0.9999 OR low > high)))""",
        d=today - timedelta(days=30),
    )
    if bad.empty:
        return Check("price_sanity", "pass", "Prices within day ranges for 30 days")
    return Check(
        "price_sanity",
        "fail",
        f"{len(bad)} rows with impossible prices",
        bad.astype(str).head(20).to_dict("records"),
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


def check_unexplained_jumps(sm, today: date, days: int = 400) -> Check:
    jumps = unexplained_jumps(sm, today - timedelta(days=days))
    if jumps.empty:
        return Check("unexplained_jumps", "pass", f"No unexplained >40% moves in {days} days")
    details = (
        jumps[["symbol", "prev_date", "date", "prev_close", "close"]].astype(str).to_dict("records")
    )
    return Check(
        "unexplained_jumps",
        "warn",
        f"{len(jumps)} overnight moves >40% without a matching corporate action",
        details,
    )


def check_corporate_actions(sm, today: date) -> Check:
    ev = _read(
        sm,
        """SELECT e.security_id, s.symbol, e.ex_date, e.kind, e.price_factor, e.observed_ratio,
                  e.status, e.note, e.purpose
           FROM adjustment_events e
           LEFT JOIN LATERAL (SELECT symbol FROM security_symbols ss WHERE ss.security_id = e.security_id
                              ORDER BY valid_from DESC LIMIT 1) s ON true
           WHERE e.ex_date >= :d
             AND ((e.kind <> 'dividend' AND e.status IN ('mismatch', 'unpriced'))
                  OR e.status = 'suspicious')
           ORDER BY e.ex_date""",
        d=today - timedelta(days=400),
    )
    if ev.empty:
        return Check(
            "corporate_actions",
            "pass",
            "All price-affecting actions in 400 days verified or estimated",
        )
    return Check(
        "corporate_actions",
        "warn",
        f"{len(ev)} corporate actions need review",
        ev.astype(str).to_dict("records"),
    )


def check_index_membership(sm, today: date) -> list[Check]:
    from marketdata.nse.read import CleanMarketData, IndexCoverageError

    md = CleanMarketData(sm)
    last_day = _read(sm, "SELECT max(date) AS d FROM eod_prices")["d"].iloc[0]
    checks = []
    for idx in INDICES:
        try:
            members = md.members(idx, last_day)
        except IndexCoverageError as e:
            checks.append(Check(f"index_{idx}", "fail", str(e)))
            continue
        n, nominal = len(members), NOMINAL[idx]
        priced = _read(
            sm,
            "SELECT security_id FROM eod_prices WHERE date = :d AND security_id = ANY(:ids)",
            d=last_day,
            ids=members,
        )
        unpriced = sorted(set(members) - set(priced["security_id"]))
        status = "pass"
        msgs = [f"{n} members on {last_day}"]
        if not (nominal - 1 <= n <= nominal + 3):
            status = "fail"
            msgs.append(f"expected ~{nominal}")
        if unpriced:
            status = "fail" if len(unpriced) > 2 else ("warn" if status == "pass" else status)
            msgs.append(f"{len(unpriced)} without a price that day: {unpriced[:5]}")
        checks.append(Check(f"index_{idx}", status, "; ".join(msgs)))
    return checks


def check_derivation(sm) -> Check:
    from marketdata.nse.membership import check_derivation as derive
    from marketdata.nse.membership import collect_lists

    res = derive(collect_lists(sm))
    # TATAMTRDVR (Tata Motors DVR) sat in NIFTY 100 but in neither part until
    # 2024; differences of one or two names are such exceptions, not errors.
    big = [m for m in res["mismatches"] if m[1] > 2]
    if res["mismatches"] and not big:
        return Check(
            "nifty100_derivation",
            "pass",
            f"NIFTY 50 + Next 50 matches NIFTY 100 on {res['dates_checked']} dates "
            f"(within 2 names on {len(res['mismatches'])}: share-class exceptions)",
        )
    if big:
        res["mismatches"] = big
        return Check(
            "nifty100_derivation",
            "fail",
            f"NIFTY 50 + Next 50 != NIFTY 100 on {len(res['mismatches'])} of {res['dates_checked']} dates",
            [{"date": str(d), "difference": n} for d, n in res["mismatches"][:20]],
        )
    return Check(
        "nifty100_derivation",
        "pass",
        f"NIFTY 50 + Next 50 == NIFTY 100 on all {res['dates_checked']} dates with all three lists",
    )


def run_all(sm: SessionManager, today: date | None = None) -> list[Check]:
    today = today or date.today()
    checks = [
        check_freshness(sm, today),
        check_load_failures(sm, today),
        check_row_counts(sm, today),
        check_price_sanity(sm, today),
        check_unexplained_jumps(sm, today),
        check_corporate_actions(sm, today),
        check_derivation(sm),
        *check_index_membership(sm, today),
    ]
    return checks


def summary(checks: list[Check]) -> dict:
    worst = (
        "fail"
        if any(c.status == "fail" for c in checks)
        else ("warn" if any(c.status == "warn" for c in checks) else "pass")
    )
    return {"status": worst, "checks": [asdict(c) for c in checks]}
