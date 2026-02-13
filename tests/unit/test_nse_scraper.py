"""Tests for the NSE constituent scraper."""

from unittest.mock import MagicMock, patch

from marketdata.universe.nse_scraper import NSEConstituentScraper


class TestNSEConstituentScraper:
    def test_index_map(self):
        """INDEX_MAP has expected indices."""
        scraper = NSEConstituentScraper()
        assert "NIFTY50" in scraper.INDEX_MAP
        assert "NIFTY500" in scraper.INDEX_MAP
        assert scraper.INDEX_MAP["NIFTY50"] == "NIFTY 50"

    def test_fetch_success(self):
        """Successful fetch returns sorted symbol list."""
        scraper = NSEConstituentScraper()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": [
                {"symbol": "RELIANCE"},
                {"symbol": "TCS"},
                {"symbol": "INFY"},
                {"symbol": "NIFTY 50"},  # Index name should be excluded
            ]
        }
        mock_resp.raise_for_status = MagicMock()

        with patch.object(scraper._session, "get", return_value=mock_resp):
            scraper._cookies_set = True  # Skip session init
            result = scraper.fetch_constituents("NIFTY50")
            assert result == ["INFY", "RELIANCE", "TCS"]

    def test_fetch_failure_returns_empty(self):
        """Network failure returns empty list."""
        scraper = NSEConstituentScraper()
        scraper._cookies_set = True

        with patch.object(
            scraper._session, "get", side_effect=ConnectionError("timeout")
        ):
            result = scraper.fetch_constituents("NIFTY50")
            assert result == []

    def test_init_session_called_once(self):
        """Session init only happens once (cookies)."""
        scraper = NSEConstituentScraper()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"data": []}
        mock_resp.raise_for_status = MagicMock()

        with patch.object(scraper._session, "get", return_value=mock_resp) as mock_get:
            scraper.fetch_constituents("NIFTY50")
            # First call is session init, second is the actual fetch
            assert mock_get.call_count == 2

            # Second call should not reinitialize
            scraper.fetch_constituents("NIFTY50")
            assert mock_get.call_count == 3  # Only the fetch call
