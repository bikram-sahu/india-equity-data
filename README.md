# India Equity Data

Python package `marketdata`: Indian equity market data for multi-factor research and backtesting. It fetches prices, fundamentals, corporate actions and index membership from several providers, cleans and adjusts them, and stores everything in TimescaleDB behind a single research API.

## Features

- **Providers:** Yahoo Finance (default), NSE and jugaad-data, with rate limiting, retries and cross-provider reconciliation
- **Pipeline:** cleaning, corporate-action adjustment, derived series and incremental updates
- **Point-in-time data:** index constituents as of any date, and fundamentals lagged to their publication date to avoid look-ahead bias
- **Quality checks:** outlier, gap and liquidity checks with a summary report
- **Storage:** PostgreSQL/TimescaleDB with Alembic migrations

## Quick start

```bash
make dev          # install with all extras
cp .env.example .env
make docker-up    # start TimescaleDB on 127.0.0.1:5433 (set POSTGRES_PASSWORD in .env first)
make db-init      # run migrations
```

## Research API

```python
from marketdata import MarketData

md = MarketData()
md.update("NIFTY200", start="2020-01-01")

prices = md.prices("NIFTY200", "2020-01-01", "2024-12-31")
returns = md.returns(["RELIANCE", "TCS"], "2023-01-01", freq="monthly")
fund = md.fundamentals("NIFTY200", as_of="2023-06-30")
symbols = md.universe("NIFTY200", as_of="2023-06-30")
md.quality_report()
```

## CLI

```bash
marketdata fetch all -u NIFTY200 -s 2020-01-01   # prices + fundamentals
marketdata update -u NIFTY200 -d 7               # incremental update
marketdata status -u NIFTY200
marketdata quality check -u NIFTY200
marketdata universe show -i NIFTY200 --as-of 2023-06-30
```

Run `marketdata --help` for all commands and options.

## Configuration

Settings come from environment variables or `.env`; see `.env.example` for database, provider rate-limit and pipeline options.

## Development

```bash
make test         # all tests (integration tests need the database)
make test-unit
make lint
make typecheck
```

## License

MIT. Data fetched from Yahoo Finance, NSE and other providers is subject to their terms of use; none is redistributed here.
