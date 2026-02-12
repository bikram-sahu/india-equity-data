"""NSE constituent scraper — fetch index constituents from NSE India."""

from typing import List

import requests

from marketdata.core.logging import get_logger

logger = get_logger("universe.nse_scraper")

_NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.5",
}


class NSEConstituentScraper:
    """Scrape current index constituents from NSE India website."""

    INDEX_MAP = {
        "NIFTY50": "NIFTY 50",
        "NIFTY100": "NIFTY 100",
        "NIFTY200": "NIFTY 200",
        "NIFTY500": "NIFTY 500",
        "NIFTYNEXT50": "NIFTY NEXT 50",
        "NIFTYMIDCAP150": "NIFTY MIDCAP 150",
        "NIFTYSMALLCAP250": "NIFTY SMALLCAP 250",
    }

    def __init__(self):
        self._session = requests.Session()
        self._session.headers.update(_NSE_HEADERS)
        self._cookies_set = False

    def _init_session(self):
        if self._cookies_set:
            return
        try:
            self._session.get("https://www.nseindia.com", timeout=10)
            self._cookies_set = True
        except Exception as e:
            logger.warning("NSE session init failed: %s", e)

    def fetch_constituents(self, index_name: str) -> List[str]:
        """Fetch current constituents for an NSE index."""
        nse_name = self.INDEX_MAP.get(index_name, index_name)
        self._init_session()

        try:
            url = (
                f"https://www.nseindia.com/api/equity-stockIndices"
                f"?index={nse_name.replace(' ', '%20')}"
            )
            resp = self._session.get(url, timeout=30)
            resp.raise_for_status()
            data = resp.json().get("data", [])

            symbols = sorted(
                item["symbol"]
                for item in data
                if item.get("symbol") and item["symbol"] != nse_name
            )
            logger.info("Scraped %d constituents for %s", len(symbols), index_name)
            return symbols
        except Exception as e:
            logger.error("Failed to scrape constituents for %s: %s", index_name, e)
            return []
