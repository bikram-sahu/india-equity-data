"""Unit tests for historical_loader — no DB, no network (mocked HTTP)."""

import calendar
import io
import zipfile
from datetime import date, timedelta
from unittest.mock import patch

import pandas as pd
import pytest

from marketdata.universe.historical_loader import (
    HistoricalLoader,
    _extract_table_columns,
    _identify_index,
    _month_keys,
    _normalize_name,
    _parse_tabular_file,
)

# ── Helpers ──────────────────────────────────────────────────


def _make_events_xls(events: list[dict]) -> bytes:
    """Create a minimal IndexInclExcl.xls in memory."""
    df = pd.DataFrame(events)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="NIFTY 500", index=False)
    return buf.getvalue()


def _make_zip_with_csv(filename: str, csv_content: str) -> bytes:
    """Create a ZIP containing a single CSV file."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(filename, csv_content)
    return buf.getvalue()


def _make_zip_with_multiple_csvs(files: dict[str, str]) -> bytes:
    """Create a ZIP containing multiple CSV files."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for filename, content in files.items():
            zf.writestr(filename, content)
    return buf.getvalue()


# ── Tests ────────────────────────────────────────────────────


class TestMonthKeys:
    def test_default_range_runs_to_last_full_month(self):
        keys = _month_keys()
        last = date.today().replace(day=1) - timedelta(days=1)
        assert keys[0] == "Apr2013"
        assert keys[-1] == f"{calendar.month_abbr[last.month]}{last.year}"

    def test_explicit_end(self):
        keys = _month_keys(end=(2022, 3))
        # Apr 2013 to Mar 2022 = 9 years = 108 months
        assert len(keys) == 108

    def test_custom_range(self):
        keys = _month_keys(start=(2020, 1), end=(2020, 3))
        assert keys == ["Jan2020", "Feb2020", "Mar2020"]


class TestIdentifyIndex:
    def test_nifty500(self):
        assert _identify_index("NIFTY 500 weightage.pdf") == "NIFTY500"

    def test_nifty50(self):
        assert _identify_index("nifty 50 market cap.csv") == "NIFTY50"

    def test_nifty100(self):
        assert _identify_index("NIFTY 100 data.pdf") == "NIFTY100"

    def test_midcap150(self):
        assert _identify_index("nifty midcap 150 report.pdf") == "NIFTYMIDCAP150"

    def test_unknown(self):
        assert _identify_index("random_file.pdf") is None

    def test_nifty500_before_nifty50(self):
        """'nifty 500' should NOT match 'nifty 50' — longer patterns first."""
        assert _identify_index("nifty 500.pdf") == "NIFTY500"

    @pytest.mark.parametrize(
        "filename, expected",
        [
            # niftyindices.com names since 2017 use underscores
            ("NIFTY_50_Feb2021.pdf", "NIFTY50"),
            ("NIFTY_100_Feb2021.pdf", "NIFTY100"),
            ("NIFTY_500_Feb2021.pdf", "NIFTY500"),
            ("NIFTY_Next_50_Jun2024.pdf", "NIFTYNEXT50"),
            ("nifty50_Feb2016.pdf", "NIFTY50"),
        ],
    )
    def test_underscore_file_names(self, filename, expected):
        assert _identify_index(filename) == expected

    @pytest.mark.parametrize(
        "filename",
        [
            "NIFTY50_Value_20_Feb2021.pdf",
            "NIFTY100_Liquid_15_Feb2021.pdf",
            "NIFTY_50_Equal_Weight_Jun2024.pdf",
            "NIFTY500_Multicap_50_25_25_Feb2021.pdf",
        ],
    )
    def test_strategy_indices_are_not_the_parent_index(self, filename):
        """These 20/15-stock files were stored as NIFTY50/NIFTY100 snapshots."""
        assert _identify_index(filename) is None


class TestExtractTableColumns:
    def test_finds_symbol_and_security_name(self):
        table = [["Symbol", "Security Name", "Industry", "Close Price"]]
        cols = _extract_table_columns(table)
        assert cols["symbol"] == 0
        assert cols["security_name"] == 1

    def test_case_insensitive(self):
        table = [["SYMBOL", "SECURITY NAME", "INDUSTRY"]]
        cols = _extract_table_columns(table)
        assert "symbol" in cols
        assert "security_name" in cols

    def test_empty_table(self):
        assert _extract_table_columns([]) == {}
        assert _extract_table_columns(None) == {}


