"""Click CLI for marketdata operations.

Usage:
    marketdata fetch prices --universe NIFTY200 --start 2020-01-01
    marketdata update --universe NIFTY200 --days-back 7
    marketdata status --universe NIFTY200
    marketdata quality check --universe NIFTY200
    marketdata db init
"""

import click

from marketdata.core.logging import get_logger

logger = get_logger("cli")


@click.group()
@click.version_option(package_name="marketdata")
def cli():
    """MarketData — fetch, store, and analyze Indian stock market data."""
    pass


# ── fetch commands ──────────────────────────────────────────


@cli.group()
def fetch():
    """Fetch data from providers."""
    pass


@fetch.command("prices")
@click.option("--universe", "-u", required=True, help="Index name or comma-separated symbols")
@click.option("--start", "-s", required=True, help="Start date (YYYY-MM-DD)")
@click.option("--end", "-e", default=None, help="End date (YYYY-MM-DD)")
@click.option("--provider", "-p", default="yahoo", help="Data provider")
def fetch_prices(universe, start, end, provider):
    """Fetch price data."""
    from marketdata.research.api import MarketData

    md = MarketData()
    symbols = _parse_universe(universe, md)
    click.echo(f"Fetching prices for {len(symbols)} symbols from {start}...")
    md.update(symbols, start=start, end=end, provider=provider, skip_fundamentals=True)
    click.echo("Done.")


@fetch.command("fundamentals")
@click.option("--universe", "-u", required=True, help="Index name or comma-separated symbols")
@click.option("--provider", "-p", default="yahoo", help="Data provider")
def fetch_fundamentals(universe, provider):
    """Fetch fundamental data."""
    from marketdata.research.api import MarketData
    from marketdata.providers import provider_factory

    md = MarketData()
    symbols = _parse_universe(universe, md)
    click.echo(f"Fetching fundamentals for {len(symbols)} symbols...")
    prov = provider_factory(provider)
    df = prov.fetch_fundamentals(symbols)
    if not df.empty:
        click.echo(f"Fetched {len(df)} fundamental records.")
    else:
        click.echo("No fundamental data returned.")


@fetch.command("all")
@click.option("--universe", "-u", required=True, help="Index name or comma-separated symbols")
@click.option("--start", "-s", required=True, help="Start date (YYYY-MM-DD)")
@click.option("--end", "-e", default=None, help="End date")
@click.option("--provider", "-p", default="yahoo", help="Data provider")
def fetch_all(universe, start, end, provider):
    """Fetch all data (prices, fundamentals, corporate actions)."""
    from marketdata.research.api import MarketData

    md = MarketData()
    symbols = _parse_universe(universe, md)
    click.echo(f"Fetching all data for {len(symbols)} symbols from {start}...")
    md.update(symbols, start=start, end=end, provider=provider)
    click.echo("Done.")


# ── update command ──────────────────────────────────────────


@cli.command()
@click.option("--universe", "-u", required=True, help="Index name or comma-separated symbols")
@click.option("--days-back", "-d", default=7, help="Days to look back for incremental update")
@click.option("--provider", "-p", default="yahoo", help="Data provider")
def update(universe, days_back, provider):
    """Incremental update (fetch recent data)."""
    from datetime import date, timedelta
    from marketdata.research.api import MarketData

    md = MarketData()
    symbols = _parse_universe(universe, md)
    start = str(date.today() - timedelta(days=days_back))
    click.echo(f"Updating {len(symbols)} symbols from {start}...")
    md.update(symbols, start=start, provider=provider)
    click.echo("Done.")


# ── status command ──────────────────────────────────────────


