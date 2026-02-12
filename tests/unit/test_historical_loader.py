"""Unit tests for historical_loader — no DB, no network (mocked HTTP)."""

import io
import zipfile

import pandas as pd

from marketdata.universe.historical_loader import (
    HistoricalLoader,
    _extract_table_columns,
    _identify_index,
    _month_keys,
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
    def test_default_range(self):
        keys = _month_keys()
        assert keys[0] == "Apr2013"
        assert keys[-1] == "Mar2022"

    def test_count(self):
        keys = _month_keys()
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
        csv_50 = "Symbol,Security Name\nRELIANCE,Reliance Industries Ltd.\nTCS,Tata Consultancy Services Ltd.\n"
        csv_500 = "Symbol,Security Name\nRELIANCE,Reliance Industries Ltd.\nINFY,Infosys Ltd.\nHDFCBANK,HDFC Bank Ltd.\n"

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
        assert len(snapshots["NIFTY50"][ts]) == 2
        assert len(snapshots["NIFTY500"][ts]) == 3
        assert "RELIANCE" in name_to_symbol.values()
