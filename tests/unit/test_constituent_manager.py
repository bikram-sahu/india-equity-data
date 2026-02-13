"""Tests for the ConstituentManager."""

from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from marketdata.core.constants import NIFTY50_FALLBACK
from marketdata.universe.constituent_manager import ConstituentManager


@pytest.fixture
def mock_session_manager():
    return MagicMock()


@pytest.fixture
def manager(mock_session_manager):
    """Create ConstituentManager with mocked session manager."""
    with patch(
        "marketdata.universe.constituent_manager.IndexRepository"
    ) as mock_repo_cls:
        mock_repo = MagicMock()
        mock_repo_cls.return_value = mock_repo
        mgr = ConstituentManager(mock_session_manager)
        mgr._mock_repo = mock_repo
        return mgr


class TestConstituentManager:
    def test_get_constituents_returns_from_repo(self, manager):
        """Returns symbols from the repository."""
        manager._mock_repo.get_constituents_as_of.return_value = [
            "RELIANCE", "TCS", "INFY"
        ]
        result = manager.get_constituents("NIFTY50", date(2023, 6, 30))
        assert result == ["RELIANCE", "TCS", "INFY"]
        manager._mock_repo.get_constituents_as_of.assert_called_once_with(
            "NIFTY50", date(2023, 6, 30)
        )

    def test_nifty50_fallback(self, manager):
        """Returns NIFTY50_FALLBACK when no snapshot exists."""
        manager._mock_repo.get_constituents_as_of.return_value = []
        result = manager.get_constituents("NIFTY50", date(2023, 6, 30))
        assert result == NIFTY50_FALLBACK

    def test_non_nifty50_empty(self, manager):
        """Non-NIFTY50 index returns empty list if no snapshot."""
        manager._mock_repo.get_constituents_as_of.return_value = []
        result = manager.get_constituents("NIFTY200", date(2023, 6, 30))
        assert result == []

    def test_universe_map_delegation(self, manager):
        """universe_map delegates to repository."""
        expected = {
            date(2023, 1, 2): ["RELIANCE", "TCS"],
            date(2023, 1, 3): ["RELIANCE", "TCS", "INFY"],
        }
        manager._mock_repo.get_universe_map.return_value = expected
        result = manager.universe_map("NIFTY50", date(2023, 1, 1), date(2023, 12, 31))
        assert result == expected

    def test_get_all_snapshots(self, manager):
        """get_all_snapshots delegates to repository."""
        mock_df = pd.DataFrame({"effective_date": [date(2023, 1, 1)]})
        manager._mock_repo.get_all_snapshots.return_value = mock_df
        result = manager.get_all_snapshots("NIFTY50")
        assert len(result) == 1

    def test_get_constituents_default_date(self, manager):
        """Defaults to today when as_of is None."""
        manager._mock_repo.get_constituents_as_of.return_value = ["RELIANCE"]
        result = manager.get_constituents("NIFTY50")
        assert result == ["RELIANCE"]
        call_args = manager._mock_repo.get_constituents_as_of.call_args
        assert call_args[0][1] == date.today()
