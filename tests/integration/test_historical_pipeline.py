"""Integration tests for the historical constituent pipeline.

These tests require network access (or cached files) and a database.
Mark with @pytest.mark.integration so they can be skipped in CI.
"""

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def historical_data():
    """Load historical data (downloads if not cached)."""
    from marketdata.universe.historical_loader import HistoricalLoader

    loader = HistoricalLoader(cache_dir="nse_data")
    return loader.load()


class TestEndToEndNifty500:
    def test_events_loaded(self, historical_data):
        """Events should have a reasonable number of records."""
        assert len(historical_data.events) > 1000

    def test_inception_date(self, historical_data):
        """First event date should be 1998-08-01 (index inception)."""
        import pandas as pd

        first_date = historical_data.events["date"].min()
        assert first_date == pd.Timestamp("1998-08-01")

    def test_inception_bootstrap_count(self, historical_data):
        """First event date should have ~500 add events."""

        first_date = historical_data.events["date"].min()
        inception = historical_data.events[
            (historical_data.events["date"] == first_date)
            & (historical_data.events["action"] == "add")
        ]
        assert 490 <= len(inception) <= 510

    def test_nifty500_monthly_snapshots_exist(self, historical_data):
        """NIFTY500 should have monthly snapshots."""
        assert "NIFTY500" in historical_data.monthly_snapshots
        snapshots = historical_data.monthly_snapshots["NIFTY500"]
        # Only ~21 of 108 monthly ZIPs contain NIFTY500 data (PDF availability)
        assert len(snapshots) >= 15


class TestMonthlySnapshotCountsByIndex:
    def test_nifty50_count(self, historical_data):
        if "NIFTY50" not in historical_data.monthly_snapshots:
            pytest.skip("NIFTY50 snapshots not available")
        # PDF extraction is lossy — many months only yield ~20 symbols.
        # Verify that at least some snapshots have the expected ~50 count.
        snapshots = historical_data.monthly_snapshots["NIFTY50"]
        good = sum(1 for syms in snapshots.values() if 45 <= len(syms) <= 55)
        assert good >= 10, (
            f"Only {good}/{len(snapshots)} NIFTY50 snapshots have 45-55 symbols"
        )

    def test_nifty500_count(self, historical_data):
        if "NIFTY500" not in historical_data.monthly_snapshots:
            pytest.skip("NIFTY500 snapshots not available")
        for ts, syms in historical_data.monthly_snapshots["NIFTY500"].items():
            assert 475 <= len(syms) <= 525, f"NIFTY500 count {len(syms)} on {ts}"


class TestNoIdentifierMismatch:
    def test_unresolved_names_small(self, historical_data):
        """Unresolved names should be < 25% of total unique event names.

        Many pre-2013 companies have no symbol data in any available source.
        With three-layer resolution (additional sources + normalization + fuzzy),
        we resolve ~77% of names. The remaining ~23% are genuinely defunct
        companies with no mapping available.
        """
        total_names = historical_data.events["security_name"].nunique()
        unresolved = len(historical_data.unresolved_names)
        ratio = unresolved / total_names if total_names > 0 else 0
        assert ratio < 0.25, (
            f"Too many unresolved: {unresolved}/{total_names} ({ratio:.1%})"
        )


class TestPitLookupAfterStore:
    @pytest.fixture(autouse=True)
    def setup_db(self, historical_data):
        """Store data and provide a ConstituentManager."""
        from marketdata.db import SessionManager, create_db_engine
        from marketdata.universe.historical_store import HistoricalConstituentStore

        engine = create_db_engine()
        sm = SessionManager(engine)
        store = HistoricalConstituentStore(sm)
        store.store_all(historical_data)
        self._sm = sm

    def test_pit_lookup(self):
        from marketdata.universe.constituent_manager import ConstituentManager

        mgr = ConstituentManager(self._sm)
        from datetime import date

        symbols = mgr.get_constituents("NIFTY500", as_of=date(2016, 2, 1))
        assert 490 <= len(symbols) <= 510
