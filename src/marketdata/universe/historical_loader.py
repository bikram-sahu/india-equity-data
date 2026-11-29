"""Download and parse historical NSE index constituent data.

Two data sources:
1. IndexInclExcl.xls (NSE Archives) — add/remove events, Aug 1998 – Sep 2020.
2. Monthly weightage ZIPs (niftyindices.com) — snapshots, Apr 2013 to last month.
   Contains data for multiple indices (NIFTY50, 100, 200, 500, etc.).

This module is pure Python with no DB dependency — returns plain data structures.
"""

import calendar
import io
import os
import re
import warnings
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd
import requests

from marketdata.core.logging import get_logger


def _get_pdfplumber():
    """Lazy import for optional pdfplumber dependency."""
    try:
        import pdfplumber
        return pdfplumber
    except ImportError as err:
        raise ImportError(
            "pdfplumber is required for PDF parsing. "
            "Install it with: pip install marketdata[historical]"
        ) from err


def _get_tqdm():
    """Lazy import for optional tqdm dependency."""
    try:
        from tqdm import tqdm
        return tqdm
    except ImportError:
        # Fallback: return a no-op wrapper
        def _noop_tqdm(iterable, **kwargs):
            return iterable
        return _noop_tqdm


warnings.filterwarnings("ignore")
logger = get_logger("universe.historical_loader")

INCL_EXCL_URL = "https://archives.nseindia.com/content/indices/IndexInclExcl.xls"
WEIGHTAGE_URL_TEMPLATE = (
    "https://www.niftyindices.com/Indices_-_Market_Capitalisation_and_Weightage/"
    "indices_data{month_year}.zip"
)
EQUITY_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
DELISTED_URL = (
    "https://nsearchives.nseindia.com/web/sites/default/files/inline-files/"
    "List%20of%20delisted%20Companies.xlsx"
)
NIFTY500_CURRENT_URL = (
    "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"
)
HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# Map PDF/file keywords to normalized index names
INDEX_KEYWORDS = {
    "nifty 500": "NIFTY500",
    "nifty500": "NIFTY500",
    "nifty 200": "NIFTY200",
    "nifty200": "NIFTY200",
    "nifty 100": "NIFTY100",
    "nifty100": "NIFTY100",
    "nifty next 50": "NIFTYNEXT50",
    "nifty midcap 150": "NIFTYMIDCAP150",
    "nifty midcap 100": "NIFTYMIDCAP100",
    "nifty midcap 50": "NIFTYMIDCAP50",
    "nifty smallcap 250": "NIFTYSMALLCAP250",
    "nifty smallcap 100": "NIFTYSMALLCAP100",
    "nifty smallcap 50": "NIFTYSMALLCAP50",
    "nifty midsmallcap 400": "NIFTYMIDSMALLCAP400",
    "nifty largemidcap 250": "NIFTYLARGEMIDCAP250",
    "nifty 50": "NIFTY50",
    "nifty50": "NIFTY50",
}

# Sorted by specificity — longer patterns first so "nifty 500" matches before "nifty 50"
_SORTED_KEYWORDS = sorted(INDEX_KEYWORDS.keys(), key=len, reverse=True)


@dataclass
class HistoricalData:
    """Parsed historical constituent data from both sources."""

    events: pd.DataFrame  # [security_name, symbol, action, date]
    monthly_snapshots: dict  # {index_name: {Timestamp: [symbols]}}
    name_to_symbol: dict  # company name -> NSE symbol
    unresolved_names: set = field(default_factory=set)


# Words that may follow an index name in a file name without changing which
# index it is ("NIFTY 500 weightage.pdf"). Anything else after the index name
# means a different index built from it, e.g. "NIFTY50 Value 20", "NIFTY100
# Liquid 15" or "NIFTY 50 Equal Weight", whose files sit in the same ZIPs.
_GENERIC_SUFFIX_WORDS = {
    "weightage", "weightages", "weights", "data", "report", "list",
    "constituents", "market", "cap", "index", "file",
}

