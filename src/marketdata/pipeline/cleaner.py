"""Data cleaning with look-ahead bias prevention.

Key principles:
1. Forward-fill only (never back-fill) to prevent look-ahead bias
2. Flag outliers conservatively (never auto-remove)
3. Validate OHLC relationships
"""

from typing import Optional

import numpy as np
import pandas as pd

from marketdata.core.config import PipelineConfig
from marketdata.core.logging import get_logger

logger = get_logger("pipeline.cleaner")


class DataCleaner:
    """Clean and preprocess stock market data."""

    def __init__(self, config: Optional[PipelineConfig] = None):
        cfg = config or PipelineConfig()
        self.outlier_threshold = cfg.outlier_threshold_sigma
        self.max_ffill_days = cfg.max_ffill_days

    def clean_price_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Clean OHLCV data without introducing look-ahead bias.

        Steps: dedup → sort → forward-fill → flag outliers → validate OHLC → compute returns.
        """
        df = df.copy()
        initial_rows = len(df)

        df = df.drop_duplicates(subset=["symbol", "date"], keep="last")
        df = df.sort_values(["symbol", "date"]).reset_index(drop=True)
        df = self._handle_missing_prices(df)
        df = self._flag_outliers(df)
        df = self._validate_ohlc(df)
        df = self._compute_returns(df)

        removed = initial_rows - len(df)
        if removed > 0:
            logger.info("Cleaned data: removed %d rows (%.1f%%)", removed, 100 * removed / initial_rows)
        return df

    def _handle_missing_prices(self, df: pd.DataFrame) -> pd.DataFrame:
        """Forward-fill only. NEVER back-fill."""
        filled_frames = []
        for symbol in df["symbol"].unique():
            sym = df[df["symbol"] == symbol].copy().set_index("date").sort_index()
            for col in ["open", "high", "low", "close"]:
                if col in sym.columns:
                    sym[col] = sym[col].ffill(limit=self.max_ffill_days)
            if "volume" in sym.columns:
                sym["volume"] = sym["volume"].fillna(0)
            sym = sym.reset_index()
            sym["symbol"] = symbol
            sym["gap_filled"] = False
            filled_frames.append(sym)

        df = pd.concat(filled_frames, ignore_index=True)
        before = len(df)
        df = df.dropna(subset=["close"])
        dropped = before - len(df)
        if dropped > 0:
            logger.debug("Dropped %d rows with NaN close", dropped)
        return df

    def _flag_outliers(self, df: pd.DataFrame) -> pd.DataFrame:
        """Flag (not remove) price outliers based on z-score of returns."""
        df["is_outlier"] = False
        df["outlier_zscore"] = None

        for symbol in df["symbol"].unique():
            mask = df["symbol"] == symbol
            sym = df.loc[mask].sort_values("date")
            if len(sym) < 20:
                continue

            returns = sym["close"].astype(float).pct_change()
            mean_ret = returns.mean()
            std_ret = returns.std()

            if std_ret > 0 and std_ret < 1:
                z_scores = (returns - mean_ret).abs() / std_ret
                outlier_mask = z_scores > self.outlier_threshold
                if outlier_mask.any():
                    outlier_idx = sym.index[outlier_mask.values]
                    df.loc[outlier_idx, "is_outlier"] = True
                    df.loc[outlier_idx, "outlier_zscore"] = z_scores[outlier_mask].values
                    logger.warning(
                        "%s: %d outliers flagged (>%.0f sigma)",
                        symbol, outlier_mask.sum(), self.outlier_threshold,
                    )
        return df

    def _validate_ohlc(self, df: pd.DataFrame) -> pd.DataFrame:
        """Fix OHLC inconsistencies: high >= all, low <= all."""
        invalid_high = (df["high"] < df["open"]) | (df["high"] < df["close"]) | (df["high"] < df["low"])
        if invalid_high.any():
            df.loc[invalid_high, "high"] = df.loc[invalid_high, ["open", "high", "low", "close"]].max(axis=1)

        invalid_low = (df["low"] > df["open"]) | (df["low"] > df["close"]) | (df["low"] > df["high"])
        if invalid_low.any():
            df.loc[invalid_low, "low"] = df.loc[invalid_low, ["open", "high", "low", "close"]].min(axis=1)
        return df

    def _compute_returns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Compute daily and log returns per symbol."""
        frames = []
        for symbol in df["symbol"].unique():
            sym = df[df["symbol"] == symbol].sort_values("date").copy()
            close = sym["close"].astype(float)
            sym["daily_return"] = close.pct_change()
            sym["log_return"] = np.log(close / close.shift(1))
            frames.append(sym)
        return pd.concat(frames, ignore_index=True)
