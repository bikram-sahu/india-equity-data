"""Exception hierarchy for the marketdata package."""


class MarketDataError(Exception):
    """Base exception for all marketdata errors."""


class ConfigurationError(MarketDataError):
    """Invalid or missing configuration."""


class DataError(MarketDataError):
    """Data quality or availability issue."""


class InsufficientDataError(DataError):
    """Not enough data to perform the requested operation."""


class StaleDataError(DataError):
    """Data is too old for the requested operation."""


class LookAheadBiasError(DataError):
    """Attempted to access data that would introduce look-ahead bias."""


class ProviderError(MarketDataError):
    """Data provider communication failure."""


class RateLimitError(ProviderError):
    """Rate limit exceeded."""


class FetchError(ProviderError):
    """Failed to fetch data from provider."""


class PipelineError(MarketDataError):
    """Pipeline orchestration failure."""


class MigrationError(MarketDataError):
    """Database migration failure."""
