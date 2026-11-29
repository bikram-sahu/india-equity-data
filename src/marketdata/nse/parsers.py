"""Parse NSE archive files into normalised DataFrames.

Bhavcopy: official end-of-day prices as actually traded (not adjusted), with
ISIN. Two formats: the classic ``cmDDMONYYYYbhav.csv`` (to 5 Jul 2024) and
UDiFF (from 8 Jul 2024).

Corporate actions: the ``Bc`` file in the daily PR archive, with ex-date and
a free-text purpose such as "FVSPLT FRM RS 10 TO RE 1" or "BONUS 1:1".
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass

import pandas as pd

# Series kept: equity normal (EQ), trade-for-trade (BE, BZ), and REIT (RR) /
# InvIT (IV) units, which NIFTY 500 can include. Index stocks trade in EQ.
EQUITY_SERIES = ("EQ", "BE", "BZ", "RR", "IV")
SERIES_PRIORITY = {s: i for i, s in enumerate(EQUITY_SERIES)}

BHAV_COLUMNS = [
    "date",
    "symbol",
    "series",
    "isin",
    "open",
    "high",
    "low",
    "close",
    "last",
    "prev_close",
    "volume",
    "value",
    "trades",
]


def parse_bhavcopy(zip_bytes: bytes) -> pd.DataFrame:
    """Normalise either bhavcopy format to BHAV_COLUMNS, equity series only."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        raw = pd.read_csv(zf.open(zf.namelist()[0]), dtype=str)
    raw.columns = [c.strip() for c in raw.columns]
    raw = raw.loc[:, [c for c in raw.columns if c and not c.startswith("Unnamed")]]

    if "TckrSymb" in raw.columns:  # UDiFF
        df = pd.DataFrame(
            {
                "date": raw["TradDt"],
                "symbol": raw["TckrSymb"],
                "series": raw["SctySrs"],
                "isin": raw["ISIN"],
                "open": raw["OpnPric"],
                "high": raw["HghPric"],
                "low": raw["LwPric"],
                "close": raw["ClsPric"],
                "last": raw["LastPric"],
                "prev_close": raw["PrvsClsgPric"],
                "volume": raw["TtlTradgVol"],
                "value": raw["TtlTrfVal"],
                "trades": raw["TtlNbOfTxsExctd"],
            }
        )
        df["date"] = pd.to_datetime(df["date"], format="%Y-%m-%d")
    else:  # classic
        df = pd.DataFrame(
            {
                "date": raw["TIMESTAMP"],
                "symbol": raw["SYMBOL"],
                "series": raw["SERIES"],
                "isin": raw["ISIN"],
                "open": raw["OPEN"],
                "high": raw["HIGH"],
                "low": raw["LOW"],
                "close": raw["CLOSE"],
                "last": raw["LAST"],
                "prev_close": raw["PREVCLOSE"],
                "volume": raw["TOTTRDQTY"],
                "value": raw["TOTTRDVAL"],
                "trades": raw.get("TOTALTRADES"),
            }
        )
        raw_dates = df["date"].str.strip()
        df["date"] = pd.to_datetime(raw_dates, format="%d-%b-%Y", errors="coerce").fillna(
            pd.to_datetime(raw_dates, format="%d-%b-%y", errors="coerce")  # e.g. 13-Jul-20
        )
        if df["date"].isna().any():
            raise ValueError(
                f"Unparseable bhavcopy dates: {raw_dates[df['date'].isna()].unique()[:3]}"
            )

    for col in ("symbol", "series", "isin"):
        df[col] = df[col].astype(str).str.strip()
    df = df[df["series"].isin(EQUITY_SERIES)].copy()
    for col in ("open", "high", "low", "close", "last", "prev_close", "value"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("volume", "trades"):
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")
    df["date"] = df["date"].dt.date
    return df[BHAV_COLUMNS].reset_index(drop=True)


def parse_corporate_actions(csv_bytes: bytes) -> pd.DataFrame:
    """Bc file -> [symbol, series, ex_date, record_date, purpose], equity series only."""
    raw = _read_bc_csv(csv_bytes)
    if raw.empty:
        return pd.DataFrame(columns=["symbol", "series", "ex_date", "record_date", "purpose"])
    df = pd.DataFrame(
        {
            "symbol": raw["SYMBOL"].str.strip(),
            "series": raw["SERIES"].str.strip(),
            "ex_date": _nse_dates(raw["EX_DT"]),
            "record_date": _nse_dates(raw["RECORD_DT"]),
            "purpose": raw["PURPOSE"].str.strip().str.upper(),
        }
    )
    df = df[df["series"].isin(EQUITY_SERIES) & df["ex_date"].notna()].copy()
    df["ex_date"] = df["ex_date"].dt.date
    df["record_date"] = df["record_date"].dt.date
    return df.drop_duplicates(["symbol", "ex_date", "purpose"]).reset_index(drop=True)


def _read_bc_csv(csv_bytes: bytes) -> pd.DataFrame:
    """Read a Bc file. PURPOSE is the last column and sometimes contains an
    unquoted comma, so extra fields are joined back into it."""
    import csv

    text = csv_bytes.decode("latin-1").strip()
    if not text:
        return pd.DataFrame()
    rows = list(csv.reader(io.StringIO(text), skipinitialspace=True))
    header = [h.strip().upper() for h in rows[0]]
    n = len(header)
    fixed = [r[: n - 1] + [",".join(r[n - 1 :])] for r in rows[1:] if len(r) >= n - 1 and any(r)]
    return pd.DataFrame(fixed, columns=header, dtype=str)


def _nse_dates(col: pd.Series) -> pd.Series:
    """NSE files use DD/MM/YYYY until 2025 and YYYY-MM-DD after."""
    col = col.fillna("").astype(str).str.strip()
    dmy = pd.to_datetime(col, format="%d/%m/%Y", errors="coerce")
    iso = pd.to_datetime(col, format="%Y-%m-%d", errors="coerce")
    return dmy.fillna(iso)


def parse_symbol_changes(csv_bytes: bytes) -> pd.DataFrame:
    raw = pd.read_csv(io.BytesIO(csv_bytes), dtype=str, encoding="latin-1")
    raw.columns = [c.strip().upper() for c in raw.columns]
    df = pd.DataFrame(
        {
            "company": raw.iloc[:, 0].str.strip(),
            "old_symbol": raw["OLD SYMBOL"].str.strip(),
            "new_symbol": raw["NEW SYMBOL"].str.strip(),
            "effective_date": pd.to_datetime(
                raw["EFFECTIVE DATE"].str.strip(), format="%d-%b-%Y", errors="coerce"
            ).dt.date,
        }
    )
    return df.dropna(subset=["old_symbol", "new_symbol", "effective_date"]).drop_duplicates(
        ["old_symbol", "new_symbol", "effective_date"]
    )


def parse_index_list(csv_bytes: bytes) -> pd.DataFrame:
    """niftyindices constituent list -> [symbol, isin, company, industry]."""
    raw = pd.read_csv(io.BytesIO(csv_bytes), dtype=str)
    raw.columns = [c.strip().lower() for c in raw.columns]
    return pd.DataFrame(
        {
            "symbol": raw["symbol"].str.strip(),
            "isin": raw.get("isin code", pd.Series(dtype=str)).str.strip(),
            "company": raw.get("company name", pd.Series(dtype=str)).str.strip(),
            "industry": raw.get("industry", pd.Series(dtype=str)).str.strip(),
        }
    )


# ── Corporate action purpose -> price factor ──────────────────

_NUM = r"(\d+(?:\.\d+)?)"
_MONEY = rf"(?:RS|RE|INR)\.?\s*{_NUM}"


@dataclass(frozen=True)
class ActionTerms:
    """What a purpose text means for prices.

    price_factor multiplies prices before the ex-date to make them comparable
    with prices on and after it (1.0 = no price effect). cash is the dividend
    per share. needs_price marks actions whose factor must come from prices
    (rights, demergers); method says how the factor was derived.
    """

    kind: str
    price_factor: float = 1.0
    cash: float = 0.0
    needs_price: bool = False
    rights_ratio: tuple[float, float] | None = None
    rights_price: float | None = None
    method: str = "purpose text"


def parse_purpose(purpose: str) -> list[ActionTerms]:
    """Interpret an NSE corporate action purpose. Returns one item per action."""
    p = re.sub(r"\s+", " ", purpose.upper()).strip()
    p = re.sub(r"(\d),(\d{2})\b", r"\1.\2", p)  # "RS 2,50" means 2.50
    out: list[ActionTerms] = []

    split = re.search(
        rf"(?:FV\s*SPLI?T|SPLI?T|SUB-?DIVISION|FACE VALUE SPLIT|CONSOLIDATION|FV\s*CONSOLIDATION)"
        rf".*?{_MONEY}.*?(?<![A-Z])TO\s*(?:RS|RE|INR)?\.?\s*{_NUM}",  # "TO RE 1", "TO 1", "10TORS.2"
        p,
    )
    if split:
        old_fv, new_fv = float(split.group(1)), float(split.group(2))
        if old_fv > 0 and new_fv > 0 and old_fv != new_fv:
            out.append(ActionTerms("split", price_factor=new_fv / old_fv))

    for a, b in re.findall(r"\bBON(?:US)?\s*(?:ISSUE)?\s*(\d+)\s*:\s*(\d+)", p):
        a, b = float(a), float(b)
        if a > 0 and b > 0:
            out.append(ActionTerms("bonus", price_factor=b / (a + b)))

    rights = re.search(rf"RIGHTS?\s*(?:ISSUE)?\s*(\d+)\s*:\s*(\d+)(?:.*?@.*?{_NUM})?", p)
    if rights:
        r, n = float(rights.group(1)), float(rights.group(2))
        price = float(rights.group(3)) if rights.group(3) else None
        out.append(ActionTerms("rights", needs_price=True, rights_ratio=(r, n), rights_price=price))

    if re.search(r"DEMERGER|SCHEME OF ARRANGEMENT|SPIN.?OFF", p):
        out.append(ActionTerms("demerger", needs_price=True, method="estimated from prices"))

    # "DIV", "INTDIV", "FINDIV", "DIVIDEND" — but not "SUB-DIVISION"
    if re.search(r"DIV(?:IDEND)?\b", p):
        amounts = [float(m) for m in re.findall(rf"(?:DIV(?:IDEND)?[^@]*?){_MONEY}", p)]
        cash = sum(amounts)
        if cash > 0:
            out.append(ActionTerms("dividend", cash=cash))
        else:  # e.g. "DIVIDEND 150%" of face value: amount not stated in rupees
            out.append(ActionTerms("dividend", method="amount not stated in rupees"))

    if re.search(r"CAPITAL REDUCTION|RETURN OF CAPITAL", p):
        out.append(
            ActionTerms("capital_reduction", needs_price=True, method="estimated from prices")
        )

    return out
