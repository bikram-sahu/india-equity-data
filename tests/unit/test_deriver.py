"""Tests for the DerivedDataBuilder (factor scoring)."""

import numpy as np
import pandas as pd
import pytest

from marketdata.pipeline.deriver import DerivedDataBuilder


@pytest.fixture
def deriver():
    return DerivedDataBuilder()


@pytest.fixture
def prices_wide():
    """Wide-format prices: 300 trading days, 3 symbols."""
    dates = pd.bdate_range("2022-01-03", periods=300)
    np.random.seed(42)
    data = {}
    for sym, base in [("RELIANCE", 2500), ("TCS", 3400), ("INFY", 1500)]:
        data[sym] = base * np.cumprod(1 + np.random.randn(300) * 0.015)
    return pd.DataFrame(data, index=dates)


@pytest.fixture
def fundamentals():
    """Sample PIT fundamentals."""
    return pd.DataFrame([
        {
            "symbol": "RELIANCE",
            "period_end_date": pd.Timestamp("2023-03-31"),
            "revenue": 2.1e12,
            "net_income": 1.5e11,
            "book_value_per_share": 118.0,
            "roe": 0.19,
            "roa": 0.08,
            "debt_to_equity": 0.31,
            "market_cap": 17e12,
        },
        {
            "symbol": "TCS",
            "period_end_date": pd.Timestamp("2023-03-31"),
            "revenue": 5.9e11,
            "net_income": 1.1e11,
            "book_value_per_share": 65.0,
            "roe": 0.45,
            "roa": 0.25,
            "debt_to_equity": 0.12,
            "market_cap": 12e12,
        },
    ])


class TestDerivedDataBuilder:
    def test_empty_prices(self, deriver):
        """Empty input returns empty output."""
        result = deriver.compute_factor_scores(pd.DataFrame())
        assert result.empty

    def test_short_series_skipped(self, deriver):
        """Symbols with < 60 data points are skipped."""
        dates = pd.bdate_range("2023-01-01", periods=30)
        prices = pd.DataFrame({"SHORT": np.arange(30, dtype=float) + 100}, index=dates)
        result = deriver.compute_factor_scores(prices)
        assert result.empty

    def test_momentum_computed(self, deriver, prices_wide):
        """Momentum factor is computed for all symbols."""
        result = deriver.compute_factor_scores(prices_wide)
        assert "momentum" in result.columns
        assert len(result) == 3

    def test_low_volatility_computed(self, deriver, prices_wide):
        """Low volatility factor is computed."""
        result = deriver.compute_factor_scores(prices_wide)
        assert "low_volatility" in result.columns
        assert all(result["low_volatility"].notna())

    def test_size_from_price(self, deriver, prices_wide):
        """Size is computed from price when no fundamentals are available."""
        result = deriver.compute_factor_scores(prices_wide)
        assert "size" in result.columns
        assert all(result["size"].notna())

    def test_size_from_market_cap(self, deriver, prices_wide, fundamentals):
        """Size uses market_cap from fundamentals when available."""
        result = deriver.compute_factor_scores(prices_wide, fundamentals)
        assert "size" in result.columns
        # RELIANCE and TCS should use market_cap from fundamentals
        rel_row = result[result["symbol"] == "RELIANCE"]
        assert not rel_row.empty

    def test_value_from_fundamentals(self, deriver, prices_wide, fundamentals):
        """Value factor comes from book_value_per_share / price."""
        result = deriver.compute_factor_scores(prices_wide, fundamentals)
        assert "value" in result.columns

    def test_quality_from_fundamentals(self, deriver, prices_wide, fundamentals):
        """Quality factor comes from ROE, ROA, debt_to_equity."""
        result = deriver.compute_factor_scores(prices_wide, fundamentals)
        assert "quality" in result.columns

    def test_growth_from_fundamentals(self, deriver, prices_wide, fundamentals):
        """Growth factor comes from net_income / revenue."""
        result = deriver.compute_factor_scores(prices_wide, fundamentals)
        assert "growth" in result.columns

    def test_rank_normalization(self, deriver, prices_wide):
        """Factor values should be rank-normalized to [0, 1]."""
        result = deriver.compute_factor_scores(prices_wide)
        for col in ["momentum", "low_volatility", "size"]:
            if col in result.columns:
                assert result[col].min() >= 0.0
                assert result[col].max() <= 1.0

    def test_composite_score(self, deriver, prices_wide, fundamentals):
        """Composite is the equal-weight average of available factors."""
        result = deriver.compute_factor_scores(prices_wide, fundamentals)
        assert "composite" in result.columns
        assert all(result["composite"].between(0, 1))

    def test_date_column(self, deriver, prices_wide):
        """Each row has a date column."""
        result = deriver.compute_factor_scores(prices_wide, as_of_date="2023-03-31")
        assert "date" in result.columns
        assert all(result["date"] == pd.Timestamp("2023-03-31"))

    def test_no_fundamentals_still_works(self, deriver, prices_wide):
        """Factor scores work with only price data (no fundamentals)."""
        result = deriver.compute_factor_scores(prices_wide, fundamentals=None)
        assert len(result) == 3
        assert "momentum" in result.columns
        assert "low_volatility" in result.columns

    def test_value_includes_earnings_yield(self, deriver, prices_wide):
        """Value uses earnings yield when eps_diluted is available."""
        fund = pd.DataFrame([{
            "symbol": "RELIANCE",
            "period_end_date": pd.Timestamp("2023-03-31"),
            "book_value_per_share": 118.0,
            "eps_diluted": 22.5,
        }])
        result = deriver.compute_factor_scores(prices_wide, fund)
        rel = result[result["symbol"] == "RELIANCE"]
        assert "value" in result.columns
        assert not rel.empty

    def test_quality_includes_margins(self, deriver, prices_wide):
        """Quality includes operating and net margin when available."""
        fund = pd.DataFrame([{
            "symbol": "TCS",
            "period_end_date": pd.Timestamp("2023-03-31"),
            "roe": 0.45,
            "roa": 0.25,
            "operating_margin": 0.30,
            "net_margin": 0.20,
            "debt_to_equity": 0.12,
        }])
        result = deriver.compute_factor_scores(prices_wide, fund)
        assert "quality" in result.columns

    def test_yoy_growth_with_multi_period(self, deriver, prices_wide):
        """Growth computes actual YoY when multiple periods available."""
        fund = pd.DataFrame([
            {
                "symbol": "RELIANCE",
                "period_end_date": pd.Timestamp("2022-03-31"),
                "revenue": 2.0e12,
                "net_income": 1.2e11,
            },
            {
                "symbol": "RELIANCE",
                "period_end_date": pd.Timestamp("2023-03-31"),
                "revenue": 2.4e12,
                "net_income": 1.5e11,
            },
        ])
        result = deriver.compute_factor_scores(prices_wide, fund)
        assert "growth" in result.columns

    def test_dividend_yield_from_net_income(self, deriver, prices_wide, fundamentals):
        """Dividend yield is estimated from net income when no dividend_per_share."""
        result = deriver.compute_factor_scores(prices_wide, fundamentals)
        assert "dividend_yield" in result.columns
