"""Tests for multi-provider data reconciliation."""

import pandas as pd
import pytest

from marketdata.providers.reconciliation import DataReconciler, ReconciliationResult


@pytest.fixture
def reconciler():
    return DataReconciler(price_tolerance_pct=2.0)


@pytest.fixture
def prices_a():
    """Provider A prices."""
    return pd.DataFrame({
        "symbol": ["RELIANCE", "RELIANCE", "TCS", "TCS"],
        "date": pd.to_datetime(["2023-01-02", "2023-01-03", "2023-01-02", "2023-01-03"]),
        "close": [2500.0, 2520.0, 3400.0, 3410.0],
        "volume": [1_000_000, 1_100_000, 500_000, 600_000],
    })


@pytest.fixture
def prices_b_matching(prices_a):
    """Provider B prices that match A within tolerance."""
    df = prices_a.copy()
    df["close"] = df["close"] * 1.005  # 0.5% difference — within 2% tolerance
    df["volume"] = df["volume"] * 0.95
    return df


@pytest.fixture
def prices_b_divergent():
    """Provider B prices with significant mismatch."""
    return pd.DataFrame({
        "symbol": ["RELIANCE", "RELIANCE", "TCS", "TCS"],
        "date": pd.to_datetime(["2023-01-02", "2023-01-03", "2023-01-02", "2023-01-03"]),
        "close": [2500.0, 2700.0, 3400.0, 3600.0],  # 2700 is 7.1% off 2520; 3600 is 5.6% off 3410
        "volume": [1_000_000, 1_100_000, 500_000, 600_000],
    })


class TestDataReconciler:
    def test_matching_prices(self, reconciler, prices_a, prices_b_matching):
        """Prices within tolerance are reported as matches."""
        result = reconciler.compare_two(prices_a, prices_b_matching, "yahoo", "jugaad")
        assert isinstance(result, ReconciliationResult)
        assert result.is_clean
        assert len(result.matches) == 4
        assert result.mismatches.empty

    def test_mismatched_prices(self, reconciler, prices_a, prices_b_divergent):
        """Prices beyond tolerance are flagged as mismatches."""
        result = reconciler.compare_two(prices_a, prices_b_divergent, "yahoo", "jugaad")
        # 2023-01-02 prices match, 2023-01-03 prices diverge
        assert len(result.mismatches) > 0
        assert not result.is_clean

    def test_missing_data_detected(self, reconciler, prices_a):
        """Missing dates in one provider are detected."""
        prices_b = prices_a[prices_a["symbol"] == "RELIANCE"].copy()  # Missing TCS
        result = reconciler.compare_two(prices_a, prices_b, "A", "B")
        assert len(result.missing) > 0
        missing_syms = result.missing["symbol"].unique()
        assert "TCS" in missing_syms

    def test_empty_result_for_identical(self, reconciler, prices_a):
        """Identical data produces perfect match."""
        result = reconciler.compare_two(prices_a, prices_a.copy(), "A", "B")
        assert result.is_clean
        assert len(result.matches) == 4

    def test_summary_statistics(self, reconciler, prices_a, prices_b_divergent):
        """Summary includes key statistics."""
        result = reconciler.compare_two(prices_a, prices_b_divergent, "yahoo", "jugaad")
        summary = result.summary
        assert "providers" in summary
        assert "total_matches" in summary
        assert "total_mismatches" in summary
        assert "match_rate" in summary
        assert summary["providers"] == ["yahoo", "jugaad"]

    def test_mismatch_symbols(self, reconciler, prices_a, prices_b_divergent):
        """mismatch_symbols returns affected symbols."""
        result = reconciler.compare_two(prices_a, prices_b_divergent, "yahoo", "jugaad")
        syms = result.mismatch_symbols()
        assert isinstance(syms, list)

    def test_custom_tolerance(self, prices_a, prices_b_matching):
        """Stricter tolerance flags more mismatches."""
        strict = DataReconciler(price_tolerance_pct=0.1)
        result = strict.compare_two(prices_a, prices_b_matching, "A", "B")
        # 0.5% diff > 0.1% tolerance
        assert len(result.mismatches) > 0

    def test_zero_prices_handled(self, reconciler):
        """Zero prices don't cause division errors."""
        df_a = pd.DataFrame({
            "symbol": ["X"],
            "date": [pd.Timestamp("2023-01-02")],
            "close": [0.0],
            "volume": [100],
        })
        df_b = df_a.copy()
        result = reconciler.compare_two(df_a, df_b, "A", "B")
        assert result.is_clean

    def test_empty_dataframes(self, reconciler):
        """Empty input returns empty result."""
        empty = pd.DataFrame(columns=["symbol", "date", "close", "volume"])
        result = reconciler.compare_two(empty, empty, "A", "B")
        assert result.matches.empty
        assert result.mismatches.empty

    def test_tz_aware_dates_normalized(self, reconciler):
        """Timezone-aware dates are normalized for comparison."""
        df_a = pd.DataFrame({
            "symbol": ["X"],
            "date": pd.to_datetime(["2023-01-02"]).tz_localize("UTC"),
            "close": [100.0],
            "volume": [1000],
        })
        df_b = pd.DataFrame({
            "symbol": ["X"],
            "date": pd.to_datetime(["2023-01-02"]),
            "close": [100.0],
            "volume": [1000],
        })
        # Should not raise even with mixed tz
        result = reconciler.compare_two(df_a, df_b, "A", "B")
        assert isinstance(result, ReconciliationResult)
