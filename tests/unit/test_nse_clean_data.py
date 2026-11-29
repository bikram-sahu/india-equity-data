"""Unit tests for the NSE clean-data layer (no network, no database)."""

import io
import zipfile
from datetime import date

import numpy as np
import pandas as pd
import pytest

from marketdata.nse.build import link_runs
from marketdata.nse.membership import _group_runs, check_derivation
from marketdata.nse.parsers import (
    parse_bhavcopy,
    parse_corporate_actions,
    parse_purpose,
    parse_symbol_changes,
)
from marketdata.nse.read import adjustment_factors


def _zip(name: str, content: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, content)
    return buf.getvalue()


class TestBhavcopy:
    CLASSIC = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,TOTALTRADES,ISIN,\n"
        "TATASTEEL,EQ,98.1,102,97.15,100.35,100.2,959.4,137156107,13644336927.1,28-JUL-2022,628262,INE081A01012,\n"
        "SOMEBOND,N1,100,100,100,100,100,100,1,100,28-JUL-2022,1,INE000000001,\n"
    )
    UDIFF = (
        "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,"
        "StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,"
        "SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,"
        "Rsvd1,Rsvd2,Rsvd3,Rsvd4\n"
        "2025-11-26,2025-11-26,CM,NSE,STK,2885,INE002A01018,RELIANCE,EQ,,,,,RELIANCE IND,1542.3,1571.6,"
        "1540.5,1569.9,1569.6,1539.7,,1569.9,,,14054299,21966590000,285274,F1,1,,,,,\n"
        "2025-11-26,2025-11-26,CM,NSE,STK,1,INE041025011,EMBASSY,RR,,,,,EMBASSY REIT,400,405,399,402,402,"
        "401,,402,,,100,40200,10,F1,1,,,,,\n"
    )

    def test_classic_format_keeps_equity_series(self):
        df = parse_bhavcopy(_zip("cm28JUL2022bhav.csv", self.CLASSIC))
        assert df["symbol"].tolist() == ["TATASTEEL"]
        row = df.iloc[0]
        assert row["date"] == date(2022, 7, 28)
        assert row["close"] == 100.35 and row["prev_close"] == 959.4  # actual, not adjusted
        assert row["isin"] == "INE081A01012"

    def test_classic_two_digit_year(self):
        csv = self.CLASSIC.replace("28-JUL-2022", "13-Jul-20")
        assert parse_bhavcopy(_zip("x.csv", csv))["date"].iloc[0] == date(2020, 7, 13)

    def test_udiff_format_includes_reit_units(self):
        df = parse_bhavcopy(_zip("BhavCopy.csv", self.UDIFF))
        assert df["symbol"].tolist() == ["RELIANCE", "EMBASSY"]
        assert df["date"].iloc[0] == date(2025, 11, 26)
        assert df["volume"].iloc[0] == 14054299


class TestCorporateActionsFile:
    HEADER = (
        "SERIES,SYMBOL,SECURITY,RECORD_DT,BC_STRT_DT,BC_END_DT,EX_DT,ND_STRT_DT,ND_END_DT,PURPOSE\n"
    )

    def test_old_date_format_and_unquoted_comma(self):
        csv = (
            self.HEADER + "EQ,ABC,Abc Ltd,05/08/2022, , ,04/08/2022, , ,INT DIV-RS 5,SPL DIV-RS 3\n"
        )
        df = parse_corporate_actions(csv.encode())
        assert df.iloc[0]["ex_date"] == date(2022, 8, 4)
        assert df.iloc[0]["purpose"] == "INT DIV-RS 5,SPL DIV-RS 3"

    def test_iso_date_format(self):
        csv = self.HEADER + "EQ,HDFCAMC,HDFC AMC,2025-11-26,,,2025-11-26,,,BONUS 1:1\n"
        assert parse_corporate_actions(csv.encode()).iloc[0]["ex_date"] == date(2025, 11, 26)

    def test_debt_series_dropped_and_empty_file(self):
        csv = self.HEADER + "N1,1003SCL32,Sammaan,2025-12-04,,,2025-12-04,,,INTEREST PAYMENT\n"
        assert parse_corporate_actions(csv.encode()).empty
        assert parse_corporate_actions(b"").empty

    def test_symbol_changes(self):
        csv = b"NAME OF THE COMPANY,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE\nETERNAL LIMITED,ZOMATO,ETERNAL,09-APR-2025\n"
        df = parse_symbol_changes(csv)
        assert df.iloc[0][["old_symbol", "new_symbol", "effective_date"]].tolist() == [
            "ZOMATO",
            "ETERNAL",
            date(2025, 4, 9),
        ]


