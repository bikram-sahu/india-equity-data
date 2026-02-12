"""Tests for the PriceAdjuster."""

import pandas as pd
import pytest

from marketdata.pipeline.adjuster import PriceAdjuster


@pytest.fixture
def adjuster():
    return PriceAdjuster()


class TestPriceAdjuster:
    def test_no_corporate_actions(self, adjuster):
        """With no actions, adj_close == close."""
        prices = pd.DataFrame({
            "symbol": ["TEST"] * 4,
            "date": pd.to_datetime(["2023-01-01", "2023-01-02", "2023-01-03", "2023-01-04"]),
            "close": [100.0, 101.0, 102.0, 103.0],
        })
        result = adjuster.adjust_prices(prices, pd.DataFrame())
        assert (result["adj_close"] == result["close"].astype(float)).all()

    def test_2for1_split(self, adjuster):
        """2:1 split divides pre-split prices by 2."""
        prices = pd.DataFrame({
            "symbol": ["A"] * 4,
            "date": pd.to_datetime(["2023-01-01", "2023-01-02", "2023-01-03", "2023-01-04"]),
            "close": [200.0, 200.0, 100.0, 100.0],
        })
        actions = pd.DataFrame({
            "symbol": ["A"],
            "ex_date": [pd.Timestamp("2023-01-03")],
            "action_type": ["split"],
            "ratio_numerator": [2.0],
            "ratio_denominator": [1.0],
        })
        result = adjuster.adjust_prices(prices, actions)
        pre = result[result["date"] < pd.Timestamp("2023-01-03")]
        post = result[result["date"] >= pd.Timestamp("2023-01-03")]
        assert all(pre["adj_close"] == 100.0)
        assert all(post["adj_close"] == 100.0)

    def test_bonus_1for1(self, adjuster):
        """1:1 bonus should halve pre-bonus adj_close."""
        prices = pd.DataFrame({
            "symbol": ["B"] * 4,
            "date": pd.to_datetime(["2023-01-01", "2023-01-02", "2023-01-03", "2023-01-04"]),
            "close": [400.0, 400.0, 200.0, 200.0],
        })
        actions = pd.DataFrame({
            "symbol": ["B"],
            "ex_date": [pd.Timestamp("2023-01-03")],
            "action_type": ["bonus"],
            "ratio_numerator": [2.0],
            "ratio_denominator": [1.0],
        })
        result = adjuster.adjust_prices(prices, actions)
        pre = result[result["date"] < pd.Timestamp("2023-01-03")]
        assert all(pre["adj_close"] == 200.0)

    def test_ratio_of_1_ignored(self, adjuster):
        """Ratio == 1.0 means no adjustment."""
        prices = pd.DataFrame({
            "symbol": ["C"] * 3,
            "date": pd.to_datetime(["2023-01-01", "2023-01-02", "2023-01-03"]),
            "close": [100.0, 100.0, 100.0],
        })
        actions = pd.DataFrame({
            "symbol": ["C"],
            "ex_date": [pd.Timestamp("2023-01-02")],
            "action_type": ["split"],
            "ratio_numerator": [1.0],
            "ratio_denominator": [1.0],
        })
        result = adjuster.adjust_prices(prices, actions)
        assert all(result["adj_close"] == 100.0)

    def test_multiple_symbols(self, adjuster):
        """Adjustments applied per-symbol independently."""
        prices = pd.DataFrame({
            "symbol": ["X", "X", "X", "Y", "Y", "Y"],
            "date": pd.to_datetime([
                "2023-01-01", "2023-01-02", "2023-01-03",
                "2023-01-01", "2023-01-02", "2023-01-03",
            ]),
            "close": [200.0, 200.0, 100.0, 300.0, 300.0, 300.0],
        })
        actions = pd.DataFrame({
            "symbol": ["X"],
            "ex_date": [pd.Timestamp("2023-01-03")],
            "action_type": ["split"],
            "ratio_numerator": [2.0],
            "ratio_denominator": [1.0],
        })
        result = adjuster.adjust_prices(prices, actions)
        # X pre-split should be halved
        x_pre = result[(result["symbol"] == "X") & (result["date"] < pd.Timestamp("2023-01-03"))]
        assert all(x_pre["adj_close"] == 100.0)
        # Y should be unchanged
        y_rows = result[result["symbol"] == "Y"]
        assert all(y_rows["adj_close"] == 300.0)

    def test_multiple_actions_same_symbol(self, adjuster):
        """Multiple corporate actions for the same symbol."""
        dates = pd.to_datetime(["2023-01-01", "2023-02-01", "2023-03-01", "2023-04-01"])
        prices = pd.DataFrame({
            "symbol": ["A"] * 4,
            "date": dates,
            "close": [400.0, 400.0, 200.0, 200.0],
        })
        actions = pd.DataFrame({
            "symbol": ["A", "A"],
            "ex_date": [pd.Timestamp("2023-03-01"), pd.Timestamp("2023-02-01")],
            "action_type": ["split", "split"],
            "ratio_numerator": [2.0, 2.0],
            "ratio_denominator": [1.0, 1.0],
        })
        result = adjuster.adjust_prices(prices, actions)
        # The first date should be divided by both ratios (2*2=4)
        first_adj = result.iloc[0]["adj_close"]
        assert abs(first_adj - 100.0) < 0.01

    def test_tz_aware_dates(self, adjuster):
        """Timezone-aware dates should be handled."""
        prices = pd.DataFrame({
            "symbol": ["D"] * 3,
            "date": pd.to_datetime(["2023-01-01", "2023-01-02", "2023-01-03"]).tz_localize("UTC"),
            "close": [200.0, 200.0, 100.0],
        })
        actions = pd.DataFrame({
            "symbol": ["D"],
            "ex_date": [pd.Timestamp("2023-01-03")],
            "action_type": ["split"],
            "ratio_numerator": [2.0],
            "ratio_denominator": [1.0],
        })
        result = adjuster.adjust_prices(prices, actions)
        pre = result[result["date"] < pd.Timestamp("2023-01-03")]
        assert all(pre["adj_close"] == 100.0)
