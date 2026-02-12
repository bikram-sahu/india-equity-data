"""Abstract base class for data providers."""

from abc import ABC, abstractmethod
from typing import List, Optional

import pandas as pd


class AbstractDataProvider(ABC):
    """Base interface for all market data providers.

    Every provider must implement fetch_prices, fetch_metadata,
    fetch_corporate_actions, and fetch_dividends. Optional methods
    (fetch_fundamentals, fetch_index_prices, fetch_index_constituents)
    return empty results by default.
    """

    name: str = "base"

    @abstractmethod
    def fetch_prices(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch OHLCV price data.

        Returns DataFrame with columns:
            [symbol, date, open, high, low, close, volume]
        """
        ...

    @abstractmethod
    def fetch_metadata(self, symbols: List[str]) -> pd.DataFrame:
        """Fetch stock metadata.

        Returns DataFrame with columns:
            [symbol, name, sector, industry, market_cap, exchange]
        """
        ...

    @abstractmethod
    def fetch_corporate_actions(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch corporate actions (splits, bonuses, rights).

        Returns DataFrame with columns:
            [symbol, ex_date, action_type, ratio_numerator, ratio_denominator]
        """
        ...

    @abstractmethod
    def fetch_dividends(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch dividend records.

        Returns DataFrame with columns:
            [symbol, ex_date, amount, dividend_type]
        """
        ...

    def fetch_fundamentals(
        self,
        symbols: List[str],
        period_type: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch fundamental data. Optional — not all providers support this.

        Returns DataFrame with columns like:
            [symbol, period_end_date, period_type, revenue, net_income, ...]
        """
        return pd.DataFrame()

    def fetch_index_prices(
        self,
        index_names: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch index OHLCV data. Optional.

        Returns DataFrame with columns:
            [index_name, date, open, high, low, close, volume]
        """
        return pd.DataFrame()

    def fetch_index_constituents(self, index_name: str) -> List[str]:
        """Fetch current index constituents. Optional."""
        return []
