"""Indian equity market data module for multi-factor backtesting.

Usage:
    from marketdata import MarketData

    md = MarketData()
    prices = md.prices("NIFTY200", "2020-01-01", "2024-12-31")
    fund = md.fundamentals("NIFTY200", as_of="2023-06-30")
"""

__version__ = "0.1.0"

from marketdata.research.api import MarketData

__all__ = ["MarketData", "__version__"]
