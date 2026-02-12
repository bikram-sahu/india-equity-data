"""Derived data builder — compute factor scores from clean data."""

from typing import Any

import numpy as np
import pandas as pd

from marketdata.core.logging import get_logger

logger = get_logger("pipeline.deriver")


class DerivedDataBuilder:
    """Compute factor scores from clean prices and fundamentals."""

    def compute_factor_scores(
        self,
        prices_wide: pd.DataFrame,
        fundamentals: pd.DataFrame | None = None,
        as_of_date: str | None = None,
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
        rows: list[dict[str, Any]] = []

        for symbol in symbols:
            series = prices_wide[symbol].dropna()
            if len(series) < 60:
                continue

            row: dict[str, Any] = {"symbol": symbol, "date": date}
            last_price = series.iloc[-1]
            returns = series.pct_change().dropna()

            self._compute_momentum(row, series)
            self._compute_low_volatility(row, returns)
            self._compute_size(row, last_price, symbol, fundamentals)

            if fundamentals is not None and not fundamentals.empty:
                sym_fund = fundamentals[fundamentals["symbol"] == symbol]
                if not sym_fund.empty:
                    latest = sym_fund.iloc[-1]
                    self._compute_value(row, latest, last_price)
                    self._compute_quality(row, latest)
                    self._compute_growth(row, latest, sym_fund)
                    self._compute_dividend_yield(row, latest, last_price)

            rows.append(row)

        if not rows:
            return pd.DataFrame()

        result = pd.DataFrame(rows)

        # Rank-normalize each factor to [0, 1]
        factor_cols = [
            "momentum", "value", "quality", "low_volatility",
            "size", "growth", "dividend_yield",
        ]
        for col in factor_cols:
            if col in result.columns:
                result[col] = result[col].rank(pct=True)

        # Composite: equal-weight average of available factors
        available = [c for c in factor_cols if c in result.columns]
        if available:
            result["composite"] = result[available].mean(axis=1)

        return result

    # ── individual factor computations ────────────────────────

    @staticmethod
    def _compute_momentum(row: dict, series: pd.Series) -> None:
        """Momentum: 12-month return minus last month (skip recent reversal).

        Falls back to 6-month or available-period return for shorter histories.
        """
        n = len(series)
        if n >= 252:
            mom_12m = series.iloc[-1] / series.iloc[-252] - 1
            mom_1m = series.iloc[-1] / series.iloc[-21] - 1 if n >= 21 else 0
            row["momentum"] = mom_12m - mom_1m
        elif n >= 126:
            row["momentum"] = series.iloc[-1] / series.iloc[-126] - 1
        else:
            row["momentum"] = series.iloc[-1] / series.iloc[0] - 1

    @staticmethod
    def _compute_low_volatility(row: dict, returns: pd.Series) -> None:
        """Low volatility: negative of 60-day rolling std of returns.

        Higher score = lower volatility = more attractive for low-vol factor.
        """
        vol_60d = returns.tail(60).std()
        row["low_volatility"] = -vol_60d if vol_60d > 0 else 0.0

    @staticmethod
    def _compute_size(
        row: dict,
        last_price: float,
        symbol: str,
        fundamentals: pd.DataFrame | None,
    ) -> None:
        """Size: -log(market_cap) or -log(price) as proxy.

        Negative so smaller companies get higher scores (small-cap premium).
        """
        if fundamentals is not None and not fundamentals.empty:
            sym_fund = fundamentals[fundamentals["symbol"] == symbol]
            if not sym_fund.empty:
                latest = sym_fund.iloc[-1]
                if pd.notna(latest.get("market_cap")) and latest["market_cap"] > 0:
                    row["size"] = -np.log(latest["market_cap"])
                    return
        if last_price > 0:
            row["size"] = -np.log(last_price)
        else:
            row["size"] = 0.0

    @staticmethod
    def _compute_value(row: dict, latest: pd.Series, last_price: float) -> None:
        """Value: composite of book-to-price and earnings yield.

        - Book-to-price = book_value_per_share / price
        - Earnings yield = EPS / price (inverse of P/E)
        Higher values indicate cheaper stocks.
        """
        value_components: list[float] = []

        # Book-to-price ratio
        bvps = latest.get("book_value_per_share")
        if pd.notna(bvps) and bvps > 0 and last_price > 0:
            value_components.append(bvps / last_price)

        # Earnings yield (inverse P/E)
        eps = latest.get("eps_diluted")
        if pd.notna(eps) and eps > 0 and last_price > 0:
            value_components.append(eps / last_price)

        # EBITDA yield (if available with market_cap)
        ebitda = latest.get("ebitda")
        mkt_cap = latest.get("market_cap")
        if pd.notna(ebitda) and pd.notna(mkt_cap) and mkt_cap > 0:
            value_components.append(ebitda / mkt_cap)

        if value_components:
            row["value"] = float(np.mean(value_components))

    @staticmethod
    def _compute_quality(row: dict, latest: pd.Series) -> None:
        """Quality: composite of profitability and financial health metrics.

        - ROE (return on equity) — higher is better
        - ROA (return on assets) — higher is better
        - Operating margin — higher is better
        - Net margin — higher is better
        - Debt-to-equity — lower is better (inverted)
        """
        quality_components: list[float] = []

        if pd.notna(latest.get("roe")):
            quality_components.append(float(latest["roe"]))

        if pd.notna(latest.get("roa")):
            quality_components.append(float(latest["roa"]))

        op_margin = latest.get("operating_margin")
        if pd.notna(op_margin):
            quality_components.append(float(op_margin))

        net_margin = latest.get("net_margin")
        if pd.notna(net_margin):
            quality_components.append(float(net_margin))

        d2e = latest.get("debt_to_equity")
        if pd.notna(d2e) and d2e != 0:
            # Lower debt-to-equity is better quality
            quality_components.append(-float(d2e))

        if quality_components:
            row["quality"] = float(np.mean(quality_components))

    @staticmethod
    def _compute_growth(
        row: dict,
        latest: pd.Series,
        sym_fund: pd.DataFrame,
    ) -> None:
        """Growth: year-over-year revenue and earnings growth.

        If multiple periods available, compute actual YoY growth.
        Otherwise, approximate from net margin (net_income/revenue).
        """
        # Try to compute actual YoY revenue growth from historical data
        if len(sym_fund) >= 2 and "revenue" in sym_fund.columns:
            sorted_fund = sym_fund.sort_values("period_end_date")
            rev_series = sorted_fund["revenue"].dropna()
            if len(rev_series) >= 2:
                prev_rev = rev_series.iloc[-2]
                curr_rev = rev_series.iloc[-1]
                if prev_rev > 0:
                    revenue_growth = (curr_rev - prev_rev) / prev_rev
                    # Also compute earnings growth if available
                    growth_components = [revenue_growth]

                    if "net_income" in sorted_fund.columns:
                        ni_series = sorted_fund["net_income"].dropna()
                        if len(ni_series) >= 2 and ni_series.iloc[-2] > 0:
                            ni_growth = (ni_series.iloc[-1] - ni_series.iloc[-2]) / ni_series.iloc[-2]
                            growth_components.append(ni_growth)

                    row["growth"] = float(np.mean(growth_components))
                    return

        # Fallback: approximate growth from net margin
        net_income = latest.get("net_income")
        revenue = latest.get("revenue")
        if pd.notna(net_income) and pd.notna(revenue) and revenue != 0:
            row["growth"] = float(net_income) / float(revenue)

    @staticmethod
    def _compute_dividend_yield(
        row: dict,
        latest: pd.Series,
        last_price: float,
    ) -> None:
        """Dividend yield from fundamentals.

        Uses free_cash_flow with assumed payout ratio as proxy when
        actual dividend data is not available in fundamentals.
        """
        if last_price <= 0:
            return

        # Prefer actual dividend data if available
        div_per_share = latest.get("dividend_per_share")
        if pd.notna(div_per_share) and div_per_share > 0:
            row["dividend_yield"] = float(div_per_share) / last_price
            return

        # FCF-based proxy: assume 30% payout ratio on free_cash_flow per share
        fcf = latest.get("free_cash_flow")
        total_equity = latest.get("total_equity")
        bvps = latest.get("book_value_per_share")
        if pd.notna(fcf) and pd.notna(total_equity) and total_equity > 0 and pd.notna(bvps) and bvps > 0:
            shares_approx = total_equity / bvps
            if shares_approx > 0:
                fcf_per_share = fcf / shares_approx
                row["dividend_yield"] = (fcf_per_share * 0.3) / last_price
                return

        # Last resort: net income proxy with 30% payout
        net_income = latest.get("net_income")
        if pd.notna(net_income) and net_income > 0:
            row["dividend_yield"] = (float(net_income) * 0.3) / last_price
