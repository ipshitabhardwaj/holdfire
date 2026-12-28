PYTHON ?= python3
export HOLDFIRE_DATABASE_URL ?= postgresql://holdfire_app:holdfire_app@127.0.0.1:5432/holdfire
export HOLDFIRE_OWNER_DATABASE_URL ?= postgresql://postgres:postgres@127.0.0.1:5432/holdfire
export HOLDFIRE_TEST_DATABASE_URL ?= postgresql://postgres:postgres@127.0.0.1:5432/postgres

.PHONY: setup db migrate test eval demo up down

setup:
	$(PYTHON) -m pip install -e ".[test]"

db:
	docker compose up -d --wait db

migrate:
	$(PYTHON) -m holdfire.cli migrate

test:
	$(PYTHON) -m pytest

eval:
	$(PYTHON) eval/run.py

demo:
	$(PYTHON) -m holdfire.cli demo

up:
	docker compose up --build -d

down:
	docker compose down