@cli.command()
@click.option("--universe", "-u", default=None, help="Index name or comma-separated symbols")
def status(universe):
    """Show data status summary."""
    from marketdata.research.api import MarketData

    md = MarketData()
    if universe:
        symbols = _parse_universe(universe, md)
        st = md.status(symbols)
    else:
        st = md.status()

    click.echo(f"\nTotal Symbols: {st['total_symbols']}")
    if "date_range" in st and st["date_range"]:
        click.echo(f"Date Range: {st['date_range']}")
    if "staleness_summary" in st:
        ss = st["staleness_summary"]
        click.echo(f"Staleness: OK={ss['ok']}, Warn={ss['warn']}, Error={ss['error']}")
    click.echo()


# ── quality commands ────────────────────────────────────────


@cli.group()
def quality():
    """Data quality checks."""
    pass


@quality.command("check")
@click.option("--universe", "-u", default=None, help="Index name or comma-separated symbols")
@click.option("--start", "-s", default="2020-01-01", help="Start date")
def quality_check(universe, start):
    """Run quality checks and print report."""
    from marketdata.research.api import MarketData

    md = MarketData()
    if universe:
        symbols = _parse_universe(universe, md)
    else:
        symbols = md._price_repo.get_available_symbols(layer="clean")

    from datetime import date as date_type
    import pandas as pd

    md._quality_reporter.print_report(symbols, pd.Timestamp(start).date())


# ── universe commands ───────────────────────────────────────


@cli.group()
def universe():
    """Manage index universes."""
    pass


@universe.command("fetch")
@click.option("--index", "-i", required=True, help="Index name (e.g. NIFTY200)")
@click.option("--provider", "-p", default="nse", help="Provider for constituents")
def universe_fetch(index, provider):
    """Fetch and store current index constituents."""
    from marketdata.research.api import MarketData

    md = MarketData()
    symbols = md._constituent_mgr.fetch_and_store(index, provider)
    click.echo(f"Stored {len(symbols)} constituents for {index}.")


@universe.command("show")
@click.option("--index", "-i", required=True, help="Index name")
@click.option("--as-of", default=None, help="PIT date (YYYY-MM-DD)")
def universe_show(index, as_of):
    """Show index constituents."""
    from marketdata.research.api import MarketData

    md = MarketData()
    symbols = md.universe(index, as_of=as_of)
    click.echo(f"\n{index} ({len(symbols)} symbols):")
    for i, sym in enumerate(sorted(symbols), 1):
        click.echo(f"  {i:3d}. {sym}")
    click.echo()


@universe.command("load-historical")
@click.option("--cache-dir", default="nse_data", help="Directory for cached downloads")
def universe_load_historical(cache_dir):
    """Load historical index constituents (1998-2022) from NSE archives."""
    from marketdata.db import SessionManager, create_db_engine
    from marketdata.universe.historical_loader import HistoricalLoader
    from marketdata.universe.historical_store import HistoricalConstituentStore

    click.echo("Loading historical constituent data...")

    loader = HistoricalLoader(cache_dir=cache_dir)
    data = loader.load()

    click.echo(f"  Events: {len(data.events)}")
    click.echo(f"  Indices found: {list(data.monthly_snapshots.keys())}")
    click.echo(f"  Name→symbol mappings: {len(data.name_to_symbol)}")
    click.echo(f"  Unresolved names: {len(data.unresolved_names)}")

    engine = create_db_engine()
    sm = SessionManager(engine)
    store = HistoricalConstituentStore(sm)

    click.echo("\nStoring to database...")
    summary = store.store_all(data)

    click.echo(f"\nDone.")
    click.echo(f"  Monthly snapshots stored: {summary['monthly_snapshots_stored']}")
    click.echo(f"  Daily NIFTY500 snapshots: {summary['daily_nifty500_snapshots_stored']}")
    click.echo(f"  Indices: {summary['indices']}")
    click.echo(f"  Unresolved names: {summary['unresolved_names']}")


# ── db commands ─────────────────────────────────────────────


@cli.group()
def db():
    """Database management."""
    pass


