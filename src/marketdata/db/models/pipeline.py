"""Pipeline tracking ORM models (quality log, watermarks)."""

from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Date, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from marketdata.db.models.base import Base


class DataQualityLog(Base):
    """Log of data quality check results."""

    __tablename__ = "data_quality_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    check_type: Mapped[str] = mapped_column(String(50), nullable=False)
    symbol: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    def __repr__(self) -> str:
        return f"<DataQualityLog({self.check_type}, {self.symbol}, {self.status})>"


class FetchWatermark(Base):
    """Tracks the last date fetched per (symbol, data_type, provider).

    Used by IncrementalUpdateManager to determine what data to fetch next.
    """

    __tablename__ = "fetch_watermarks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    data_type: Mapped[str] = mapped_column(String(30), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    last_fetched_date: Mapped[date] = mapped_column(Date, nullable=False)
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "data_type", "provider", name="uix_fetch_watermark"),
    )

    def __repr__(self) -> str:
        return (
            f"<FetchWatermark({self.symbol}, {self.data_type}, "
            f"{self.provider}, {self.last_fetched_date})>"
        )
