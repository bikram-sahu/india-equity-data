"""Derived data ORM models (factor scores).

TimescaleDB hypertable candidate (chunked by quarter).
"""

from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Date, DateTime, Numeric, String, UniqueConstraint
from sqlalchemy import Index as SaIndex
from sqlalchemy.orm import Mapped, mapped_column

from marketdata.db.models.base import Base


class FactorScore(Base):
    """Computed factor scores for multi-factor models."""

    __tablename__ = "factor_scores"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    momentum: Mapped[float | None] = mapped_column(Numeric(8, 4))
    value: Mapped[float | None] = mapped_column(Numeric(8, 4))
    quality: Mapped[float | None] = mapped_column(Numeric(8, 4))
    low_vol: Mapped[float | None] = mapped_column(Numeric(8, 4))
    size: Mapped[float | None] = mapped_column(Numeric(8, 4))
    growth: Mapped[float | None] = mapped_column(Numeric(8, 4))
    dividend_yield: Mapped[float | None] = mapped_column(Numeric(8, 4))
    earnings_revision: Mapped[float | None] = mapped_column(Numeric(8, 4))
    composite: Mapped[float | None] = mapped_column(Numeric(8, 4))
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "date", name="uix_factor_score"),
        SaIndex("idx_factor_scores_symbol", "symbol", "date"),
    )

    def __repr__(self) -> str:
        return f"<FactorScore({self.symbol}, {self.date})>"
