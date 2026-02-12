"""Price repository for raw and clean price data."""

from datetime import date
from typing import List, Optional, Tuple

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.repositories.base import BaseRepository

logger = get_logger("db.repositories.price")


class PriceRepository(BaseRepository):
    """Repository for raw and clean price CRUD operations."""

    # --- Raw prices ---

    _RAW_COLUMNS = [
        "symbol", "date", "open", "high", "low", "close", "volume",
        "turnover", "provider",
    ]

    _CLEAN_COLUMNS = [
        "symbol", "date", "open", "high", "low", "close", "adj_close",
        "volume", "turnover", "daily_return", "log_return",
        "is_outlier", "outlier_zscore", "gap_filled",
    ]

    def save_raw_prices(self, df: pd.DataFrame, provider: str = "yahoo") -> int:
        """Save raw OHLCV data (upsert on symbol+date+provider)."""
        if df.empty:
            return 0
        df = df.copy()
        df["provider"] = provider
        keep = [c for c in self._RAW_COLUMNS if c in df.columns]
        return self.upsert_dataframe(
            df[keep],
            "raw_prices",
            conflict_columns=["symbol", "date", "provider"],
        )

    def get_raw_prices(
        self,
        symbols: List[str],
        start_date: date,
        end_date: date,
        provider: Optional[str] = None,
    ) -> pd.DataFrame:
        """Load raw OHLCV data with optional provider filter."""
        sql = (
            "SELECT symbol, date, open, high, low, close, volume, provider "
            "FROM raw_prices "
            "WHERE symbol = ANY(:symbols) "
            "AND date >= :start_date AND date <= :end_date "
        )
        params: dict = {
            "symbols": symbols,
            "start_date": start_date,
            "end_date": end_date,
        }
        if provider:
            sql += "AND provider = :provider "
            params["provider"] = provider
        sql += "ORDER BY symbol, date"
        return self.query_to_dataframe(sql, params)

    # --- Clean prices ---

    def save_clean_prices(self, df: pd.DataFrame) -> int:
        """Save cleaned, adjusted price data (upsert on symbol+date)."""
        if df.empty:
            return 0
        df = df.copy()
        keep = [c for c in self._CLEAN_COLUMNS if c in df.columns]
        return self.upsert_dataframe(
            df[keep],
            "clean_prices",
            conflict_columns=["symbol", "date"],
        )

    def get_clean_prices(
        self,
        symbols: List[str],
        start_date: date,
        end_date: date,
    ) -> pd.DataFrame:
        """Load clean prices in long format."""
        return self.query_by_symbols_and_dates(
            "clean_prices", symbols, start_date, end_date
        )

    def get_clean_prices_wide(
        self,
        symbols: List[str],
        start_date: date,
        end_date: date,
        column: str = "adj_close",
    ) -> pd.DataFrame:
        """Load clean prices as wide-format DataFrame (date x symbol).

        Returns:
            DataFrame with DatetimeIndex and one column per symbol.
        """
        sql = (
            f"SELECT date, symbol, {column} "
            "FROM clean_prices "
            "WHERE symbol = ANY(:symbols) "
            "AND date >= :start_date AND date <= :end_date "
            "ORDER BY date, symbol"
        )
        df = self.query_to_dataframe(
            sql,
            {"symbols": symbols, "start_date": start_date, "end_date": end_date},
        )
        if df.empty:
            return pd.DataFrame()

        wide = df.pivot(index="date", columns="symbol", values=column)
        wide.index = pd.to_datetime(wide.index)
        wide.index.name = "date"
        return wide

    # --- Introspection ---

    def get_available_symbols(self, layer: str = "raw") -> List[str]:
        """List symbols that have data in a given layer."""
        table = "raw_prices" if layer == "raw" else "clean_prices"
        df = self.query_to_dataframe(f"SELECT DISTINCT symbol FROM {table} ORDER BY symbol")
        return df["symbol"].tolist() if not df.empty else []

    def get_date_range(
        self, symbol: str, layer: str = "raw"
    ) -> Optional[Tuple[date, date]]:
        """Get the date range for a symbol's price data."""
        table = "raw_prices" if layer == "raw" else "clean_prices"
        df = self.query_to_dataframe(
            f"SELECT MIN(date) as min_date, MAX(date) as max_date FROM {table} WHERE symbol = :symbol",
            {"symbol": symbol},
        )
        if df.empty or df["min_date"].iloc[0] is None:
            return None
        return (df["min_date"].iloc[0], df["max_date"].iloc[0])

    def get_latest_date(self, symbol: str, layer: str = "raw") -> Optional[date]:
        """Get the most recent date for a symbol."""
        table = "raw_prices" if layer == "raw" else "clean_prices"
        df = self.query_to_dataframe(
            f"SELECT MAX(date) as max_date FROM {table} WHERE symbol = :symbol",
            {"symbol": symbol},
        )
        if df.empty or df["max_date"].iloc[0] is None:
            return None
        return df["max_date"].iloc[0]

    def get_record_count(self, layer: str = "raw") -> int:
        """Get total number of price records."""
        table = "raw_prices" if layer == "raw" else "clean_prices"
        df = self.query_to_dataframe(f"SELECT COUNT(*) as cnt FROM {table}")
        return int(df["cnt"].iloc[0]) if not df.empty else 0
