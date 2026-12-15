.DEFAULT_GOAL := help
.PHONY: help install dev migrate revision db-reset seed test test-fast test-cov lint fmt verify-session secret-push

help:
	@echo "make install        - uv sync"
	@echo "make dev            - run the API on :8080 with reload"
	@echo "make migrate        - alembic upgrade head"
	@echo "make revision m=... - create a timestamp-named migration"
	@echo "make db-reset       - drop + recreate the local database, migrate, seed"
	@echo "make seed           - demo quiz + open DEMO01 session (idempotent)"
	@echo "make test           - full suite"
	@echo "make test-fast      - skip the slow concurrency tests"
	@echo "make test-cov       - coverage report"
	@echo "make lint / fmt"
	@echo "make verify-session SESSION=<uuid> - check the scoring invariant (docs/06 §5)"
	@echo "make secret-push    - push .env as one Secret Manager secret"

PROJECT ?= $(shell gcloud config get-value project 2>/dev/null)
# Server-level connection for db-reset / verify-session, derived from DATABASE_URL (env or
# .env) by dropping the driver suffix and the database name, so the local credentials live in
# .env only. Pass PGURL on the command line (a server URL, no database name) to target another.
DATABASE_URL ?= $(shell sed -n 's/^DATABASE_URL=//p' .env 2>/dev/null)
PGURL        ?= $(shell echo '$(DATABASE_URL)' | sed -e 's/+[a-z0-9]*:/:/' -e 's|/[^/]*$$||')

install:
	uv sync

dev:
	uv run uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload

migrate:
	uv run alembic upgrade head

revision:
	uv run alembic revision -m "$(m)"

db-reset:
	psql "$(PGURL)/postgres" -c "DROP DATABASE IF EXISTS quizrush WITH (FORCE)"
	psql "$(PGURL)/postgres" -c "CREATE DATABASE quizrush"
	uv run alembic upgrade head
	$(MAKE) seed

seed:
	uv run python -m scripts.seed

test:
	uv run pytest

test-fast:
	uv run pytest -m "not slow"

test-cov:
	uv run pytest --cov=app --cov-report=term-missing --cov-report=html
	@echo "report: htmlcov/index.html"

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

## The scoring invariant from docs/06 §5: participants.score must equal the sum of that
## participant's awards. Zero rows is the only acceptable result — anything else means a
## scoring bug is live and users are being shown the wrong numbers.
verify-session:
	@test -n "$(SESSION)" || (echo "usage: make verify-session SESSION=<uuid>" && exit 1)
	@psql "$(PGURL)/quizrush" -v ON_ERROR_STOP=1 -c "\
	  SELECT p.id, p.display_name, p.score AS stored, COALESCE(SUM(a.points_awarded), 0) AS computed \
	  FROM participants p LEFT JOIN answers a ON a.participant_id = p.id \
	  WHERE p.session_id = '$(SESSION)' \
	  GROUP BY p.id, p.display_name, p.score \
	  HAVING p.score <> COALESCE(SUM(a.points_awarded), 0);"
	@echo "(no rows above = no score drift)"

secret-push:
	@test -f .env || (echo ".env not found" && exit 1)
	gcloud secrets create quizrush-env --project=$(PROJECT) --data-file=.env 2>/dev/null \
	  || gcloud secrets versions add quizrush-env --project=$(PROJECT) --data-file=.env
	@echo "pushed .env -> secret 'quizrush-env'"
