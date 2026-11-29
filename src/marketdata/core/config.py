"""Pydantic settings for the marketdata package.

All configuration is driven by environment variables with sane defaults.
Uses pydantic-settings to auto-read from environment and .env files.

Usage:
    from marketdata.core.config import MarketDataConfig
    config = MarketDataConfig()  # reads from environment
    print(config.database.url)
"""

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings


def with_psycopg_driver(url: str) -> str:
    """Name the psycopg (v3) driver in a bare PostgreSQL URL.

    SQLAlchemy maps a bare ``postgresql://`` URL to psycopg2 before 2.1 and to
    psycopg 3 from 2.1, so the driver must be explicit to work on both. URLs
    that already name a driver (``postgresql+...://``) are left unchanged.
    """
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


class DatabaseConfig(BaseSettings):
    """Database connection configuration."""

    url: str = Field(
        "postgresql://postgres:postgres@localhost:5433/marketdata",
        description="PostgreSQL/TimescaleDB connection URL",
    )
    pool_size: int = Field(5, ge=1, description="Connection pool size")
    max_overflow: int = Field(10, ge=0, description="Max overflow connections")
    pool_timeout: int = Field(30, ge=5, description="Pool timeout in seconds")
    echo: bool = Field(False, description="Echo SQL statements")

    model_config = {"env_prefix": "DB_"}

    @field_validator("url")
    @classmethod
    def _pin_driver(cls, v: str) -> str:
        return with_psycopg_driver(v)


class ProviderConfig(BaseSettings):
    """Data provider configuration."""

    yahoo_rate_limit: float = Field(0.3, ge=0.1, description="Yahoo Finance delay between requests")
    yahoo_max_retries: int = Field(3, ge=1, description="Yahoo Finance max retries")
    yahoo_batch_size: int = Field(50, ge=1, le=100, description="Yahoo Finance batch size")
    nse_rate_limit: float = Field(1.0, ge=0.5, description="NSE delay between requests")
    nse_max_retries: int = Field(3, ge=1, description="NSE max retries")
    jugaad_rate_limit: float = Field(0.5, ge=0.1, description="Jugaad delay between requests")
    default_provider: str = Field("yahoo", description="Default data provider")

    model_config = {"env_prefix": "PROVIDER_"}


class PipelineConfig(BaseSettings):
    """Data pipeline configuration."""

    fundamental_lag_quarterly: int = Field(
        45, ge=30, le=90,
        description="Days after quarter end before fundamentals become 'available' (PIT lag)",
    )
    fundamental_lag_annual: int = Field(
        90, ge=60, le=180,
        description="Days after fiscal year end before annual fundamentals become 'available'",
    )
    outlier_threshold_sigma: float = Field(
        5.0, ge=3.0,
        description="Z-score threshold for flagging price outliers",
    )
    max_ffill_days: int = Field(
        5, ge=1, le=30,
        description="Maximum days to forward-fill missing prices",
    )
    min_liquid_volume: int = Field(
        100_000, ge=0,
        description="Minimum average daily volume for liquidity filter",
    )
    min_trading_days: int = Field(
        200, ge=20,
        description="Minimum trading days for liquidity filter",
    )

    model_config = {"env_prefix": "PIPELINE_"}


class MarketDataConfig(BaseSettings):
    """Top-level configuration composing all sub-configs."""

    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    providers: ProviderConfig = Field(default_factory=ProviderConfig)
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    log_level: str = Field("INFO", description="Logging level")

    model_config = {"env_prefix": "MARKETDATA_"}
