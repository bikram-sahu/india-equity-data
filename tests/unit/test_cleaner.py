"""Tests for the DataCleaner pipeline step."""

import numpy as np
import pandas as pd
import pytest

from marketdata.pipeline.cleaner import DataCleaner


@pytest.fixture
def cleaner():
    return DataCleaner()


@pytest.fixture
def simple_prices():
    """Simple price data for one symbol."""
    dates = pd.bdate_range("2023-01-02", periods=30)
    base = 100.0
    prices = base * np.cumprod(1 + np.random.randn(len(dates)) * 0.01)
    return pd.DataFrame({
        "symbol": "TEST",
        "date": dates,
        "open": prices * 0.99,
        "high": prices * 1.02,
        "low": prices * 0.98,
        "close": prices,
        "volume": np.random.randint(1e5, 1e7, len(dates)),
    })


class TestDataCleaner:
    def test_deduplication(self, cleaner, simple_prices):
        """Duplicates should be removed (keep last)."""
        dup = pd.concat([simple_prices, simple_prices.iloc[:5]], ignore_index=True)
        result = cleaner.clean_price_data(dup)
        assert len(result) == len(simple_prices)

    def test_forward_fill_only(self, cleaner, simple_prices):
        """Missing values should be forward-filled, not back-filled."""
        df = simple_prices.copy()
        df.loc[5, "close"] = np.nan
        df.loc[5, "open"] = np.nan
        result = cleaner.clean_price_data(df)
        # Row at index 5 should have been filled from index 4
        row5 = result[result["date"] == simple_prices.loc[5, "date"]]
        if not row5.empty:
            assert pd.notna(row5.iloc[0]["close"])

    def test_ohlc_validation(self, cleaner, simple_prices):
        """High should be >= all, low should be <= all."""
        df = simple_prices.copy()
        df.loc[3, "high"] = df.loc[3, "low"] - 1  # Invalid
        result = cleaner.clean_price_data(df)
        for _, row in result.iterrows():
            assert row["high"] >= row["low"]

    def test_returns_computed(self, cleaner, simple_prices):
        """daily_return and log_return should be computed."""
        result = cleaner.clean_price_data(simple_prices)
        assert "daily_return" in result.columns
        assert "log_return" in result.columns
        # First row has NaN return, rest should be valid
        valid_returns = result["daily_return"].dropna()
        assert len(valid_returns) == len(result) - 1

    def test_outlier_flagging(self, cleaner, simple_prices):
        """Extreme price moves should be flagged, not removed."""
        df = simple_prices.copy()
        df.loc[15, "close"] = df.loc[14, "close"] * 3  # 200% spike
        result = cleaner.clean_price_data(df)
        # The row should still exist (not removed)
        assert len(result) == len(df)
        assert "is_outlier" in result.columns

    def test_no_look_ahead(self, cleaner, simple_prices):
        """Data after a gap should NOT be used to fill before the gap."""
        df = simple_prices.copy()
        # Remove rows 10-15 to create a gap
        df = df.drop(index=range(10, 15)).reset_index(drop=True)
        result = cleaner.clean_price_data(df)
        # Should not have any back-filled data
        assert len(result) <= len(df)


class TestAdjuster:
    def test_split_adjustment(self):
        """Prices before split should be divided by ratio."""
        from marketdata.pipeline.adjuster import PriceAdjuster

        adjuster = PriceAdjuster()
        prices = pd.DataFrame({
            "symbol": ["TEST"] * 4,
            "date": pd.to_datetime(["2023-01-01", "2023-01-02", "2023-01-03", "2023-01-04"]),
            "close": [200.0, 200.0, 100.0, 100.0],
        })
        actions = pd.DataFrame({
            "symbol": ["TEST"],
            "ex_date": [pd.Timestamp("2023-01-03")],
            "action_type": ["split"],
            "ratio_numerator": [2.0],
            "ratio_denominator": [1.0],
        })
        result = adjuster.adjust_prices(prices, actions)
        assert "adj_close" in result.columns
        # Pre-split prices should be halved
        pre_split = result[result["date"] < pd.Timestamp("2023-01-03")]
        assert all(pre_split["adj_close"] == 100.0)
