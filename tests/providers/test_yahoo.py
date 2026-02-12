"""Tests for Yahoo Finance provider (mocked)."""

import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from marketdata.providers.yahoo import YahooFinanceProvider


@pytest.fixture
def provider():
    return YahooFinanceProvider(rate_limit_delay=0.01, max_retries=1, batch_size=5)


class TestYahooSymbolHandling:
    def test_ensure_ns_suffix(self, provider):
        assert provider._ensure_ns_suffix("RELIANCE") == "RELIANCE.NS"
        assert provider._ensure_ns_suffix("RELIANCE.NS") == "RELIANCE.NS"
        assert provider._ensure_ns_suffix("RELIANCE.BO") == "RELIANCE.BO"

    def test_strip_suffix(self, provider):
        assert provider._strip_suffix("RELIANCE.NS") == "RELIANCE"
        assert provider._strip_suffix("RELIANCE.BO") == "RELIANCE"
        assert provider._strip_suffix("RELIANCE") == "RELIANCE"


class TestYahooFetchPrices:
    @patch.dict(sys.modules, {"yfinance": MagicMock()})
    def test_empty_result(self, provider):
        """Should return empty DataFrame with correct columns when no data."""
        import yfinance as yf
        yf.download.return_value = pd.DataFrame()

        result = provider.fetch_prices(["RELIANCE"], "2023-01-01")
        assert result.empty
        assert list(result.columns) == [
            "symbol", "date", "open", "high", "low", "close", "volume"
        ]

    @patch.dict(sys.modules, {"yfinance": MagicMock()})
    def test_single_symbol(self, provider):
        """Should parse single-symbol batch download correctly."""
        import yfinance as yf

        dates = pd.date_range("2023-01-02", periods=3)
        mock_data = pd.DataFrame(
            {
                "open": [100.0, 101.0, 102.0],
                "high": [105.0, 106.0, 107.0],
                "low": [99.0, 100.0, 101.0],
                "close": [103.0, 104.0, 105.0],
                "volume": [1e6, 1.1e6, 1.2e6],
            },
            index=dates,
        )
        yf.download.return_value = mock_data

        result = provider.fetch_prices(["RELIANCE"], "2023-01-01")
        assert len(result) == 3
        assert result["symbol"].iloc[0] == "RELIANCE"
        assert result["close"].iloc[0] == 103.0


class TestYahooMetadata:
    @patch.dict(sys.modules, {"yfinance": MagicMock()})
    def test_fetch_metadata(self, provider):
        """Should extract metadata from yfinance info dict."""
        import yfinance as yf

        mock_ticker = MagicMock()
        mock_ticker.info = {
            "longName": "Reliance Industries",
            "sector": "Energy",
            "industry": "Oil & Gas",
            "marketCap": 1.5e13,
        }
        yf.Ticker.return_value = mock_ticker

        result = provider.fetch_metadata(["RELIANCE"])
        assert len(result) == 1
        assert result.iloc[0]["name"] == "Reliance Industries"
        assert result.iloc[0]["sector"] == "Energy"
