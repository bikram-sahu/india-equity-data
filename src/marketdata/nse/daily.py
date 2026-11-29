"""The daily job: append new NSE data, rebuild clean tables, validate.

Safe to run any number of times a day: loads are idempotent, already-loaded
days are skipped, and clean tables are rebuilt from raw.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from marketdata.core.logging import get_logger
from marketdata.db.session import SessionManager
from marketdata.nse import build, load, membership, validate
from marketdata.nse.sources import NSEArchive

logger = get_logger("nse.daily")


def _first_unloaded(sm: SessionManager, default_start: date) -> date:
    with sm.session_scope() as s:
        last = s.execute(text("SELECT max(date) FROM nse_bhavcopy")).scalar()
    return (last + timedelta(days=1)) if last else default_start


def _load_monthly_snapshot(sm: SessionManager, month: date) -> int:
    """Store last month's niftyindices weightage ZIP (NIFTY 50 / Next 50 lists)."""
    import requests

    from marketdata.db.repositories.index_repo import IndexRepository
    from marketdata.universe.historical_loader import (
        HTTP_HEADERS,
        WEIGHTAGE_URL_TEMPLATE,
        HistoricalLoader,
    )

    key = f"{month:%b%Y}"
    resp = requests.get(
        WEIGHTAGE_URL_TEMPLATE.format(month_year=key), headers=HTTP_HEADERS, timeout=30
    )
    if resp.status_code != 200 or not resp.content.startswith(b"PK"):
        logger.info("Monthly weightage ZIP %s not available yet", key)
        return 0
    snaps, names = {}, {}
    ts = pd.Timestamp(month.year, month.month, 1)
    HistoricalLoader()._process_zip(resp.content, ts, snaps, names)
    repo = IndexRepository(sm)
    for index_name, by_date in snaps.items():
        repo.save_constituent_snapshot(
            index_name=index_name,
            effective_date=ts.date(),
            symbols=sorted(by_date[ts]),
            source="nse_monthly_pdf",
            additions=None,
            deletions=None,
        )
    return len(snaps)


def run_daily(
    sm: SessionManager,
    archive: NSEArchive,
    status_dir: Path,
    today: date | None = None,
    default_start: date = date(2016, 1, 1),
    mode: str | None = None,
) -> dict:
    today = today or date.today()
    started = datetime.now()
    steps = {}

    # 1. raw loads
    start = _first_unloaded(sm, default_start)
    steps["backfill"] = load.backfill(sm, archive, start, today)
    # weekend / holiday special sessions (Muhurat, Budget day) aren't on the
    # weekday calendar: find them through NSE's previous-close chain
    steps["special_sessions"] = [
        str(d) for d in load.load_missing_sessions(sm, archive, start - timedelta(days=15))
    ]
    # corporate actions are announced ahead: always refresh the last few days
    for d in load.weekdays(today - timedelta(days=3), today):
        try:
            load.load_corporate_actions(sm, archive, d)
        except Exception as e:
            logger.warning("Corporate actions %s: %s", d, e)
    steps["symbol_changes"] = load.load_symbol_changes(sm, archive)
    steps["index_lists"] = load.load_index_lists(sm, archive, today)
    prev_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    steps["monthly_snapshot"] = _load_monthly_snapshot(sm, prev_month)

    # 2. clean tables
    mapping_changed = build.rebuild_securities(sm)
    steps["eod_rows"] = build.rebuild_eod_prices(sm, since=None if mapping_changed else start)
    steps["events"] = len(build.rebuild_adjustment_events(sm))
    steps["membership"] = membership.rebuild_membership(sm)["intervals"]

    # 3. validate: recent days on weekdays, the whole history on Saturdays
    if mode is None:
        mode = "full" if today.weekday() == 5 else "incremental"
    status_dir.mkdir(parents=True, exist_ok=True)
    checks = validate.run_all(sm, today, mode=mode, status_dir=status_dir)
    report = validate.summary(checks, mode) | {
        "run_started": started.isoformat(timespec="seconds"),
        "run_finished": datetime.now().isoformat(timespec="seconds"),
        "steps": {k: v for k, v in steps.items()},
    }
    latest = status_dir / ("latest_full.json" if mode == "full" else "latest.json")
    previous = json.loads(latest.read_text()) if latest.exists() else None
    text_ = json.dumps(report, indent=2, default=str)
    latest.write_text(text_)
    suffix = "_full" if mode == "full" else ""
    (status_dir / f"{today:%Y%m%d}{suffix}.json").write_text(text_)
    _notify(report, previous)
    return report


def _issues(report: dict | None) -> set:
    """Each non-passing check and the items it lists, to compare runs."""
    if not report:
        return set()
    return {
        (c["name"], c["status"], json.dumps(c.get("details", []), sort_keys=True, default=str))
        for c in report["checks"]
        if c["status"] != "pass"
    }


def _notify(report: dict, previous: dict | None = None) -> None:
    """macOS notification on any failure, or when warnings change since the last run."""
    if report["status"] == "pass":
        return
    if report["status"] == "warn" and _issues(report) == _issues(previous):
        return  # same warnings as last time: already notified
    bad = [c["name"] for c in report["checks"] if c["status"] != "pass"]
    msg = f"Market data {report['status'].upper()} ({report.get('mode', 'incremental')}): {', '.join(bad)[:140]}"
    with contextlib.suppress(Exception):
        subprocess.run(
            ["osascript", "-e", f'display notification "{msg}" with title "marketdata daily job"'],
            check=False,
            timeout=10,
        )
