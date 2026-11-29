"""Rebuild the clean tables from the raw NSE tables, deterministically.

securities / security_symbols
    A security is a listed equity line of one issuer. Its id is the first 7
    ISIN characters of its earliest line (e.g. INE081A for Tata Steel): the
    issuer part survives face-value splits, which change the full ISIN.
    Symbol renames are linked through NSE's symbol-change file, so ZOMATO and
    ETERNAL are one security. A symbol reused by a different issuer is a new
    security.

eod_prices
    One row per security per trading day, as actually traded (EQ series
    preferred over BE/BZ).

adjustment_events
    One row per corporate action with a price effect or cash. Split and bonus
    factors come from NSE's purpose text and are checked against the price
    move on the ex-date; rights, demerger and capital-reduction factors are
    estimated from prices. Only events with an accepted status are applied
    when adjusting prices.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta

import pandas as pd
from sqlalchemy import text

from marketdata.core.logging import get_logger
from marketdata.db.session import SessionManager
from marketdata.nse.parsers import parse_purpose

logger = get_logger("nse.build")

# Accepted when adjusting prices
APPLIED_STATUSES = ("verified", "estimated", "ok", "inferred")
# A split/bonus is verified if the ex-date open / previous close is within
# this log-distance of the stated factor (about +-16%, beyond a normal day).
VERIFY_TOLERANCE = 0.15


def _read(sm: SessionManager, sql: str, **params) -> pd.DataFrame:
    with sm.session_scope() as s:
        result = s.execute(text(sql), params)
        return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


# ── securities ──────────────────────────────────────────────────


class _UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def link_runs(runs: pd.DataFrame, changes: pd.DataFrame) -> pd.DataFrame:
    """Group symbol runs into securities.

    Args:
        runs: [symbol, issuer, first_date, last_date], one row per (symbol, ISIN issuer).
        changes: [old_symbol, new_symbol, effective_date] from NSE's symbol-change file.

    Returns:
        runs with a security_id column.
    """
    runs = runs.copy()
    uf = _UnionFind()
    keys = list(zip(runs["symbol"], runs["issuer"], strict=True))
    for k in keys:
        uf.find(k)
    by_symbol = defaultdict(list)
    for row in runs.itertuples(index=False):
        by_symbol[row.symbol].append(row)

    for ch in changes.itertuples(index=False):
        eff = ch.effective_date
        olds = [
            r
            for r in by_symbol.get(ch.old_symbol, [])
            if eff - timedelta(days=45) <= r.last_date <= eff + timedelta(days=5)
        ]
        news = [
            r
            for r in by_symbol.get(ch.new_symbol, [])
            if eff - timedelta(days=5) <= r.first_date <= eff + timedelta(days=45)
        ]
        best = None
        for o in olds:
            for n in news:
                score = (o.issuer != n.issuer, abs((n.first_date - o.last_date).days))
                if best is None or score < best[0]:
                    best = (score, o, n)
        if best:
            _, o, n = best
            uf.union((o.symbol, o.issuer), (n.symbol, n.issuer))

    # Renames missing from the symbol-change file: same issuer, and the new
    # symbol starts within 10 days after the old one's last trade.
    # An identical full ISIN is the same instrument whatever the gap (e.g. an
    # illiquid InvIT renamed after months without a trade).
    for _, g in runs.sort_values("first_date").groupby("issuer"):
        rows = list(g.itertuples(index=False))
        for prev, cur in zip(rows, rows[1:], strict=False):
            gap = (cur.first_date - prev.last_date).days
            same_isin = getattr(prev, "isin_last", None) is not None and getattr(
                prev, "isin_last", None
            ) == getattr(cur, "isin_first", None)
            if prev.symbol != cur.symbol and gap > 0 and (gap <= 10 or same_isin):
                uf.union((prev.symbol, prev.issuer), (cur.symbol, cur.issuer))

    comps = [uf.find(k) for k in keys]
    runs["component"] = [f"{c[0]}|{c[1]}" for c in comps]
    runs = runs.sort_values(["component", "first_date"])
    first = runs.groupby("component")[["issuer", "first_date"]].first()
    ids = first["issuer"].to_dict()
    counts = first["issuer"].value_counts()
    for comp, iss in ids.items():
        if counts[iss] > 1:  # an issuer prefix reused by another component (e.g. relisting)
            ids[comp] = f"{iss}-{first.at[comp, 'first_date']:%Y%m%d}"
    runs["security_id"] = runs["component"].map(ids)
    return runs.drop(columns="component")


def build_securities(sm: SessionManager) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compute securities and their symbol history from raw bhavcopy + symbol changes."""
    runs = _read(
        sm,
        """
        SELECT symbol, substr(isin, 1, 7) AS issuer, min(date) AS first_date, max(date) AS last_date,
               (array_agg(isin ORDER BY date))[1] AS isin_first,
               (array_agg(isin ORDER BY date DESC))[1] AS isin_last
        FROM nse_bhavcopy
        -- Equity shares (INE / IN9 with ISIN security type 01) plus REIT and
        -- InvIT units (series RR / IV). Excludes ETFs and fund units (INF,
        -- whose "issuer" is the fund house) and rights entitlements (type 20).
        WHERE isin ~ '^IN[E9]' AND (substr(isin, 8, 2) = '01' OR series IN ('RR', 'IV'))
        GROUP BY 1, 2
        """,
    )
    changes = _read(sm, "SELECT old_symbol, new_symbol, effective_date FROM nse_symbol_changes")
    runs = link_runs(runs, changes)
    securities = (
        runs.groupby("security_id")
        .agg(
            issuer_code=("issuer", "first"),
            first_date=("first_date", "min"),
            last_date=("last_date", "max"),
        )
        .reset_index()
    )
    symbols = runs.rename(columns={"first_date": "valid_from", "last_date": "valid_to"})[
        ["security_id", "symbol", "valid_from", "valid_to"]
    ]
    logger.info("Securities: %d from %d symbol runs", len(securities), len(runs))
    return securities, symbols


