"""Corporate action and dividend ORM models."""

from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from marketdata.db.models.base import Base


class CorporateAction(Base):
    """Corporate actions: splits, bonuses, rights, mergers, demergers."""

    __tablename__ = "corporate_actions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    ex_date: Mapped[date] = mapped_column(Date, nullable=False)
    record_date: Mapped[date | None] = mapped_column(Date)
    action_type: Mapped[str] = mapped_column(String(20), nullable=False)
    ratio_numerator: Mapped[float | None] = mapped_column(Numeric(10, 4))
    ratio_denominator: Mapped[float | None] = mapped_column(Numeric(10, 4))
    details: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="nse")
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "ex_date", "action_type", name="uix_corp_action"),
        Index("idx_corp_actions_symbol", "symbol", "ex_date"),
    )

    def __repr__(self) -> str:
        return f"<CorporateAction({self.symbol}, {self.ex_date}, {self.action_type})>"


class Dividend(Base):
    """Dividend records with ex-dates and payment dates."""

    __tablename__ = "dividends"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    ex_date: Mapped[date] = mapped_column(Date, nullable=False)
    record_date: Mapped[date | None] = mapped_column(Date)
    payment_date: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[float] = mapped_column(Numeric(12, 4), nullable=False)
    dividend_type: Mapped[str] = mapped_column(String(20), default="interim")
    provider: Mapped[str] = mapped_column(String(20), nullable=False, default="yahoo")
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("symbol", "ex_date", "dividend_type", name="uix_dividend"),
        Index("idx_dividends_symbol", "symbol", "ex_date"),
    )

    def __repr__(self) -> str:
        return f"<Dividend({self.symbol}, {self.ex_date}, {self.amount})>"
