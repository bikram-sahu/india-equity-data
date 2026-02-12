"""Fundamental data repository with point-in-time query support."""

from datetime import date
from typing import List, Optional

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.repositories.base import BaseRepository

logger = get_logger("db.repositories.fundamental")


class FundamentalRepository(BaseRepository):
    """Repository for raw and PIT fundamental data."""

    _RAW_COLUMNS = [
        "symbol", "period_end_date", "period_type", "provider", "filing_date",
        "revenue", "net_income", "ebitda", "operating_income", "eps_diluted",
        "total_assets", "total_equity", "total_debt", "book_value_per_share",
        "free_cash_flow", "roe", "roa", "debt_to_equity",
        "operating_margin", "net_margin",
    ]

    _PIT_COLUMNS = [
        "symbol", "available_date", "period_end_date", "period_type",
        "reporting_lag_days", "revenue", "net_income", "ebitda",
        "eps_diluted", "book_value_per_share", "total_equity", "total_debt",
        "free_cash_flow", "roe", "roa", "debt_to_equity",
        "operating_margin", "net_margin",
    ]

    # --- Raw fundamentals ---

    def save_raw_fundamentals(self, df: pd.DataFrame, provider: str = "yahoo") -> int:
        """Save raw fundamental data (upsert on symbol+period_end_date+period_type+provider)."""
        if df.empty:
            return 0
        df = df.copy()
        df["provider"] = provider
        keep = [c for c in self._RAW_COLUMNS if c in df.columns]
        return self.upsert_dataframe(
            df[keep],
            "raw_fundamentals",
            conflict_columns=["symbol", "period_end_date", "period_type", "provider"],
        )

    def get_raw_fundamentals(
        self,
        symbols: List[str],
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        period_type: Optional[str] = None,
    ) -> pd.DataFrame:
        """Load raw fundamentals with optional filters."""
        sql = "SELECT * FROM raw_fundamentals WHERE symbol = ANY(:symbols) "
        params: dict = {"symbols": symbols}

        if start_date:
            sql += "AND period_end_date >= :start_date "
            params["start_date"] = start_date
        if end_date:
            sql += "AND period_end_date <= :end_date "
            params["end_date"] = end_date
        if period_type:
            sql += "AND period_type = :period_type "
            params["period_type"] = period_type

        sql += "ORDER BY symbol, period_end_date"
        return self.query_to_dataframe(sql, params)

    # --- PIT fundamentals ---

    def save_pit_fundamentals(self, df: pd.DataFrame) -> int:
        """Save point-in-time fundamentals (upsert on symbol+available_date+period_type)."""
        if df.empty:
            return 0
        df = df.copy()
        keep = [c for c in self._PIT_COLUMNS if c in df.columns]
        return self.upsert_dataframe(
            df[keep],
            "pit_fundamentals",
            conflict_columns=["symbol", "available_date", "period_type"],
        )

    def get_pit_fundamentals(
        self,
        symbols: List[str],
        as_of_date: date,
        period_type: Optional[str] = None,
    ) -> pd.DataFrame:
        """Point-in-time query: returns most recent available fundamental for each symbol.

        Only returns data where available_date <= as_of_date, ensuring no look-ahead bias.

        Uses DISTINCT ON (symbol) to get the latest available record per symbol.
        """
        sql = (
            "SELECT DISTINCT ON (symbol) * "
            "FROM pit_fundamentals "
            "WHERE symbol = ANY(:symbols) "
            "AND available_date <= :as_of_date "
        )
        params: dict = {"symbols": symbols, "as_of_date": as_of_date}

        if period_type:
            sql += "AND period_type = :period_type "
            params["period_type"] = period_type

        sql += "ORDER BY symbol, available_date DESC"
        return self.query_to_dataframe(sql, params)

    def get_fundamental_history(
        self,
        symbol: str,
        period_type: str = "Q4",
    ) -> pd.DataFrame:
        """Get full fundamental history for a single symbol."""
        sql = (
            "SELECT * FROM pit_fundamentals "
            "WHERE symbol = :symbol AND period_type = :period_type "
            "ORDER BY period_end_date"
        )
        return self.query_to_dataframe(
            sql, {"symbol": symbol, "period_type": period_type}
        )

    def get_fundamental_as_of_timeline(
        self,
        symbol: str,
        dates: List[date],
        period_type: Optional[str] = None,
    ) -> pd.DataFrame:
        """Get PIT fundamentals for a symbol at multiple dates.

        Useful for building a timeline of what was known at each date.
        """
        results = []
        for d in dates:
            row = self.get_pit_fundamentals([symbol], d, period_type)
            if not row.empty:
                row = row.iloc[0:1].copy()
                row["query_date"] = d
                results.append(row)

        if not results:
            return pd.DataFrame()
        return pd.concat(results, ignore_index=True)