def rebuild_securities(sm: SessionManager) -> bool:
    """Rewrite securities tables. Returns True if the symbol mapping changed."""
    securities, symbols = build_securities(sm)
    before = _read(sm, "SELECT security_id, symbol, valid_from FROM security_symbols")
    with sm.session_scope() as s:
        s.execute(text("DELETE FROM security_symbols"))
        s.execute(text("DELETE FROM securities"))
        s.execute(
            text("""INSERT INTO securities (security_id, issuer_code, first_date, last_date)
                    VALUES (:security_id, :issuer_code, :first_date, :last_date)"""),
            securities.to_dict("records"),
        )
        s.execute(
            text("""INSERT INTO security_symbols (security_id, symbol, valid_from, valid_to)
                    VALUES (:security_id, :symbol, :valid_from, :valid_to)"""),
            symbols.to_dict("records"),
        )
    key = lambda df: set(map(tuple, df[["security_id", "symbol", "valid_from"]].astype(str).values))  # noqa: E731
    return key(before) != key(symbols)


# ── prices ──────────────────────────────────────────────────────


def rebuild_eod_prices(sm: SessionManager, since=None) -> int:
    """Rewrite eod_prices from raw bhavcopy (all dates, or from ``since``)."""
    where = "WHERE b.date >= :since" if since else ""
    with sm.session_scope() as s:
        if since:
            s.execute(text("DELETE FROM eod_prices WHERE date >= :since"), {"since": since})
        else:
            s.execute(text("TRUNCATE eod_prices"))
        result = s.execute(
            text(f"""
                INSERT INTO eod_prices (security_id, date, symbol, series, isin, open, high, low,
                    close, prev_close, volume, value, trades)
                SELECT DISTINCT ON (ss.security_id, b.date)
                    ss.security_id, b.date, b.symbol, b.series, b.isin, b.open, b.high, b.low,
                    b.close, b.prev_close, b.volume, b.value, b.trades
                FROM nse_bhavcopy b
                -- A symbol belongs to one security at a time: symbol runs are per
                -- (symbol, issuer) and never overlap in time.
                JOIN security_symbols ss
                  ON ss.symbol = b.symbol
                 AND b.date BETWEEN ss.valid_from AND ss.valid_to
                {where}
                ORDER BY ss.security_id, b.date,
                    CASE b.series WHEN 'EQ' THEN 0 WHEN 'RR' THEN 0 WHEN 'IV' THEN 0 WHEN 'BE' THEN 1 ELSE 2 END
            """),
            {"since": since} if since else {},
        )
        n = result.rowcount
    logger.info("eod_prices: %d rows written%s", n, f" since {since}" if since else "")
    return n


