.PHONY: setup build demo run test browser contract lint docker-demo clean-demo

setup: ## Install Python and Node dependencies
	uv sync --locked
	cd frontend && npm ci

build: ## Build the web interface
	cd frontend && npm run build

demo: build ## Run with synthetic data on http://127.0.0.1:8790
	./scripts/demo.sh

run: build ## Run against your own Sonarr and Radarr (config in ./config)
	HARVESTARR_CONFIG_DIR=$(CURDIR)/config PYTHONPATH=backend uv run python -m harvestarr

test: ## Run backend tests
	uv run pytest

browser: build ## Test the interface in your installed Chrome
	uv run --group browser pytest tests/browser

contract: ## Test against real, disposable Sonarr and Radarr containers. Needs Docker
	uv run pytest tests/contract

lint:
	uv run ruff check .
	uv run ruff format --check .
	cd frontend && npx tsc --noEmit

docker-demo: ## Run the container image with synthetic data
	docker compose -f deploy/compose.demo.yml up --build

clean-demo: ## Forget the demo database
	rm -rf .demo
