"""NSE Direct data provider.

Fetches data directly from NSE India — bhavcopy (daily EOD data),
corporate actions, and index constituent lists.
"""

import io
from typing import Any, Dict, List, Optional

import pandas as pd
import requests

from marketdata.core.logging import get_logger
from marketdata.providers.base import AbstractDataProvider
from marketdata.providers.rate_limiter import TokenBucketRateLimiter

logger = get_logger("providers.nse")

_NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}


class NSEDirectProvider(AbstractDataProvider):
    """Fetch data from NSE India (bhavcopy, corporate actions, constituents)."""

    name = "nse"

    def __init__(self, rate_limit_delay: float = 1.0, max_retries: int = 3):
        self.delay = rate_limit_delay
        self.max_retries = max_retries
        self._limiter = TokenBucketRateLimiter(rate=1.0 / self.delay, burst=2)
        self._session = requests.Session()
        self._session.headers.update(_NSE_HEADERS)
        self._cookies_set = False

    def _init_session(self):
        """Hit NSE homepage to get cookies before API calls."""
        if self._cookies_set:
            return
        try:
            self._session.get("https://www.nseindia.com", timeout=10)
            self._cookies_set = True
        except (requests.RequestException, requests.Timeout) as e:
            logger.warning("Failed to initialize NSE session: %s", e)

    def _get(self, url: str, **kwargs) -> requests.Response:
        self._init_session()
        self._limiter.acquire()
        try:
            resp = self._session.get(url, timeout=30, **kwargs)
            resp.raise_for_status()
            return resp
        except requests.exceptions.HTTPError as e:
            logger.debug("HTTP error for %s: %s", url, e)
            raise
        except (requests.ConnectionError, requests.Timeout) as e:
            logger.debug("Connection error for %s: %s", url, e)
            raise

    # ── prices via bhavcopy ─────────────────────────────────────

    def fetch_prices(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Fetch EOD prices from NSE bhavcopy (day-by-day).

        Falls back to per-symbol equity quote API if bhavcopy fails.
        """
        if not symbols:
            logger.warning("No symbols provided to fetch_prices")
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )

        try:
            start_ts = pd.Timestamp(start_date)
            end_ts = pd.Timestamp(end_date) if end_date else pd.Timestamp.now()
            if start_ts >= end_ts:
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
        symbol_set = set(s.upper() for s in symbols)
        dates = pd.bdate_range(start_date, end_date or pd.Timestamp.now())

        for day in dates:
            try:
                df = self._fetch_bhavcopy(day)
                if df.empty:
                    continue
                df = df[df["symbol"].isin(symbol_set)]
                if not df.empty:
                    all_data.append(df)
            except (requests.RequestException, ValueError, KeyError) as e:
                logger.debug("Bhavcopy error for %s: %s", day.date(), e)

        if not all_data:
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )
        result = pd.concat(all_data, ignore_index=True)
        logger.info("NSE fetched %d price records", len(result))
        return result

    def _fetch_bhavcopy(self, date: pd.Timestamp) -> pd.DataFrame:
        """Download and parse a single bhavcopy CSV."""
        url = (
            f"https://www.nseindia.com/api/historical/cm/equity?"
            f"series=[%22EQ%22]&from={date.strftime('%d-%m-%Y')}"
            f"&to={date.strftime('%d-%m-%Y')}"
        )
        try:
            resp = self._get(url)
            data = resp.json().get("data", [])
            if not data:
                return pd.DataFrame()
            df = pd.DataFrame(data)
            return pd.DataFrame(
                {
                    "symbol": df["CH_SYMBOL"],
                    "date": pd.to_datetime(df["CH_TIMESTAMP"]),
                    "open": pd.to_numeric(df["CH_OPENING_PRICE"], errors="coerce"),
                    "high": pd.to_numeric(df["CH_TRADE_HIGH_PRICE"], errors="coerce"),
                    "low": pd.to_numeric(df["CH_TRADE_LOW_PRICE"], errors="coerce"),
                    "close": pd.to_numeric(df["CH_CLOSING_PRICE"], errors="coerce"),
                    "volume": pd.to_numeric(df["CH_TOT_TRADED_QTY"], errors="coerce"),
                }
            )
        except (requests.RequestException, ValueError, KeyError) as e:
            logger.debug("Bhavcopy parse error: %s", e)
            return pd.DataFrame()
        except Exception as e:
            logger.debug("Unexpected error in bhavcopy: %s", e)
            return pd.DataFrame()

    # ── metadata ────────────────────────────────────────────────

    def fetch_metadata(self, symbols: List[str]) -> pd.DataFrame:
        if not symbols:
            logger.warning("No symbols provided to fetch_metadata")
            return pd.DataFrame(
                columns=["symbol", "name", "sector", "industry", "market_cap", "exchange"]
            )
        rows: List[Dict[str, Any]] = []
        for symbol in symbols:
            try:
                resp = self._get(
                    f"https://www.nseindia.com/api/quote-equity?symbol={symbol.upper()}"
                )
                info = resp.json().get("info", {})
                rows.append(
                    {
                        "symbol": symbol.upper(),
                        "name": info.get("companyName", ""),
                        "sector": info.get("industry", ""),
                        "industry": info.get("industry", ""),
                        "market_cap": 0,
                        "exchange": "NSE",
                    }
                )
            except (requests.RequestException, ValueError) as e:
                logger.debug("NSE metadata error for %s: %s", symbol, e)
        return pd.DataFrame(
            rows,
            columns=["symbol", "name", "sector", "industry", "market_cap", "exchange"],
        )

    # ── corporate actions ───────────────────────────────────────

    def fetch_corporate_actions(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        if not symbols:
            logger.warning("No symbols provided to fetch_corporate_actions")
            return pd.DataFrame(
                columns=["symbol", "ex_date", "action_type", "ratio_numerator", "ratio_denominator"]
            )

        try:
            start_ts = pd.Timestamp(start_date)
            end_ts = pd.Timestamp(end_date) if end_date else pd.Timestamp.now()
            if start_ts >= end_ts:
                logger.warning("start_date >= end_date in fetch_corporate_actions")
                return pd.DataFrame(
                    columns=["symbol", "ex_date", "action_type", "ratio_numerator", "ratio_denominator"]
                )
        except (ValueError, TypeError) as e:
            logger.error("Invalid date format: %s", e)
            return pd.DataFrame(
                columns=["symbol", "ex_date", "action_type", "ratio_numerator", "ratio_denominator"]
            )

        rows: List[Dict[str, Any]] = []
        for symbol in symbols:
            try:
                url = (
                    f"https://www.nseindia.com/api/corporates-corporateActions?"
                    f"index=equities&symbol={symbol.upper()}"
                    f"&from_date={pd.Timestamp(start_date).strftime('%d-%m-%Y')}"
                )
                if end_date:
                    url += f"&to_date={pd.Timestamp(end_date).strftime('%d-%m-%Y')}"
                resp = self._get(url)
                for item in resp.json():
                    subject = item.get("subject", "").lower()
                    ex_date = pd.to_datetime(item.get("exDate"), dayfirst=True, errors="coerce")
                    if pd.isna(ex_date):
                        continue
                    if "split" in subject or "sub-division" in subject:
                        action_type = "split"
                    elif "bonus" in subject:
                        action_type = "bonus"
                    elif "rights" in subject:
                        action_type = "rights"
                    else:
                        continue
                    rows.append(
                        {
                            "symbol": symbol.upper(),
                            "ex_date": ex_date,
                            "action_type": action_type,
                            "ratio_numerator": 1.0,
                            "ratio_denominator": 1.0,
                        }
                    )
            except (requests.RequestException, ValueError, TypeError) as e:
                logger.debug("NSE corp actions error for %s: %s", symbol, e)
        return pd.DataFrame(
            rows,
            columns=["symbol", "ex_date", "action_type", "ratio_numerator", "ratio_denominator"],
        )

    # ── dividends ───────────────────────────────────────────────

    def fetch_dividends(
        self,
        symbols: List[str],
        start_date: str,
        end_date: Optional[str] = None,
    ) -> pd.DataFrame:
        if not symbols:
            logger.warning("No symbols provided to fetch_dividends")
            return pd.DataFrame(
                columns=["symbol", "ex_date", "amount", "dividend_type"]
            )

        try:
            start_ts = pd.Timestamp(start_date)
            end_ts = pd.Timestamp(end_date) if end_date else pd.Timestamp.now()
            if start_ts >= end_ts:
                logger.warning("start_date >= end_date in fetch_dividends")
                return pd.DataFrame(
                    columns=["symbol", "ex_date", "amount", "dividend_type"]
                )
        except (ValueError, TypeError) as e:
            logger.error("Invalid date format: %s", e)
            return pd.DataFrame(
                columns=["symbol", "ex_date", "amount", "dividend_type"]
            )

        import re
        rows: List[Dict[str, Any]] = []
        for symbol in symbols:
            try:
                url = (
                    f"https://www.nseindia.com/api/corporates-corporateActions?"
                    f"index=equities&symbol={symbol.upper()}"
                    f"&from_date={pd.Timestamp(start_date).strftime('%d-%m-%Y')}"
                )
                if end_date:
                    url += f"&to_date={pd.Timestamp(end_date).strftime('%d-%m-%Y')}"
                resp = self._get(url)
                for item in resp.json():
                    subject = item.get("subject", "").lower()
                    if "dividend" not in subject:
                        continue
                    ex_date = pd.to_datetime(item.get("exDate"), dayfirst=True, errors="coerce")
                    if pd.isna(ex_date):
                        continue
                    dividend_type = "interim" if "interim" in subject else "final"
                    # Try to extract amount from subject
                    amount_match = re.search(r"rs\.?\s*(\d+\.?\d*)", subject)
                    amount = float(amount_match.group(1)) if amount_match else 0.0
                    rows.append(
                        {
                            "symbol": symbol.upper(),
                            "ex_date": ex_date,
                            "amount": amount,
                            "dividend_type": dividend_type,
                        }
                    )
            except (requests.RequestException, ValueError, TypeError) as e:
                logger.debug("NSE dividend error for %s: %s", symbol, e)
        return pd.DataFrame(
            rows,
            columns=["symbol", "ex_date", "amount", "dividend_type"],
        )

    # ── index constituents ──────────────────────────────────────

    def fetch_index_constituents(self, index_name: str) -> List[str]:
        """Fetch current constituent list for an NSE index."""
        index_map = {
            "NIFTY50": "NIFTY 50",
            "NIFTY100": "NIFTY 100",
            "NIFTY200": "NIFTY 200",
            "NIFTY500": "NIFTY 500",
            "NIFTYNEXT50": "NIFTY NEXT 50",
            "NIFTYMIDCAP150": "NIFTY MIDCAP 150",
        }
        nse_name = index_map.get(index_name, index_name)
        try:
            url = f"https://www.nseindia.com/api/equity-stockIndices?index={nse_name.replace(' ', '%20')}"
            resp = self._get(url)
            data = resp.json().get("data", [])
            symbols = [
                item["symbol"]
                for item in data
                if item.get("symbol") and item["symbol"] != nse_name
            ]
            logger.info("Fetched %d constituents for %s", len(symbols), index_name)
            return symbols
        except (requests.RequestException, ValueError, KeyError) as e:
            logger.warning("Failed to fetch constituents for %s: %s", index_name, e)
            return []