# ── corporate actions -> adjustment events ──────────────────────


def build_adjustment_events(sm: SessionManager) -> pd.DataFrame:
    ca = _read(
        sm,
        """
        SELECT DISTINCT ON (c.symbol, c.ex_date, c.purpose)
               c.symbol, c.ex_date, c.purpose, c.first_seen, c.last_seen
        FROM nse_corp_actions c
        ORDER BY c.symbol, c.ex_date, c.purpose
        """,
    )
    if ca.empty:
        return pd.DataFrame()
    syms = _read(sm, "SELECT security_id, symbol, valid_from, valid_to FROM security_symbols")
    last_loaded = _read(sm, "SELECT max(date) AS d FROM nse_bhavcopy")["d"].iloc[0]

    # Map (symbol, ex_date) to the security trading under that symbol then
    by_sym = defaultdict(list)
    for r in syms.itertuples(index=False):
        by_sym[r.symbol].append(r)

    def security_for(symbol, ex_date):
        best = None
        for r in by_sym.get(symbol, []):
            gap = (
                0
                if r.valid_from <= ex_date <= r.valid_to
                else min(abs((ex_date - r.valid_from).days), abs((ex_date - r.valid_to).days))
            )
            if gap <= 30 and (best is None or gap < best[0]):
                best = (gap, r.security_id)
        return best[1] if best else None

    rows = []
    for c in ca.itertuples(index=False):
        sec = security_for(c.symbol, c.ex_date)
        for t in parse_purpose(c.purpose):
            rows.append(
                {
                    "security_id": sec,
                    "symbol": c.symbol,
                    "ex_date": c.ex_date,
                    "kind": t.kind,
                    "price_factor": t.price_factor,
                    "cash": t.cash,
                    "needs_price": t.needs_price,
                    "rights_ratio": t.rights_ratio,
                    "rights_price": t.rights_price,
                    "method": t.method,
                    "purpose": c.purpose,
                    "first_seen": c.first_seen,
                    "last_seen": c.last_seen,
                }
            )
    ev = pd.DataFrame(rows)
    if ev.empty:
        return ev

    unmapped = ev["security_id"].isna()

    # Combine duplicates (same action listed under several purposes or series):
    # one event per security, ex-date and kind; dividends from distinct
    # purposes add up, a price factor is taken once.
    combined = []
    for (_sid, _ex, kind), g in ev[ev["security_id"].notna()].groupby(
        ["security_id", "ex_date", "kind"]
    ):
        rec = g.iloc[0].to_dict()
        if kind == "dividend":
            rec["cash"] = g.drop_duplicates("purpose")["cash"].sum()
        rec["purpose"] = " | ".join(sorted(set(g["purpose"])))
        rec["first_seen"], rec["last_seen"] = g["first_seen"].min(), g["last_seen"].max()
        combined.append(rec)
    mapped = pd.DataFrame(combined)

    # Prices around each ex-date: previous close, ex-date open
    prices = _read(
        sm,
        """
        SELECT security_id, date, open, close FROM eod_prices
        WHERE security_id = ANY(:ids)
        ORDER BY security_id, date
        """,
        ids=list(mapped["security_id"].unique()),
    )
    prices["open"] = prices["open"].astype(float)
    prices["close"] = prices["close"].astype(float)
    by_sec = {k: g.reset_index(drop=True) for k, g in prices.groupby("security_id")}

    sb = mapped[mapped["kind"].isin(["split", "bonus"])]
    combined_factor = sb.groupby(["security_id", "ex_date"])["price_factor"].prod().to_dict()

    out = []
    for e in mapped.itertuples(index=False):
        rec = {
            "security_id": e.security_id,
            "ex_date": e.ex_date,
            "kind": e.kind,
            "price_factor": float(e.price_factor),
            "cash": float(e.cash),
            "purpose": e.purpose,
            "method": e.method,
            "observed_ratio": None,
            "status": None,
            "note": None,
        }
        p = by_sec.get(e.security_id)
        prev_close = ex_open = None
        if p is not None:
            before = p[p["date"] < e.ex_date]
            on_after = p[p["date"] >= e.ex_date]
            if not before.empty and not on_after.empty:
                prev_close = before["close"].iloc[-1]
                ex_open = (
                    on_after["open"].iloc[0]
                    if pd.notna(on_after["open"].iloc[0])
                    else on_after["close"].iloc[0]
                )
                rec["observed_ratio"] = ex_open / prev_close if prev_close else None
                if (on_after["date"].iloc[0] - e.ex_date).days > 7:
                    rec["note"] = f"first trade after ex-date on {on_after['date'].iloc[0]}"

        withdrawn = (
            e.last_seen is not None
            and e.ex_date <= last_loaded
            and (e.ex_date - e.last_seen).days > 4
        )
        if withdrawn:
            rec["status"] = "withdrawn"
            rec["note"] = (
                f"last listed {e.last_seen}, {(e.ex_date - e.last_seen).days} days before ex-date"
            )
        elif e.ex_date > last_loaded:
            rec["status"] = "upcoming"
        elif e.kind in ("split", "bonus"):
            obs = rec["observed_ratio"]
            # a split and a bonus on the same ex-date move the price together
            combined = combined_factor.get((e.security_id, e.ex_date), rec["price_factor"])
            if obs is None:
                rec["status"] = "no_prices"
            elif abs(math.log(obs / combined)) <= VERIFY_TOLERANCE:
                rec["status"] = "verified"
            else:
                rec["status"] = "mismatch"
                rec["note"] = f"stated factor {combined:.4f}, observed {obs:.4f}"
        elif e.kind == "rights":
            r, n = e.rights_ratio if e.rights_ratio else (None, None)
            if prev_close and r and n and e.rights_price:
                terp = (n * prev_close + r * e.rights_price) / (n + r)
                rec["price_factor"] = min(1.0, terp / prev_close)
                rec["status"] = "estimated"
                rec["method"] = "theoretical ex-rights price (premium as issue price)"
            else:
                rec["status"] = "unpriced"
        elif e.kind in ("demerger", "capital_reduction"):
            obs = rec["observed_ratio"]
            if obs is not None and 0.05 < obs < 1.0:
                rec["price_factor"] = obs
                rec["status"] = "estimated"
            else:
                rec["status"] = "unpriced"
                rec["note"] = f"observed ratio {obs}" if obs is not None else "no prices"
        elif e.kind == "dividend":
            if rec["cash"] <= 0:
                rec["status"] = "unknown_amount"
            elif prev_close and rec["cash"] / prev_close > 0.5:
                rec["status"] = "suspicious"
                rec["note"] = f"dividend {rec['cash']} vs price {prev_close:.2f}"
            else:
                rec["status"] = "ok"
        else:
            rec["status"] = "ok"
        out.append(rec)

    result = pd.DataFrame(out)
    logger.info(
        "Adjustment events: %d (%s); %d actions on unmapped symbols",
        len(result),
        result["status"].value_counts().to_dict(),
        int(unmapped.sum()),
    )
    return result


