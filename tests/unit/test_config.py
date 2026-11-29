"""Tests for configuration module."""

import pytest

from marketdata.core.config import (
    DatabaseConfig,
    MarketDataConfig,
    PipelineConfig,
    ProviderConfig,
)


class TestDatabaseConfig:
    def test_defaults(self):
        cfg = DatabaseConfig()
        assert "localhost" in cfg.url
        assert cfg.pool_size == 5
        assert cfg.max_overflow == 10
        assert cfg.echo is False

    def test_custom_values(self):
        cfg = DatabaseConfig(url="postgresql://test:test@db:5432/testdb", pool_size=10)
        assert cfg.url == "postgresql+psycopg://test:test@db:5432/testdb"
        assert cfg.pool_size == 10

    @pytest.mark.parametrize(
        "url, expected",
        [
            ("postgresql://u@h/d", "postgresql+psycopg://u@h/d"),
            ("postgres://u@h/d", "postgresql+psycopg://u@h/d"),
            ("postgresql+psycopg2://u@h/d", "postgresql+psycopg2://u@h/d"),
            ("sqlite:///x.db", "sqlite:///x.db"),
        ],
    )
    def test_bare_postgres_url_names_psycopg_driver(self, url, expected):
        assert DatabaseConfig(url=url).url == expected

    def test_default_url_resolves_to_psycopg(self):
        from sqlalchemy.engine import make_url

        assert make_url(DatabaseConfig().url).get_dialect().driver == "psycopg"


class TestProviderConfig:
    def test_defaults(self):
        cfg = ProviderConfig()
        assert cfg.yahoo_rate_limit >= 0.1
        assert cfg.yahoo_batch_size == 50
        assert cfg.default_provider == "yahoo"


class TestPipelineConfig:
    def test_defaults(self):
        cfg = PipelineConfig()
        assert cfg.fundamental_lag_quarterly == 45
        assert cfg.fundamental_lag_annual == 90
        assert cfg.outlier_threshold_sigma == 5.0
        assert cfg.max_ffill_days == 5

    def test_validation(self):
        with pytest.raises(ValueError):
            PipelineConfig(fundamental_lag_quarterly=10)  # below ge=30


class TestMarketDataConfig:
    def test_defaults(self):
        cfg = MarketDataConfig()
        assert isinstance(cfg.database, DatabaseConfig)
        assert isinstance(cfg.providers, ProviderConfig)
        assert isinstance(cfg.pipeline, PipelineConfig)
        assert cfg.log_level == "INFO"
