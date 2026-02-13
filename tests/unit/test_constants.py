"""Tests for constants module."""

from marketdata.core.constants import (
    DEFAULT_MAX_FFILL_DAYS,
    DEFAULT_MIN_LIQUID_VOLUME,
    DEFAULT_MIN_TRADING_DAYS,
    DEFAULT_OUTLIER_SIGMA,
    MIN_COMPLETENESS_RATIO,
    NIFTY50_FALLBACK,
    NSE_INDEX_TICKERS,
    STALENESS_ERROR_DAYS,
    STALENESS_WARNING_DAYS,
)


class TestConstants:
    def test_nse_index_tickers(self):
        """Key indices have Yahoo Finance tickers."""
        assert "NIFTY50" in NSE_INDEX_TICKERS
        assert "NIFTY200" in NSE_INDEX_TICKERS
        assert "NIFTY500" in NSE_INDEX_TICKERS
        assert NSE_INDEX_TICKERS["NIFTY50"] == "^NSEI"

    def test_nifty50_fallback_count(self):
        """Fallback list has 50 stocks."""
        assert len(NIFTY50_FALLBACK) == 50

    def test_nifty50_fallback_known_stocks(self):
        """Known blue-chip stocks are in the fallback list."""
        for sym in ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK"]:
            assert sym in NIFTY50_FALLBACK

    def test_nifty50_fallback_unique(self):
        """No duplicates in fallback list."""
        assert len(NIFTY50_FALLBACK) == len(set(NIFTY50_FALLBACK))

    def test_staleness_thresholds(self):
        """Warning < error threshold."""
        assert STALENESS_WARNING_DAYS < STALENESS_ERROR_DAYS
        assert STALENESS_WARNING_DAYS > 0

    def test_quality_thresholds(self):
        """Quality thresholds are reasonable."""
        assert 0 < MIN_COMPLETENESS_RATIO <= 1.0
        assert DEFAULT_OUTLIER_SIGMA > 0
        assert DEFAULT_MAX_FFILL_DAYS > 0
        assert DEFAULT_MIN_LIQUID_VOLUME > 0
        assert DEFAULT_MIN_TRADING_DAYS > 0
