"""Yahoo Finance data provider.

Uses yfinance for OHLCV, metadata, corporate actions, dividends,
and quarterly/annual fundamentals. Indian stocks use .NS suffix.

Known issues:
- Some symbols intermittently return "No price data found"
- Bonus issues sometimes handled inconsistently by yfinance
- Rate limited at ~2000 requests/hour
"""

import time
from typing import Any

import numpy as np
import pandas as pd

from marketdata.core.config import ProviderConfig
from marketdata.core.logging import get_logger
from marketdata.providers.base import AbstractDataProvider
from marketdata.providers.rate_limiter import TokenBucketRateLimiter

logger = get_logger("providers.yahoo")


class YahooFinanceProvider(AbstractDataProvider):
    """Fetch Indian stock data from Yahoo Finance with batch download and retries."""

    name = "yahoo"
    prices_adjusted = True  # yfinance auto_adjust=True applies splits and dividends

    def __init__(
        self,
        rate_limit_delay: float | None = None,
        max_retries: int | None = None,
        batch_size: int | None = None,
    ):
        cfg = ProviderConfig()
        self.delay = rate_limit_delay or cfg.yahoo_rate_limit
        self.max_retries = max_retries or cfg.yahoo_max_retries
        self.batch_size = batch_size or cfg.yahoo_batch_size
        self._limiter = TokenBucketRateLimiter(rate=1.0 / self.delay, burst=5)

    # ── symbol helpers ──────────────────────────────────────────

    @staticmethod
    def _ensure_ns_suffix(symbol: str) -> str:
        if not symbol.endswith(".NS") and not symbol.endswith(".BO"):
            return f"{symbol}.NS"
        return symbol

    @staticmethod
    def _strip_suffix(symbol: str) -> str:
        return symbol.replace(".NS", "").replace(".BO", "")

    # ── internal download helpers ───────────────────────────────

    def _download_with_retry(self, ticker_obj, **kwargs) -> pd.DataFrame:
        for attempt in range(self.max_retries):
            try:
                df = ticker_obj.history(**kwargs)
                if not df.empty:
                    return df
                if attempt < self.max_retries - 1:
                    time.sleep(self.delay * (attempt + 1))
            except Exception as e:
                logger.debug("Attempt %d failed: %s", attempt + 1, e)
                if attempt < self.max_retries - 1:
                    time.sleep(self.delay * (attempt + 1))
        return pd.DataFrame()

    def _fetch_single(
        self, symbol: str, start_date: str, end_date: str | None, collector: list
    ):
        import yfinance as yf

        try:
            self._limiter.acquire()
            ticker = yf.Ticker(symbol)
            df = self._download_with_retry(
                ticker, start=start_date, end=end_date, auto_adjust=True
            )
            if df.empty:
                logger.debug("No data for %s", symbol)
                return
            df["symbol"] = self._strip_suffix(symbol)
            df["date"] = df.index
            df = df.reset_index(drop=True)
            df.columns = [c.lower() if isinstance(c, str) else c for c in df.columns]
            if "close" in df.columns:
                collector.append(
                    df[["symbol", "date", "open", "high", "low", "close", "volume"]]
                )
        except Exception as e:
            logger.warning("Error fetching %s: %s", symbol, e)

    def _flag_adjustment_issues(self, df: pd.DataFrame):
        for symbol in df["symbol"].unique():
            sym_data = df[df["symbol"] == symbol].sort_values("date")
            if len(sym_data) < 2:
                continue
            returns = sym_data["close"].pct_change()
            large_moves = returns.abs() > 0.5
            if large_moves.any():
                dates = sym_data.loc[large_moves[large_moves].index, "date"].tolist()
                logger.warning(
                    "%s: %d suspicious moves (>50%%) on: %s",
                    symbol,
                    large_moves.sum(),
                    ", ".join(str(d)[:10] for d in dates[:3]),
                )

    # ── public interface ────────────────────────────────────────

    def fetch_prices(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        import yfinance as yf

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

        all_data: list[pd.DataFrame] = []
        yahoo_symbols = [self._ensure_ns_suffix(s) for s in symbols]

        for i in range(0, len(yahoo_symbols), self.batch_size):
            batch = yahoo_symbols[i : i + self.batch_size]
            try:
                self._limiter.acquire()
                data = yf.download(
                    batch,
                    start=start_date,
                    end=end_date,
                    group_by="ticker",
                    auto_adjust=True,
                    progress=False,
                    threads=True,
                )

                if data.empty:
                    logger.warning("Empty batch for %d symbols, falling back", len(batch))
                    for sym in batch:
                        self._fetch_single(sym, start_date, end_date, all_data)
                    continue

                if len(batch) == 1:
                    sym = batch[0]
                    df = data.copy()
                    df["symbol"] = self._strip_suffix(sym)
                    df["date"] = df.index
                    df = df.reset_index(drop=True)
                    df.columns = [c.lower() if isinstance(c, str) else c for c in df.columns]
                    if "close" in df.columns and not df["close"].isna().all():
                        all_data.append(
                            df[["symbol", "date", "open", "high", "low", "close", "volume"]]
                        )
                else:
                    for sym in batch:
                        try:
                            if sym in data.columns.get_level_values(0):
                                sym_data = data[sym].copy()
                            else:
                                continue
                            if sym_data.empty or sym_data["Close"].isna().all():
                                continue
                            sym_data["symbol"] = self._strip_suffix(sym)
                            sym_data["date"] = sym_data.index
                            sym_data = sym_data.reset_index(drop=True)
                            sym_data = sym_data.rename(
                                columns={
                                    "Open": "open",
                                    "High": "high",
                                    "Low": "low",
                                    "Close": "close",
                                    "Volume": "volume",
                                }
                            )
                            all_data.append(
                                sym_data[["symbol", "date", "open", "high", "low", "close", "volume"]]
                            )
                        except Exception as e:
                            logger.debug("Error parsing %s: %s", sym, e)

            except Exception as e:
                logger.warning("Batch error: %s, falling back", e)
                for sym in batch:
                    self._fetch_single(sym, start_date, end_date, all_data)

        if not all_data:
            logger.warning("No price data fetched")
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )

        result = pd.concat(all_data, ignore_index=True)
        result["date"] = pd.to_datetime(result["date"])
        result = result[result["close"] > 0]
        self._flag_adjustment_issues(result)
        logger.info(
            "Fetched %d price records for %d symbols",
            len(result),
            result["symbol"].nunique(),
        )
        return result

    def fetch_metadata(self, symbols: list[str]) -> pd.DataFrame:
        import yfinance as yf

        if not symbols:
            logger.warning("No symbols provided to fetch_metadata")
            return pd.DataFrame(
                columns=["symbol", "name", "sector", "industry", "market_cap", "exchange"]
            )

        rows: list[dict[str, Any]] = []
        for symbol in symbols:
            yahoo_sym = self._ensure_ns_suffix(symbol)
            try:
                self._limiter.acquire()
                info = yf.Ticker(yahoo_sym).info
                rows.append(
                    {
                        "symbol": self._strip_suffix(yahoo_sym),
                        "name": info.get("longName", info.get("shortName", "")),
                        "sector": info.get("sector", ""),
                        "industry": info.get("industry", ""),
                        "market_cap": info.get("marketCap", 0),
                        "exchange": "NSE",
                    }
                )
            except Exception as e:
                logger.warning("Metadata error for %s: %s", symbol, e)
        return pd.DataFrame(
            rows,
            columns=["symbol", "name", "sector", "industry", "market_cap", "exchange"],
        )

    def fetch_corporate_actions(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        import yfinance as yf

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

        rows: list[dict[str, Any]] = []
        for symbol in symbols:
            yahoo_sym = self._ensure_ns_suffix(symbol)
            try:
                self._limiter.acquire()
                splits = yf.Ticker(yahoo_sym).splits
                if splits.empty:
                    continue
                for dt, ratio in splits.items():
                    dt_str = str(dt.date()) if hasattr(dt, "date") else str(dt)[:10]
                    if dt_str >= start_date and (end_date is None or dt_str <= end_date):
                        rows.append(
                            {
                                "symbol": self._strip_suffix(yahoo_sym),
                                "ex_date": pd.Timestamp(dt),
                                "action_type": "split",
                                "ratio_numerator": float(ratio),
                                "ratio_denominator": 1.0,
                            }
                        )
            except Exception as e:
                logger.warning("Corp action error for %s: %s", symbol, e)
        return pd.DataFrame(
            rows,
            columns=["symbol", "ex_date", "action_type", "ratio_numerator", "ratio_denominator"],
        )

    def fetch_dividends(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        import yfinance as yf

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

        rows: list[dict[str, Any]] = []
        for symbol in symbols:
            yahoo_sym = self._ensure_ns_suffix(symbol)
            try:
                self._limiter.acquire()
                divs = yf.Ticker(yahoo_sym).dividends
                if divs.empty:
                    continue
                for dt, amount in divs.items():
                    dt_str = str(dt.date()) if hasattr(dt, "date") else str(dt)[:10]
                    if dt_str >= start_date and (end_date is None or dt_str <= end_date):
                        rows.append(
                            {
                                "symbol": self._strip_suffix(yahoo_sym),
                                "ex_date": pd.Timestamp(dt),
                                "amount": float(amount),
                                "dividend_type": "interim",
                            }
                        )
            except Exception as e:
                logger.warning("Dividend error for %s: %s", symbol, e)
        return pd.DataFrame(
            rows,
            columns=["symbol", "ex_date", "amount", "dividend_type"],
        )

    def fetch_fundamentals(
        self,
        symbols: list[str],
        period_type: str | None = None,
    ) -> pd.DataFrame:
        """Fetch quarterly/annual financials from yfinance.

        WARNING: yfinance gives current-known data, NOT point-in-time.
        The pipeline adds reporting lag before storing as PIT.
        """
        import yfinance as yf

        rows: list[dict[str, Any]] = []
        for symbol in symbols:
            yahoo_sym = self._ensure_ns_suffix(symbol)
            try:
                self._limiter.acquire()
                ticker = yf.Ticker(yahoo_sym)

                financials = ticker.quarterly_financials
                balance = ticker.quarterly_balance_sheet
                cashflow = ticker.quarterly_cashflow

                if financials is None or financials.empty:
                    continue

                for col_date in financials.columns:
                    row: dict = {
                        "symbol": self._strip_suffix(yahoo_sym),
                        "period_end_date": pd.Timestamp(col_date),
                        "period_type": "Q1",
                        "provider": "yahoo",
                    }
                    fin = financials[col_date]
                    row["revenue"] = fin.get("Total Revenue", np.nan)
                    row["net_income"] = fin.get("Net Income", np.nan)
                    row["ebitda"] = fin.get("EBITDA", np.nan)
                    row["operating_income"] = fin.get("Operating Income", np.nan)

                    if balance is not None and col_date in balance.columns:
                        bs = balance[col_date]
                        row["total_equity"] = bs.get("Total Stockholder Equity", np.nan)
                        row["total_debt"] = bs.get("Total Debt", bs.get("Long Term Debt", np.nan))
                        total_assets = bs.get("Total Assets", np.nan)
                        if pd.notna(row["total_equity"]) and pd.notna(total_assets) and total_assets != 0:
                            row["roe"] = row.get("net_income", np.nan) / row["total_equity"] if row["total_equity"] != 0 else np.nan
                            row["roa"] = row.get("net_income", np.nan) / total_assets if total_assets != 0 else np.nan
                        shares = bs.get("Share Issued", bs.get("Ordinary Shares Number", np.nan))
                        if pd.notna(shares) and shares > 0:
                            row["eps_diluted"] = row.get("net_income", np.nan) / shares if pd.notna(row.get("net_income")) else np.nan
                            row["book_value_per_share"] = row.get("total_equity", np.nan) / shares if pd.notna(row.get("total_equity")) else np.nan
                        if pd.notna(row.get("total_debt")) and pd.notna(row.get("total_equity")) and row["total_equity"] != 0:
                            row["debt_to_equity"] = row["total_debt"] / row["total_equity"]

                    if cashflow is not None and col_date in cashflow.columns:
                        cf = cashflow[col_date]
                        row["free_cash_flow"] = cf.get("Free Cash Flow", np.nan)

                    if pd.notna(row.get("revenue")) and row["revenue"] != 0:
                        row["operating_margin"] = row.get("operating_income", np.nan) / row["revenue"] if pd.notna(row.get("operating_income")) else np.nan
                        row["net_margin"] = row.get("net_income", np.nan) / row["revenue"] if pd.notna(row.get("net_income")) else np.nan

                    rows.append(row)

            except Exception as e:
                logger.warning("Fundamentals error for %s: %s", symbol, e)

        if not rows:
            return pd.DataFrame()
        return pd.DataFrame(rows)

    def fetch_index_prices(
        self,
        index_names: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        import yfinance as yf

        from marketdata.core.constants import NSE_INDEX_TICKERS

        if not index_names:
            logger.warning("No index names provided to fetch_index_prices")
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )

        try:
            start_ts = pd.Timestamp(start_date)
            end_ts = pd.Timestamp(end_date) if end_date else pd.Timestamp.now()
            if start_ts >= end_ts:
                logger.warning("start_date >= end_date in fetch_index_prices")
                return pd.DataFrame(
                    columns=["index_name", "date", "open", "high", "low", "close", "volume"]
                )
        except (ValueError, TypeError) as e:
            logger.error("Invalid date format: %s", e)
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )

        rows: list[pd.DataFrame] = []
        for name in index_names:
            yahoo_ticker = NSE_INDEX_TICKERS.get(name, name)
            try:
                self._limiter.acquire()
                ticker = yf.Ticker(yahoo_ticker)
                df = self._download_with_retry(ticker, start=start_date, end=end_date)
                if df.empty:
                    continue
                df["index_name"] = name
                df["date"] = df.index
                df = df.reset_index(drop=True)
                df.columns = [c.lower() if isinstance(c, str) else c for c in df.columns]
                rows.append(
                    df[["index_name", "date", "open", "high", "low", "close", "volume"]]
                )
            except Exception as e:
                logger.warning("Index price error for %s: %s", name, e)
        if not rows:
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )
        return pd.concat(rows, ignore_index=True)
