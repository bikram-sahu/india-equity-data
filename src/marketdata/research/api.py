"""MarketData — primary user-facing research API.

Usage:
    from marketdata import MarketData

    md = MarketData()
    md.update("NIFTY200", start="2020-01-01")

    prices = md.prices("NIFTY200", "2020-01-01", "2024-12-31")
    returns = md.returns(["RELIANCE", "TCS"], "2023-01-01", freq="monthly")
    fund = md.fundamentals("NIFTY200", as_of="2023-06-30")
    symbols = md.universe("NIFTY200", as_of="2023-06-30")
    md.quality_report()
"""

from datetime import date
from typing import Dict, List, Optional, Union

import numpy as np
import pandas as pd

from marketdata.core.config import MarketDataConfig
from marketdata.core.logging import get_logger
from marketdata.db.engine import create_db_engine
from marketdata.db.session import SessionManager
from marketdata.db.repositories.price_repo import PriceRepository
from marketdata.db.repositories.fundamental_repo import FundamentalRepository
from marketdata.db.repositories.metadata_repo import MetadataRepository
from marketdata.db.repositories.index_repo import IndexRepository
from marketdata.db.repositories.corporate_action_repo import CorporateActionRepository
from marketdata.db.repositories.derived_repo import DerivedDataRepository
from marketdata.universe.constituent_manager import ConstituentManager
from marketdata.quality.checker import DataQualityChecker
from marketdata.quality.reporter import QualityReportGenerator

logger = get_logger("research.api")


