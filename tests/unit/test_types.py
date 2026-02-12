"""Tests for type definitions."""

from marketdata.core.types import (
    AssetType,
    CorporateActionType,
    DataLayer,
    DividendType,
    MarketCapCategory,
    PeriodType,
    ProviderName,
    QualityStatus,
)


class TestEnums:
    def test_data_layer_values(self):
        assert DataLayer.RAW.value == "raw"
        assert DataLayer.CLEAN.value == "clean"
        assert DataLayer.DERIVED.value == "derived"

    def test_asset_type(self):
        assert AssetType.EQUITY.value == "equity"
        assert AssetType.INDEX.value == "index"

    def test_corporate_action_type(self):
        assert CorporateActionType.SPLIT.value == "split"
        assert CorporateActionType.BONUS.value == "bonus"

    def test_period_type(self):
        assert PeriodType.Q1.value == "Q1"
        assert PeriodType.ANNUAL.value == "annual"

    def test_provider_name(self):
        assert ProviderName.YAHOO.value == "yahoo"
        assert ProviderName.NSE.value == "nse"
        assert ProviderName.JUGAAD.value == "jugaad"

    def test_quality_status(self):
        assert QualityStatus.OK.value == "ok"
        assert QualityStatus.WARN.value == "warn"
        assert QualityStatus.ERROR.value == "error"

    def test_enum_str_compatibility(self):
        """Enums should be usable as strings."""
        assert DataLayer.RAW == "raw"
        assert ProviderName.YAHOO == "yahoo"
