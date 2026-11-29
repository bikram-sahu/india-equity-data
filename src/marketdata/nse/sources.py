"""Download NSE / niftyindices public archive files, keeping an on-disk copy.

Every file is stored exactly as published under ``archive_dir`` so the
database can be rebuilt from originals at any time. Only public archive
file URLs are used (no cookie-gated APIs).
"""

from __future__ import annotations

import io
import time
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import requests

from marketdata.core.logging import get_logger

logger = get_logger("nse.sources")

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)
NSE_ARCHIVES = "https://nsearchives.nseindia.com"
NIFTY_INDICES = "https://www.niftyindices.com"

# NSE switched the bhavcopy to the UDiFF format on this date.
UDIFF_START = date(2024, 7, 8)

# Index name -> niftyindices list file stem
INDEX_LIST_FILES = {
    "NIFTY50": "nifty50",
    "NIFTYNEXT50": "niftynext50",
    "NIFTY100": "nifty100",
    "NIFTY200": "nifty200",
    "NIFTY500": "nifty500",
    "NIFTYMIDCAP100": "niftymidcap100",
    "NIFTYMIDCAP150": "niftymidcap150",
    "NIFTYSMALLCAP250": "niftysmallcap250",
}


class NotPublishedError(Exception):
    """The file does not exist (holiday, not yet published, or before coverage)."""


@dataclass
class NSEArchive:
    archive_dir: Path
    delay_seconds: float = 0.4
    timeout: int = 30
    retries: int = 3

    def __post_init__(self) -> None:
        self.archive_dir = Path(self.archive_dir)
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": USER_AGENT})
        self._last_request = 0.0

    # ── URLs ────────────────────────────────────────────────────

    @staticmethod
    def bhavcopy_url(d: date) -> str:
        if d >= UDIFF_START:
            return f"{NSE_ARCHIVES}/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
        mon = d.strftime("%b").upper()
        return f"{NSE_ARCHIVES}/content/historical/EQUITIES/{d:%Y}/{mon}/cm{d:%d}{mon}{d:%Y}bhav.csv.zip"

    @staticmethod
    def pr_url(d: date) -> str:
        return f"{NSE_ARCHIVES}/archives/equities/bhavcopy/pr/PR{d:%d%m%y}.zip"

    # ── public fetchers ─────────────────────────────────────────

    def bhavcopy(self, d: date, refresh: bool = False) -> bytes:
        """Zipped bhavcopy for a trading day. Raises NotPublishedError for holidays."""
        path = self.archive_dir / "bhavcopy" / f"{d:%Y}" / f"{d:%Y%m%d}.csv.zip"
        return self._cached(path, self.bhavcopy_url(d), refresh, expect_zip=True)

    def corporate_actions(self, d: date, refresh: bool = False) -> bytes:
        """The Bc (corporate actions) CSV from the day's PR archive."""
        path = self.archive_dir / "corp_actions" / f"{d:%Y}" / f"Bc{d:%Y%m%d}.csv"
        if path.exists() and not refresh:
            return path.read_bytes()
        content = self._download(self.pr_url(d), expect_zip=True)
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = [n for n in zf.namelist() if n.lower().startswith("bc")]
            if not names:
                raise NotPublishedError(f"No Bc file in PR archive for {d}")
            data = zf.read(names[0])
        self._write(path, data)
        return data

    def symbol_changes(self) -> bytes:
        path = self.archive_dir / "static" / f"symbolchange_{date.today():%Y%m%d}.csv"
        return self._cached(path, f"{NSE_ARCHIVES}/content/equities/symbolchange.csv", False)

    def equity_list(self) -> bytes:
        path = self.archive_dir / "static" / f"EQUITY_L_{date.today():%Y%m%d}.csv"
        return self._cached(path, f"{NSE_ARCHIVES}/content/equities/EQUITY_L.csv", False)

    def index_list(self, index_name: str, on: date | None = None) -> bytes:
        """Current constituents CSV for an index, archived under the fetch date."""
        stem = INDEX_LIST_FILES[index_name]
        on = on or date.today()
        path = self.archive_dir / "index_lists" / index_name / f"{on:%Y%m%d}.csv"
        url = f"{NIFTY_INDICES}/IndexConstituent/ind_{stem}list.csv"
        return self._cached(path, url, False)

    # ── internals ───────────────────────────────────────────────

    def _cached(self, path: Path, url: str, refresh: bool, expect_zip: bool = False) -> bytes:
        if path.exists() and not refresh:
            return path.read_bytes()
        data = self._download(url, expect_zip=expect_zip)
        self._write(path, data)
        return data

    def _download(self, url: str, expect_zip: bool = False) -> bytes:
        last_error: Exception | None = None
        for attempt in range(self.retries):
            wait = self.delay_seconds - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            try:
                resp = self._session.get(url, timeout=self.timeout)
            except requests.RequestException as e:
                last_error = e
                time.sleep(2 * (attempt + 1))
                continue
            if resp.status_code == 404:
                raise NotPublishedError(url)
            if resp.status_code != 200:
                last_error = RuntimeError(f"HTTP {resp.status_code} for {url}")
                time.sleep(2 * (attempt + 1))
                continue
            body = resp.content
            if expect_zip and not body.startswith(b"PK"):
                # NSE serves an HTML error page with 200 for missing archives
                raise NotPublishedError(url)
            if not body:
                raise NotPublishedError(url)
            return body
        raise RuntimeError(f"Failed to download {url}: {last_error}")

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)
