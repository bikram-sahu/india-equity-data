"""Data quality checker — staleness, completeness, gaps, outliers."""

from datetime import date
from typing import Any, Dict, List, Optional

import pandas as pd

from marketdata.core.constants import (
    STALENESS_WARNING_DAYS,
    STALENESS_ERROR_DAYS,
    MIN_COMPLETENESS_RATIO,
)
from marketdata.core.logging import get_logger
from marketdata.core.types import QualityStatus
from marketdata.db.repositories.price_repo import PriceRepository
from marketdata.db.session import SessionManager

logger = get_logger("quality.checker")


class DataQualityChecker:
    """Check data quality: staleness, completeness, gaps, outliers."""

    def __init__(self, session_manager: SessionManager):
        self._sm = session_manager
        self._price_repo = PriceRepository(session_manager)

    def check_staleness(
        self,
        symbols: List[str],
        layer: str = "clean",
    ) -> pd.DataFrame:
        """Check how stale each symbol's data is."""
        rows: List[Dict[str, Any]] = []
        today = date.today()

        for symbol in symbols:
            last = self._price_repo.get_latest_date(symbol, layer)
            if last is None:
                rows.append(
                    {
                        "symbol": symbol,
                        "last_date": None,
                        "days_stale": 999,
                        "status": QualityStatus.ERROR.value,
                    }
                )
                continue

            days = (today - last).days
            if days <= STALENESS_WARNING_DAYS:
                status = QualityStatus.OK.value
            elif days <= STALENESS_ERROR_DAYS:
                status = QualityStatus.WARN.value
            else:
                status = QualityStatus.ERROR.value

            rows.append(
                {
                    "symbol": symbol,
                    "last_date": last,
                    "days_stale": days,
                    "status": status,
                }
            )

        return pd.DataFrame(rows)

    def check_completeness(
        self,
        symbols: List[str],
        start_date: date,
        end_date: Optional[date] = None,
        layer: str = "clean",
    ) -> pd.DataFrame:
        """Check data completeness (ratio of actual vs expected trading days)."""
        end_date = end_date or date.today()
        expected_days = len(pd.bdate_range(start_date, end_date))
        rows: List[Dict[str, Any]] = []

        for symbol in symbols:
            prices = self._price_repo.get_clean_prices([symbol], start_date, end_date) if layer == "clean" else self._price_repo.get_raw_prices([symbol], start_date, end_date)
            count = len(prices)
            ratio = count / expected_days if expected_days > 0 else 0
            status = QualityStatus.OK.value if ratio >= MIN_COMPLETENESS_RATIO else QualityStatus.WARN.value
            rows.append(
                {
                    "symbol": symbol,
                    "expected_days": expected_days,
                    "actual_days": count,
                    "completeness": round(ratio, 4),
                    "status": status,
                }
            )

        return pd.DataFrame(rows)

    def check_gaps(
        self,
        symbols: List[str],
        start_date: date,
        end_date: Optional[date] = None,
    ) -> pd.DataFrame:
        """Detect gaps in price data (missing trading days)."""
        end_date = end_date or date.today()
        rows: List[Dict[str, Any]] = []

        for symbol in symbols:
            prices = self._price_repo.get_clean_prices([symbol], start_date, end_date)
            if prices.empty or len(prices) < 2:
                continue

            dates = pd.to_datetime(prices["date"]).sort_values()
            bdays = pd.bdate_range(dates.min(), dates.max())
            missing = bdays.difference(dates)

            if missing.empty:
                continue

            # Group consecutive missing dates into gap ranges
            gaps: List[tuple] = []
            gap_start = missing[0]
            prev = missing[0]
            for d in missing[1:]:
                if (d - prev).days <= 3:
                    prev = d
                else:
                    gap_days = (prev - gap_start).days + 1
                    if gap_days >= 1:
                        gaps.append((gap_start, prev, gap_days))
                    gap_start = d
                    prev = d
            gap_days = (prev - gap_start).days + 1
            if gap_days >= 1:
                gaps.append((gap_start, prev, gap_days))

            for gs, ge, gd in gaps:
                rows.append(
                    {
                        "symbol": symbol,
                        "gap_start": gs.date(),
                        "gap_end": ge.date(),
                        "gap_days": gd,
                    }
                )

        return pd.DataFrame(rows)

    def check_outliers(
        self,
        symbols: List[str],
        start_date: date,
        end_date: Optional[date] = None,
    ) -> pd.DataFrame:
        """Return flagged outliers from clean prices."""
        end_date = end_date or date.today()
        prices = self._price_repo.get_clean_prices(symbols, start_date, end_date)
        if prices.empty:
            return pd.DataFrame(columns=["symbol", "date", "close", "outlier_zscore"])

        if "is_outlier" not in prices.columns:
            return pd.DataFrame(columns=["symbol", "date", "close", "outlier_zscore"])

        outliers = prices[prices["is_outlier"] == True]  # noqa: E712
        if outliers.empty:
            return pd.DataFrame(columns=["symbol", "date", "close", "outlier_zscore"])

        return outliers[["symbol", "date", "close", "outlier_zscore"]].reset_index(drop=True)

    def run_all_checks(
        self,
        symbols: List[str],
        start_date: date,
        end_date: Optional[date] = None,
    ) -> Dict[str, pd.DataFrame]:
        """Run all quality checks and return results."""
        return {
            "staleness": self.check_staleness(symbols),
            "completeness": self.check_completeness(symbols, start_date, end_date),
            "gaps": self.check_gaps(symbols, start_date, end_date),
            "outliers": self.check_outliers(symbols, start_date, end_date),
        }
