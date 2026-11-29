"""The pipeline must not split-adjust prices that a source already adjusted."""

from unittest.mock import MagicMock

import pandas as pd
import pytest

from marketdata.pipeline.adjuster import PriceAdjuster
from marketdata.pipeline.orchestrator import DataPipelineOrchestrator
from marketdata.providers.composite import CompositeProvider
from marketdata.providers.yahoo import YahooFinanceProvider

# A 1:10 split effective 2022-07-29 (ratio = numerator / denominator = 10)
SPLIT = pd.DataFrame(
    {
        "symbol": ["TATASTEEL"],
        "ex_date": [pd.Timestamp("2022-07-29")],
        "action_type": ["split"],
        "ratio_numerator": [10],
        "ratio_denominator": [1],
    }
)
DATES = pd.to_datetime(["2022-07-27", "2022-07-28", "2022-07-29", "2022-08-01"])


def prices(close, provider=None):
    df = pd.DataFrame({"symbol": "TATASTEEL", "date": DATES, "close": close})
    if provider:
        df["provider"] = provider
    return df


def orchestrator_for(provider):
    orch = DataPipelineOrchestrator.__new__(DataPipelineOrchestrator)  # skip DB setup
    orch.provider = provider
    orch._adjuster = PriceAdjuster()
    return orch


def raw_source(name):
    p = MagicMock()
    p.name = name
    p.prices_adjusted = False
    return p


class TestSourceFlags:
    def test_yahoo_declares_adjusted_prices(self):
        assert YahooFinanceProvider.prices_adjusted is True

    def test_other_sources_default_to_raw(self):
        from marketdata.providers.nse import NSEDirectProvider

        assert NSEDirectProvider.prices_adjusted is False


class TestPipelineAdjustment:
    def test_yahoo_prices_are_not_adjusted_twice(self):
        # Yahoo's history is already continuous across the split
        df = prices([87.2, 91.2, 97.8, 98.4])
        out = orchestrator_for(YahooFinanceProvider())._adjust(df, SPLIT)
        assert out["adj_close"].tolist() == pytest.approx([87.2, 91.2, 97.8, 98.4])

    def test_raw_source_is_back_adjusted(self):
        # A raw source shows the real ~10x drop on the ex-date
        df = prices([872.0, 912.0, 97.8, 98.4])
        out = orchestrator_for(raw_source("nse"))._adjust(df, SPLIT)
        assert out["adj_close"].tolist() == pytest.approx([87.2, 91.2, 97.8, 98.4])
        assert out["close"].tolist() == [872.0, 912.0, 97.8, 98.4]

    def test_composite_adjusts_only_raw_rows(self):
        yahoo = YahooFinanceProvider()
        nse = raw_source("nse")
        composite = CompositeProvider(providers=[yahoo, nse])
        df = pd.concat(
            [
                prices([87.2, 91.2, 97.8, 98.4], provider="yahoo"),
                prices([872.0, 912.0, 97.8, 98.4], provider="nse"),
            ],
            ignore_index=True,
        )
        out = orchestrator_for(composite)._adjust(df, SPLIT)
        expected = [87.2, 91.2, 97.8, 98.4]
        assert out.loc[out["provider"] == "yahoo", "adj_close"].tolist() == pytest.approx(expected)
        assert out.loc[out["provider"] == "nse", "adj_close"].tolist() == pytest.approx(expected)

    def test_no_corporate_actions_copies_close(self):
        df = prices([1.0, 2.0, 3.0, 4.0])
        out = orchestrator_for(raw_source("nse"))._adjust(df, pd.DataFrame())
        assert out["adj_close"].tolist() == [1.0, 2.0, 3.0, 4.0]
