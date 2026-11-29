"""Abstract base class for data providers."""

from abc import ABC, abstractmethod

import pandas as pd


class AbstractDataProvider(ABC):
    """Base interface for all market data providers.

    Every provider must implement fetch_prices, fetch_metadata,
    fetch_corporate_actions, and fetch_dividends. Optional methods
    (fetch_fundamentals, fetch_index_prices, fetch_index_constituents)
    return empty results by default.
    """

    name: str = "base"
    # True if fetch_prices already returns split/bonus-adjusted prices, so the
    # pipeline must not back-adjust them again from corporate actions.
    prices_adjusted: bool = False

    @abstractmethod
    def fetch_prices(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """Fetch OHLCV price data.

        Returns DataFrame with columns:
            [symbol, date, open, high, low, close, volume]
        """
        ...

    @abstractmethod
    def fetch_metadata(self, symbols: list[str]) -> pd.DataFrame:
        """Fetch stock metadata.

        Returns DataFrame with columns:
            [symbol, name, sector, industry, market_cap, exchange]
        """
        ...

    @abstractmethod
    def fetch_corporate_actions(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """Fetch corporate actions (splits, bonuses, rights).

        Returns DataFrame with columns:
            [symbol, ex_date, action_type, ratio_numerator, ratio_denominator]
        """
        ...

    @abstractmethod
    def fetch_dividends(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """Fetch dividend records.

        Returns DataFrame with columns:
            [symbol, ex_date, amount, dividend_type]
        """
        ...

    def fetch_fundamentals(
        self,
        symbols: list[str],
        period_type: str | None = None,
    ) -> pd.DataFrame:
        """Fetch fundamental data. Optional — not all providers support this.

        Returns DataFrame with columns like:
            [symbol, period_end_date, period_type, revenue, net_income, ...]
        """
        return pd.DataFrame()

    def fetch_index_prices(
        self,
        index_names: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """Fetch index OHLCV data. Optional.

        Returns DataFrame with columns:
            [index_name, date, open, high, low, close, volume]
        """
        return pd.DataFrame()

    def fetch_index_constituents(self, index_name: str) -> list[str]:
        """Fetch current index constituents. Optional."""
        return []