class TestParseEventsDatefirst:
    """Verify DD-MM-YYYY parsing with dayfirst=True."""

    def test_dayfirst_parsing(self, tmp_path):
        events = [
            {
                "Scrip Name": "Test Company Ltd.",
                "Description": "Inclusion into Index",
                "Event Date": "01-08-1998",
            },
        ]
        xls_bytes = _make_events_xls(events)
        xls_path = tmp_path / "IndexInclExcl.xlsx"
        xls_path.write_bytes(xls_bytes)

        loader = HistoricalLoader(cache_dir=str(tmp_path))
        loader._incl_excl_path = str(xls_path)
        df = loader._parse_events()

        # dayfirst=True: "01-08-1998" → Aug 1, not Jan 8
        assert df.iloc[0]["date"] == pd.Timestamp("1998-08-01")

    def test_actions(self, tmp_path):
        events = [
            {
                "Scrip Name": "Company A",
                "Description": "Inclusion into Index",
                "Event Date": "01-08-1998",
            },
            {
                "Scrip Name": "Company B",
                "Description": "Exclusion from Index",
                "Event Date": "02-08-1998",
            },
        ]
        xls_bytes = _make_events_xls(events)
        xls_path = tmp_path / "IndexInclExcl.xlsx"
        xls_path.write_bytes(xls_bytes)

        loader = HistoricalLoader(cache_dir=str(tmp_path))
        loader._incl_excl_path = str(xls_path)
        df = loader._parse_events()

        assert df.iloc[0]["action"] == "add"
        assert df.iloc[1]["action"] == "remove"


class TestNamesFromTabularCsv:
    def test_csv_with_symbol_and_security_name(self):
        csv = "Symbol,Security Name,Industry\nRELIANCE,Reliance Industries Ltd.,Oil\nTCS,Tata Consultancy Services Ltd.,IT\n"
        rows = _parse_tabular_file(csv.encode(), "nifty500.csv")
        symbols = {r["symbol"] for r in rows if "symbol" in r}
        names = {r["security_name"] for r in rows if "security_name" in r}
        assert "RELIANCE" in symbols
        assert "TCS" in symbols
        assert "Reliance Industries Ltd." in names


class TestNameToSymbolMapping:
    def test_mapping_from_csv(self):
        csv = "Symbol,Security Name,Industry\nRELIANCE,Reliance Industries Ltd.,Oil\nINFY,Infosys Ltd.,IT\n"
        rows = _parse_tabular_file(csv.encode(), "nifty500.csv")
        mapping = {
            r["security_name"]: r["symbol"]
            for r in rows
            if "symbol" in r and "security_name" in r
        }
        assert mapping["Reliance Industries Ltd."] == "RELIANCE"
        assert mapping["Infosys Ltd."] == "INFY"


class TestMultiIndexExtraction:
    """Verify that multiple indices are extracted from a single ZIP."""

    def test_multi_index_from_zip(self):
        def csv(n):
            # Full-size lists: shorter ones are rejected as parsing errors
            rows = ["RELIANCE,Reliance Industries Ltd."] + [f"S{i},Company {i} Ltd." for i in range(n - 1)]
            return "Symbol,Security Name\n" + "\n".join(rows) + "\n"

        csv_50, csv_500 = csv(50), csv(500)

        files = {
            "NIFTY 50 weightage.csv": csv_50,
            "NIFTY 500 weightage.csv": csv_500,
        }
        zip_bytes = _make_zip_with_multiple_csvs(files)

        loader = HistoricalLoader()
        snapshots: dict = {}
        name_to_symbol: dict = {}
        ts = pd.Timestamp("2020-01-01")

        loader._process_zip(zip_bytes, ts, snapshots, name_to_symbol)

        assert "NIFTY50" in snapshots
        assert "NIFTY500" in snapshots
        assert len(snapshots["NIFTY50"][ts]) == 50
        assert len(snapshots["NIFTY500"][ts]) == 500
        assert "RELIANCE" in name_to_symbol.values()


# ── Name normalization tests ────────────────────────────────


class TestNormalizeName:
    def test_strips_ltd_dot(self):
        assert _normalize_name("Reliance Industries Ltd.") == "reliance industries"

    def test_strips_limited(self):
        assert _normalize_name("Infosys Limited") == "infosys"

    def test_strips_old_suffix(self):
        assert _normalize_name("Tata Motors (Old)") == "tata motors"

    def test_strips_delisted(self):
        assert _normalize_name("XYZ Corp-Delisted") == "xyz"

    def test_strips_erstwhile(self):
        assert _normalize_name("ABC Ltd. (Erstwhile)") == "abc"

    def test_preserves_meaningful_content(self):
        assert _normalize_name("HDFC Bank") == "hdfc bank"

    def test_collapses_whitespace(self):
        assert _normalize_name("  Reliance   Industries  ") == "reliance industries"

    def test_empty_string(self):
        assert _normalize_name("") == ""

    def test_just_suffix(self):
        assert _normalize_name("Ltd.") == ""