# Nominal constituent counts; a parsed list far below this is a parsing or
# matching error, not a real snapshot.
NOMINAL_SIZES = {
    "NIFTY50": 50,
    "NIFTYNEXT50": 50,
    "NIFTY100": 100,
    "NIFTY200": 200,
    "NIFTY500": 500,
    "NIFTYMIDCAP50": 50,
    "NIFTYMIDCAP100": 100,
    "NIFTYMIDCAP150": 150,
    "NIFTYSMALLCAP50": 50,
    "NIFTYSMALLCAP100": 100,
    "NIFTYSMALLCAP250": 250,
    "NIFTYMIDSMALLCAP400": 400,
    "NIFTYLARGEMIDCAP250": 250,
}
MIN_SIZE_FRACTION = 0.9

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"


def _normalize_filename(filename: str) -> str:
    """'NIFTY_50_Feb2021.pdf' -> 'nifty 50'; 'nifty50_Feb2016.pdf' -> 'nifty 50'."""
    s = os.path.basename(filename).lower()
    s = re.sub(r"\.(pdf|csv|xlsx?)$", "", s)
    s = re.sub(r"[_\-]+", " ", s)
    s = re.sub(rf"\b({_MONTHS})[a-z]*\s*(19|20)\d{{2}}\b", " ", s)  # month-year suffix
    s = re.sub(r"\bnifty(?=\d)", "nifty ", s)
    return re.sub(r"\s+", " ", s).strip()


def _identify_index(filename: str) -> str | None:
    """Identify a broad index from a file name, or None.

    The index name must start the (normalised) file name and be followed only
    by generic words, so strategy indices built on it are not mistaken for it.
    """
    name = _normalize_filename(filename)
    for keyword in _SORTED_KEYWORDS:
        key = re.sub(r"\bnifty(?=\d)", "nifty ", keyword)
        if name == key or name.startswith(key + " "):
            rest = name[len(key):].split()
            if all(word in _GENERIC_SUFFIX_WORDS for word in rest):
                return INDEX_KEYWORDS[keyword]
    return None


def _normalize_name(name: str) -> str:
    """Normalize a company name for matching.

    Strips common suffixes, parenthetical annotations, and extra whitespace.
    """
    s = name.strip().lower()
    # Remove parenthetical suffixes: (Old), (Erstwhile), (New), (Formerly ...), (Merged)
    s = re.sub(
        r"\s*\((?:old|erstwhile|new|formerly[^)]*|merged)\)",
        "",
        s,
        flags=re.IGNORECASE,
    )
    # Remove trailing annotations like -Delisted, -Suspended, -Merged
    s = re.sub(r"\s*-\s*(?:delisted|suspended|merged)\s*$", "", s, flags=re.IGNORECASE)
    # Remove corporate suffixes at end of string
    for suffix in ["limited", "ltd.", "ltd", "pvt.", "pvt", "inc.", "inc", "corp.", "corp"]:
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    # Collapse whitespace, strip punctuation edges
    s = re.sub(r"\s+", " ", s).strip().rstrip(".")
    return s