# Face-value changes NSE uses (old -> new) and their price factors; consolidations > 1.
SPLIT_FACTORS = sorted(
    {n / o for o in (10, 5, 2, 1) for n in (5, 2, 1, 0.5) if n < o}
    | {o / n for o in (10, 5, 2, 1) for n in (5, 2, 1, 0.5) if n < o}
)
BONUS_FACTORS = sorted({b / (a + b) for a in range(1, 6) for b in range(1, 6)})
INFER_TOLERANCE = 0.06  # |log(observed / factor)|


def _nearest(r: float, factors) -> tuple[float, float]:
    f = min(factors, key=lambda f: abs(math.log(r / f)))
    return f, abs(math.log(r / f))


def infer_missing_events(sm: SessionManager, ev: pd.DataFrame) -> pd.DataFrame:
    """Splits and bonuses missing from NSE's corporate-action file, found in prices.

    NSE's file misses some actions (e.g. SHRIRAMFIN's 1:5 split on 10 Jan 2025).
    A >40% overnight move with no applied event whose ex-date open/close ratio
    sits within 6% of a standard face-value ratio, and where the ISIN changes
    within 5 days (a face-value change always issues a new ISIN), is recorded
    as an ``inferred`` split and applied. A move matching a split or bonus
    ratio without an ISIN change is recorded ``unconfirmed`` and not applied:
    a crash can mimic a bonus ratio.
    """
    jumps = _read(
        sm,
        """
        WITH x AS (
            SELECT security_id, date, open, close, isin,
                   lag(close) OVER w AS pc, lag(date) OVER w AS pd, lag(isin) OVER w AS pisin
            FROM eod_prices WINDOW w AS (PARTITION BY security_id ORDER BY date))
        SELECT security_id, pd AS prev_date, date, pc, open, close, pisin,
               EXISTS (SELECT 1 FROM eod_prices q WHERE q.security_id = x.security_id
                       AND q.date BETWEEN x.date AND x.date + 5 AND q.isin <> x.pisin) AS isin_changed
        FROM x WHERE pc >= 2 AND abs(ln(close / pc)) > ln(1.4)
        """,
    )
    if jumps.empty:
        return ev.iloc[0:0]
    applied = ev[
        ev["status"].isin(APPLIED_STATUSES)
        & ev["kind"].isin(["split", "bonus", "rights", "demerger", "capital_reduction"])
    ]
    existing = set(zip(ev["security_id"], ev["ex_date"], ev["kind"], strict=True))
    out = []
    for j in jumps.itertuples(index=False):
        e = applied[
            (applied["security_id"] == j.security_id)
            & (applied["ex_date"] > j.prev_date)
            & (applied["ex_date"] <= j.date)
        ]
        r_close = float(j.close) / float(j.pc)
        r_open = float(j.open) / float(j.pc) if j.open else r_close
        if not e.empty and abs(math.log(r_close) - math.log(math.prod(e["price_factor"]))) < 0.15:
            continue  # explained
        f_split, d_split = _nearest(r_open, SPLIT_FACTORS)
        f_bonus, d_bonus = _nearest(r_open, BONUS_FACTORS)
        if j.isin_changed and d_split < INFER_TOLERANCE:
            kind, f, status = "split", f_split, "inferred"
            note = f"not in NSE file; ex-date open/prev close {r_open:.4f}; ISIN changed from {j.pisin}"
        elif min(d_split, d_bonus) < INFER_TOLERANCE:
            kind, f = ("split", f_split) if d_split <= d_bonus else ("bonus", f_bonus)
            status = "unconfirmed"
            note = f"not in NSE file; move {r_open:.4f} matches {kind} {f:.4f} but ISIN unchanged"
        else:
            continue
        if (j.security_id, j.date, kind) in existing:
            continue
        out.append(
            {
                "security_id": j.security_id,
                "ex_date": j.date,
                "kind": kind,
                "price_factor": f,
                "cash": 0.0,
                "purpose": None,
                "method": "inferred from prices and ISIN",
                "observed_ratio": r_close,
                "status": status,
                "note": note,
            }
        )
    inferred = pd.DataFrame(out, columns=ev.columns if not ev.empty else None)
    logger.info(
        "Inferred events: %d applied, %d unconfirmed",
        int((inferred.get("status") == "inferred").sum()) if out else 0,
        int((inferred.get("status") == "unconfirmed").sum()) if out else 0,
    )
    return inferred


def rebuild_adjustment_events(sm: SessionManager) -> pd.DataFrame:
    ev = build_adjustment_events(sm)
    extra = infer_missing_events(sm, ev)
    if not extra.empty:
        ev = pd.concat([ev, extra[ev.columns]], ignore_index=True)
    with sm.session_scope() as s:
        s.execute(text("DELETE FROM adjustment_events"))
        if not ev.empty:
            s.execute(
                text("""
                    INSERT INTO adjustment_events (security_id, ex_date, kind, price_factor, cash,
                        purpose, method, observed_ratio, status, note)
                    VALUES (:security_id, :ex_date, :kind, :price_factor, :cash, :purpose,
                        :method, :observed_ratio, :status, :note)
                """),
                ev.astype(object).where(ev.notna(), None).to_dict("records"),
            )
    return ev


def rebuild_all(sm: SessionManager) -> dict:
    changed = rebuild_securities(sm)
    n_prices = rebuild_eod_prices(sm)
    ev = rebuild_adjustment_events(sm)
    return {"mapping_changed": changed, "eod_rows": n_prices, "events": len(ev)}
