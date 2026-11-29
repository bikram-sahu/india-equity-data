"""Read clean, point-in-time data. Read-only: nothing here writes.

Prices are stored as actually traded. Adjustments are applied on read using
only corporate actions with ex-date on or before ``as_of`` (default: the end
of the requested range), so a backtest never sees an action that hadn't
happened yet.

adjust="none"   actual traded prices (what cost basis and tax use)
adjust="split"  comparable across splits, bonuses, rights, demergers
adjust="total"  "split" plus dividends reinvested (total return)
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import text

from marketdata.db.session import SessionManager
from marketdata.nse.build import APPLIED_STATUSES

PRICE_KINDS = ("split", "bonus", "rights", "demerger", "capital_reduction")


def adjustment_factors(px: pd.DataFrame, events: pd.DataFrame, adjust: str) -> np.ndarray:
    """Multiplier per price row so earlier prices compare with later ones.

    Args:
        px: [security_id, date, close] rows (close as actually traded).
        events: applied adjustment events [security_id, ex_date, kind, price_factor, cash].
        adjust: "split" uses price events only; "total" also reinvests dividends,
            each worth 1 - cash / close on the day before the ex-date.
    """
    factor = np.ones(len(px))
    if events is None or events.empty:
        return factor
    if adjust == "split":
        events = events[events["kind"].isin(PRICE_KINDS)]
    pos = {
        sid: np.nonzero((px["security_id"] == sid).to_numpy())[0]
        for sid in events["security_id"].unique()
    }
    for e in events.itertuples(index=False):
        idx = pos.get(e.security_id)
        if idx is None or len(idx) == 0:
            continue
        dates = px["date"].to_numpy()[idx]
        before = idx[dates < e.ex_date]
        if len(before) == 0:
            continue
        if e.kind in PRICE_KINDS:
            f = float(e.price_factor)
        elif e.kind == "dividend":
            prev_close = float(px["close"].to_numpy()[before[-1]])
            f = 1.0 - float(e.cash) / prev_close if prev_close > 0 else 1.0
        else:
            continue
        factor[before] *= f
    return factor


class IndexCoverageError(LookupError):
    """Index membership was requested for a date outside verified coverage."""


def _d(x) -> date:
    return pd.Timestamp(x).date()


class CleanMarketData:
    def __init__(self, sm: SessionManager):
        self._sm = sm

    def _read(self, sql: str, **params) -> pd.DataFrame:
        with self._sm.session_scope() as s:
            r = s.execute(text(sql), params)
            return pd.DataFrame(r.fetchall(), columns=list(r.keys()))

    # ── identity ────────────────────────────────────────────────

    def resolve(self, symbols: list[str], as_of=None) -> pd.DataFrame:
        """Map NSE symbols to security ids, using the symbol as it was on ``as_of``.

        Old symbols resolve too (ZOMATO -> the security now trading as ETERNAL).
        """
        as_of = _d(as_of or date.today())
        df = self._read(
            """
            SELECT DISTINCT ON (symbol) symbol, security_id, valid_from, valid_to
            FROM security_symbols
            WHERE symbol = ANY(:symbols) AND valid_from <= :as_of
            ORDER BY symbol, valid_from DESC
            """,
            symbols=list(symbols),
            as_of=as_of,
        )
        return df[["symbol", "security_id"]]

    def symbol_on(self, security_ids: list[str], as_of=None) -> pd.Series:
        """The symbol each security traded under on ``as_of`` (or most recently before)."""
        as_of = _d(as_of or date.today())
        df = self._read(
            """
            SELECT DISTINCT ON (security_id) security_id, symbol
            FROM security_symbols
            WHERE security_id = ANY(:ids) AND valid_from <= :as_of
            ORDER BY security_id, valid_from DESC
            """,
            ids=list(security_ids),
            as_of=as_of,
        )
        return df.set_index("security_id")["symbol"]

    # ── prices ──────────────────────────────────────────────────

    def adjustment_events(self, security_ids: list[str], as_of=None) -> pd.DataFrame:
        as_of = _d(as_of or date.today())
        return self._read(
            """
            SELECT security_id, ex_date, kind, price_factor, cash, status, purpose
            FROM adjustment_events
            WHERE security_id = ANY(:ids) AND ex_date <= :as_of AND status = ANY(:ok)
            ORDER BY security_id, ex_date
            """,
            ids=list(security_ids),
            as_of=as_of,
            ok=list(APPLIED_STATUSES),
        )

    def eod(
        self,
        symbols: list[str] | None = None,
        *,
        security_ids: list[str] | None = None,
        start=None,
        end=None,
        field: str = "close",
        adjust: str = "split",
        as_of=None,
        label: str = "symbol",
    ) -> pd.DataFrame:
        """Wide (date x security) prices for ``field``.

        Args:
            symbols / security_ids: what to load (symbols resolved as of ``as_of``).
            adjust: "none", "split" or "total" (see module docstring).
            as_of: only corporate actions with ex-date <= as_of are applied.
                Defaults to ``end``.
            label: "symbol" (the symbol on as_of) or "security_id" for columns.
        """
        if adjust not in ("none", "split", "total"):
            raise ValueError("adjust must be 'none', 'split' or 'total'")
        end = _d(end or date.today())
        start = _d(start or "1990-01-01")
        as_of = _d(as_of or end)

        ids = list(security_ids or [])
        if symbols:
            ids += self.resolve(symbols, as_of)["security_id"].tolist()
        ids = list(dict.fromkeys(ids))
        if not ids:
            return pd.DataFrame()

        px = self._read(
            f"""
            SELECT security_id, date, {field} AS value, close FROM eod_prices
            WHERE security_id = ANY(:ids) AND date BETWEEN :start AND :end
            ORDER BY security_id, date
            """,
            ids=ids,
            start=start,
            end=end,
        )
        if px.empty:
            return pd.DataFrame()
        px["value"] = px["value"].astype(float)
        px["close"] = px["close"].astype(float)

        if adjust != "none":
            ev = self.adjustment_events(ids, as_of)
            px["value"] = px["value"] * adjustment_factors(px, ev, adjust)

        wide = px.pivot(index="date", columns="security_id", values="value")
        wide.index = pd.to_datetime(wide.index)
        if label == "symbol":
            names = self.symbol_on(list(wide.columns), as_of)
            wide = wide.rename(columns=names.to_dict())
        return wide.sort_index()

    # ── index membership ────────────────────────────────────────

    def coverage(self, index_name: str) -> pd.DataFrame:
        return self._read(
            """SELECT covered_from, covered_to, granularity, source FROM index_coverage
               WHERE index_name = :i ORDER BY covered_from""",
            i=index_name.upper(),
        )

    def members(
        self, index_name: str, as_of, label: str = "security_id", label_as_of=None
    ) -> list[str]:
        """Point-in-time members on ``as_of``. Raises IndexCoverageError outside coverage.

        With label="symbol", each member is named by its symbol on ``label_as_of``
        (default ``as_of``). Use the same label date as eod() so a renamed stock
        (ZOMATO -> ETERNAL) has one name throughout a backtest.
        """
        idx, as_of = index_name.upper(), _d(as_of)
        cov = self.coverage(idx)
        inside = cov[(cov["covered_from"] <= as_of) & (cov["covered_to"] >= as_of)]
        if inside.empty:
            spans = ", ".join(f"{r.covered_from}..{r.covered_to}" for r in cov.itertuples())
            raise IndexCoverageError(
                f"{idx} membership is not known for {as_of}. Covered: {spans or 'nothing'}"
            )
        df = self._read(
            """SELECT security_id, symbol FROM index_membership
               WHERE index_name = :i AND valid_from <= :d AND (valid_to IS NULL OR valid_to >= :d)
               ORDER BY symbol""",
            i=idx,
            d=as_of,
        )
        if label == "symbol":
            return (
                self.symbol_on(df["security_id"].tolist(), as_of)
                .reindex(df["security_id"])
                .tolist()
            )
        return df["security_id"].tolist()

    def membership_history(self, index_name: str, start, end) -> pd.DataFrame:
        """Every security that was a member at any time in [start, end], with its intervals."""
        return self._read(
            """SELECT security_id, symbol, valid_from, valid_to, source FROM index_membership
               WHERE index_name = :i AND valid_from <= :end AND (valid_to IS NULL OR valid_to >= :start)
               ORDER BY valid_from, symbol""",
            i=index_name.upper(),
            start=_d(start),
            end=_d(end),
        )