@pytest.mark.parametrize(
    "purpose, expected",
    [
        ("FVSPLT FRM RS 10 TO RE 1", [("split", 0.1, 0.0)]),
        ("FV SPLT FRM RS 10 TO 1", [("split", 0.1, 0.0)]),
        (
            "FACE VALUE SPLIT (SUB-DIVISION) - FROM RS 10/- PER SHARE TO RS 2/- PER SHARE",
            [("split", 0.2, 0.0)],
        ),
        ("FV CONSOLIDATION FRM RS 1 TO RS 10", [("split", 10.0, 0.0)]),
        ("BONUS 1:1", [("bonus", 0.5, 0.0)]),
        ("BONUS 3:2", [("bonus", 0.4, 0.0)]),
        ("INTDIV - RS 3.65 PER SH", [("dividend", 1.0, 3.65)]),
        ("AGM/DIV - RS 4 PER SH", [("dividend", 1.0, 4.0)]),
        ("DIV - RS 2,50 PER SH", [("dividend", 1.0, 2.5)]),
        (
            "INTERIM DIVIDEND - RS 5 PER SHARE AND SPECIAL DIVIDEND - RS 10 PER SHARE",
            [("dividend", 1.0, 15.0)],
        ),
        ("DIVIDEND 150%", [("dividend", 1.0, 0.0)]),
        ("ANNUAL GENERAL MEETING", []),
        # spellings NSE actually used, which were missed before
        ("FVSPLT FRM RS 10TO RS 2", [("split", 0.2, 0.0)]),
        ("FV SPLT FRM RS10TO RS2", [("split", 0.2, 0.0)]),
        ("BON 1:1/SPLIT RS.10TORS.2", [("split", 0.2, 0.0), ("bonus", 0.5, 0.0)]),
        ("BONUS 1:4/SPLT RS10 TO RS5", [("split", 0.5, 0.0), ("bonus", 0.8, 0.0)]),
    ],
)
def test_parse_purpose(purpose, expected):
    got = [(t.kind, round(t.price_factor, 4), t.cash) for t in parse_purpose(purpose)]
    assert got == expected


def test_parse_purpose_flags_estimated_kinds():
    (rights,) = parse_purpose("RIGHTS 1:15 @ PREMIUM RS 2462/-")
    assert rights.kind == "rights" and rights.needs_price and rights.rights_ratio == (1.0, 15.0)
    (dem,) = parse_purpose("DEMERGER")
    assert dem.kind == "demerger" and dem.needs_price


class TestLinkRuns:
    @staticmethod
    def runs(rows):
        return pd.DataFrame(rows, columns=["symbol", "issuer", "first_date", "last_date"])

    @staticmethod
    def changes(rows=()):
        return pd.DataFrame(list(rows), columns=["old_symbol", "new_symbol", "effective_date"])

    def test_rename_from_symbol_change_file(self):
        r = self.runs(
            [
                ("ZOMATO", "INE758T", date(2021, 7, 23), date(2025, 4, 8)),
                ("ETERNAL", "INE758T", date(2025, 4, 9), date(2026, 11, 27)),
            ]
        )
        out = link_runs(r, self.changes([("ZOMATO", "ETERNAL", date(2025, 4, 9))]))
        assert out["security_id"].nunique() == 1

    def test_rename_missing_from_file_linked_by_issuer_and_contiguity(self):
        r = self.runs(
            [
                ("OCLINDIA", "INE00R7", date(2018, 12, 21), date(2019, 1, 4)),
                ("DALBHARAT", "INE00R7", date(2019, 1, 7), date(2026, 11, 27)),
            ]
        )
        assert link_runs(r, self.changes())["security_id"].nunique() == 1

    def test_symbol_reused_by_another_issuer_is_a_new_security(self):
        r = self.runs(
            [
                ("XYZ", "INE111A", date(2016, 1, 1), date(2018, 1, 1)),
                ("XYZ", "INE999Z", date(2022, 1, 1), date(2026, 1, 1)),
            ]
        )
        assert link_runs(r, self.changes())["security_id"].nunique() == 2

    def test_split_keeps_the_same_security(self):
        # TATASTEEL's ISIN changed after its 2022 split, but the issuer prefix did not
        r = self.runs([("TATASTEEL", "INE081A", date(2016, 1, 1), date(2026, 11, 27))])
        assert link_runs(r, self.changes())["security_id"].tolist() == ["INE081A"]


