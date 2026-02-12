"""Constituent manager — PIT index constituent lookups.

Stores constituent snapshots in PostgreSQL and provides point-in-time
lookups so backtests use the correct universe at each date.
"""

from datetime import date
from typing import Dict, List, Optional

import pandas as pd

from marketdata.core.constants import NIFTY50_FALLBACK
from marketdata.core.logging import get_logger
from marketdata.db.repositories.index_repo import IndexRepository
from marketdata.db.session import SessionManager

logger = get_logger("universe.constituent_manager")


class ConstituentManager:
    """Manage index constituent snapshots with point-in-time lookups."""

    def __init__(self, session_manager: SessionManager):
        self._repo = IndexRepository(session_manager)

    def fetch_and_store(
        self,
        index_name: str,
        provider_name: str = "nse",
    ) -> List[str]:
        """Fetch current constituents from provider and store a snapshot."""
        from marketdata.providers import provider_factory

        provider = provider_factory(provider_name)
        symbols = provider.fetch_index_constituents(index_name)

        if not symbols:
            logger.warning(
                "No constituents returned for %s, using fallback", index_name
            )
            if index_name == "NIFTY50":
                symbols = NIFTY50_FALLBACK
            else:
                return []

        # Compare with latest snapshot to compute additions/deletions
        prev = self.get_constituents(index_name)
        prev_set = set(prev)
        curr_set = set(symbols)
        additions = sorted(curr_set - prev_set) if prev else None
        deletions = sorted(prev_set - curr_set) if prev else None

        self._repo.save_constituent_snapshot(
            index_name=index_name,
            effective_date=date.today(),
            symbols=symbols,
            source=provider_name,
            additions=additions,
            deletions=deletions,
        )
        logger.info(
            "Stored %d constituents for %s (added=%s, removed=%s)",
            len(symbols),
            index_name,
            len(additions) if additions else 0,
            len(deletions) if deletions else 0,
        )
        return symbols

    def get_constituents(
        self,
        index_name: str,
        as_of: Optional[date] = None,
    ) -> List[str]:
        """Get PIT constituent list for an index."""
        as_of = as_of or date.today()
        symbols = self._repo.get_constituents_as_of(index_name, as_of)
        if not symbols and index_name == "NIFTY50":
            logger.info("No snapshot found for NIFTY50, using fallback")
            return NIFTY50_FALLBACK
        return symbols

    def universe_map(
        self,
        index_name: str,
        start_date: date,
        end_date: date,
    ) -> Dict[date, List[str]]:
        """Build a date→constituents mapping for backtesting."""
        return self._repo.get_universe_map(index_name, start_date, end_date)

    def get_all_snapshots(self, index_name: str) -> pd.DataFrame:
        """Get all historical snapshots for an index."""
        return self._repo.get_all_snapshots(index_name)
