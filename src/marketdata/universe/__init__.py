"""Universe management — index constituents and PIT lookups."""

from marketdata.universe.constituent_manager import ConstituentManager
from marketdata.universe.nse_scraper import NSEConstituentScraper


def __getattr__(name):
    """Lazy imports for modules with optional dependencies."""
    if name == "HistoricalLoader":
        from marketdata.universe.historical_loader import HistoricalLoader
        return HistoricalLoader
    if name == "HistoricalData":
        from marketdata.universe.historical_loader import HistoricalData
        return HistoricalData
    if name == "HistoricalConstituentStore":
        from marketdata.universe.historical_store import HistoricalConstituentStore
        return HistoricalConstituentStore
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ConstituentManager",
    "NSEConstituentScraper",
    "HistoricalData",
    "HistoricalLoader",
    "HistoricalConstituentStore",
]
