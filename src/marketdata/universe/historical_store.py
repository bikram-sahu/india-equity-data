"""Store historical constituent data in the database.

Takes HistoricalData from the loader and writes to the ConstituentSnapshot table.
Handles both monthly PDF snapshots and daily NIFTY500 reconstruction from events.
"""


import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.repositories.index_repo import IndexRepository
from marketdata.db.session import SessionManager
from marketdata.universe.historical_loader import HistoricalData

logger = get_logger("universe.historical_store")


class HistoricalConstituentStore:
    """Store historical constituent data in the database."""

    def __init__(self, session_manager: SessionManager):
        self._repo = IndexRepository(session_manager)

    def store_all(self, data: HistoricalData) -> dict:
        """Store monthly snapshots + reconstructed daily NIFTY500.

        Returns summary dict with counts.
        """
        monthly_count = self.store_monthly_snapshots(data)
        daily_count = self.store_daily_nifty500(data)

        summary = {
            "monthly_snapshots_stored": monthly_count,
            "daily_nifty500_snapshots_stored": daily_count,
            "indices": list(data.monthly_snapshots.keys()),
            "unresolved_names": len(data.unresolved_names),
        }
        logger.info("Store complete: %s", summary)
        return summary

    def store_monthly_snapshots(self, data: HistoricalData) -> int:
        """Store monthly PDF snapshots for all indices."""
        count = 0
        for index_name, date_map in data.monthly_snapshots.items():
            sorted_dates = sorted(date_map.keys())
            prev_symbols: set[str] = set()

            for ts in sorted_dates:
                symbols = date_map[ts]
                curr_set = set(symbols)
                additions = sorted(curr_set - prev_symbols) if prev_symbols else None
                deletions = sorted(prev_symbols - curr_set) if prev_symbols else None

                self._repo.save_constituent_snapshot(
                    index_name=index_name,
                    effective_date=ts.date() if hasattr(ts, "date") else ts,
                    symbols=sorted(symbols),
                    source="nse_monthly_pdf",
                    additions=additions,
                    deletions=deletions,
                )
                prev_symbols = curr_set
                count += 1

            logger.info(
                "Stored %d monthly snapshots for %s", len(sorted_dates), index_name
            )
        return count

    def store_daily_nifty500(self, data: HistoricalData) -> int:
        """Reconstruct and store daily NIFTY500 membership from events.

        Forward-only reconstruction algorithm:
        1. Bootstrap from ~500 "add" events on inception date (1998-08-01).
        2. Walk forward through business days.
        3. On snapshot dates, reset to monthly snapshot (ground truth).
        4. Apply add/remove events for each date.
        5. Store snapshot only when the constituent set changes.
        """
        events_df = data.events
        nifty500_snapshots = data.monthly_snapshots.get("NIFTY500", {})

        # We need resolved symbols for events — use name→symbol map
        # Filter to events that have resolved symbols
        resolved = events_df.dropna(subset=["symbol"]).copy()
        if resolved.empty:
            logger.warning("No resolved events for NIFTY500 reconstruction")
            return 0

        # Date range
        start = resolved["date"].min()
        end = resolved["date"].max()
        if nifty500_snapshots:
            end = max(end, max(nifty500_snapshots.keys()))

        logger.info(
            "Reconstructing NIFTY500 daily membership: %s to %s",
            start.date(),
            end.date(),
        )

        # Bootstrap: inception events
        inception_date = resolved["date"].min()
        inception = resolved[
            (resolved["date"] == inception_date) & (resolved["action"] == "add")
        ]
        current: set[str] = set(inception["symbol"])
        logger.info("Inception (%s): %d stocks", inception_date.date(), len(current))

        # Index events by date
        events_by_date: dict[pd.Timestamp, list[tuple[str, str]]] = {}
        for _, row in resolved.iterrows():
            events_by_date.setdefault(row["date"], []).append(
                (row["symbol"], row["action"])
            )

        # Convert snapshot names to symbols if needed
        snapshot_symbols: dict[pd.Timestamp, set[str]] = {}
        for ts, syms in nifty500_snapshots.items():
            snapshot_symbols[ts] = set(syms)

        # Forward pass
        trading_days = pd.bdate_range(start, end)
        prev_set: set[str] = set()
        count = 0

        for day in trading_days:
            # Anchor: reset to snapshot if one exists
            if day in snapshot_symbols:
                current = snapshot_symbols[day].copy()

            # Apply events
            for symbol, action in events_by_date.get(day, []):
                if action == "add":
                    current.add(symbol)
                else:
                    current.discard(symbol)

            # Only store when set changes
            if current != prev_set:
                additions = sorted(current - prev_set) if prev_set else None
                deletions = sorted(prev_set - current) if prev_set else None

                self._repo.save_constituent_snapshot(
                    index_name="NIFTY500",
                    effective_date=day.date(),
                    symbols=sorted(current),
                    source="nse_events_reconstructed",
                    additions=additions,
                    deletions=deletions,
                )
                count += 1
                prev_set = current.copy()

        logger.info("Stored %d daily change snapshots for NIFTY500", count)
        return count
