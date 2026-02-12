"""Price ORM models (raw and clean layers).

Both tables are TimescaleDB hypertable candidates (chunked by month).
"""

from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from marketdata.db.models.base import Base


class RawPrice(Base):
    """Immutable OHLCV data as received from providers."""

    __tablename__ = "raw_prices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[float | None] = mapped_column(Numeric(12, 4))
    high: Mapped[float | None] = mapped_column(Numeric(12, 4))
    low: Mapped[float | None] = mapped_column(Numeric(12, 4))
    close: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    turnover: Mapped[float | None] = mapped_column(Numeric(18, 2))
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="yahoo")
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "date", "provider", name="uix_raw_price"),
        Index("idx_raw_prices_symbol", "symbol", "date"),
    )

    def __repr__(self) -> str:
        return f"<RawPrice({self.symbol}, {self.date}, {self.close})>"


class CleanPrice(Base):
    """Cleaned, adjusted prices with computed returns."""

    __tablename__ = "clean_prices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[float | None] = mapped_column(Numeric(12, 4))
    high: Mapped[float | None] = mapped_column(Numeric(12, 4))
    low: Mapped[float | None] = mapped_column(Numeric(12, 4))
    close: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    adj_close: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    daily_return: Mapped[float | None] = mapped_column(Numeric(10, 6))
    log_return: Mapped[float | None] = mapped_column(Numeric(10, 6))
    is_outlier: Mapped[bool] = mapped_column(Boolean, default=False)
    outlier_zscore: Mapped[float | None] = mapped_column(Numeric(6, 2))
    gap_filled: Mapped[bool] = mapped_column(Boolean, default=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "date", name="uix_clean_price"),
        Index("idx_clean_prices_symbol", "symbol", "date"),
    )

    def __repr__(self) -> str:
        return f"<CleanPrice({self.symbol}, {self.date}, {self.adj_close})>"
