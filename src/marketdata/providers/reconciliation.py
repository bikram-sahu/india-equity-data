"""Multi-provider data reconciliation.

Compares price data from multiple providers and flags discrepancies.
This helps ensure data quality when using composite data sources.
"""

from typing import Any

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.providers.base import AbstractDataProvider

logger = get_logger("providers.reconciliation")

# Maximum acceptable close-price deviation between providers (percentage)
DEFAULT_PRICE_TOLERANCE_PCT = 2.0

# Maximum acceptable volume deviation between providers (percentage)
DEFAULT_VOLUME_TOLERANCE_PCT = 20.0


class ReconciliationResult:
    """Result of a multi-provider data reconciliation."""

    def __init__(
        self,
        matches: pd.DataFrame,
        mismatches: pd.DataFrame,
        missing: pd.DataFrame,
        summary: dict[str, Any],
    ):
        self.matches = matches
        self.mismatches = mismatches
        self.missing = missing
        self.summary = summary

    @property
    def is_clean(self) -> bool:
        """True if there are no mismatches or missing data."""
        return self.mismatches.empty and self.missing.empty

    def mismatch_symbols(self) -> list[str]:
        """Symbols with price discrepancies."""
        if self.mismatches.empty:
            return []
        return sorted(self.mismatches["symbol"].unique().tolist())


