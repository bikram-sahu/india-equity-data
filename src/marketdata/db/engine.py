"""SQLAlchemy engine factory with connection pooling."""

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from marketdata.core.config import DatabaseConfig


def create_db_engine(config: DatabaseConfig | None = None) -> Engine:
    """Create a SQLAlchemy engine with connection pooling.

    Args:
        config: Database configuration. If None, uses defaults from environment.

    Returns:
        Configured SQLAlchemy Engine.
    """
    if config is None:
        config = DatabaseConfig()

    return create_engine(
        config.url,
        pool_size=config.pool_size,
        max_overflow=config.max_overflow,
        pool_timeout=config.pool_timeout,
        pool_pre_ping=True,
        echo=config.echo,
    )
