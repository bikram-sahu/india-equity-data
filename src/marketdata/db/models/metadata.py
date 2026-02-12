"""Stock metadata and symbol mapping ORM models."""

from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from marketdata.db.models.base import Base


class StockMetadata(Base):
    """Stock metadata: name, sector, industry, market cap."""

    __tablename__ = "stock_metadata"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    isin: Mapped[str | None] = mapped_column(String(12), unique=True)
    name: Mapped[str | None] = mapped_column(String(200))
    sector: Mapped[str | None] = mapped_column(String(100))
    industry: Mapped[str | None] = mapped_column(String(100))
    market_cap: Mapped[float | None] = mapped_column(Numeric(18, 2))
    market_cap_category: Mapped[str | None] = mapped_column(String(20))
    exchange: Mapped[str] = mapped_column(String(10), nullable=False, default="NSE")
    series: Mapped[str] = mapped_column(String(5), default="EQ")
    listing_date: Mapped[date | None] = mapped_column(Date)
    face_value: Mapped[float | None] = mapped_column(Numeric(8, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        Index("idx_metadata_sector", "sector"),
        Index("idx_metadata_market_cap_cat", "market_cap_category"),
    )

    def __repr__(self) -> str:
        return f"<StockMetadata({self.symbol}, {self.name})>"


class SymbolMapping(Base):
    """Cross-provider symbol mapping (NSE <-> Yahoo <-> BSE <-> Jugaad)."""

    __tablename__ = "symbol_mapping"

    nse_symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    yahoo_symbol: Mapped[str | None] = mapped_column(String(25))
    bse_code: Mapped[str | None] = mapped_column(String(10))
    isin: Mapped[str | None] = mapped_column(String(12))
    jugaad_symbol: Mapped[str | None] = mapped_column(String(20))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    def __repr__(self) -> str:
        return f"<SymbolMapping({self.nse_symbol} -> yahoo:{self.yahoo_symbol})>"
