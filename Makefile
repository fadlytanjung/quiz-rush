.DEFAULT_GOAL := help
.PHONY: help up down setup dev dev-api dev-web seed test test-fast lint build clean logs deploy

PROJECT ?= $(shell gcloud config get-value project 2>/dev/null)
REGION  ?= asia-southeast1

help: ## Show this help
	@echo "QuizRush — real-time vocabulary quiz"
	@echo
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'
	@echo
	@echo "First run:  make up && make setup && make dev"

up: ## Start Postgres + Redis (Docker)
	docker compose up -d
	@echo "waiting for health..."
	@until [ "$$(docker inspect -f '{{.State.Health.Status}}' quizrush-postgres 2>/dev/null)" = "healthy" ]; do sleep 1; done
	@until [ "$$(docker inspect -f '{{.State.Health.Status}}' quizrush-redis 2>/dev/null)" = "healthy" ]; do sleep 1; done
	@echo "postgres :5433  redis :6380  ready"

down: ## Stop the local containers
	docker compose down

setup: ## Install deps, migrate, and seed the demo quiz
	@test -f backend/.env || (cp backend/.env.example backend/.env && echo "created backend/.env")
	cd backend && uv sync
	cd backend && uv run alembic upgrade head
	cd frontend && pnpm install
	$(MAKE) seed

seed: ## Create the demo quiz + an open DEMO01 session (idempotent)
	cd backend && uv run python -m scripts.seed

dev: ## Run the API and the web app together
	@echo "api  -> http://localhost:8080/docs"
	@echo "web  -> http://localhost:5173"
	@echo
	@trap 'kill 0' EXIT INT TERM; \
	  (cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload) & \
	  (cd frontend && pnpm dev) & \
	  wait

dev-api: ## Run only the API
	cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload

dev-web: ## Run only the web app
	cd frontend && pnpm dev

test: ## Run the full backend suite
	cd backend && uv run pytest

test-fast: ## Skip the slow concurrency tests
	cd backend && uv run pytest -m "not slow"

lint: ## Lint and typecheck both sides
	cd backend && uv run ruff check . && uv run ruff format --check .
	cd frontend && pnpm typecheck

build: ## Production build of the web app
	cd frontend && pnpm build

logs: ## Tail the local container logs
	docker compose logs -f

clean: ## Remove containers, volumes and build artefacts
	docker compose down -v
	rm -rf frontend/dist backend/.pytest_cache backend/.ruff_cache

deploy: ## Deploy backend then frontend to GCP
	./scripts/deploy-backend.sh
	./scripts/deploy-frontend.sh
