.PHONY: run test migrate lint

run:
	uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

test:
	pytest

migrate:
	alembic upgrade head

lint:
	ruff check .
