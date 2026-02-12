"""Shared test fixtures and sample data factories."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest


@pytest.fixture
def sample_raw_prices() -> pd.DataFrame:
    """Create sample raw price data for testing."""
    symbols = ["RELIANCE", "TCS", "INFY"]
    dates = pd.bdate_range("2023-01-01", periods=50)
    rows = []
    for sym in symbols:
        base = {"RELIANCE": 2500, "TCS": 3400, "INFY": 1500}[sym]
        prices = base * np.cumprod(1 + np.random.randn(len(dates)) * 0.02)
        for i, d in enumerate(dates):
            rows.append({
                "symbol": sym,
                "date": d,
                "open": prices[i] * (1 + np.random.uniform(-0.01, 0.01)),
                "high": prices[i] * (1 + np.random.uniform(0, 0.02)),
                "low": prices[i] * (1 - np.random.uniform(0, 0.02)),
                "close": prices[i],
                "volume": int(np.random.uniform(1e6, 1e7)),
                "provider": "yahoo",
            })
    return pd.DataFrame(rows)


@pytest.fixture
def sample_corporate_actions() -> pd.DataFrame:
    """Create sample corporate action data."""
    return pd.DataFrame([
        {
            "symbol": "RELIANCE",
            "ex_date": pd.Timestamp("2023-01-15"),
            "action_type": "split",
            "ratio_numerator": 2.0,
            "ratio_denominator": 1.0,
        },
        {
            "symbol": "TCS",
            "ex_date": pd.Timestamp("2023-02-01"),
            "action_type": "bonus",
            "ratio_numerator": 1.0,
            "ratio_denominator": 1.0,
        },
    ])


@pytest.fixture
def sample_fundamentals() -> pd.DataFrame:
    """Create sample fundamental data."""
    return pd.DataFrame([
        {
            "symbol": "RELIANCE",
            "period_end_date": pd.Timestamp("2023-03-31"),
            "period_type": "Q4",
            "provider": "yahoo",
            "revenue": 2.1e12,
            "net_income": 1.5e11,
            "ebitda": 3.5e11,
            "total_equity": 8.0e11,
            "total_debt": 2.5e11,
            "roe": 0.19,
            "roa": 0.08,
            "eps_diluted": 22.5,
            "book_value_per_share": 118.0,
        },
        {
            "symbol": "TCS",
            "period_end_date": pd.Timestamp("2023-03-31"),
            "period_type": "Q4",
            "provider": "yahoo",
            "revenue": 5.9e11,
            "net_income": 1.1e11,
            "ebitda": 1.5e11,
            "total_equity": 8.5e10,
            "total_debt": 1.0e10,
            "roe": 0.45,
            "roa": 0.25,
            "eps_diluted": 30.2,
            "book_value_per_share": 65.0,
        },
    ])


@pytest.fixture
def sample_clean_prices(sample_raw_prices) -> pd.DataFrame:
    """Create cleaned price data with additional columns."""
    df = sample_raw_prices.copy()
    df["adj_close"] = df["close"]
    df["daily_return"] = df.groupby("symbol")["close"].pct_change()
    df["log_return"] = np.log(df["close"] / df.groupby("symbol")["close"].shift(1))
    df["is_outlier"] = False
    df["outlier_zscore"] = None
    df["gap_filled"] = False
    return df
