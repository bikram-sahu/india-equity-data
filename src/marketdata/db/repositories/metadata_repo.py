"""Metadata and symbol mapping repository."""

from typing import Dict, List, Optional

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.db.repositories.base import BaseRepository

logger = get_logger("db.repositories.metadata")


class MetadataRepository(BaseRepository):
    """Repository for stock metadata and symbol mappings."""

    def save_metadata(self, df: pd.DataFrame) -> int:
        """Save stock metadata (upsert on symbol)."""
        if df.empty:
            return 0
        return self.upsert_dataframe(df, "stock_metadata", conflict_columns=["symbol"])

    def get_metadata(self, symbols: Optional[List[str]] = None) -> pd.DataFrame:
        """Load stock metadata, optionally filtered by symbols."""
        if symbols:
            sql = "SELECT * FROM stock_metadata WHERE symbol = ANY(:symbols) ORDER BY symbol"
            return self.query_to_dataframe(sql, {"symbols": symbols})
        return self.query_to_dataframe("SELECT * FROM stock_metadata ORDER BY symbol")

    def get_symbols_by_sector(self, sector: str) -> List[str]:
        """Get symbols in a given sector."""
        df = self.query_to_dataframe(
            "SELECT symbol FROM stock_metadata WHERE sector = :sector ORDER BY symbol",
            {"sector": sector},
        )
        return df["symbol"].tolist() if not df.empty else []

    def get_symbols_by_market_cap(self, category: str) -> List[str]:
        """Get symbols by market cap category (large, mid, small, micro)."""
        df = self.query_to_dataframe(
            "SELECT symbol FROM stock_metadata WHERE market_cap_category = :category ORDER BY symbol",
            {"category": category},
        )
        return df["symbol"].tolist() if not df.empty else []

    # --- Symbol mapping ---

    def save_symbol_mapping(self, df: pd.DataFrame) -> int:
        """Save symbol mappings (upsert on nse_symbol)."""
        if df.empty:
            return 0
        return self.upsert_dataframe(df, "symbol_mapping", conflict_columns=["nse_symbol"])

    def get_symbol_mapping(self, nse_symbols: Optional[List[str]] = None) -> pd.DataFrame:
        """Load symbol mappings."""
        if nse_symbols:
            sql = "SELECT * FROM symbol_mapping WHERE nse_symbol = ANY(:symbols)"
            return self.query_to_dataframe(sql, {"symbols": nse_symbols})
        return self.query_to_dataframe("SELECT * FROM symbol_mapping")

    def nse_to_yahoo(self, nse_symbol: str) -> Optional[str]:
        """Convert NSE symbol to Yahoo symbol."""
        df = self.query_to_dataframe(
            "SELECT yahoo_symbol FROM symbol_mapping WHERE nse_symbol = :sym",
            {"sym": nse_symbol},
        )
        if not df.empty and df["yahoo_symbol"].iloc[0]:
            return df["yahoo_symbol"].iloc[0]
        return f"{nse_symbol}.NS"

    def yahoo_to_nse(self, yahoo_symbol: str) -> Optional[str]:
        """Convert Yahoo symbol to NSE symbol."""
        df = self.query_to_dataframe(
            "SELECT nse_symbol FROM symbol_mapping WHERE yahoo_symbol = :sym",
            {"sym": yahoo_symbol},
        )
        if not df.empty:
            return df["nse_symbol"].iloc[0]
        return yahoo_symbol.replace(".NS", "").replace(".BO", "")

    def build_mapping_dict(self, direction: str = "nse_to_yahoo") -> Dict[str, str]:
        """Build a full mapping dictionary for fast lookups."""
        df = self.get_symbol_mapping()
        if df.empty:
            return {}
        if direction == "nse_to_yahoo":
            return dict(zip(df["nse_symbol"], df["yahoo_symbol"]))
        return dict(zip(df["yahoo_symbol"], df["nse_symbol"]))