@db.command("init")
def db_init():
    """Initialize database (run migrations)."""
    import subprocess
    click.echo("Running alembic upgrade head...")
    result = subprocess.run(["alembic", "upgrade", "head"], capture_output=True, text=True)
    click.echo(result.stdout)
    if result.returncode != 0:
        click.echo(f"Error: {result.stderr}", err=True)
    else:
        click.echo("Database initialized.")


@db.command("migrate")
@click.option("--message", "-m", required=True, help="Migration message")
def db_migrate(message):
    """Generate a new migration."""
    import subprocess
    result = subprocess.run(
        ["alembic", "revision", "--autogenerate", "-m", message],
        capture_output=True, text=True,
    )
    click.echo(result.stdout)
    if result.returncode != 0:
        click.echo(f"Error: {result.stderr}", err=True)


@db.command("reset")
@click.confirmation_option(prompt="This will drop all tables. Are you sure?")
def db_reset():
    """Reset database (drop all tables and re-run migrations)."""
    import subprocess
    click.echo("Running alembic downgrade base...")
    subprocess.run(["alembic", "downgrade", "base"], capture_output=True, text=True)
    click.echo("Running alembic upgrade head...")
    result = subprocess.run(["alembic", "upgrade", "head"], capture_output=True, text=True)
    click.echo(result.stdout)
    if result.returncode != 0:
        click.echo(f"Error: {result.stderr}", err=True)
    else:
        click.echo("Database reset complete.")


# ── pipeline commands ───────────────────────────────────────


@cli.group()
def pipeline():
    """Pipeline operations."""
    pass


@pipeline.command("run")
@click.option("--universe", "-u", required=True, help="Index name or comma-separated symbols")
@click.option("--start", "-s", required=True, help="Start date")
@click.option("--end", "-e", default=None, help="End date")
@click.option("--provider", "-p", default="yahoo", help="Data provider")
def pipeline_run(universe, start, end, provider):
    """Run the full pipeline."""
    from marketdata.research.api import MarketData

    md = MarketData()
    symbols = _parse_universe(universe, md)
    md.update(symbols, start=start, end=end, provider=provider)


@pipeline.command("rebuild-clean")
@click.option("--universe", "-u", required=True, help="Index name or comma-separated symbols")
@click.option("--start", "-s", required=True, help="Start date")
def pipeline_rebuild_clean(universe, start):
    """Rebuild clean prices from raw data."""
    from marketdata.research.api import MarketData
    from marketdata.providers import provider_factory
    from marketdata.pipeline.orchestrator import DataPipelineOrchestrator

    md = MarketData()
    symbols = _parse_universe(universe, md)
    prov = provider_factory("yahoo")
    orch = DataPipelineOrchestrator(prov, md.config)
    orch.rebuild_clean(symbols, start)
    click.echo("Clean prices rebuilt.")


@pipeline.command("rebuild-derived")
@click.option("--universe", "-u", required=True, help="Index name or comma-separated symbols")
@click.option("--start", "-s", required=True, help="Start date")
def pipeline_rebuild_derived(universe, start):
    """Rebuild derived data from clean prices."""
    from marketdata.research.api import MarketData
    from marketdata.providers import provider_factory
    from marketdata.pipeline.orchestrator import DataPipelineOrchestrator

    md = MarketData()
    symbols = _parse_universe(universe, md)
    prov = provider_factory("yahoo")
    orch = DataPipelineOrchestrator(prov, md.config)
    orch.rebuild_derived(symbols, start)
    click.echo("Derived data rebuilt.")


# ── helpers ─────────────────────────────────────────────────


def _parse_universe(universe_str: str, md=None) -> list:
    """Parse a universe string: either an index name or comma-separated symbols."""
    if "," in universe_str:
        return [s.strip().upper() for s in universe_str.split(",")]
    # Try as index name
    if md:
        symbols = md.universe(universe_str)
        if symbols:
            return symbols
    return [universe_str.upper()]


if __name__ == "__main__":
    cli()
