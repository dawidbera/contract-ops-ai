SHELL := /bin/bash

.PHONY: help up down logs ps lint typecheck test test-unit test-integration tf-validate

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

up: ## Start local infrastructure and application stack
	docker compose up -d --build

down: ## Stop local stack and remove containers
	docker compose down

logs: ## Tail Docker Compose logs
	docker compose logs -f

ps: ## Show running container status
	docker compose ps

lint: ## Run backend and frontend linters
	cd backend && .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
	@if [ -d frontend/node_modules ]; then cd frontend && npm run lint; fi

typecheck: ## Run strict static typechecks
	cd backend && .venv/bin/mypy --strict src
	@if [ -d frontend/node_modules ]; then cd frontend && npx tsc --noEmit; fi

test-unit: ## Run fast offline unit tests
	cd backend && .venv/bin/pytest tests/unit -q

test-integration: ## Run integration tests against local services
	cd backend && .venv/bin/pytest tests/integration -q

test: test-unit ## Run unit test suite
	@if [ -d frontend/node_modules ]; then cd frontend && npm test; fi

tf-validate: ## Validate Azure Terraform configuration
	terraform -chdir=infra/terraform init -backend=false
	terraform -chdir=infra/terraform validate
