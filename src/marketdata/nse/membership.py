"""Point-in-time index membership with explicit coverage.

Inputs (dated constituent lists):
- nse_monthly_pdf snapshots (constituent_snapshots): composition at the END of
  the named month, so each is dated to that month's last day. A mid-month
  change is therefore picked up late, never early (no look-ahead).
- nse_events_reconstructed (constituent_snapshots): NIFTY 500 rebuilt daily
  from NSE's inclusion/exclusion events, 1998-2020, exact dates.
- nse_index_lists: lists published by niftyindices, recorded daily from now on.
- Derived: NIFTY 100 = NIFTY 50 + NIFTY Next 50 by definition, used where the
  NIFTY 100 list itself is missing.

Output: index_membership intervals [valid_from, valid_to] per security, and
index_coverage: the date ranges where membership is known. Queries outside
coverage must fail rather than fall back to some other date's list.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from marketdata.core.logging import get_logger
from marketdata.db.session import SessionManager

logger = get_logger("nse.membership")

INDICES = ("NIFTY50", "NIFTYNEXT50", "NIFTY100", "NIFTY200", "NIFTY500")
# Consecutive lists further apart than this break coverage. Event-reconstructed
# lists exist only on days membership changed, so any gap is fine there.
MAX_GAP = {"monthly": 45, "daily": 10, "changes": 10_000}


def _read(sm, sql, **params) -> pd.DataFrame:
    with sm.session_scope() as s:
        r = s.execute(text(sql), params)
        return pd.DataFrame(r.fetchall(), columns=list(r.keys()))


def _month_end(d: date) -> date:
    return (pd.Timestamp(d) + pd.offsets.MonthEnd(0)).date()


def collect_lists(sm: SessionManager) -> dict[str, list[tuple[date, frozenset, str, str]]]:
    """Every dated list per index: (as_of, symbols, source, granularity)."""
    lists: dict[str, list] = defaultdict(list)

    snaps = _read(
        sm,
        """SELECT index_name, effective_date, source, symbols FROM constituent_snapshots
           WHERE index_name = ANY(:idx)""",
        idx=list(INDICES),
    )
    for r in snaps.itertuples(index=False):
        if r.source == "nse_monthly_pdf":
            lists[r.index_name].append(
                (_month_end(r.effective_date), frozenset(r.symbols), r.source, "monthly")
            )
        elif r.source == "nse_events_reconstructed":
            lists[r.index_name].append(
                (r.effective_date, frozenset(r.symbols), r.source, "changes")
            )
        # older single "nse" snapshots are superseded by nse_index_lists

    daily = _read(
        sm,
        "SELECT index_name, as_of, array_agg(symbol) AS symbols FROM nse_index_lists GROUP BY 1, 2",
    )
    for r in daily.itertuples(index=False):
        if r.index_name in INDICES:
            lists[r.index_name].append(
                (r.as_of, frozenset(r.symbols), "niftyindices_list", "daily")
            )

    # Derive NIFTY 100 = NIFTY 50 + Next 50 on dates where both exist but 100 doesn't
    n50 = {d: s for d, s, *_ in lists["NIFTY50"]}
    nxt = {d: s for d, s, *_ in lists["NIFTYNEXT50"]}
    have100 = {d for d, *_ in lists["NIFTY100"]}
    for d in sorted(set(n50) & set(nxt) - have100):
        lists["NIFTY100"].append((d, n50[d] | nxt[d], "derived_50_plus_next50", "monthly"))

    for idx in lists:
        # one list per date; prefer exact sources over derived/monthly
        rank = {
            "niftyindices_list": 0,
            "nse_events_reconstructed": 1,
            "nse_monthly_pdf": 2,
            "derived_50_plus_next50": 3,
        }
        best = {}
        for item in lists[idx]:
            if item[0] not in best or rank[item[2]] < rank[best[item[0]][2]]:
                best[item[0]] = item
        lists[idx] = sorted(best.values(), key=lambda x: x[0])
    return lists


def check_derivation(lists) -> dict:
    """On dates with NIFTY 50, Next 50 and NIFTY 100 lists, does 50 + Next 50 equal 100?"""
    n50 = {d: s for d, s, *_ in lists["NIFTY50"]}
    nxt = {d: s for d, s, *_ in lists["NIFTYNEXT50"]}
    real100 = {d: s for d, s, src, _ in lists["NIFTY100"] if src != "derived_50_plus_next50"}
    common = sorted(set(n50) & set(nxt) & set(real100))
    mismatches = [
        (d, len((n50[d] | nxt[d]) ^ real100[d])) for d in common if (n50[d] | nxt[d]) != real100[d]
    ]
    return {"dates_checked": len(common), "mismatches": mismatches}


def build_membership(sm: SessionManager, lists=None):
    lists = lists or collect_lists(sm)
    syms = _read(sm, "SELECT security_id, symbol, valid_from, valid_to FROM security_symbols")
    by_sym = defaultdict(list)
    for r in syms.itertuples(index=False):
        by_sym[r.symbol].append(r)

    def resolve(symbol, on):
        best = None
        for r in by_sym.get(symbol, []):
            gap = (
                0
                if r.valid_from <= on <= r.valid_to
                else min(abs((on - r.valid_from).days), abs((on - r.valid_to).days))
            )
            if best is None or gap < best[0]:
                best = (gap, r.security_id)
        return best[1] if best and best[0] <= 120 else None

    membership, coverage, unresolved = [], [], defaultdict(set)
    for idx, items in lists.items():
        if idx not in INDICES or not items:
            continue
        # coverage segments: consecutive lists close enough together
        segments, seg = [], [items[0]]
        for prev, cur in zip(items, items[1:], strict=False):
            limit = MAX_GAP[cur[3]] if cur[3] == prev[3] else MAX_GAP["monthly"]
            if (cur[0] - prev[0]).days > limit:
                segments.append(seg)
                seg = []
            seg.append(cur)
        segments.append(seg)

        for seg in segments:
            seg_to = seg[-1][0]
            runs = _group_runs(seg)
            for i, (g, sources) in enumerate(runs):
                # Within a segment coverage is continuous: a run lasts until the next begins
                covered_to = runs[i + 1][0][0] - timedelta(days=1) if i + 1 < len(runs) else g[1]
                coverage.append(
                    {
                        "index_name": idx,
                        "covered_from": g[0],
                        "covered_to": covered_to,
                        "granularity": sources[1],
                        "source": sources[0],
                    }
                )
            open_since: dict[str, tuple[date, str]] = {}
            for as_of, members, source, _ in seg:
                for s in members - set(open_since):
                    open_since[s] = (as_of, source)
                for s in set(open_since) - members:
                    start, src = open_since.pop(s)
                    membership.append((idx, s, start, as_of - timedelta(days=1), src))
            for s, (start, src) in open_since.items():
                membership.append((idx, s, start, None if seg is segments[-1] else seg_to, src))

    rows = []
    for idx, symbol, start, end, src in membership:
        sec = resolve(symbol, start)
        if sec is None:
            unresolved[idx].add(symbol)
            continue
        rows.append(
            {
                "index_name": idx,
                "security_id": sec,
                "symbol": symbol,
                "valid_from": start,
                "valid_to": end,
                "source": src,
            }
        )
    df = pd.DataFrame(rows).drop_duplicates(["index_name", "security_id", "valid_from"])
    cov = pd.DataFrame(coverage)
    return df, cov, {k: sorted(v) for k, v in unresolved.items()}


def _group_runs(seg):
    """Split a coverage segment into runs with the same (source, granularity)."""
    out, start, key = [], seg[0][0], (seg[0][2], seg[0][3])
    prev = seg[0][0]
    for as_of, _, src, gran in seg[1:]:
        if (src, gran) != key:
            out.append(((start, prev), key))
            start, key = as_of, (src, gran)
        prev = as_of
    out.append(((start, prev), key))
    return out


def rebuild_membership(sm: SessionManager) -> dict:
    lists = collect_lists(sm)
    derivation = check_derivation(lists)
    df, cov, unresolved = build_membership(sm, lists)
    with sm.session_scope() as s:
        s.execute(text("DELETE FROM index_membership"))
        s.execute(text("DELETE FROM index_coverage"))
        recs = df.astype(object).where(df.notna(), None).to_dict("records")
        s.execute(
            text("""INSERT INTO index_membership (index_name, security_id, symbol, valid_from, valid_to, source)
                    VALUES (:index_name, :security_id, :symbol, :valid_from, :valid_to, :source)"""),
            recs,
        )
        s.execute(
            text("""INSERT INTO index_coverage (index_name, covered_from, covered_to, granularity, source)
                    VALUES (:index_name, :covered_from, :covered_to, :granularity, :source)
                    ON CONFLICT DO NOTHING"""),
            cov.to_dict("records"),
        )
    logger.info(
        "Membership: %d intervals; unresolved symbols: %s",
        len(df),
        {k: len(v) for k, v in unresolved.items()},
    )
    return {
        "intervals": len(df),
        "coverage": cov,
        "unresolved": unresolved,
        "derivation": derivation,
    }
