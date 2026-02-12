"""Incremental update manager — watermark tracking for efficient fetches."""

from datetime import date, timedelta
from typing import Optional

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.session import SessionManager

logger = get_logger("pipeline.incremental")


class IncrementalUpdateManager:
    """Track last-fetched dates per symbol/data_type/provider to enable incremental updates."""

    def __init__(self, session_manager: SessionManager):
        self._sm = session_manager

    def get_last_fetched(
        self,
        symbol: str,
        data_type: str,
        provider: str,
    ) -> Optional[date]:
        """Return the last fetched date for this symbol/type/provider, or None."""
        from marketdata.db.models.pipeline import FetchWatermark

        with self._sm.session_scope() as session:
            wm = (
                session.query(FetchWatermark)
                .filter_by(symbol=symbol, data_type=data_type, provider=provider)
                .first()
            )
            return wm.last_fetched_date if wm else None

    def update_watermark(
        self,
        symbol: str,
        data_type: str,
        provider: str,
        last_date: date,
        record_count: int = 0,
    ):
        """Upsert the watermark for a symbol/type/provider."""
        from marketdata.db.models.pipeline import FetchWatermark
        from sqlalchemy import func

        with self._sm.session_scope() as session:
            wm = (
                session.query(FetchWatermark)
                .filter_by(symbol=symbol, data_type=data_type, provider=provider)
                .first()
            )
            if wm:
                wm.last_fetched_date = last_date
                wm.record_count = record_count
                wm.updated_at = func.now()
            else:
                wm = FetchWatermark(
                    symbol=symbol,
                    data_type=data_type,
                    provider=provider,
                    last_fetched_date=last_date,
                    record_count=record_count,
                )
                session.add(wm)

    def get_start_date(
        self,
        symbol: str,
        data_type: str,
        provider: str,
        default_start: str = "2020-01-01",
        overlap_days: int = 5,
    ) -> str:
        """Get the start date for the next incremental fetch.

        Returns the last fetched date minus overlap_days (for safety),
        or default_start if no watermark exists.
        """
        last = self.get_last_fetched(symbol, data_type, provider)
        if last is None:
            return default_start
        start = last - timedelta(days=overlap_days)
        return str(start)

    def bulk_update_watermarks(
        self,
        df: pd.DataFrame,
        data_type: str,
        provider: str,
    ):
        """Update watermarks for all symbols in a DataFrame that has 'symbol' and 'date' columns."""
        if df.empty or "symbol" not in df.columns or "date" not in df.columns:
            return
        for symbol in df["symbol"].unique():
            sym_data = df[df["symbol"] == symbol]
            last_date = pd.Timestamp(sym_data["date"].max()).date()
            self.update_watermark(
                symbol=symbol,
                data_type=data_type,
                provider=provider,
                last_date=last_date,
                record_count=len(sym_data),
            )
