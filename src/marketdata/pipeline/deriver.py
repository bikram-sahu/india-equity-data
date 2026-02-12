"""Derived data builder — compute factor scores from clean data."""

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from marketdata.core.logging import get_logger

logger = get_logger("pipeline.deriver")


class DerivedDataBuilder:
    """Compute factor scores from clean prices and fundamentals."""

    def compute_factor_scores(
        self,
        prices_wide: pd.DataFrame,
        fundamentals: Optional[pd.DataFrame] = None,
        as_of_date: Optional[str] = None,
    ) -> pd.DataFrame:
        """Compute multi-factor scores for each symbol.

        Args:
            prices_wide: Wide-format prices (date index, symbol columns).
            fundamentals: Optional PIT fundamentals DataFrame.
            as_of_date: Date to compute factors for.

        Returns:
            DataFrame with [symbol, date, momentum, value, quality, low_volatility,
            size, growth, dividend_yield, composite].
        """
        if prices_wide.empty:
            return pd.DataFrame()

        date = pd.Timestamp(as_of_date) if as_of_date else prices_wide.index.max()
        symbols = prices_wide.columns.tolist()
        rows: List[Dict[str, Any]] = []

        for symbol in symbols:
            series = prices_wide[symbol].dropna()
            if len(series) < 60:
                continue

            row: Dict[str, Any] = {"symbol": symbol, "date": date}

            # Momentum: 12-month return minus last month
            if len(series) >= 252:
                mom_12m = series.iloc[-1] / series.iloc[-252] - 1
                mom_1m = series.iloc[-1] / series.iloc[-21] - 1 if len(series) >= 21 else 0
                row["momentum"] = mom_12m - mom_1m
            elif len(series) >= 126:
                row["momentum"] = series.iloc[-1] / series.iloc[-126] - 1
            else:
                row["momentum"] = series.iloc[-1] / series.iloc[0] - 1

            # Low volatility: inverse of 60-day rolling std of returns
            returns = series.pct_change().dropna()
            vol_60d = returns.tail(60).std()
            row["low_volatility"] = -vol_60d if vol_60d > 0 else 0.0

            # Size: -log(last_price) as proxy for market cap (larger price -> smaller size score)
            # If market_cap is available from fundamentals, use that instead
            last_price = series.iloc[-1]
            if fundamentals is not None and not fundamentals.empty:
                sym_fund = fundamentals[fundamentals["symbol"] == symbol]
                if not sym_fund.empty:
                    latest = sym_fund.iloc[-1]
                    if pd.notna(latest.get("market_cap")) and latest["market_cap"] > 0:
                        row["size"] = -np.log(latest["market_cap"])
                    elif last_price > 0:
                        row["size"] = -np.log(last_price)
                    else:
                        row["size"] = 0.0
            elif last_price > 0:
                row["size"] = -np.log(last_price)
            else:
                row["size"] = 0.0

            # Value and quality from fundamentals
            if fundamentals is not None and not fundamentals.empty:
                sym_fund = fundamentals[fundamentals["symbol"] == symbol]
                if not sym_fund.empty:
                    latest = sym_fund.iloc[-1]
                    if pd.notna(latest.get("book_value_per_share")) and latest["book_value_per_share"] > 0:
                        row["value"] = latest["book_value_per_share"] / last_price if last_price > 0 else 0.0

                    # Quality: average of ROE, ROA, and inverse of debt_to_equity
                    quality_components = []
                    if pd.notna(latest.get("roe")):
                        quality_components.append(float(latest["roe"]))
                    if pd.notna(latest.get("roa")):
                        quality_components.append(float(latest["roa"]))
                    if pd.notna(latest.get("debt_to_equity")) and latest["debt_to_equity"] != 0:
                        # Lower debt-to-equity is better (high quality)
                        quality_components.append(-float(latest["debt_to_equity"]))
                    if quality_components:
                        row["quality"] = np.mean(quality_components)

                    # Growth: year-over-year revenue growth rate
                    # For now, approximate with earnings growth (net_income growth)
                    if pd.notna(latest.get("net_income")) and latest["net_income"] != 0:
                        # If we had historical data we could compute YoY growth
                        # For PIT fundamentals, we estimate growth from available metrics
                        if pd.notna(latest.get("revenue")) and latest["revenue"] != 0:
                            row["growth"] = latest.get("net_income", 0) / latest.get("revenue", 1)
                        else:
                            row["growth"] = 0.0

                    # Dividend Yield: annual dividend / current price
                    # Estimate from net income or use historical dividend data
                    if pd.notna(latest.get("net_income")) and last_price > 0:
                        # Rough estimate: assume payout ratio exists or use net_income as proxy
                        # This would be improved with actual dividend data
                        row["dividend_yield"] = (latest.get("net_income", 0) * 0.3) / last_price if last_price > 0 else 0.0

            rows.append(row)

        if not rows:
            return pd.DataFrame()

        result = pd.DataFrame(rows)

        # Rank-normalize each factor to [0, 1]
        factor_cols = ["momentum", "value", "quality", "low_volatility", "size", "growth", "dividend_yield"]
        for col in factor_cols:
            if col in result.columns:
                result[col] = result[col].rank(pct=True)

        # Composite: equal-weight average of available factors
        available = [c for c in factor_cols if c in result.columns]
        if available:
            result["composite"] = result[available].mean(axis=1)

        return result