# ── Comprehensive name map tests ────────────────────────────


class TestComprehensiveNameMap:
    def test_exact_match_from_additional_source(self):
        loader = HistoricalLoader()
        base_map = {"Known Company Ltd.": "KNOWN"}
        unresolved = {"New Company Ltd."}

        with (
            patch.object(
                loader, "_download_equity_list",
                return_value={"New Company Ltd.": "NEWCO"},
            ),
            patch.object(loader, "_download_delisted_companies", return_value={}),
            patch.object(loader, "_download_nifty500_current", return_value={}),
        ):
            result = loader._build_comprehensive_name_map(base_map, unresolved)

        assert result["New Company Ltd."] == "NEWCO"
        assert result["Known Company Ltd."] == "KNOWN"

    def test_normalized_match(self):
        loader = HistoricalLoader()
        base_map = {"Reliance Industries Limited": "RELIANCE"}
        unresolved = {"Reliance Industries Ltd."}

        with (
            patch.object(loader, "_download_equity_list", return_value={}),
            patch.object(loader, "_download_delisted_companies", return_value={}),
            patch.object(loader, "_download_nifty500_current", return_value={}),
        ):
            result = loader._build_comprehensive_name_map(base_map, unresolved)

        assert result["Reliance Industries Ltd."] == "RELIANCE"

    def test_failed_source_does_not_crash(self):
        loader = HistoricalLoader()
        base_map = {"A": "SYM_A"}
        unresolved = {"B"}

        with (
            patch.object(
                loader, "_download_equity_list",
                side_effect=Exception("Network error"),
            ),
            patch.object(loader, "_download_delisted_companies", return_value={}),
            patch.object(loader, "_download_nifty500_current", return_value={}),
        ):
            result = loader._build_comprehensive_name_map(base_map, unresolved)

        assert "B" not in result
        assert result["A"] == "SYM_A"


# ── Fuzzy resolve tests ─────────────────────────────────────


class TestFuzzyResolve:
    def test_fuzzy_match_above_threshold(self):
        loader = HistoricalLoader()
        enhanced: dict = {}
        remaining = {"reliance industrie"}
        norm_lookup = {"reliance industries": "RELIANCE"}

        result_map, still_unresolved = loader._fuzzy_resolve(
            enhanced, remaining, norm_lookup, threshold=85
        )
        assert result_map.get("reliance industrie") == "RELIANCE"
        assert len(still_unresolved) == 0

    def test_fuzzy_no_match_below_threshold(self):
        loader = HistoricalLoader()
        enhanced: dict = {}
        remaining = {"completely different name"}
        norm_lookup = {"reliance industries": "RELIANCE"}

        result_map, still_unresolved = loader._fuzzy_resolve(
            enhanced, remaining, norm_lookup, threshold=90
        )
        assert "completely different name" in still_unresolved

    def test_fuzzy_graceful_without_rapidfuzz(self):
        loader = HistoricalLoader()
        enhanced = {"A": "SYM_A"}
        remaining = {"B"}
        norm_lookup = {"b company": "SYM_B"}

        with patch.dict(
            "sys.modules",
            {"rapidfuzz": None, "rapidfuzz.fuzz": None, "rapidfuzz.process": None},
        ):
            result_map, still_unresolved = loader._fuzzy_resolve(
                enhanced, remaining, norm_lookup
            )
        assert "B" in still_unresolved
        assert result_map == {"A": "SYM_A"}


class TestSnapshotSizeCheck:
    def test_short_list_for_known_index_is_skipped(self):
        csv = "Symbol,Security Name\n" + "\n".join(f"S{i},Co {i}" for i in range(20))
        zip_bytes = _make_zip_with_csv("NIFTY_50_Feb2021.csv", csv)
        snaps, names = {}, {}
        HistoricalLoader()._process_zip(zip_bytes, pd.Timestamp("2021-02-01"), snaps, names)
        assert "NIFTY50" not in snaps

    def test_full_list_is_kept(self):
        csv = "Symbol,Security Name\n" + "\n".join(f"S{i},Co {i}" for i in range(50))
        zip_bytes = _make_zip_with_csv("NIFTY_50_Feb2021.csv", csv)
        snaps, names = {}, {}
        HistoricalLoader()._process_zip(zip_bytes, pd.Timestamp("2021-02-01"), snaps, names)
        assert len(snaps["NIFTY50"][pd.Timestamp("2021-02-01")]) == 50
