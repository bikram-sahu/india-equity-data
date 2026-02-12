"""Derived data repository (factor scores)."""

from datetime import date
from typing import List, Optional

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.repositories.base import BaseRepository

logger = get_logger("db.repositories.derived")


class DerivedDataRepository(BaseRepository):
    """Repository for computed/derived data (factor scores, etc.)."""

    def save_factor_scores(self, df: pd.DataFrame) -> int:
        """Save factor scores (upsert on symbol+date)."""
        if df.empty:
            return 0
        return self.upsert_dataframe(
            df, "factor_scores", conflict_columns=["symbol", "date"]
        )

    def get_factor_scores(
        self,
        symbols: List[str],
        as_of_date: date,
    ) -> pd.DataFrame:
        """Get most recent factor scores for symbols on or before a date."""
        sql = (
            "SELECT DISTINCT ON (symbol) * "
            "FROM factor_scores "
            "WHERE symbol = ANY(:symbols) "
            "AND date <= :as_of_date "
            "ORDER BY symbol, date DESC"
        )
        return self.query_to_dataframe(
            sql, {"symbols": symbols, "as_of_date": as_of_date}
        )

    def get_factor_history(
        self,
        symbols: List[str],
        start_date: date,
        end_date: date,
        factor_name: Optional[str] = None,
    ) -> pd.DataFrame:
        """Get factor score history for symbols in a date range."""
        if factor_name:
            sql = (
                f"SELECT symbol, date, {factor_name} "
                "FROM factor_scores "
                "WHERE symbol = ANY(:symbols) "
                "AND date >= :start_date AND date <= :end_date "
                "ORDER BY symbol, date"
            )
        else:
            sql = (
                "SELECT * FROM factor_scores "
                "WHERE symbol = ANY(:symbols) "
                "AND date >= :start_date AND date <= :end_date "
                "ORDER BY symbol, date"
            )
        return self.query_to_dataframe(
            sql,
            {"symbols": symbols, "start_date": start_date, "end_date": end_date},
        )
