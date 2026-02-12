"""Tests for the CompositeProvider."""


import pandas as pd
import pytest

from marketdata.providers.base import AbstractDataProvider
from marketdata.providers.composite import CompositeProvider


class MockProvider(AbstractDataProvider):
    """A simple mock provider for testing composite logic."""

    def __init__(self, name: str, prices_data=None, metadata_data=None,
                 corp_data=None, div_data=None, fund_data=None):
        self.name = name
        self._prices = prices_data if prices_data is not None else pd.DataFrame()
        self._metadata = metadata_data if metadata_data is not None else pd.DataFrame()
        self._corp = corp_data if corp_data is not None else pd.DataFrame()
        self._div = div_data if div_data is not None else pd.DataFrame()
        self._fund = fund_data if fund_data is not None else pd.DataFrame()

    def fetch_prices(self, symbols, start_date, end_date=None):
        return self._prices

    def fetch_metadata(self, symbols):
        return self._metadata

    def fetch_corporate_actions(self, symbols, start_date, end_date=None):
        return self._corp

    def fetch_dividends(self, symbols, start_date, end_date=None):
        return self._div

    def fetch_fundamentals(self, symbols, period_type=None):
        return self._fund


@pytest.fixture
def yahoo_prices():
    return pd.DataFrame({
        "symbol": ["RELIANCE", "RELIANCE", "TCS", "TCS"],
        "date": pd.to_datetime(["2023-01-01", "2023-01-02"] * 2),
        "open": [2500.0, 2510.0, 3400.0, 3410.0],
        "high": [2520.0, 2530.0, 3420.0, 3430.0],
        "low": [2480.0, 2490.0, 3380.0, 3390.0],
        "close": [2510.0, 2520.0, 3410.0, 3420.0],
        "volume": [1000000, 1100000, 500000, 600000],
    })


class TestCompositeProvider:
    def test_single_provider(self, yahoo_prices):
        """With one provider, returns its data."""
        yahoo = MockProvider("yahoo", prices_data=yahoo_prices)
        comp = CompositeProvider(providers=[yahoo])
        result = comp.fetch_prices(["RELIANCE", "TCS"], "2023-01-01")
        assert len(result) == 4
        assert set(result["symbol"]) == {"RELIANCE", "TCS"}

    def test_fallback_to_second_provider(self):
        """If first provider returns empty, second provider is used."""
        prov1 = MockProvider("yahoo", prices_data=pd.DataFrame())
        prices2 = pd.DataFrame({
            "symbol": ["INFY", "INFY"],
            "date": pd.to_datetime(["2023-01-01", "2023-01-02"]),
            "open": [1500.0, 1510.0],
            "high": [1520.0, 1530.0],
            "low": [1480.0, 1490.0],
            "close": [1510.0, 1520.0],
            "volume": [800000, 900000],
        })
        prov2 = MockProvider("jugaad", prices_data=prices2)
        comp = CompositeProvider(
            providers=[prov1, prov2],
            price_priority=["yahoo", "jugaad"],
        )
        result = comp.fetch_prices(["INFY"], "2023-01-01")
        assert len(result) == 2

    def test_provider_exception_handled(self):
        """If a provider raises, composite continues to next."""
        class FailingProvider(AbstractDataProvider):
            name = "failing"
            def fetch_prices(self, symbols, start_date, end_date=None):
                raise ConnectionError("API down")
            def fetch_metadata(self, symbols):
                return pd.DataFrame()
            def fetch_corporate_actions(self, symbols, start_date, end_date=None):
                return pd.DataFrame()
            def fetch_dividends(self, symbols, start_date, end_date=None):
                return pd.DataFrame()

        backup_prices = pd.DataFrame({
            "symbol": ["TCS"],
            "date": [pd.Timestamp("2023-01-01")],
            "open": [3400.0],
            "high": [3420.0],
            "low": [3380.0],
            "close": [3410.0],
            "volume": [500000],
        })
        backup = MockProvider("yahoo", prices_data=backup_prices)
        comp = CompositeProvider(
            providers=[FailingProvider(), backup],
            price_priority=["failing", "yahoo"],
        )
        result = comp.fetch_prices(["TCS"], "2023-01-01")
        assert len(result) == 1

    def test_empty_result(self):
        """If no providers succeed, returns empty DataFrame with schema."""
        comp = CompositeProvider(providers=[], price_priority=[])
        result = comp.fetch_prices(["RELIANCE"], "2023-01-01")
        assert result.empty
        assert "symbol" in result.columns

    def test_metadata_delegation(self):
        """Metadata is delegated to the best provider."""
        meta = pd.DataFrame({
            "symbol": ["RELIANCE"],
            "name": ["Reliance Industries"],
            "sector": ["Energy"],
            "industry": ["Oil & Gas"],
            "market_cap": [17e12],
            "exchange": ["NSE"],
        })
        prov = MockProvider("yahoo", metadata_data=meta)
        comp = CompositeProvider(providers=[prov])
        result = comp.fetch_metadata(["RELIANCE"])
        assert len(result) == 1
        assert result.iloc[0]["name"] == "Reliance Industries"

    def test_corporate_actions_deduplication(self):
        """Duplicate corporate actions from multiple providers are removed."""
        corp1 = pd.DataFrame({
            "symbol": ["X"],
            "ex_date": [pd.Timestamp("2023-01-15")],
            "action_type": ["split"],
            "ratio_numerator": [2.0],
            "ratio_denominator": [1.0],
        })
        corp2 = corp1.copy()  # Same action from different provider
        prov1 = MockProvider("nse", corp_data=corp1)
        prov2 = MockProvider("yahoo", corp_data=corp2)
        comp = CompositeProvider(providers=[prov1, prov2])
        result = comp.fetch_corporate_actions(["X"], "2023-01-01")
        assert len(result) == 1  # Deduplicated

    def test_dividends_deduplication(self):
        """Duplicate dividends are removed."""
        div1 = pd.DataFrame({
            "symbol": ["Y"],
            "ex_date": [pd.Timestamp("2023-06-15")],
            "amount": [10.0],
            "dividend_type": ["interim"],
        })
        div2 = div1.copy()
        prov1 = MockProvider("nse", div_data=div1)
        prov2 = MockProvider("yahoo", div_data=div2)
        comp = CompositeProvider(providers=[prov1, prov2])
        result = comp.fetch_dividends(["Y"], "2023-01-01")
        assert len(result) == 1

    def test_fundamentals_delegation(self):
        """Fundamentals are fetched from preferred provider."""
        fund = pd.DataFrame({
            "symbol": ["RELIANCE"],
            "revenue": [2.1e12],
        })
        prov = MockProvider("yahoo", fund_data=fund)
        comp = CompositeProvider(providers=[prov])
        result = comp.fetch_fundamentals(["RELIANCE"])
        assert len(result) == 1
