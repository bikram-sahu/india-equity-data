#!/bin/zsh
# Daily NSE data job: start the database if needed, append new data, rebuild,
# validate. Logs to logs/daily_YYYYMMDD.log; macOS notification on failure.
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p logs
LOG="logs/daily_$(date +%Y%m%d).log"
exec >>"$LOG" 2>&1
echo "=== $(date '+%F %T') start"

notify() { osascript -e "display notification \"$1\" with title \"marketdata daily job\"" || true; }
fail() { echo "FAILED: $1"; notify "FAILED: $1 (see $LOG)"; exit 1; }

if ! docker info >/dev/null 2>&1; then
  open -a Docker
  for _ in {1..90}; do docker info >/dev/null 2>&1 && break; sleep 2; done
  docker info >/dev/null 2>&1 || fail "Docker did not start"
fi
if [ -z "$(docker compose ps --status running -q timescaledb 2>/dev/null)" ]; then
  docker compose up -d timescaledb || fail "could not start TimescaleDB"
fi
for _ in {1..60}; do docker compose exec -T timescaledb pg_isready -U postgres -q && break; sleep 2; done
docker compose exec -T timescaledb pg_isready -U postgres -q || fail "TimescaleDB not ready"

set -a; . ./.env; set +a
.venv/bin/alembic upgrade head || fail "database migration"
.venv/bin/marketdata nse daily
rc=$?
echo "=== $(date '+%F %T') finished (exit $rc)"
# run_daily already notifies on warn/fail check results; this covers crashes
[ $rc -le 1 ] || notify "marketdata daily job crashed (exit $rc, see $LOG)"
exit $rc
