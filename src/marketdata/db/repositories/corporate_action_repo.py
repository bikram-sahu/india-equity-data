"""Corporate action and dividend repository."""

from datetime import date
from typing import List

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.repositories.base import BaseRepository

logger = get_logger("db.repositories.corporate_action")


class CorporateActionRepository(BaseRepository):
    """Repository for corporate actions and dividends."""

    # --- Corporate actions ---

    def save_corporate_actions(self, df: pd.DataFrame, provider: str = "nse") -> int:
        """Save corporate actions (upsert on symbol+ex_date+action_type)."""
        if df.empty:
            return 0
        df = df.copy()
        df["provider"] = provider
        return self.upsert_dataframe(
            df, "corporate_actions", conflict_columns=["symbol", "ex_date", "action_type"]
        )

    def get_corporate_actions(
        self,
        symbols: List[str],
        start_date: date,
        end_date: date,
    ) -> pd.DataFrame:
        """Load corporate actions for symbols in a date range."""
        return self.query_by_symbols_and_dates(
            "corporate_actions", symbols, start_date, end_date, date_column="ex_date"
        )

    def get_splits(self, symbol: str, start_date: date, end_date: date) -> pd.DataFrame:
        """Get splits for a single symbol."""
        sql = (
            "SELECT * FROM corporate_actions "
            "WHERE symbol = :symbol AND action_type = 'split' "
            "AND ex_date >= :start_date AND ex_date <= :end_date "
            "ORDER BY ex_date"
        )
        return self.query_to_dataframe(
            sql, {"symbol": symbol, "start_date": start_date, "end_date": end_date}
        )

    # --- Dividends ---

    def save_dividends(self, df: pd.DataFrame, provider: str = "yahoo") -> int:
        """Save dividends (upsert on symbol+ex_date+dividend_type)."""
        if df.empty:
            return 0
        df = df.copy()
        df["provider"] = provider
        return self.upsert_dataframe(
            df, "dividends", conflict_columns=["symbol", "ex_date", "dividend_type"]
        )

    def get_dividends(
        self,
        symbols: List[str],
        start_date: date,
        end_date: date,
    ) -> pd.DataFrame:
        """Load dividends for symbols in a date range."""
        return self.query_by_symbols_and_dates(
            "dividends", symbols, start_date, end_date, date_column="ex_date"
        )
