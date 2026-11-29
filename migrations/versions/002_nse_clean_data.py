"""NSE-sourced clean data layer: raw archives, securities, PIT prices and membership.

Revision ID: 002
Revises: 001
Create Date: 2026-11-29

Raw tables hold NSE files as published. Clean tables are rebuilt from them
deterministically (see marketdata.nse.build), so they can always be
regenerated. Prices are stored as actually traded; adjustment factors are
applied on read, as of a chosen date, so no future corporate action leaks
into the past.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── raw, as published ────────────────────────────────────────
    op.execute("""
        CREATE TABLE nse_bhavcopy (
            date DATE NOT NULL,
            symbol VARCHAR(20) NOT NULL,
            series VARCHAR(4) NOT NULL,
            isin VARCHAR(12),
            open NUMERIC(14,4), high NUMERIC(14,4), low NUMERIC(14,4),
            close NUMERIC(14,4) NOT NULL, last NUMERIC(14,4), prev_close NUMERIC(14,4),
            volume BIGINT, value NUMERIC(20,2), trades BIGINT,
            loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (date, symbol, series)
        )
    """)
    op.execute("SELECT create_hypertable('nse_bhavcopy', 'date', chunk_time_interval => INTERVAL '1 year')")
    op.execute("CREATE INDEX ix_nse_bhavcopy_symbol ON nse_bhavcopy (symbol, date DESC)")

    op.execute("""
        CREATE TABLE nse_corp_actions (
            symbol VARCHAR(20) NOT NULL,
            series VARCHAR(4) NOT NULL,
            ex_date DATE NOT NULL,
            record_date DATE,
            purpose TEXT NOT NULL,
            first_seen DATE NOT NULL,
            last_seen DATE NOT NULL,
            PRIMARY KEY (symbol, ex_date, purpose)
        )
    """)
    op.execute("""
        CREATE TABLE nse_symbol_changes (
            old_symbol VARCHAR(20) NOT NULL,
            new_symbol VARCHAR(20) NOT NULL,
            effective_date DATE NOT NULL,
            company TEXT,
            PRIMARY KEY (old_symbol, new_symbol, effective_date)
        )
    """)
    op.execute("""
        CREATE TABLE nse_index_lists (
            index_name VARCHAR(40) NOT NULL,
            as_of DATE NOT NULL,
            symbol VARCHAR(20) NOT NULL,
            isin VARCHAR(12),
            company TEXT,
            industry TEXT,
            source VARCHAR(40) NOT NULL,
            PRIMARY KEY (index_name, as_of, symbol)
        )
    """)
    op.execute("""
        CREATE TABLE nse_load_log (
            dataset VARCHAR(40) NOT NULL,
            date DATE NOT NULL,
            status VARCHAR(20) NOT NULL,
            rows INTEGER,
            message TEXT,
            loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (dataset, date)
        )
    """)

    # ── clean, rebuilt from raw ──────────────────────────────────
    op.execute("""
        CREATE TABLE securities (
            security_id VARCHAR(40) PRIMARY KEY,
            issuer_code VARCHAR(12),
            name TEXT,
            first_date DATE NOT NULL,
            last_date DATE NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE security_symbols (
            security_id VARCHAR(40) NOT NULL REFERENCES securities ON DELETE CASCADE,
            symbol VARCHAR(20) NOT NULL,
            valid_from DATE NOT NULL,
            valid_to DATE NOT NULL,
            PRIMARY KEY (security_id, symbol, valid_from)
        )
    """)
    op.execute("CREATE INDEX ix_security_symbols_symbol ON security_symbols (symbol, valid_from)")
    op.execute("""
        CREATE TABLE eod_prices (
            security_id VARCHAR(40) NOT NULL,
            date DATE NOT NULL,
            symbol VARCHAR(20) NOT NULL,
            series VARCHAR(4) NOT NULL,
            isin VARCHAR(12),
            open NUMERIC(14,4), high NUMERIC(14,4), low NUMERIC(14,4),
            close NUMERIC(14,4) NOT NULL, prev_close NUMERIC(14,4),
            volume BIGINT, value NUMERIC(20,2), trades BIGINT,
            PRIMARY KEY (security_id, date)
        )
    """)
    op.execute("SELECT create_hypertable('eod_prices', 'date', chunk_time_interval => INTERVAL '1 year')")
    op.execute("CREATE INDEX ix_eod_prices_symbol ON eod_prices (symbol, date DESC)")
    op.execute("""
        CREATE TABLE adjustment_events (
            security_id VARCHAR(40) NOT NULL,
            ex_date DATE NOT NULL,
            kind VARCHAR(20) NOT NULL,
            price_factor DOUBLE PRECISION NOT NULL DEFAULT 1.0,
            cash DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            purpose TEXT,
            method TEXT NOT NULL,
            observed_ratio DOUBLE PRECISION,
            status VARCHAR(20) NOT NULL,
            note TEXT,
            PRIMARY KEY (security_id, ex_date, kind)
        )
    """)
    op.execute("""
        CREATE TABLE index_membership (
            index_name VARCHAR(40) NOT NULL,
            security_id VARCHAR(40) NOT NULL,
            symbol VARCHAR(20) NOT NULL,
            valid_from DATE NOT NULL,
            valid_to DATE,
            source VARCHAR(40) NOT NULL,
            PRIMARY KEY (index_name, security_id, valid_from)
        )
    """)
    op.execute("""
        CREATE TABLE index_coverage (
            index_name VARCHAR(40) NOT NULL,
            covered_from DATE NOT NULL,
            covered_to DATE NOT NULL,
            granularity VARCHAR(20) NOT NULL,
            source VARCHAR(40) NOT NULL,
            PRIMARY KEY (index_name, covered_from)
        )
    """)


def downgrade() -> None:
    for t in (
        "index_coverage", "index_membership", "adjustment_events", "eod_prices",
        "security_symbols", "securities", "nse_load_log", "nse_index_lists",
        "nse_symbol_changes", "nse_corp_actions", "nse_bhavcopy",
    ):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