def _month_keys(start=(2013, 4), end: tuple[int, int] | None = None) -> list[str]:
    """Generate URL month keys from Apr 2013 to ``end`` (default: last full month)."""
    if end is None:
        first_of_month = date.today().replace(day=1)
        last = first_of_month - timedelta(days=1)
        end = (last.year, last.month)
    keys = []
    y, m = start
    while (y, m) <= end:
        keys.append(f"{calendar.month_abbr[m]}{y}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return keys


def _extract_table_columns(table: list[list]) -> dict[str, int]:
    """Find column indices for Symbol and Security Name in a table header."""
    if not table or not table[0]:
        return {}
    header = [str(h).lower().strip() if h else "" for h in table[0]]
    cols = {}
    for i, h in enumerate(header):
        if "symbol" in h and "security" not in h:
            cols["symbol"] = i
        elif "security" in h and "name" in h or h == "company name" or h == "company":
            cols["security_name"] = i
    return cols


def _parse_pdf_tables(pdf_bytes: bytes) -> list[dict[str, str]]:
    """Extract (symbol, security_name) pairs from a PDF.

    Returns list of dicts with 'symbol' and/or 'security_name' keys.
    """
    pdfplumber = _get_pdfplumber()
    rows = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                if not table:
                    continue
                cols = _extract_table_columns(table)
                if not cols:
                    continue
                for row in table[1:]:
                    if not row or len(row) <= max(cols.values()):
                        continue
                    entry = {}
                    if "symbol" in cols and row[cols["symbol"]]:
                        val = str(row[cols["symbol"]]).strip()
                        if val and val.lower() not in ("symbol", "nan", ""):
                            entry["symbol"] = val
                    if "security_name" in cols and row[cols["security_name"]]:
                        val = str(row[cols["security_name"]]).strip()
                        if val and val.lower() not in ("security name", "nan", ""):
                            entry["security_name"] = val
                    if entry:
                        rows.append(entry)
    return rows


def _parse_tabular_file(file_bytes: bytes, filename: str) -> list[dict[str, str]]:
    """Extract (symbol, security_name) pairs from CSV/Excel file."""
    if filename.lower().endswith(".csv"):
        df = pd.read_csv(io.BytesIO(file_bytes))
    else:
        df = pd.read_excel(io.BytesIO(file_bytes))

    sym_col = None
    name_col = None
    for c in df.columns:
        cl = str(c).lower().strip()
        if "symbol" in cl and "security" not in cl and sym_col is None:
            sym_col = c
        elif ("security" in cl and "name" in cl) or cl in ("company name", "company"):
            name_col = c

    rows = []
    for _, row in df.iterrows():
        entry = {}
        if sym_col is not None and pd.notna(row.get(sym_col)):
            val = str(row[sym_col]).strip()
            if val and val.lower() != "nan":
                entry["symbol"] = val
        if name_col is not None and pd.notna(row.get(name_col)):
            val = str(row[name_col]).strip()
            if val and val.lower() != "nan":
                entry["security_name"] = val
        if entry:
            rows.append(entry)
    return rows


class HistoricalLoader:
    """Download and parse historical NSE index constituent data."""

    def __init__(self, cache_dir: str = "nse_data"):
        self.cache_dir = cache_dir
        self._incl_excl_path = os.path.join(cache_dir, "IndexInclExcl.xls")

    def load(self) -> HistoricalData:
        """Download both sources, parse, return structured data."""
        os.makedirs(self.cache_dir, exist_ok=True)

        logger.info("Loading historical constituent data...")

        # Source 1: events
        self._download_events_file()
        events_df = self._parse_events()

        # Source 2: monthly snapshots (also builds initial name→symbol map)
        snapshots, name_to_symbol = self._download_and_parse_snapshots()

        # Initial resolution pass
        events_df["symbol"] = events_df["security_name"].map(name_to_symbol)
        initial_unresolved = set(
            events_df.loc[events_df["symbol"].isna(), "security_name"].unique()
        )

        logger.info(
            "Initial resolution: %d mappings, %d unresolved",
            len(name_to_symbol),
            len(initial_unresolved),
        )

        # Enhanced resolution: additional sources + normalization + fuzzy
        if initial_unresolved:
            name_to_symbol = self._build_comprehensive_name_map(
                name_to_symbol, initial_unresolved
            )
            events_df["symbol"] = events_df["security_name"].map(name_to_symbol)

        unresolved = set(
            events_df.loc[events_df["symbol"].isna(), "security_name"].unique()
        )

        logger.info(
            "Loaded %d events, %d indices with snapshots, %d name→symbol mappings, "
            "%d unresolved names",
            len(events_df),
            len(snapshots),
            len(name_to_symbol),
            len(unresolved),
        )

        return HistoricalData(
            events=events_df,
            monthly_snapshots=snapshots,
            name_to_symbol=name_to_symbol,
            unresolved_names=unresolved,
        )

    def _download_events_file(self) -> None:
        """Download IndexInclExcl.xls from NSE archives (if not cached)."""
        if os.path.exists(self._incl_excl_path):
            logger.info("Events file cached: %s", self._incl_excl_path)
            return
        logger.info("Downloading IndexInclExcl.xls ...")
        resp = requests.get(INCL_EXCL_URL, headers=HTTP_HEADERS, timeout=30)
        resp.raise_for_status()
        with open(self._incl_excl_path, "wb") as f:
            f.write(resp.content)
        logger.info("Saved to %s", self._incl_excl_path)

    def _parse_events(self) -> pd.DataFrame:
        """Parse Nifty 500 add/remove events from IndexInclExcl.xls.

        Returns DataFrame with columns [security_name, action, date].
        """
        logger.info("Parsing IndexInclExcl.xls ...")
        # Real file is .xls (xlrd), but allow .xlsx (openpyxl) for tests
        engine = "xlrd" if self._incl_excl_path.endswith(".xls") else "openpyxl"
        xls = pd.ExcelFile(self._incl_excl_path, engine=engine)

        sheet = None
        for name in xls.sheet_names:
            if "500" in name:
                sheet = name
                break
        if sheet is None:
            raise ValueError(f"No Nifty 500 sheet found. Sheets: {xls.sheet_names}")

        df = pd.read_excel(xls, sheet_name=sheet)
        logger.info("Sheet '%s' — %d rows", sheet, len(df))

        events = []
        for _, row in df.iterrows():
            name = str(row["Scrip Name"]).strip()
            if not name or name == "nan":
                continue

            desc = str(row["Description"]).lower()
            if "incl" in desc:
                action = "add"
            elif "excl" in desc:
                action = "remove"
            else:
                continue

            date = pd.to_datetime(row["Event Date"], dayfirst=True)
            events.append({"security_name": name, "action": action, "date": date})

        events_df = pd.DataFrame(events).sort_values("date").reset_index(drop=True)
        adds = (events_df["action"] == "add").sum()
        removes = (events_df["action"] == "remove").sum()
        logger.info(
            "%d events (%d adds, %d removes), range: %s to %s",
            len(events_df),
            adds,
            removes,
            events_df["date"].min().date(),
            events_df["date"].max().date(),
        )
        return events_df

    def _download_and_parse_snapshots(
        self,
    ) -> tuple[dict[str, dict[pd.Timestamp, list[str]]], dict[str, str]]:
        """Download monthly ZIPs and extract ALL index constituents.

        Returns:
            (snapshots, name_to_symbol) where:
            - snapshots: {index_name: {Timestamp: [symbols]}}
            - name_to_symbol: {company_name: symbol}
        """
        name_to_symbol: dict[str, str] = {}
        # {index_name: {timestamp: [symbols]}}
        snapshots: dict[str, dict[pd.Timestamp, list[str]]] = {}

        month_keys = _month_keys()
        logger.info("Downloading %d monthly weightage ZIPs ...", len(month_keys))

        tqdm = _get_tqdm()
        for mk in tqdm(month_keys, desc="Downloading snapshots"):
            url = WEIGHTAGE_URL_TEMPLATE.format(month_year=mk)
            try:
                resp = requests.get(url, headers=HTTP_HEADERS, timeout=20)
                if resp.status_code != 200:
                    continue
                if "html" in resp.headers.get("Content-Type", ""):
                    continue

                month_num = list(calendar.month_abbr).index(mk[:3])
                year_num = int(mk[3:])
                ts = pd.Timestamp(year_num, month_num, 1)

                self._process_zip(resp.content, ts, snapshots, name_to_symbol)

            except Exception as e:
                logger.debug("Failed to process %s: %s", mk, e)
                continue

        logger.info(
            "Parsed snapshots for %d indices, %d name→symbol mappings",
            len(snapshots),
            len(name_to_symbol),
        )
        return snapshots, name_to_symbol

    def _process_zip(
        self,
        zip_bytes: bytes,
        ts: pd.Timestamp,
        snapshots: dict[str, dict[pd.Timestamp, list[str]]],
        name_to_symbol: dict[str, str],
    ) -> None:
        """Process a single ZIP file, extracting ALL indices found inside."""
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            for fname in zf.namelist():
                fl = fname.lower()
                if not (
                    fl.endswith(".pdf")
                    or fl.endswith(".csv")
                    or fl.endswith(".xlsx")
                    or fl.endswith(".xls")
                ):
                    continue

                index_name = _identify_index(fname)
                if index_name is None:
                    continue

                file_bytes = zf.read(fname)

                if fl.endswith(".pdf"):
                    rows = _parse_pdf_tables(file_bytes)
                else:
                    rows = _parse_tabular_file(file_bytes, fname)

                if not rows:
                    continue

                # Build name→symbol map from rows that have both
                for entry in rows:
                    if "symbol" in entry and "security_name" in entry:
                        name_to_symbol[entry["security_name"]] = entry["symbol"]

                # Extract symbol list for this index
                symbols = sorted(
                    {entry["symbol"] for entry in rows if "symbol" in entry}
                )

                nominal = NOMINAL_SIZES.get(index_name)
                if nominal and len(symbols) < MIN_SIZE_FRACTION * nominal:
                    logger.warning(
                        "%s %s: %s gave %d symbols (expected ~%d); skipped",
                        index_name, ts.date(), fname, len(symbols), nominal,
                    )
                    continue

                if symbols:
                    snapshots.setdefault(index_name, {})[ts] = symbols

    # ── Enhanced name resolution ────────────────────────────────

    def _download_equity_list(self) -> dict[str, str]:
        """Download NSE EQUITY_L.csv — currently listed companies."""
        cache_path = os.path.join(self.cache_dir, "EQUITY_L.csv")
        if os.path.exists(cache_path):
            content = open(cache_path, "rb").read()
        else:
            logger.info("Downloading EQUITY_L.csv ...")
            resp = requests.get(EQUITY_LIST_URL, headers=HTTP_HEADERS, timeout=30)
            resp.raise_for_status()
            content = resp.content
            with open(cache_path, "wb") as f:
                f.write(content)

        df = pd.read_csv(io.BytesIO(content))
        mapping: dict[str, str] = {}
        sym_col = next((c for c in df.columns if "SYMBOL" in c.upper()), None)
        name_col = next(
            (c for c in df.columns if "NAME" in c.upper() and "COMPANY" in c.upper()),
            None,
        )
        if sym_col and name_col:
            for _, row in df.iterrows():
                if pd.notna(row[sym_col]) and pd.notna(row[name_col]):
                    mapping[str(row[name_col]).strip()] = str(row[sym_col]).strip()
        logger.info("EQUITY_L.csv: %d name→symbol pairs", len(mapping))
        return mapping

    def _download_delisted_companies(self) -> dict[str, str]:
        """Download NSE delisted companies list."""
        cache_path = os.path.join(self.cache_dir, "delisted_companies.xlsx")
        if os.path.exists(cache_path):
            content = open(cache_path, "rb").read()
        else:
            logger.info("Downloading delisted companies list ...")
            resp = requests.get(DELISTED_URL, headers=HTTP_HEADERS, timeout=30)
            resp.raise_for_status()
            content = resp.content
            with open(cache_path, "wb") as f:
                f.write(content)

        df = pd.read_excel(io.BytesIO(content))
        mapping: dict[str, str] = {}
        sym_col = next((c for c in df.columns if "symbol" in c.lower()), None)
        name_col = next(
            (c for c in df.columns if "name" in c.lower() and "company" in c.lower()),
            None,
        )
        if not name_col:
            name_col = next((c for c in df.columns if "name" in c.lower()), None)
        if sym_col and name_col:
            for _, row in df.iterrows():
                if pd.notna(row[sym_col]) and pd.notna(row[name_col]):
                    mapping[str(row[name_col]).strip()] = str(row[sym_col]).strip()
        logger.info("Delisted companies: %d name→symbol pairs", len(mapping))
        return mapping

    def _download_nifty500_current(self) -> dict[str, str]:
        """Download current NIFTY500 constituents from niftyindices.com."""
        cache_path = os.path.join(self.cache_dir, "nifty500_current.csv")
        if os.path.exists(cache_path):
            content = open(cache_path, "rb").read()
        else:
            logger.info("Downloading current NIFTY500 constituents ...")
            resp = requests.get(NIFTY500_CURRENT_URL, headers=HTTP_HEADERS, timeout=30)
            resp.raise_for_status()
            content = resp.content
            with open(cache_path, "wb") as f:
                f.write(content)

        df = pd.read_csv(io.BytesIO(content))
        mapping: dict[str, str] = {}
        sym_col = next((c for c in df.columns if "symbol" in c.lower()), None)
        name_col = next(
            (c for c in df.columns if "company" in c.lower() and "name" in c.lower()),
            None,
        )
        if sym_col and name_col:
            for _, row in df.iterrows():
                if pd.notna(row[sym_col]) and pd.notna(row[name_col]):
                    mapping[str(row[name_col]).strip()] = str(row[sym_col]).strip()
        logger.info("NIFTY500 current: %d name→symbol pairs", len(mapping))
        return mapping

    def _build_comprehensive_name_map(
        self,
        base_map: dict[str, str],
        unresolved_names: set[str],
    ) -> dict[str, str]:
        """Enhance name→symbol map using additional sources and fuzzy matching.

        Three resolution passes:
        1. Exact match from additional NSE data sources.
        2. Normalized exact match (strip suffixes, case-fold).
        3. Fuzzy match via rapidfuzz (score >= 90).
        """
        enhanced = dict(base_map)
        remaining = set(unresolved_names)

        # --- Pass 1: Additional data sources (exact match) ---
        additional_sources: dict[str, str] = {}
        for fetch_fn, label in [
            (self._download_equity_list, "EQUITY_L"),
            (self._download_delisted_companies, "delisted"),
            (self._download_nifty500_current, "nifty500_current"),
        ]:
            try:
                source_map = fetch_fn()
                additional_sources.update(source_map)
            except Exception as e:
                logger.warning("Failed to fetch %s: %s", label, e)

        for name in list(remaining):
            if name in additional_sources:
                enhanced[name] = additional_sources[name]
                remaining.discard(name)

        logger.info(
            "After additional sources (exact): %d resolved, %d remaining",
            len(unresolved_names) - len(remaining),
            len(remaining),
        )

        # --- Pass 2: Normalized exact match ---
        norm_lookup: dict[str, str] = {}  # normalized_name -> symbol
        all_reference = {**additional_sources, **enhanced}
        for ref_name, symbol in all_reference.items():
            norm = _normalize_name(ref_name)
            if norm and norm not in norm_lookup:
                norm_lookup[norm] = symbol

        resolved_by_norm = 0
        for name in list(remaining):
            norm = _normalize_name(name)
            if norm in norm_lookup:
                enhanced[name] = norm_lookup[norm]
                remaining.discard(name)
                resolved_by_norm += 1

        logger.info(
            "After normalization: %d resolved, %d remaining",
            resolved_by_norm,
            len(remaining),
        )

        # --- Pass 3: Fuzzy matching ---
        if remaining:
            enhanced, remaining = self._fuzzy_resolve(enhanced, remaining, norm_lookup)

        logger.info(
            "Final: %d total mappings, %d still unresolved",
            len(enhanced),
            len(remaining),
        )
        return enhanced

    def _fuzzy_resolve(
        self,
        enhanced: dict[str, str],
        remaining: set[str],
        norm_lookup: dict[str, str],
        threshold: int = 90,
    ) -> tuple[dict[str, str], set[str]]:
        """Resolve remaining names via fuzzy matching against normalized reference."""
        try:
            from rapidfuzz import fuzz, process
        except ImportError:
            logger.warning(
                "rapidfuzz not installed — skipping fuzzy matching. "
                "Install with: pip install marketdata[historical]"
            )
            return enhanced, remaining

        ref_names = list(norm_lookup.keys())
        resolved_count = 0
        still_unresolved: set[str] = set()

        for name in remaining:
            norm = _normalize_name(name)
            if not norm:
                still_unresolved.add(name)
                continue

            result = process.extractOne(
                norm,
                ref_names,
                scorer=fuzz.token_sort_ratio,
                score_cutoff=threshold,
            )
            if result is not None:
                match_name, score, _ = result
                enhanced[name] = norm_lookup[match_name]
                resolved_count += 1
                logger.debug(
                    "Fuzzy: '%s' -> '%s' (symbol=%s, score=%d)",
                    name,
                    match_name,
                    norm_lookup[match_name],
                    score,
                )
            else:
                still_unresolved.add(name)

        logger.info(
            "Fuzzy matching: %d resolved (threshold=%d), %d still unresolved",
            resolved_count,
            threshold,
            len(still_unresolved),
        )
        return enhanced, still_unresolved
