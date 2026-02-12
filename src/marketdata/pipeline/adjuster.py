"""Price adjuster for corporate actions (splits, bonuses)."""

import pandas as pd

from marketdata.core.logging import get_logger

logger = get_logger("pipeline.adjuster")


class PriceAdjuster:
    """Apply corporate-action adjustments to produce adj_close."""

    def adjust_prices(
        self,
        prices: pd.DataFrame,
        corporate_actions: pd.DataFrame,
    ) -> pd.DataFrame:
        """Compute adj_close by back-adjusting for splits/bonuses.

        Adjustment is applied backwards from the most recent price:
        for each corporate action, all prices BEFORE the ex_date
        are divided by the adjustment ratio.

        Args:
            prices: DataFrame with [symbol, date, close, ...].
            corporate_actions: DataFrame with [symbol, ex_date, action_type,
                ratio_numerator, ratio_denominator].

        Returns:
            prices with an 'adj_close' column added.
        """
        df = prices.copy()
        df["adj_close"] = df["close"].astype(float)
        # Normalize dates to tz-naive for comparison
        df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None)

        if corporate_actions.empty:
            return df

        for symbol in df["symbol"].unique():
            sym_mask = df["symbol"] == symbol
            sym_actions = corporate_actions[
                corporate_actions["symbol"] == symbol
            ].sort_values("ex_date", ascending=False)

            if sym_actions.empty:
                continue

            for _, action in sym_actions.iterrows():
                ex_date = pd.Timestamp(action["ex_date"]).tz_localize(None)
                ratio = float(action["ratio_numerator"]) / float(action["ratio_denominator"])
                if ratio <= 0 or ratio == 1.0:
                    continue

                before_mask = sym_mask & (df["date"] < ex_date)
                if before_mask.any():
                    df.loc[before_mask, "adj_close"] = (
                        df.loc[before_mask, "adj_close"] / ratio
                    )
                    logger.debug(
                        "%s: adjusted %d rows before %s (ratio=%.4f)",
                        symbol, before_mask.sum(), ex_date.date(), ratio,
                    )
        return df
