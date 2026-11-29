"""Pipeline orchestrator — fetch → clean → adjust → store → derive."""


import pandas as pd

from marketdata.core.config import MarketDataConfig
from marketdata.core.logging import get_logger
from marketdata.db.engine import create_db_engine
from marketdata.db.repositories.corporate_action_repo import CorporateActionRepository
from marketdata.db.repositories.derived_repo import DerivedDataRepository
from marketdata.db.repositories.fundamental_repo import FundamentalRepository
from marketdata.db.repositories.price_repo import PriceRepository
from marketdata.db.session import SessionManager
from marketdata.pipeline.adjuster import PriceAdjuster
from marketdata.pipeline.cleaner import DataCleaner
from marketdata.pipeline.deriver import DerivedDataBuilder
from marketdata.pipeline.incremental import IncrementalUpdateManager
from marketdata.providers.base import AbstractDataProvider

logger = get_logger("pipeline.orchestrator")


class DataPipelineOrchestrator:
    """Full pipeline: fetch raw data → clean → adjust → store → compute derived."""

    def __init__(
        self,
        provider: AbstractDataProvider,
        config: MarketDataConfig | None = None,
    ):
        self.config = config or MarketDataConfig()
        self.provider = provider
        engine = create_db_engine(self.config.database)
        self._sm = SessionManager(engine)
        self._price_repo = PriceRepository(self._sm)
        self._fund_repo = FundamentalRepository(self._sm)
        self._corp_repo = CorporateActionRepository(self._sm)
        self._derived_repo = DerivedDataRepository(self._sm)
        self._cleaner = DataCleaner(self.config.pipeline)
        self._adjuster = PriceAdjuster()
        self._deriver = DerivedDataBuilder()
        self._incremental = IncrementalUpdateManager(self._sm)

    # ── full pipeline ───────────────────────────────────────────

    def run(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
        skip_fundamentals: bool = False,
        skip_derived: bool = False,
    ):
        """Execute the full pipeline for a list of symbols."""
        logger.info("Pipeline start: %d symbols from %s", len(symbols), start_date)

        # 1. Fetch and store raw prices
        raw_prices = self._fetch_prices(symbols, start_date, end_date)

        # 2. Fetch and store corporate actions + dividends
        corp_actions = self._fetch_corporate_actions(symbols, start_date, end_date)

        # 3. Clean raw prices → store clean prices
        if not raw_prices.empty:
            self._clean_and_store(raw_prices, corp_actions)

        # 4. Fetch and store fundamentals (optional)
        if not skip_fundamentals:
            self._fetch_fundamentals(symbols)

        # 5. Compute derived data (optional)
        if not skip_derived:
            self._compute_derived(symbols, start_date, end_date)

        logger.info("Pipeline complete")

    # ── step implementations ────────────────────────────────────

    def _fetch_prices(
        self, symbols: list[str], start_date: str, end_date: str | None
    ) -> pd.DataFrame:
        logger.info("Fetching prices for %d symbols", len(symbols))
        try:
            df = self.provider.fetch_prices(symbols, start_date, end_date)
            if not df.empty:
                self._price_repo.save_raw_prices(df, provider=self.provider.name)
                self._incremental.bulk_update_watermarks(df, "prices", self.provider.name)
                logger.info("Stored %d raw price records", len(df))
            return df
        except Exception as e:
            logger.error("Price fetch failed: %s", e)
            return pd.DataFrame()

    def _fetch_corporate_actions(
        self, symbols: list[str], start_date: str, end_date: str | None
    ) -> pd.DataFrame:
        logger.info("Fetching corporate actions")
        try:
            actions = self.provider.fetch_corporate_actions(symbols, start_date, end_date)
            if not actions.empty:
                self._corp_repo.save_corporate_actions(actions)
                logger.info("Stored %d corporate actions", len(actions))

            dividends = self.provider.fetch_dividends(symbols, start_date, end_date)
            if not dividends.empty:
                self._corp_repo.save_dividends(dividends)
                logger.info("Stored %d dividends", len(dividends))
            return actions
        except Exception as e:
            logger.error("Corporate actions fetch failed: %s", e)
            return pd.DataFrame()

    def _clean_and_store(self, raw_prices: pd.DataFrame, corp_actions: pd.DataFrame):
        logger.info("Cleaning %d raw price records", len(raw_prices))
        clean = self._cleaner.clean_price_data(raw_prices)

        clean = self._adjust(clean, corp_actions)

        self._price_repo.save_clean_prices(clean)
        logger.info("Stored %d clean price records", len(clean))

    def _adjust(self, clean: pd.DataFrame, corp_actions: pd.DataFrame) -> pd.DataFrame:
        """Back-adjust for splits/bonuses only rows whose source sent raw prices.

        Sources such as Yahoo (auto_adjust=True) already return adjusted
        prices; adjusting them again divides pre-split history by the split
        ratio a second time.
        """
        clean = clean.copy()
        clean["adj_close"] = clean["close"].astype(float)
        if corp_actions.empty or clean.empty:
            return clean

        sources = getattr(self.provider, "providers", [self.provider])
        adjusted = {p.name for p in sources if getattr(p, "prices_adjusted", False)}
        if "provider" in clean.columns:
            needs = ~clean["provider"].isin(adjusted)
        else:
            needs = pd.Series(self.provider.name not in adjusted, index=clean.index)

        if needs.any():
            raw = self._adjuster.adjust_prices(clean[needs], corp_actions)
            clean.loc[needs, "adj_close"] = raw["adj_close"].to_numpy()
        logger.info(
            "Split/bonus adjustment: %d rows adjusted, %d already adjusted at source",
            int(needs.sum()),
            int((~needs).sum()),
        )
        return clean

    def _fetch_fundamentals(self, symbols: list[str]):
        logger.info("Fetching fundamentals for %d symbols", len(symbols))
        try:
            df = self.provider.fetch_fundamentals(symbols)
            if df.empty:
                logger.info("No fundamentals returned")
                return

            self._fund_repo.save_raw_fundamentals(df)
            logger.info("Stored %d raw fundamental records", len(df))

            pit = self._build_pit_fundamentals(df)
            if not pit.empty:
                self._fund_repo.save_pit_fundamentals(pit)
                logger.info("Stored %d PIT fundamental records", len(pit))
        except Exception as e:
            logger.error("Fundamentals fetch failed: %s", e)

    def _build_pit_fundamentals(self, raw_df: pd.DataFrame) -> pd.DataFrame:
        """Add reporting lag to create point-in-time fundamentals."""
        if raw_df.empty or "period_end_date" not in raw_df.columns:
            return pd.DataFrame()

        df = raw_df.copy()
        df["period_end_date"] = pd.to_datetime(df["period_end_date"])

        lag_q = self.config.pipeline.fundamental_lag_quarterly
        lag_a = self.config.pipeline.fundamental_lag_annual

        def compute_available_date(row):
            period = row.get("period_type", "Q1")
            lag = lag_a if period == "annual" else lag_q
            return row["period_end_date"] + pd.Timedelta(days=lag)

        df["available_date"] = df.apply(compute_available_date, axis=1)
        df["reporting_lag_days"] = (df["available_date"] - df["period_end_date"]).dt.days

        # Only keep columns that exist in the pit_fundamentals table
        pit_columns = [
            "symbol", "available_date", "period_end_date", "period_type",
            "reporting_lag_days", "revenue", "net_income", "ebitda",
            "eps_diluted", "book_value_per_share", "total_equity", "total_debt",
            "free_cash_flow", "roe", "roa", "debt_to_equity",
            "operating_margin", "net_margin",
        ]
        keep = [c for c in pit_columns if c in df.columns]
        return df[keep]

    def _compute_derived(
        self, symbols: list[str], start_date: str, end_date: str | None
    ):
        logger.info("Computing derived data")
        try:
            from datetime import date as date_type

            s = pd.Timestamp(start_date).date()
            e = pd.Timestamp(end_date).date() if end_date else date_type.today()
            prices_wide = self._price_repo.get_clean_prices_wide(symbols, s, e)
            if prices_wide.empty:
                logger.info("No clean prices for derived computation")
                return

            fundamentals = self._fund_repo.get_pit_fundamentals(symbols, e)

            scores = self._deriver.compute_factor_scores(
                prices_wide, fundamentals, as_of_date=str(e)
            )
            if not scores.empty:
                self._derived_repo.save_factor_scores(scores)
                logger.info("Stored %d factor scores", len(scores))
        except Exception as e:
            logger.error("Derived computation failed: %s", e)

    # ── rebuild operations ──────────────────────────────────────

    def rebuild_clean(self, symbols: list[str], start_date: str, end_date: str | None = None):
        """Rebuild clean prices from raw data."""
        from datetime import date as date_type

        logger.info("Rebuilding clean prices")
        s = pd.Timestamp(start_date).date()
        e = pd.Timestamp(end_date).date() if end_date else date_type.today()
        raw = self._price_repo.get_raw_prices(symbols, s, e)
        if raw.empty:
            logger.warning("No raw prices to rebuild from")
            return
        corp = self._corp_repo.get_corporate_actions(symbols, s, e)
        self._clean_and_store(raw, corp)

    def rebuild_derived(self, symbols: list[str], start_date: str, end_date: str | None = None):
        """Rebuild derived data from clean prices."""
        logger.info("Rebuilding derived data")
        self._compute_derived(symbols, start_date, end_date)
