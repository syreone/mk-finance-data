.PHONY: install test lint format run accept build report serve

PYTHON ?= .venv/bin/python

install: ## create .venv and install everything
	python3.12 -m venv .venv
	$(PYTHON) -m pip install -e ".[dev]"

test: ## run the tests (no network)
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .

format:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m ruff format .

run: ## read every source; changed offers wait for review
	$(PYTHON) -m mkfin run

accept: ## write the changes of the last run after checking them
	$(PYTHON) -m mkfin build --accept-changes

build: ## rebuild the published files from data/
	$(PYTHON) -m mkfin build --data-only

report:
	$(PYTHON) -m mkfin report

serve: ## preview the site at http://localhost:8000
	$(PYTHON) -m http.server 8000 --bind 127.0.0.1
