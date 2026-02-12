"""Jugaad-data provider for NSE stock and index data.

Uses jugaad_data library (pip install jugaad-data) for historical
NSE stock prices and index data.
"""

from datetime import datetime
from typing import List, Optional

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.providers.base import AbstractDataProvider
from marketdata.providers.rate_limiter import TokenBucketRateLimiter

logger = get_logger("providers.jugaad")


class JugaadDataProvider(AbstractDataProvider):
    """Fetch NSE data via jugaad-data library."""

    name = "jugaad"

    def __init__(self, rate_limit_delay: float = 0.5, max_retries: int = 3):
        self.delay = rate_limit_delay
        self.max_retries = max_retries
        self._limiter = TokenBucketRateLimiter(rate=1.0 / self.delay, burst=3)

    def _parse_date(self, d: str) -> datetime:
        return datetime.strptime(d[:10], "%Y-%m-%d")

    def fetch_prices(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        if not symbols:
            logger.warning("No symbols provided to fetch_prices")
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )

        try:
            from jugaad_data.nse import stock_df
        except ImportError:
            logger.error("jugaad-data not installed. pip install jugaad-data")
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )

        try:
            start = self._parse_date(start_date)
            end = self._parse_date(end_date) if end_date else datetime.now()
            if start >= end:
                logger.warning("start_date >= end_date: %s >= %s", start_date, end_date)
                return pd.DataFrame(
                    columns=["symbol", "date", "open", "high", "low", "close", "volume"]
                )
        except (ValueError, TypeError) as e:
            logger.error("Invalid date format: %s", e)
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )

        all_data: List[pd.DataFrame] = []
        for symbol in symbols:
            try:
                self._limiter.acquire()
                df = stock_df(
                    symbol=symbol.upper(),
                    from_date=start,
                    to_date=end,
                    series="EQ",
                )
                if df.empty:
                    continue
                mapped = pd.DataFrame(
                    {
                        "symbol": symbol.upper(),
                        "date": pd.to_datetime(df["DATE"]),
                        "open": pd.to_numeric(df["OPEN"], errors="coerce"),
                        "high": pd.to_numeric(df["HIGH"], errors="coerce"),
                        "low": pd.to_numeric(df["LOW"], errors="coerce"),
                        "close": pd.to_numeric(df["CLOSE"], errors="coerce"),
                        "volume": pd.to_numeric(
                            df.get("TOTAL_TRADE_QUANTITY", df.get("NO OF TRADES", 0)),
                            errors="coerce",
                        ),
                    }
                )
                all_data.append(mapped)
            except Exception as e:
                logger.warning("Jugaad price error for %s: %s", symbol, e)

        if not all_data:
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )
        result = pd.concat(all_data, ignore_index=True)
        logger.info("Jugaad fetched %d price records", len(result))
        return result

    def fetch_metadata(self, symbols: List[str]) -> pd.DataFrame:
        """Jugaad library does not provide metadata; return empty DataFrame."""
        if not symbols:
            logger.warning("No symbols provided to fetch_metadata")
        return pd.DataFrame(
            columns=["symbol", "name", "sector", "industry", "market_cap", "exchange"]
        )

    def fetch_corporate_actions(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Jugaad library does not provide corporate actions; return empty DataFrame."""
        if not symbols:
            logger.warning("No symbols provided to fetch_corporate_actions")
        return pd.DataFrame(
            columns=["symbol", "ex_date", "action_type", "ratio_numerator", "ratio_denominator"]
        )

    def fetch_dividends(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Jugaad library does not provide dividend data; return empty DataFrame."""
        if not symbols:
            logger.warning("No symbols provided to fetch_dividends")
        return pd.DataFrame(
            columns=["symbol", "ex_date", "amount", "dividend_type"]
        )

    def fetch_index_prices(
        self,
        index_names: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        if not index_names:
            logger.warning("No index names provided to fetch_index_prices")
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )

        try:
            from jugaad_data.nse import index_df
        except ImportError:
            logger.error("jugaad-data not installed")
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )

        try:
            start = self._parse_date(start_date)
            end = self._parse_date(end_date) if end_date else datetime.now()
            if start >= end:
                logger.warning("start_date >= end_date: %s >= %s", start_date, end_date)
                return pd.DataFrame(
                    columns=["index_name", "date", "open", "high", "low", "close", "volume"]
                )
        except (ValueError, TypeError) as e:
            logger.error("Invalid date format: %s", e)
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )

        all_data: List[pd.DataFrame] = []
        index_map = {
            "NIFTY50": "NIFTY 50",
            "NIFTY100": "NIFTY 100",
            "NIFTY200": "NIFTY 200",
            "NIFTY500": "NIFTY 500",
            "NIFTYNEXT50": "NIFTY NEXT 50",
        }

        for name in index_names:
            jugaad_name = index_map.get(name, name)
            try:
                self._limiter.acquire()
                df = index_df(symbol=jugaad_name, from_date=start, to_date=end)
                if df.empty:
                    continue
                mapped = pd.DataFrame(
                    {
                        "index_name": name,
                        "date": pd.to_datetime(df["HistoricalDate"]),
                        "open": pd.to_numeric(df["OPEN"], errors="coerce"),
                        "high": pd.to_numeric(df["HIGH"], errors="coerce"),
                        "low": pd.to_numeric(df["LOW"], errors="coerce"),
                        "close": pd.to_numeric(df["CLOSE"], errors="coerce"),
                        "volume": 0,
                    }
                )
                all_data.append(mapped)
            except Exception as e:
                logger.warning("Jugaad index error for %s: %s", name, e)

        if not all_data:
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )
        result = pd.concat(all_data, ignore_index=True)
        logger.info("Jugaad fetched %d index price records", len(result))
        return result

    def fetch_index_constituents(self, index_name: str) -> List[str]:
        """Jugaad library does not provide index constituents; return empty list."""
        logger.warning("Jugaad provider does not support fetch_index_constituents")
        return []
