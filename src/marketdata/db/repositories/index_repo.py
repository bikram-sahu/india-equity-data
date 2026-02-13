"""Index price and constituent snapshot repository."""

import json
from datetime import date

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.repositories.base import BaseRepository

logger = get_logger("db.repositories.index")


class IndexRepository(BaseRepository):
    """Repository for index prices and constituent snapshots."""

    # --- Index prices ---

    def save_index_prices(self, df: pd.DataFrame, provider: str = "yahoo") -> int:
        """Save index OHLCV data (upsert on index_name+date+provider)."""
        if df.empty:
            return 0
        df = df.copy()
        df["provider"] = provider
        return self.upsert_dataframe(
            df, "index_prices", conflict_columns=["index_name", "date", "provider"]
        )

    def get_index_prices(
        self,
        index_name: str,
        start_date: date,
        end_date: date,
        provider: str | None = None,
    ) -> pd.DataFrame:
        """Load index OHLCV data."""
        sql = (
            "SELECT * FROM index_prices "
            "WHERE index_name = :index_name "
            "AND date >= :start_date AND date <= :end_date "
        )
        params: dict = {
            "index_name": index_name,
            "start_date": start_date,
            "end_date": end_date,
        }
        if provider:
            sql += "AND provider = :provider "
            params["provider"] = provider
        sql += "ORDER BY date"
        return self.query_to_dataframe(sql, params)

    # --- Constituent snapshots ---

    def save_constituent_snapshot(
        self,
        index_name: str,
        effective_date: date,
        symbols: list[str],
        source: str = "nse_scrape",
        additions: list[str] | None = None,
        deletions: list[str] | None = None,
    ) -> int:
        """Save a constituent snapshot."""
        df = pd.DataFrame([{
            "index_name": index_name,
            "effective_date": effective_date,
            "source": source,
            "symbols": json.dumps(symbols),
            "additions": json.dumps(additions) if additions is not None else None,
            "deletions": json.dumps(deletions) if deletions is not None else None,
        }])
        return self.upsert_dataframe(
            df,
            "constituent_snapshots",
            conflict_columns=["index_name", "effective_date", "source"],
        )

    def get_constituents_as_of(
        self, index_name: str, as_of_date: date
    ) -> list[str] | None:
        """Get index constituents as of a specific date (point-in-time).

        Returns the most recent snapshot on or before as_of_date.
        """
        sql = (
            "SELECT symbols FROM constituent_snapshots "
            "WHERE index_name = :index_name "
            "AND effective_date <= :as_of_date "
            "ORDER BY effective_date DESC "
            "LIMIT 1"
        )
        df = self.query_to_dataframe(
            sql, {"index_name": index_name, "as_of_date": as_of_date}
        )
        if df.empty:
            return None
        symbols = df["symbols"].iloc[0]
        if isinstance(symbols, list):
            return symbols
        return None

    def get_all_snapshots(self, index_name: str) -> pd.DataFrame:
        """Get all constituent snapshots for an index, ordered by date."""
        sql = (
            "SELECT * FROM constituent_snapshots "
            "WHERE index_name = :index_name "
            "ORDER BY effective_date"
        )
        return self.query_to_dataframe(sql, {"index_name": index_name})

    def get_universe_map(
        self,
        index_name: str,
        start_date: date,
        end_date: date,
        rebalance_freq: str = "ME",
    ) -> dict[date, list[str]]:
        """Build a point-in-time universe map for backtesting.

        Returns a dict mapping rebalance dates to constituent lists.
        """
        rebalance_dates = pd.date_range(
            start=start_date, end=end_date, freq=rebalance_freq
        )

        universe_map: dict[date, list[str]] = {}
        for dt in rebalance_dates:
            d = dt.date()
            constituents = self.get_constituents_as_of(index_name, d)
            if constituents:
                universe_map[d] = constituents

        return universe_map

    def get_available_indices(self) -> list[str]:
        """List indices that have constituent snapshots."""
        df = self.query_to_dataframe(
            "SELECT DISTINCT index_name FROM constituent_snapshots ORDER BY index_name"
        )
        return df["index_name"].tolist() if not df.empty else []
