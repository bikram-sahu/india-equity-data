"""Enums and type definitions for the marketdata package."""

from enum import Enum


class DataLayer(str, Enum):
    RAW = "raw"
    CLEAN = "clean"
    DERIVED = "derived"


class AssetType(str, Enum):
    EQUITY = "equity"
    INDEX = "index"
    ETF = "etf"


class CorporateActionType(str, Enum):
    SPLIT = "split"
    BONUS = "bonus"
    RIGHTS = "rights"
    MERGER = "merger"
    DEMERGER = "demerger"


class DividendType(str, Enum):
    INTERIM = "interim"
    FINAL = "final"
    SPECIAL = "special"


class PeriodType(str, Enum):
    Q1 = "Q1"
    Q2 = "Q2"
    Q3 = "Q3"
    Q4 = "Q4"
    ANNUAL = "annual"


class ProviderName(str, Enum):
    YAHOO = "yahoo"
    NSE = "nse"
    JUGAAD = "jugaad"


class MarketCapCategory(str, Enum):
    LARGE = "large"
    MID = "mid"
    SMALL = "small"
    MICRO = "micro"


class QualityStatus(str, Enum):
    OK = "ok"
    WARN = "warn"
    ERROR = "error"


class RebalanceFrequency(str, Enum):
    DAILY = "D"
    WEEKLY = "W"
    MONTHLY = "ME"
    QUARTERLY = "QE"
    YEARLY = "YE"
