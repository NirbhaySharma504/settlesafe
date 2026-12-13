PY ?= python3.12
VENV ?= .venv
BIN := $(VENV)/bin
TEST_DATABASE_URL ?= postgresql://localhost/settlesafe_test
export TEST_DATABASE_URL

.PHONY: venv lint fmt test itest alltest run-api run-gen testdb clean

venv:
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -U pip
	$(BIN)/pip install -r requirements-dev.txt -r requirements-ml.txt

lint:
	$(BIN)/ruff check .

fmt:
	$(BIN)/ruff format .

test:
	$(BIN)/pytest tests/unit tests/smoke -q

testdb:
	createdb settlesafe_test 2>/dev/null || true

itest: testdb
	$(BIN)/pytest tests/integration -q

alltest: testdb
	$(BIN)/pytest -q -n 4

run-api:
	DATABASE_URL=$${DATABASE_URL:-postgresql://localhost/settlesafe_dev} $(BIN)/uvicorn app.payments_api.main:app --reload --port 8000

run-gen:
	API_URL=$${API_URL:-http://localhost:8000} $(BIN)/python -m app.txn_generator.main

clean:
	rm -rf .pytest_cache .ruff_cache reports build dist
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
