"""Index price and constituent snapshot ORM models."""

from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Date, DateTime, Numeric, String, Text, UniqueConstraint
from sqlalchemy import Index as SaIndex
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from marketdata.db.models.base import Base


class IndexPrice(Base):
    """Index OHLCV data (NIFTY50, NIFTY200, etc.).

    TimescaleDB hypertable candidate (chunked by month).
    """

    __tablename__ = "index_prices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    index_name: Mapped[str] = mapped_column(String(30), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[float | None] = mapped_column(Numeric(12, 4))
    high: Mapped[float | None] = mapped_column(Numeric(12, 4))
    low: Mapped[float | None] = mapped_column(Numeric(12, 4))
    close: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="yahoo")
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("index_name", "date", "provider", name="uix_index_price"),
        SaIndex("idx_index_prices_name_date", "index_name", "date"),
    )

    def __repr__(self) -> str:
        return f"<IndexPrice({self.index_name}, {self.date}, {self.close})>"


class ConstituentSnapshot(Base):
    """Point-in-time index constituent snapshot.

    Stores the list of symbols in an index at a given date.
    Used for survivorship-bias-free backtesting.
    """

    __tablename__ = "constituent_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    index_name: Mapped[str] = mapped_column(String(30), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    announcement_date: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    symbols: Mapped[dict] = mapped_column(JSONB, nullable=False)
    additions: Mapped[dict | None] = mapped_column(JSONB)
    deletions: Mapped[dict | None] = mapped_column(JSONB)
    notes: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("index_name", "effective_date", "source",
                         name="uix_constituent_snapshot"),
        SaIndex("idx_constituent_idx_date", "index_name", "effective_date"),
    )

    def __repr__(self) -> str:
        count = len(self.symbols) if isinstance(self.symbols, list) else "?"
        return f"<ConstituentSnapshot({self.index_name}, {self.effective_date}, {count} symbols)>"
