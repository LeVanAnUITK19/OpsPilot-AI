COMPOSE = docker compose --env-file .env -f deploy/compose/compose.yml

.PHONY: up down smoke check-backend check-web

up:
	$(COMPOSE) up --build --wait

down:
	$(COMPOSE) down --remove-orphans

smoke:
	python tests/smoke/health.py

check-backend:
	cd apps/backend && uv sync --locked
	cd apps/backend && uv run --locked ruff format --check . ../../tests/smoke
	cd apps/backend && uv run --locked ruff check . ../../tests/smoke
	cd apps/backend && uv run --locked mypy src migrations tests
	cd apps/backend && uv run --locked pytest

check-web:
	cd apps/web && npm ci
	cd apps/web && npm run generate:api -- --check
	cd apps/web && npm run format:check
	cd apps/web && npm run lint
	cd apps/web && npm run typecheck
	cd apps/web && npm test
	cd apps/web && npm run build