class TestAdjustmentFactors:
    px = pd.DataFrame(
        {
            "security_id": ["S"] * 4,
            "date": [date(2022, 7, 26), date(2022, 7, 27), date(2022, 7, 28), date(2022, 7, 29)],
            "close": [950.0, 959.4, 100.35, 107.6],
        }
    )

    def test_split_scales_only_earlier_prices(self):
        ev = pd.DataFrame(
            [
                {
                    "security_id": "S",
                    "ex_date": date(2022, 7, 28),
                    "kind": "split",
                    "price_factor": 0.1,
                    "cash": 0.0,
                }
            ]
        )
        f = adjustment_factors(self.px, ev, "split")
        np.testing.assert_allclose(f, [0.1, 0.1, 1.0, 1.0])

    def test_total_return_adds_dividends_split_ignores_them(self):
        ev = pd.DataFrame(
            [
                {
                    "security_id": "S",
                    "ex_date": date(2022, 7, 29),
                    "kind": "dividend",
                    "price_factor": 1.0,
                    "cash": 10.035,
                }
            ]
        )
        np.testing.assert_allclose(adjustment_factors(self.px, ev, "split"), [1, 1, 1, 1])
        # 1 - 10.035 / 100.35 (close before the ex-date) = 0.9
        np.testing.assert_allclose(adjustment_factors(self.px, ev, "total"), [0.9, 0.9, 0.9, 1.0])


class TestMembershipHelpers:
    def test_coverage_runs_split_on_source_change(self):
        seg = [
            (date(2022, 1, 31), frozenset(), "nse_monthly_pdf", "monthly"),
            (date(2022, 2, 28), frozenset(), "nse_monthly_pdf", "monthly"),
            (date(2022, 3, 31), frozenset(), "niftyindices_list", "daily"),
        ]
        runs = _group_runs(seg)
        assert [r[1] for r in runs] == [
            ("nse_monthly_pdf", "monthly"),
            ("niftyindices_list", "daily"),
        ]

    def test_derivation_check(self):
        d = date(2020, 1, 31)
        a, b = frozenset({"A", "B"}), frozenset({"C"})
        lists = {
            "NIFTY50": [(d, a, "nse_monthly_pdf", "monthly")],
            "NIFTYNEXT50": [(d, b, "nse_monthly_pdf", "monthly")],
            "NIFTY100": [(d, a | b | {"DVR"}, "nse_monthly_pdf", "monthly")],
        }
        assert check_derivation(lists) == {"dates_checked": 1, "mismatches": [(d, 1)]}


def test_members_named_by_symbol_on_label_date():
    """A renamed member keeps one name across a backtest (TATAMOTORS -> TMPV)."""
    from marketdata.nse.read import CleanMarketData

    class Fake(CleanMarketData):
        def __init__(self):
            pass

        def coverage(self, index_name):
            return pd.DataFrame(
                {"covered_from": [date(2015, 1, 1)], "covered_to": [date(2026, 12, 31)]}
            )

        def _read(self, sql, **params):
            if "FROM index_membership" in sql:
                return pd.DataFrame({"security_id": ["INE155A"], "symbol": ["TATAMOTORS"]})
            as_of = params["as_of"]
            sym = "TMPV" if as_of >= date(2025, 10, 24) else "TATAMOTORS"
            return pd.DataFrame({"security_id": ["INE155A"], "symbol": [sym]})

    md = Fake()
    assert md.members("NIFTY50", "2024-06-30", label="symbol") == ["TATAMOTORS"]
    assert md.members("NIFTY50", "2024-06-30", label="symbol", label_as_of="2025-12-31") == ["TMPV"]


class TestLinkRunsSameIsin:
    def test_identical_isin_links_across_a_long_gap(self):
        runs = pd.DataFrame(
            [
                (
                    "INDINFR",
                    "INE790Z",
                    date(2018, 5, 14),
                    date(2024, 8, 29),
                    "INE790Z23019",
                    "INE790Z23019",
                ),
                (
                    "INTERISE",
                    "INE790Z",
                    date(2025, 3, 25),
                    date(2025, 9, 16),
                    "INE790Z23019",
                    "INE790Z23019",
                ),
            ],
            columns=["symbol", "issuer", "first_date", "last_date", "isin_first", "isin_last"],
        )
        changes = pd.DataFrame(columns=["old_symbol", "new_symbol", "effective_date"])
        assert link_runs(runs, changes)["security_id"].nunique() == 1

    def test_different_isin_after_long_gap_stays_separate(self):
        runs = pd.DataFrame(
            [
                (
                    "OLDCO",
                    "INE111A",
                    date(2016, 1, 1),
                    date(2018, 1, 1),
                    "INE111A01011",
                    "INE111A01011",
                ),
                (
                    "NEWCO",
                    "INE111A",
                    date(2020, 1, 1),
                    date(2021, 1, 1),
                    "INE111A01029",
                    "INE111A01029",
                ),
            ],
            columns=["symbol", "issuer", "first_date", "last_date", "isin_first", "isin_last"],
        )
        changes = pd.DataFrame(columns=["old_symbol", "new_symbol", "effective_date"])
        assert link_runs(runs, changes)["security_id"].nunique() == 2


