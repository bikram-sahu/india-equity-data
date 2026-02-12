"""Fundamental data ORM models (raw and point-in-time layers).

Both tables are TimescaleDB hypertable candidates (chunked by year).
"""

from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Date, DateTime, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from marketdata.db.models.base import Base


class RawFundamental(Base):
    """Raw fundamental data as received from providers.

    Columns match the raw_fundamentals hypertable in the migration exactly.
    """

    __tablename__ = "raw_fundamentals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    period_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_type: Mapped[str] = mapped_column(String(10), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="yahoo")
    filing_date: Mapped[date | None] = mapped_column(Date)

    # Income Statement
    revenue: Mapped[float | None] = mapped_column(Numeric(18, 2))
    net_income: Mapped[float | None] = mapped_column(Numeric(18, 2))
    ebitda: Mapped[float | None] = mapped_column(Numeric(18, 2))
    operating_income: Mapped[float | None] = mapped_column(Numeric(18, 2))
    eps_diluted: Mapped[float | None] = mapped_column(Numeric(12, 4))

    # Balance Sheet
    total_assets: Mapped[float | None] = mapped_column(Numeric(18, 2))
    total_equity: Mapped[float | None] = mapped_column(Numeric(18, 2))
    total_debt: Mapped[float | None] = mapped_column(Numeric(18, 2))
    book_value_per_share: Mapped[float | None] = mapped_column(Numeric(12, 4))

    # Cash Flow
    free_cash_flow: Mapped[float | None] = mapped_column(Numeric(18, 2))

    # Ratios (match DB precision)
    roe: Mapped[float | None] = mapped_column(Numeric(10, 6))
    roa: Mapped[float | None] = mapped_column(Numeric(10, 6))
    debt_to_equity: Mapped[float | None] = mapped_column(Numeric(10, 4))
    operating_margin: Mapped[float | None] = mapped_column(Numeric(10, 6))
    net_margin: Mapped[float | None] = mapped_column(Numeric(10, 6))

    # Metadata
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "period_end_date", "period_type", "provider",
                         name="uix_raw_fundamental"),
        Index("idx_raw_fund_symbol", "symbol", "period_end_date"),
    )

    def __repr__(self) -> str:
        return f"<RawFundamental({self.symbol}, {self.period_end_date}, {self.period_type})>"


class PitFundamental(Base):
    """Point-in-time fundamentals with reporting lag applied.

    available_date = period_end_date + reporting_lag_days

    This ensures backtests only use data that was actually available
    at any given point in time, preventing look-ahead bias.
    """

    __tablename__ = "pit_fundamentals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    available_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    period_type: Mapped[str] = mapped_column(String(10), nullable=False)
    reporting_lag_days: Mapped[int | None] = mapped_column(Integer)

    # Key fields replicated for fast PIT queries
    revenue: Mapped[float | None] = mapped_column(Numeric(18, 2))
    net_income: Mapped[float | None] = mapped_column(Numeric(18, 2))
    ebitda: Mapped[float | None] = mapped_column(Numeric(18, 2))
    eps_diluted: Mapped[float | None] = mapped_column(Numeric(12, 4))
    book_value_per_share: Mapped[float | None] = mapped_column(Numeric(12, 4))
    total_equity: Mapped[float | None] = mapped_column(Numeric(18, 2))
    total_debt: Mapped[float | None] = mapped_column(Numeric(18, 2))
    free_cash_flow: Mapped[float | None] = mapped_column(Numeric(18, 2))
    roe: Mapped[float | None] = mapped_column(Numeric(10, 6))
    roa: Mapped[float | None] = mapped_column(Numeric(10, 6))
    debt_to_equity: Mapped[float | None] = mapped_column(Numeric(10, 4))
    operating_margin: Mapped[float | None] = mapped_column(Numeric(10, 6))
    net_margin: Mapped[float | None] = mapped_column(Numeric(10, 6))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "available_date", "period_type",
                         name="uix_pit_fundamental"),
        Index("idx_pit_fund_symbol", "symbol", "available_date"),
    )

    def __repr__(self) -> str:
        return (
            f"<PitFundamental({self.symbol}, avail={self.available_date}, "
            f"period={self.period_end_date})>"
        )
