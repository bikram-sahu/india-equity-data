"""Base repository with common CRUD patterns."""

from datetime import date
from typing import Any, List, Optional, Type

import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from marketdata.core.logging import get_logger
from marketdata.db.models.base import Base
from marketdata.db.session import SessionManager

logger = get_logger("db.repositories.base")


class BaseRepository:
    """Base repository providing common database operations."""

    def __init__(self, session_manager: SessionManager) -> None:
        self._sm = session_manager

    def bulk_insert(
        self,
        df: pd.DataFrame,
        table_name: str,
        if_exists: str = "append",
        chunksize: int = 5000,
    ) -> int:
        """Bulk insert a DataFrame into a table.

        Args:
            df: Data to insert.
            table_name: Target table name.
            if_exists: Behavior if table exists ('append', 'replace').
            chunksize: Rows per batch.

        Returns:
            Number of rows inserted.
        """
        if df.empty:
            return 0

        rows = len(df)
        df.to_sql(
            table_name,
            self._sm.engine,
            if_exists=if_exists,
            index=False,
            method="multi",
            chunksize=chunksize,
        )
        logger.debug("Inserted %d rows into %s", rows, table_name)
        return rows

    def upsert_dataframe(
        self,
        df: pd.DataFrame,
        table_name: str,
        conflict_columns: List[str],
        update_columns: Optional[List[str]] = None,
    ) -> int:
        """Upsert a DataFrame using INSERT ... ON CONFLICT DO UPDATE.

        Args:
            df: Data to upsert.
            table_name: Target table name.
            conflict_columns: Columns that form the unique constraint.
            update_columns: Columns to update on conflict. If None, updates all non-conflict columns.

        Returns:
            Number of rows processed.
        """
        if df.empty:
            return 0

        all_columns = list(df.columns)
        if update_columns is None:
            update_columns = [c for c in all_columns if c not in conflict_columns]

        if not update_columns:
            # Nothing to update on conflict, just do INSERT ... ON CONFLICT DO NOTHING
            return self._insert_ignore(df, table_name, conflict_columns)

        placeholders = ", ".join([f":{c}" for c in all_columns])
        col_list = ", ".join(all_columns)
        conflict_list = ", ".join(conflict_columns)
        update_set = ", ".join([f"{c} = EXCLUDED.{c}" for c in update_columns])

        sql = text(
            f"INSERT INTO {table_name} ({col_list}) VALUES ({placeholders}) "
            f"ON CONFLICT ({conflict_list}) DO UPDATE SET {update_set}"
        )

        rows = len(df)
        records = df.to_dict("records")

        with self._sm.session_scope() as session:
            for i in range(0, len(records), 1000):
                batch = records[i : i + 1000]
                session.execute(sql, batch)

        logger.debug("Upserted %d rows into %s", rows, table_name)
        return rows

    def _insert_ignore(
        self, df: pd.DataFrame, table_name: str, conflict_columns: List[str]
    ) -> int:
        """Insert rows, ignoring conflicts."""
        all_columns = list(df.columns)
        placeholders = ", ".join([f":{c}" for c in all_columns])
        col_list = ", ".join(all_columns)
        conflict_list = ", ".join(conflict_columns)

        sql = text(
            f"INSERT INTO {table_name} ({col_list}) VALUES ({placeholders}) "
            f"ON CONFLICT ({conflict_list}) DO NOTHING"
        )

        rows = len(df)
        records = df.to_dict("records")

        with self._sm.session_scope() as session:
            for i in range(0, len(records), 1000):
                batch = records[i : i + 1000]
                session.execute(sql, batch)

        logger.debug("Inserted (ignore conflicts) %d rows into %s", rows, table_name)
        return rows

    def query_to_dataframe(
        self,
        sql: str,
        params: Optional[dict] = None,
    ) -> pd.DataFrame:
        """Execute a SQL query and return results as a DataFrame."""
        with self._sm.engine.connect() as conn:
            return pd.read_sql(text(sql), conn, params=params or {})

    def query_by_symbols_and_dates(
        self,
        table_name: str,
        symbols: List[str],
        start_date: date,
        end_date: date,
        date_column: str = "date",
    ) -> pd.DataFrame:
        """Common query pattern: filter by symbols and date range."""
        sql = (
            f"SELECT * FROM {table_name} "
            f"WHERE symbol = ANY(:symbols) "
            f"AND {date_column} >= :start_date "
            f"AND {date_column} <= :end_date "
            f"ORDER BY symbol, {date_column}"
        )
        return self.query_to_dataframe(
            sql,
            {"symbols": symbols, "start_date": start_date, "end_date": end_date},
        )