class TestMembershipResolution:
    """Members are matched by overlap with the whole interval, not its start date."""

    def build(self, monkeypatch, lists, symbols, securities):
        from marketdata.nse import membership

        def fake_read(sm, sql, **params):
            if "FROM security_symbols" in sql:
                return pd.DataFrame(
                    symbols, columns=["security_id", "symbol", "valid_from", "valid_to"]
                )
            if "FROM securities" in sql:
                return pd.DataFrame(securities, columns=["security_id", "last_date"])
            raise AssertionError(sql)

        monkeypatch.setattr(membership, "_read", fake_read)
        return membership.build_membership(None, lists)

    def test_member_since_before_price_history_is_kept(self, monkeypatch):
        lists = {
            "NIFTY500": [
                (
                    date(2010, 1, 1),
                    frozenset({"RELIANCE", "OLDCO"}),
                    "nse_events_reconstructed",
                    "changes",
                ),
                (date(2012, 1, 1), frozenset({"RELIANCE"}), "nse_events_reconstructed", "changes"),
                (
                    date(2015, 12, 20),
                    frozenset({"RELIANCE"}),
                    "nse_events_reconstructed",
                    "changes",
                ),
                (date(2016, 1, 31), frozenset({"RELIANCE"}), "nse_monthly_pdf", "monthly"),
            ]
        }
        df, cov, unresolved = self.build(
            monkeypatch,
            lists,
            [("INE002A", "RELIANCE", date(2016, 1, 1), date(2026, 11, 27))],
            [("INE002A", date(2026, 11, 27))],
        )
        assert df["security_id"].tolist() == ["INE002A"]
        assert df["valid_from"].iloc[0] == date(2016, 1, 1)  # clipped to price history
        assert cov["covered_from"].min() == date(2016, 1, 1)
        assert "OLDCO" not in unresolved.get("NIFTY500", [])  # ended before prices: skipped

    def test_membership_ends_when_the_stock_stops_trading(self, monkeypatch):
        lists = {
            "NIFTY50": [
                (date(2023, 6, 30), frozenset({"HDFC"}), "nse_monthly_pdf", "monthly"),
                (date(2023, 7, 31), frozenset({"LTIM"}), "nse_monthly_pdf", "monthly"),
            ]
        }
        df, _, _ = self.build(
            monkeypatch,
            lists,
            [
                ("INE001A", "HDFC", date(2016, 1, 1), date(2023, 7, 12)),
                ("INE214T", "LTIM", date(2016, 1, 1), date(2026, 11, 27)),
            ],
            [("INE001A", date(2023, 7, 12)), ("INE214T", date(2026, 11, 27))],
        )
        hdfc = df[df["symbol"] == "HDFC"].iloc[0]
        assert hdfc["valid_to"] == date(2023, 7, 12)


def test_inference_factors_cover_standard_ratios():
    from marketdata.nse.build import BONUS_FACTORS, SPLIT_FACTORS, _nearest

    assert {0.1, 0.2, 0.5, 10.0} <= set(SPLIT_FACTORS)
    assert _nearest(532.0 / 2809.85, SPLIT_FACTORS)[0] == 0.2  # SHRIRAMFIN, Jan 2025
    f, d = _nearest(340.4 / 512.6, BONUS_FACTORS)  # HINDPETRO bonus 1:2, Jul 2017
    assert round(f, 4) == 0.6667 and d < 0.06


def test_scope_windows():
    from marketdata.nse.validate import HISTORY_START, Scope

    full = Scope.full(date(2026, 11, 29))
    inc = Scope.incremental(date(2026, 11, 29))
    assert full.since == HISTORY_START and full.mode == "full"
    assert inc.since == date(2026, 11, 19) and inc.mode == "incremental"


def test_failing_check_is_reported_not_raised(monkeypatch):
    from marketdata.nse import validate

    def boom(sm, sc):
        raise RuntimeError("db down")

    for name in [n for n in dir(validate) if n.startswith("check_")]:
        monkeypatch.setattr(validate, name, boom)
    checks = validate.run_all(None, date(2026, 11, 29))
    assert checks and all(c.status == "fail" and "db down" in c.message for c in checks[:-1])
