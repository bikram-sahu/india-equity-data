"""Tests for the exception hierarchy."""

import pytest

from marketdata.core.exceptions import (
    ConfigurationError,
    DataError,
    FetchError,
    InsufficientDataError,
    LookAheadBiasError,
    MarketDataError,
    MigrationError,
    PipelineError,
    ProviderError,
    RateLimitError,
    StaleDataError,
)


class TestExceptionHierarchy:
    def test_base_exception(self):
        """MarketDataError is the root exception."""
        with pytest.raises(MarketDataError):
            raise MarketDataError("base error")

    def test_configuration_error(self):
        """ConfigurationError inherits from MarketDataError."""
        with pytest.raises(MarketDataError):
            raise ConfigurationError("bad config")

    def test_data_error_hierarchy(self):
        """All data errors inherit from DataError and MarketDataError."""
        for exc_class in [InsufficientDataError, StaleDataError, LookAheadBiasError]:
            with pytest.raises(DataError):
                raise exc_class("data issue")
            with pytest.raises(MarketDataError):
                raise exc_class("data issue")

    def test_provider_error_hierarchy(self):
        """Provider errors inherit from ProviderError and MarketDataError."""
        for exc_class in [RateLimitError, FetchError]:
            with pytest.raises(ProviderError):
                raise exc_class("provider issue")
            with pytest.raises(MarketDataError):
                raise exc_class("provider issue")

    def test_pipeline_error(self):
        """PipelineError inherits from MarketDataError."""
        with pytest.raises(MarketDataError):
            raise PipelineError("pipeline broke")

    def test_migration_error(self):
        """MigrationError inherits from MarketDataError."""
        with pytest.raises(MarketDataError):
            raise MigrationError("migration failed")

    def test_error_messages(self):
        """Exception messages are preserved."""
        e = FetchError("cannot reach API")
        assert str(e) == "cannot reach API"

    def test_catch_all(self):
        """Catching MarketDataError catches all custom exceptions."""
        exceptions = [
            ConfigurationError, DataError, InsufficientDataError,
            StaleDataError, LookAheadBiasError, ProviderError,
            RateLimitError, FetchError, PipelineError, MigrationError,
        ]
        for exc_class in exceptions:
            try:
                raise exc_class("test")
            except MarketDataError:
                pass  # Should be caught
