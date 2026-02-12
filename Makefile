.PHONY: help install dev test lint format migrate docker-up docker-down db-init db-reset

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

install:  ## Install package in editable mode
	pip install -e .

dev:  ## Install with dev dependencies
	pip install -e ".[all]"

test:  ## Run tests
	pytest tests/

test-unit:  ## Run unit tests only
	pytest tests/unit/ -m unit

test-integration:  ## Run integration tests (requires DB)
	pytest tests/integration/ -m integration

lint:  ## Run linter
	ruff check src/ tests/

format:  ## Format code
	ruff format src/ tests/

typecheck:  ## Run type checker
	mypy src/marketdata/

docker-up:  ## Start TimescaleDB
	docker compose up -d timescaledb

docker-down:  ## Stop all containers
	docker compose down

db-init:  ## Initialize database (run migrations)
	marketdata db init

db-reset:  ## Reset database (drop and recreate)
	marketdata db reset
