"""Quality report generator — summarize data quality checks."""

from datetime import date
from typing import Dict, List, Optional

import pandas as pd

from marketdata.core.logging import get_logger
from marketdata.quality.checker import DataQualityChecker
from marketdata.db.session import SessionManager

logger = get_logger("quality.reporter")


class QualityReportGenerator:
    """Generate summary quality reports."""

    def __init__(self, session_manager: SessionManager):
        self._checker = DataQualityChecker(session_manager)

    def generate_report(
        self,
        symbols: List[str],
        start_date: date,
        end_date: Optional[date] = None,
    ) -> Dict:
        """Generate a comprehensive quality report."""
        results = self._checker.run_all_checks(symbols, start_date, end_date)

        staleness = results["staleness"]
        completeness = results["completeness"]
        gaps = results["gaps"]
        outliers = results["outliers"]

        n_ok = len(staleness[staleness["status"] == "ok"]) if not staleness.empty else 0
        n_warn = len(staleness[staleness["status"] == "warn"]) if not staleness.empty else 0
        n_error = len(staleness[staleness["status"] == "error"]) if not staleness.empty else 0
        avg_completeness = completeness["completeness"].mean() if not completeness.empty else 0

        summary = {
            "total_symbols": len(symbols),
            "symbols_ok": n_ok,
            "symbols_warning": n_warn,
            "symbols_error": n_error,
            "average_completeness": round(avg_completeness, 4),
            "total_gaps": len(gaps),
            "total_outliers": len(outliers),
            "check_date": date.today().isoformat(),
        }

        return {
            "summary": summary,
            "staleness": staleness,
            "completeness": completeness,
            "gaps": gaps,
            "outliers": outliers,
        }

    def print_report(
        self,
        symbols: List[str],
        start_date: date,
        end_date: Optional[date] = None,
    ):
        """Print a formatted quality report to stdout."""
        report = self.generate_report(symbols, start_date, end_date)
        summary = report["summary"]

        print("\n" + "=" * 60)
        print("DATA QUALITY REPORT")
        print("=" * 60)
        print(f"Date:           {summary['check_date']}")
        print(f"Total Symbols:  {summary['total_symbols']}")
        print(f"  OK:           {summary['symbols_ok']}")
        print(f"  Warning:      {summary['symbols_warning']}")
        print(f"  Error:        {summary['symbols_error']}")
        print(f"Avg Completeness: {summary['average_completeness']:.1%}")
        print(f"Total Gaps:     {summary['total_gaps']}")
        print(f"Total Outliers: {summary['total_outliers']}")
        print("=" * 60)

        if not report["staleness"].empty:
            stale = report["staleness"][report["staleness"]["status"] != "ok"]
            if not stale.empty:
                print("\nStale Symbols:")
                for _, row in stale.iterrows():
                    print(
                        f"  {row['symbol']:>12s}  last={row['last_date']}  "
                        f"days_stale={row['days_stale']}  [{row['status']}]"
                    )

        if not report["gaps"].empty:
            print(f"\nGaps Detected ({len(report['gaps'])} total):")
            for _, row in report["gaps"].head(20).iterrows():
                print(
                    f"  {row['symbol']:>12s}  {row['gap_start']} to {row['gap_end']}  "
                    f"({row['gap_days']} days)"
                )
        print()
