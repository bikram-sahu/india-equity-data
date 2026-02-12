"""Unit tests for historical_store — reconstruction logic with mock DB."""

from datetime import date
from unittest.mock import MagicMock

import pandas as pd

from marketdata.universe.historical_loader import HistoricalData
from marketdata.universe.historical_store import HistoricalConstituentStore


def _make_synthetic_data(
    n_inception: int = 500,
    n_changes: int = 20,
    snapshot_symbols: list[str] | None = None,
) -> HistoricalData:
    """Create synthetic HistoricalData for testing reconstruction."""
    # Generate inception events (all adds on day 1)
    symbols = [f"SYM{i:04d}" for i in range(n_inception)]
    events = []
    for sym in symbols:
        events.append(
            {
                "security_name": f"Company {sym}",
                "symbol": sym,
                "action": "add",
                "date": pd.Timestamp("2000-01-03"),  # Monday
            }
        )

    # Add some changes over time
    for i in range(n_changes):
        # Remove one, add a new one
        events.append(
            {
                "security_name": f"Company SYM{i:04d}",
                "symbol": f"SYM{i:04d}",
                "action": "remove",
                "date": pd.Timestamp("2000-02-01") + pd.Timedelta(days=i * 7),
            }
        )
        events.append(
            {
                "security_name": f"Company NEW{i:04d}",
                "symbol": f"NEW{i:04d}",
                "action": "add",
                "date": pd.Timestamp("2000-02-01") + pd.Timedelta(days=i * 7),
            }
        )

    events_df = pd.DataFrame(events)

    # Monthly snapshot (ground truth anchor)
    if snapshot_symbols is None:
        snapshot_symbols = symbols[:490] + [f"NEW{i:04d}" for i in range(10)]
    monthly_snapshots = {
        "NIFTY500": {
            pd.Timestamp("2000-03-01"): snapshot_symbols,
        }
    }

    name_to_symbol = {f"Company {s}": s for s in symbols}

    return HistoricalData(
        events=events_df,
        monthly_snapshots=monthly_snapshots,
        name_to_symbol=name_to_symbol,
    )


class TestForwardReconstruction:
    def test_count_stays_reasonable(self):
        """With synthetic events, verify daily count stays within [490, 510]."""
        data = _make_synthetic_data()
        mock_sm = MagicMock()
        store = HistoricalConstituentStore(mock_sm)

        # Track all stored snapshots
        stored_snapshots = []

        def capture_snapshot(**kwargs):
            stored_snapshots.append(kwargs)
            return 1

        store._repo = MagicMock()
        store._repo.save_constituent_snapshot = MagicMock(side_effect=capture_snapshot)

        store.store_daily_nifty500(data)

        # Check all stored snapshots have reasonable member counts
        for snap in stored_snapshots:
            count = len(snap["symbols"])
            assert 490 <= count <= 510, (
                f"Count {count} out of range on {snap['effective_date']}"
            )

    def test_snapshot_anchor_resets(self):
        """After a snapshot anchor, the set matches the snapshot exactly."""
        anchor_symbols = [f"ANCHOR{i:03d}" for i in range(500)]
        data = _make_synthetic_data(snapshot_symbols=anchor_symbols)
        mock_sm = MagicMock()
        store = HistoricalConstituentStore(mock_sm)

        stored = []
        store._repo = MagicMock()
        store._repo.save_constituent_snapshot = MagicMock(
            side_effect=lambda **kw: stored.append(kw) or 1
        )

        store.store_daily_nifty500(data)

        # Find the snapshot stored on/after the anchor date
        anchor_date = date(2000, 3, 1)
        post_anchor = [
            s for s in stored if s["effective_date"] >= anchor_date
        ]
        assert len(post_anchor) > 0

        # The first post-anchor snapshot should contain anchor symbols
        first_post = post_anchor[0]
        assert set(first_post["symbols"]) == set(anchor_symbols)


class TestStoreOnlyOnChange:
    def test_no_duplicate_snapshots(self):
        """Verify snapshots stored only when set changes, not every day."""
        data = _make_synthetic_data(n_changes=0)  # No changes after inception
        mock_sm = MagicMock()
        store = HistoricalConstituentStore(mock_sm)

        stored = []
        store._repo = MagicMock()
        store._repo.save_constituent_snapshot = MagicMock(
            side_effect=lambda **kw: stored.append(kw) or 1
        )

        count = store.store_daily_nifty500(data)

        # With no changes between inception and snapshot anchor,
        # we should have far fewer snapshots than trading days
        trading_days = len(pd.bdate_range("2000-01-03", "2000-03-01"))
        assert count < trading_days


class TestAdditionsDeletionsComputed:
    def test_additions_and_deletions(self):
        """Verify additions/deletions are correctly computed."""
        data = _make_synthetic_data(n_changes=5)
        mock_sm = MagicMock()
        store = HistoricalConstituentStore(mock_sm)

        stored = []
        store._repo = MagicMock()
        store._repo.save_constituent_snapshot = MagicMock(
            side_effect=lambda **kw: stored.append(kw) or 1
        )

        store.store_daily_nifty500(data)

        # First snapshot has no additions/deletions (bootstrap)
        assert stored[0]["additions"] is None
        assert stored[0]["deletions"] is None

        # Subsequent snapshots should have additions/deletions
        for snap in stored[1:]:
            # At least one of additions or deletions should be non-empty
            has_changes = (
                (snap["additions"] and len(snap["additions"]) > 0)
                or (snap["deletions"] and len(snap["deletions"]) > 0)
            )
            assert has_changes, f"No changes on {snap['effective_date']}"


class TestStoreMonthlySnapshots:
    def test_stores_all_indices(self):
        """Verify monthly snapshots are stored for all indices."""
        data = HistoricalData(
            events=pd.DataFrame(columns=["security_name", "symbol", "action", "date"]),
            monthly_snapshots={
                "NIFTY50": {
                    pd.Timestamp("2020-01-01"): [f"SYM{i}" for i in range(50)],
                    pd.Timestamp("2020-02-01"): [f"SYM{i}" for i in range(50)],
                },
                "NIFTY500": {
                    pd.Timestamp("2020-01-01"): [f"SYM{i}" for i in range(500)],
                },
            },
            name_to_symbol={},
        )
        mock_sm = MagicMock()
        store = HistoricalConstituentStore(mock_sm)
        store._repo = MagicMock()
        store._repo.save_constituent_snapshot = MagicMock(return_value=1)

        count = store.store_monthly_snapshots(data)

        assert count == 3  # 2 for NIFTY50 + 1 for NIFTY500
        assert store._repo.save_constituent_snapshot.call_count == 3

        # Check source tag
        for c in store._repo.save_constituent_snapshot.call_args_list:
            assert c.kwargs["source"] == "nse_monthly_pdf"