class MarketData:
    """Primary user-facing API for market data research."""

    def __init__(self, config: Optional[MarketDataConfig] = None):
        self.config = config or MarketDataConfig()
        engine = create_db_engine(self.config.database)
        self._sm = SessionManager(engine)
        self._price_repo = PriceRepository(self._sm)
        self._fund_repo = FundamentalRepository(self._sm)
        self._meta_repo = MetadataRepository(self._sm)
        self._index_repo = IndexRepository(self._sm)
        self._corp_repo = CorporateActionRepository(self._sm)
        self._derived_repo = DerivedDataRepository(self._sm)
        self._constituent_mgr = ConstituentManager(self._sm)
        self._quality_checker = DataQualityChecker(self._sm)
        self._quality_reporter = QualityReportGenerator(self._sm)

    # ── data fetching ───────────────────────────────────────────

    def update(
        self,
        universe: Union[str, List[str]],
        start: str = "2020-01-01",
        end: Optional[str] = None,
        provider: str = "yahoo",
        skip_fundamentals: bool = False,
    ):
        """Fetch, clean, and store data for a universe.

        Args:
            universe: Index name (e.g. 'NIFTY200') or list of symbols.
            start: Start date.
            end: End date (defaults to today).
            provider: Provider name ('yahoo', 'nse', 'jugaad', 'composite').
            skip_fundamentals: Skip fundamental data fetching.
        """
        from marketdata.providers import provider_factory
        from marketdata.pipeline.orchestrator import DataPipelineOrchestrator

        symbols = self._resolve_universe(universe)
        prov = provider_factory(provider)
        pipeline = DataPipelineOrchestrator(prov, self.config)
        pipeline.run(symbols, start, end, skip_fundamentals=skip_fundamentals)

    # ── price data ──────────────────────────────────────────────

    def prices(
        self,
        universe: Union[str, List[str]],
        start: str,
        end: Optional[str] = None,
        wide: bool = True,
    ) -> pd.DataFrame:
        """Get clean price data.

        Args:
            universe: Index name or list of symbols.
            start: Start date.
            end: End date.
            wide: If True, return wide format (date×symbol). Else long format.

        Returns:
            DataFrame of clean prices.
        """
        symbols = self._resolve_universe(universe)
        s = self._parse_date(start)
        e = self._parse_date(end) if end else date.today()

        if wide:
            return self._price_repo.get_clean_prices_wide(symbols, s, e)
        return self._price_repo.get_clean_prices(symbols, s, e)

    def returns(
        self,
        universe: Union[str, List[str]],
        start: str,
        end: Optional[str] = None,
        freq: str = "daily",
    ) -> pd.DataFrame:
        """Get return data.

        Args:
            universe: Index name or list of symbols.
            start: Start date.
            end: End date.
            freq: 'daily' or 'monthly'.

        Returns:
            Wide DataFrame of returns (date×symbol).
        """
        prices_wide = self.prices(universe, start, end, wide=True)
        if prices_wide.empty:
            return pd.DataFrame()

        if freq == "monthly":
            prices_wide = prices_wide.resample("ME").last()

        return prices_wide.pct_change().dropna(how="all")

    # ── fundamental data ────────────────────────────────────────

    def fundamentals(
        self,
        universe: Union[str, List[str]],
        as_of: Optional[str] = None,
    ) -> pd.DataFrame:
        """Get point-in-time fundamental data.

        Args:
            universe: Index name or list of symbols.
            as_of: PIT date (defaults to today).

        Returns:
            DataFrame with latest PIT fundamentals per symbol.
        """
        symbols = self._resolve_universe(universe)
        as_of_date = self._parse_date(as_of) if as_of else date.today()
        return self._fund_repo.get_pit_fundamentals(symbols, as_of_date)

    # ── universe data ───────────────────────────────────────────

    def universe(
        self,
        index_name: str,
        as_of: Optional[str] = None,
    ) -> List[str]:
        """Get PIT index constituents.

        Args:
            index_name: e.g. 'NIFTY50', 'NIFTY200'.
            as_of: PIT date (defaults to today).

        Returns:
            List of symbol strings.
        """
        as_of_date = self._parse_date(as_of) if as_of else date.today()
        return self._constituent_mgr.get_constituents(index_name, as_of_date)

    def universe_map(
        self,
        index_name: str,
        start: str,
        end: str,
    ) -> Dict[date, List[str]]:
        """Get date→constituents mapping for backtesting.

        Returns:
            Dict mapping each date to the list of symbols in the index.
        """
        return self._constituent_mgr.universe_map(
            index_name, self._parse_date(start), self._parse_date(end)
        )

    # ── corporate actions ───────────────────────────────────────

    def corporate_actions(
        self,
        symbol: str,
        start: str,
        end: Optional[str] = None,
    ) -> pd.DataFrame:
        """Get corporate actions for a symbol."""
        s = self._parse_date(start)
        e = self._parse_date(end) if end else date.today()
        return self._corp_repo.get_corporate_actions([symbol], s, e)

    def dividends(
        self,
        symbol: str,
        start: str,
        end: Optional[str] = None,
    ) -> pd.DataFrame:
        """Get dividends for a symbol."""
        s = self._parse_date(start)
        e = self._parse_date(end) if end else date.today()
        return self._corp_repo.get_dividends([symbol], s, e)

    # ── factor data ─────────────────────────────────────────────

    def factors(
        self,
        universe: Union[str, List[str]],
        as_of: Optional[str] = None,
    ) -> pd.DataFrame:
        """Get latest factor scores."""
        symbols = self._resolve_universe(universe)
        as_of_date = self._parse_date(as_of) if as_of else date.today()
        return self._derived_repo.get_factor_scores(symbols, as_of_date)

    # ── metadata ────────────────────────────────────────────────

    def metadata(
        self,
        symbols: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """Get stock metadata."""
        if symbols:
            return self._meta_repo.get_metadata(symbols)
        return self._meta_repo.get_metadata([])

    # ── quality ─────────────────────────────────────────────────

    def quality_report(
        self,
        universe: Union[str, List[str], None] = None,
        start: str = "2020-01-01",
    ) -> Dict:
        """Generate a data quality report."""
        if universe is None:
            symbols = self._price_repo.get_available_symbols(layer="clean")
        else:
            symbols = self._resolve_universe(universe)

        return self._quality_reporter.generate_report(
            symbols, self._parse_date(start)
        )

    def status(
        self,
        universe: Union[str, List[str], None] = None,
    ) -> Dict:
        """Get quick status summary."""
        if universe is None:
            symbols = self._price_repo.get_available_symbols(layer="clean")
        else:
            symbols = self._resolve_universe(universe)

        if not symbols:
            return {"total_symbols": 0, "message": "No data available"}

        date_range = self._price_repo.get_date_range(symbols[0], layer="clean") if symbols else None
        staleness = self._quality_checker.check_staleness(symbols)

        return {
            "total_symbols": len(symbols),
            "date_range": date_range,
            "staleness_summary": {
                "ok": len(staleness[staleness["status"] == "ok"]) if not staleness.empty else 0,
                "warn": len(staleness[staleness["status"] == "warn"]) if not staleness.empty else 0,
                "error": len(staleness[staleness["status"] == "error"]) if not staleness.empty else 0,
            },
        }

    # ── helpers ─────────────────────────────────────────────────

    def _resolve_universe(self, universe: Union[str, List[str]]) -> List[str]:
        """Resolve a universe spec to a list of symbols."""
        if isinstance(universe, list):
            return universe
        # Try as index name
        return self._constituent_mgr.get_constituents(universe)

    @staticmethod
    def _parse_date(d: Optional[str]) -> date:
        if d is None:
            return date.today()
        return pd.Timestamp(d).date()
