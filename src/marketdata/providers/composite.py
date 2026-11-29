"""Composite provider — orchestrates multiple data sources.

The composite provider tries multiple providers in a priority order,
reconciles data, and picks the best source per data type.
"""


import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.providers.base import AbstractDataProvider

logger = get_logger("providers.composite")


class CompositeProvider(AbstractDataProvider):
    """Multi-source provider that merges data from multiple providers."""

    name = "composite"

    def __init__(
        self,
        providers: list[AbstractDataProvider] | None = None,
        price_priority: list[str] | None = None,
    ):
        if providers is None:
            from marketdata.providers.yahoo import YahooFinanceProvider
            providers = [YahooFinanceProvider()]
        self._providers: dict[str, AbstractDataProvider] = {p.name: p for p in providers}
        self._price_priority = price_priority or ["yahoo", "jugaad", "nse"]

    @property
    def providers(self) -> list[AbstractDataProvider]:
        return list(self._providers.values())

    def _get_provider(self, name: str) -> AbstractDataProvider | None:
        return self._providers.get(name)

    def _best_provider(self, priority: list[str]) -> AbstractDataProvider | None:
        for name in priority:
            p = self._get_provider(name)
            if p is not None:
                return p
        return next(iter(self._providers.values()), None)

    # ── prices ──────────────────────────────────────────────────

    def fetch_prices(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        """Fetch prices using priority order, merge from multiple providers."""
        all_data: list[pd.DataFrame] = []
        remaining = set(symbols)

        for provider_name in self._price_priority:
            if not remaining:
                break
            provider = self._get_provider(provider_name)
            if provider is None:
                continue
            try:
                df = provider.fetch_prices(list(remaining), start_date, end_date)
                if not df.empty:
                    df["provider"] = provider_name
                    fetched_symbols = set(df["symbol"].unique())
                    remaining -= fetched_symbols
                    all_data.append(df)
                    logger.info(
                        "%s: fetched %d symbols, %d remaining",
                        provider_name, len(fetched_symbols), len(remaining),
                    )
            except Exception as e:
                logger.warning("Composite price error from %s: %s", provider_name, e)

        if not all_data:
            return pd.DataFrame(
                columns=["symbol", "date", "open", "high", "low", "close", "volume"]
            )
        return pd.concat(all_data, ignore_index=True)

    # ── metadata ────────────────────────────────────────────────

    def fetch_metadata(self, symbols: list[str]) -> pd.DataFrame:
        provider = self._best_provider(["yahoo", "nse"])
        if provider is None:
            return pd.DataFrame(
                columns=["symbol", "name", "sector", "industry", "market_cap", "exchange"]
            )
        return provider.fetch_metadata(symbols)

    # ── corporate actions ───────────────────────────────────────

    def fetch_corporate_actions(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        all_data: list[pd.DataFrame] = []
        for name in ["nse", "yahoo"]:
            provider = self._get_provider(name)
            if provider is None:
                continue
            try:
                df = provider.fetch_corporate_actions(symbols, start_date, end_date)
                if not df.empty:
                    all_data.append(df)
            except Exception as e:
                logger.debug("Corp actions from %s failed: %s", name, e)

        if not all_data:
            return pd.DataFrame(
                columns=["symbol", "ex_date", "action_type", "ratio_numerator", "ratio_denominator"]
            )
        combined = pd.concat(all_data, ignore_index=True)
        combined = combined.drop_duplicates(
            subset=["symbol", "ex_date", "action_type"], keep="first"
        )
        return combined

    # ── dividends ───────────────────────────────────────────────

    def fetch_dividends(
        self,
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        all_data: list[pd.DataFrame] = []
        for name in ["nse", "yahoo"]:
            provider = self._get_provider(name)
            if provider is None:
                continue
            try:
                df = provider.fetch_dividends(symbols, start_date, end_date)
                if not df.empty:
                    all_data.append(df)
            except Exception as e:
                logger.debug("Dividends from %s failed: %s", name, e)

        if not all_data:
            return pd.DataFrame(
                columns=["symbol", "ex_date", "amount", "dividend_type"]
            )
        combined = pd.concat(all_data, ignore_index=True)
        combined = combined.drop_duplicates(
            subset=["symbol", "ex_date"], keep="first"
        )
        return combined

    # ── fundamentals ────────────────────────────────────────────

    def fetch_fundamentals(
        self,
        symbols: list[str],
        period_type: str | None = None,
    ) -> pd.DataFrame:
        provider = self._best_provider(["yahoo"])
        if provider is None:
            return pd.DataFrame()
        return provider.fetch_fundamentals(symbols, period_type)

    # ── index data ──────────────────────────────────────────────

    def fetch_index_prices(
        self,
        index_names: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        provider = self._best_provider(["yahoo", "jugaad"])
        if provider is None:
            return pd.DataFrame(
                columns=["index_name", "date", "open", "high", "low", "close", "volume"]
            )
        return provider.fetch_index_prices(index_names, start_date, end_date)

    def fetch_index_constituents(self, index_name: str) -> list[str]:
        provider = self._best_provider(["nse"])
        if provider is None:
            return []
        return provider.fetch_index_constituents(index_name)