class DataReconciler:
    """Compare data across multiple providers to detect inconsistencies."""

    def __init__(
        self,
        price_tolerance_pct: float = DEFAULT_PRICE_TOLERANCE_PCT,
        volume_tolerance_pct: float = DEFAULT_VOLUME_TOLERANCE_PCT,
    ):
        self.price_tolerance_pct = price_tolerance_pct
        self.volume_tolerance_pct = volume_tolerance_pct

    def reconcile_prices(
        self,
        providers: list[AbstractDataProvider],
        symbols: list[str],
        start_date: str,
        end_date: str | None = None,
    ) -> ReconciliationResult:
        """Fetch prices from each provider and compare.

        Returns a ReconciliationResult with matches, mismatches, and missing data.
        """
        provider_data: dict[str, pd.DataFrame] = {}

        for provider in providers:
            try:
                df = provider.fetch_prices(symbols, start_date, end_date)
                if not df.empty:
                    provider_data[provider.name] = df
            except Exception as e:
                logger.warning("Reconciliation: %s fetch failed: %s", provider.name, e)

        if len(provider_data) < 2:
            logger.info(
                "Reconciliation requires at least 2 providers, got %d",
                len(provider_data),
            )
            return ReconciliationResult(
                matches=pd.DataFrame(),
                mismatches=pd.DataFrame(),
                missing=pd.DataFrame(),
                summary={"providers": list(provider_data.keys()), "status": "insufficient_providers"},
            )

        matches, mismatches, missing = self._compare_providers(provider_data)

        summary = self._build_summary(provider_data, matches, mismatches, missing)
        logger.info(
            "Reconciliation: %d matches, %d mismatches, %d missing",
            len(matches), len(mismatches), len(missing),
        )

        return ReconciliationResult(
            matches=matches,
            mismatches=mismatches,
            missing=missing,
            summary=summary,
        )

    def compare_two(
        self,
        df_a: pd.DataFrame,
        df_b: pd.DataFrame,
        provider_a: str = "A",
        provider_b: str = "B",
    ) -> ReconciliationResult:
        """Compare two DataFrames of prices directly.

        Both DataFrames must have columns: [symbol, date, close] at minimum.
        """
        provider_data = {provider_a: df_a, provider_b: df_b}
        matches, mismatches, missing = self._compare_providers(provider_data)
        summary = self._build_summary(provider_data, matches, mismatches, missing)
        return ReconciliationResult(
            matches=matches,
            mismatches=mismatches,
            missing=missing,
            summary=summary,
        )

    def _compare_providers(
        self,
        provider_data: dict[str, pd.DataFrame],
    ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        """Compare price data across providers.

        Returns (matches, mismatches, missing).
        """
        names = list(provider_data.keys())
        ref_name = names[0]
        ref_df = provider_data[ref_name]

        match_rows: list[dict[str, Any]] = []
        mismatch_rows: list[dict[str, Any]] = []
        missing_rows: list[dict[str, Any]] = []

        # Normalize dates — strip timezone info for consistent merging
        ref_df = ref_df.copy()
        ref_df["date"] = pd.to_datetime(ref_df["date"]).dt.tz_localize(None).dt.normalize()

        for comp_name in names[1:]:
            comp_df = provider_data[comp_name].copy()
            comp_df["date"] = pd.to_datetime(comp_df["date"]).dt.tz_localize(None).dt.normalize()

            # Merge on symbol + date
            merged = pd.merge(
                ref_df[["symbol", "date", "close", "volume"]].rename(
                    columns={"close": "close_ref", "volume": "volume_ref"}
                ),
                comp_df[["symbol", "date", "close", "volume"]].rename(
                    columns={"close": "close_comp", "volume": "volume_comp"}
                ),
                on=["symbol", "date"],
                how="outer",
                indicator=True,
            )

            for _, row in merged.iterrows():
                symbol = row["symbol"]
                dt = row["date"]

                if row["_merge"] == "left_only":
                    missing_rows.append({
                        "symbol": symbol,
                        "date": dt,
                        "present_in": ref_name,
                        "missing_from": comp_name,
                    })
                elif row["_merge"] == "right_only":
                    missing_rows.append({
                        "symbol": symbol,
                        "date": dt,
                        "present_in": comp_name,
                        "missing_from": ref_name,
                    })
                else:
                    close_ref = float(row["close_ref"])
                    close_comp = float(row["close_comp"])

                    if close_ref == 0 and close_comp == 0:
                        pct_diff = 0.0
                    elif close_ref == 0:
                        pct_diff = 100.0
                    else:
                        pct_diff = abs(close_comp - close_ref) / close_ref * 100

                    if pct_diff <= self.price_tolerance_pct:
                        match_rows.append({
                            "symbol": symbol,
                            "date": dt,
                            f"close_{ref_name}": close_ref,
                            f"close_{comp_name}": close_comp,
                            "pct_diff": round(pct_diff, 4),
                        })
                    else:
                        mismatch_rows.append({
                            "symbol": symbol,
                            "date": dt,
                            f"close_{ref_name}": close_ref,
                            f"close_{comp_name}": close_comp,
                            "pct_diff": round(pct_diff, 4),
                            "providers": f"{ref_name} vs {comp_name}",
                        })

        return (
            pd.DataFrame(match_rows),
            pd.DataFrame(mismatch_rows),
            pd.DataFrame(missing_rows),
        )

    @staticmethod
    def _build_summary(
        provider_data: dict[str, pd.DataFrame],
        matches: pd.DataFrame,
        mismatches: pd.DataFrame,
        missing: pd.DataFrame,
    ) -> dict[str, Any]:
        """Build a summary dict of reconciliation results."""
        providers = list(provider_data.keys())
        total_comparisons = len(matches) + len(mismatches)

        return {
            "providers": providers,
            "total_matches": len(matches),
            "total_mismatches": len(mismatches),
            "total_missing": len(missing),
            "match_rate": round(
                len(matches) / total_comparisons * 100, 2
            ) if total_comparisons > 0 else 0.0,
            "mismatch_symbols": sorted(mismatches["symbol"].unique().tolist()) if not mismatches.empty else [],
            "missing_symbols": sorted(missing["symbol"].unique().tolist()) if not missing.empty else [],
            "avg_pct_diff": round(
                float(matches["pct_diff"].mean()), 4
            ) if not matches.empty and "pct_diff" in matches.columns else 0.0,
        }
