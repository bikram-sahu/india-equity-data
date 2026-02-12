"""Initial schema: all tables, TimescaleDB hypertables, indexes.

Revision ID: 001
Revises: None
Create Date: 2026-02-09

For hypertables, TimescaleDB requires the time column to be part of the
primary key. We use (id, date) composite PKs for hypertable-enabled tables.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision: str = "001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enable TimescaleDB extension
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE")

    # ── raw_prices (hypertable) ─────────────────────────────────
    op.execute("""
        CREATE TABLE raw_prices (
            id BIGSERIAL,
            symbol VARCHAR(20) NOT NULL,
            date DATE NOT NULL,
            open NUMERIC(12,4),
            high NUMERIC(12,4),
            low NUMERIC(12,4),
            close NUMERIC(12,4) NOT NULL,
            volume BIGINT,
            turnover NUMERIC(18,2),
            provider VARCHAR(20) NOT NULL DEFAULT 'yahoo',
            fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (id, date)
        )
    """)
    op.execute("SELECT create_hypertable('raw_prices', 'date', chunk_time_interval => INTERVAL '1 month')")
    op.execute("CREATE UNIQUE INDEX uix_raw_price ON raw_prices (symbol, date, provider)")
    op.create_index("idx_raw_prices_symbol", "raw_prices", ["symbol", "date"])

    # ── clean_prices (hypertable) ───────────────────────────────
    op.execute("""
        CREATE TABLE clean_prices (
            id BIGSERIAL,
            symbol VARCHAR(20) NOT NULL,
            date DATE NOT NULL,
            open NUMERIC(12,4),
            high NUMERIC(12,4),
            low NUMERIC(12,4),
            close NUMERIC(12,4) NOT NULL,
            adj_close NUMERIC(12,4),
            volume BIGINT,
            turnover NUMERIC(18,2),
            daily_return NUMERIC(10,6),
            log_return NUMERIC(10,6),
            is_outlier BOOLEAN DEFAULT false,
            outlier_zscore NUMERIC(8,4),
            gap_filled BOOLEAN DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (id, date)
        )
    """)
    op.execute("SELECT create_hypertable('clean_prices', 'date', chunk_time_interval => INTERVAL '1 month')")
    op.execute("CREATE UNIQUE INDEX uix_clean_price ON clean_prices (symbol, date)")
    op.create_index("idx_clean_prices_symbol", "clean_prices", ["symbol", "date"])

    # ── raw_fundamentals (hypertable) ───────────────────────────
    op.execute("""
        CREATE TABLE raw_fundamentals (
            id BIGSERIAL,
            symbol VARCHAR(20) NOT NULL,
            period_end_date DATE NOT NULL,
            period_type VARCHAR(10) NOT NULL,
            provider VARCHAR(20) NOT NULL DEFAULT 'yahoo',
            filing_date DATE,
            revenue NUMERIC(18,2),
            net_income NUMERIC(18,2),
            ebitda NUMERIC(18,2),
            operating_income NUMERIC(18,2),
            eps_diluted NUMERIC(12,4),
            book_value_per_share NUMERIC(12,4),
            total_equity NUMERIC(18,2),
            total_debt NUMERIC(18,2),
            total_assets NUMERIC(18,2),
            free_cash_flow NUMERIC(18,2),
            roe NUMERIC(10,6),
            roa NUMERIC(10,6),
            debt_to_equity NUMERIC(10,4),
            operating_margin NUMERIC(10,6),
            net_margin NUMERIC(10,6),
            fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (id, period_end_date)
        )
    """)
    op.execute("SELECT create_hypertable('raw_fundamentals', 'period_end_date', chunk_time_interval => INTERVAL '1 year')")
    op.execute("CREATE UNIQUE INDEX uix_raw_fundamental ON raw_fundamentals (symbol, period_end_date, period_type, provider)")
    op.create_index("idx_raw_fund_symbol", "raw_fundamentals", ["symbol", "period_end_date"])

    # ── pit_fundamentals (hypertable) ───────────────────────────
    op.execute("""
        CREATE TABLE pit_fundamentals (
            id BIGSERIAL,
            symbol VARCHAR(20) NOT NULL,
            available_date DATE NOT NULL,
            period_end_date DATE NOT NULL,
            period_type VARCHAR(10) NOT NULL,
            reporting_lag_days INTEGER,
            revenue NUMERIC(18,2),
            net_income NUMERIC(18,2),
            ebitda NUMERIC(18,2),
            eps_diluted NUMERIC(12,4),
            book_value_per_share NUMERIC(12,4),
            total_equity NUMERIC(18,2),
            total_debt NUMERIC(18,2),
            free_cash_flow NUMERIC(18,2),
            roe NUMERIC(10,6),
            roa NUMERIC(10,6),
            debt_to_equity NUMERIC(10,4),
            operating_margin NUMERIC(10,6),
            net_margin NUMERIC(10,6),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (id, available_date)
        )
    """)
    op.execute("SELECT create_hypertable('pit_fundamentals', 'available_date', chunk_time_interval => INTERVAL '1 year')")
    op.execute("CREATE UNIQUE INDEX uix_pit_fundamental ON pit_fundamentals (symbol, available_date, period_type)")
    op.create_index("idx_pit_fund_symbol", "pit_fundamentals", ["symbol", "available_date"])

    # ── corporate_actions ───────────────────────────────────────
    op.create_table(
        "corporate_actions",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("ex_date", sa.Date, nullable=False),
        sa.Column("action_type", sa.String(20), nullable=False),
        sa.Column("ratio_numerator", sa.Numeric(10, 4), nullable=False, server_default="1"),
        sa.Column("ratio_denominator", sa.Numeric(10, 4), nullable=False, server_default="1"),
        sa.Column("description", sa.Text),
        sa.Column("provider", sa.String(20), server_default="yahoo"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                   server_default=sa.text("now()")),
        sa.UniqueConstraint("symbol", "ex_date", "action_type",
                            name="uix_corporate_action"),
    )
    op.create_index("idx_corp_action_symbol", "corporate_actions", ["symbol", "ex_date"])

    # ── dividends ───────────────────────────────────────────────
    op.create_table(
        "dividends",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("ex_date", sa.Date, nullable=False),
        sa.Column("amount", sa.Numeric(12, 4), nullable=False),
        sa.Column("dividend_type", sa.String(20), server_default="interim"),
        sa.Column("provider", sa.String(20), server_default="yahoo"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                   server_default=sa.text("now()")),
        sa.UniqueConstraint("symbol", "ex_date", "dividend_type",
                            name="uix_dividend"),
    )
    op.create_index("idx_dividend_symbol", "dividends", ["symbol", "ex_date"])

    # ── stock_metadata ──────────────────────────────────────────
    op.create_table(
        "stock_metadata",
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("isin", sa.String(20)),
        sa.Column("name", sa.String(200)),
        sa.Column("sector", sa.String(100)),
        sa.Column("industry", sa.String(100)),
        sa.Column("market_cap", sa.BigInteger),
        sa.Column("market_cap_category", sa.String(20)),
        sa.Column("exchange", sa.String(10), server_default="NSE"),
        sa.Column("listing_date", sa.Date),
        sa.Column("is_active", sa.Boolean, server_default="true"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                   server_default=sa.text("now()")),
    )

    # ── symbol_mapping ──────────────────────────────────────────
    op.create_table(
        "symbol_mapping",
        sa.Column("nse_symbol", sa.String(20), primary_key=True),
        sa.Column("yahoo_symbol", sa.String(20)),
        sa.Column("bse_code", sa.String(10)),
        sa.Column("isin", sa.String(20)),
        sa.Column("jugaad_symbol", sa.String(20)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                   server_default=sa.text("now()")),
    )

    # ── index_prices (hypertable) ───────────────────────────────
    op.execute("""
        CREATE TABLE index_prices (
            id BIGSERIAL,
            index_name VARCHAR(40) NOT NULL,
            date DATE NOT NULL,
            open NUMERIC(12,4),
            high NUMERIC(12,4),
            low NUMERIC(12,4),
            close NUMERIC(12,4) NOT NULL,
            volume BIGINT,
            provider VARCHAR(20) DEFAULT 'yahoo',
            fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (id, date)
        )
    """)
    op.execute("SELECT create_hypertable('index_prices', 'date', chunk_time_interval => INTERVAL '1 month')")
    op.execute("CREATE UNIQUE INDEX uix_index_price ON index_prices (index_name, date, provider)")
    op.create_index("idx_index_prices_name", "index_prices", ["index_name", "date"])

    # ── constituent_snapshots ───────────────────────────────────
    op.create_table(
        "constituent_snapshots",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("index_name", sa.String(40), nullable=False),
        sa.Column("effective_date", sa.Date, nullable=False),
        sa.Column("source", sa.String(40), nullable=False, server_default="nse"),
        sa.Column("symbols", JSONB, nullable=False),
        sa.Column("additions", JSONB),
        sa.Column("deletions", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                   server_default=sa.text("now()")),
        sa.UniqueConstraint("index_name", "effective_date", "source",
                            name="uix_constituent_snapshot"),
    )
    op.create_index("idx_constituent_idx", "constituent_snapshots",
                    ["index_name", "effective_date"])

    # ── factor_scores (hypertable) ──────────────────────────────
    op.execute("""
        CREATE TABLE factor_scores (
            id BIGSERIAL,
            symbol VARCHAR(20) NOT NULL,
            date DATE NOT NULL,
            momentum NUMERIC(10,6),
            value NUMERIC(10,6),
            quality NUMERIC(10,6),
            low_volatility NUMERIC(10,6),
            size NUMERIC(10,6),
            growth NUMERIC(10,6),
            dividend_yield NUMERIC(10,6),
            earnings_revision NUMERIC(10,6),
            composite NUMERIC(10,6),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (id, date)
        )
    """)
    op.execute("SELECT create_hypertable('factor_scores', 'date', chunk_time_interval => INTERVAL '3 months')")
    op.execute("CREATE UNIQUE INDEX uix_factor_score ON factor_scores (symbol, date)")
    op.create_index("idx_factor_symbol", "factor_scores", ["symbol", "date"])

    # ── fetch_watermarks ────────────────────────────────────────
    op.create_table(
        "fetch_watermarks",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("data_type", sa.String(30), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("last_fetched_date", sa.Date, nullable=False),
        sa.Column("record_count", sa.Integer, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                   server_default=sa.text("now()")),
        sa.UniqueConstraint("symbol", "data_type", "provider",
                            name="uix_fetch_watermark"),
    )

    # ── data_quality_log ────────────────────────────────────────
    op.create_table(
        "data_quality_log",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("check_type", sa.String(50), nullable=False),
        sa.Column("symbol", sa.String(20)),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("message", sa.Text),
        sa.Column("details", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                   server_default=sa.text("now()")),
    )
    op.create_index("idx_quality_log_symbol", "data_quality_log",
                    ["symbol", "created_at"])


def downgrade() -> None:
    op.drop_table("data_quality_log")
    op.drop_table("fetch_watermarks")
    op.drop_table("factor_scores")
    op.drop_table("constituent_snapshots")
    op.drop_table("index_prices")
    op.drop_table("symbol_mapping")
    op.drop_table("stock_metadata")
    op.drop_table("dividends")
    op.drop_table("corporate_actions")
    op.drop_table("pit_fundamentals")
    op.drop_table("raw_fundamentals")
    op.drop_table("clean_prices")
    op.drop_table("raw_prices")
    op.execute("DROP EXTENSION IF EXISTS timescaledb CASCADE")
