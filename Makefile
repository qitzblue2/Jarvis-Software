PY := .venv/bin/python
.PHONY: test test-all lint doctor fmt

test:
	cd backend && ../$(PY) -m pytest -q -m "not slow"

test-all:
	cd backend && ../$(PY) -m pytest -q

lint:
	cd backend && ../.venv/bin/ruff check . && ../.venv/bin/mypy app
	shellcheck -S warning -x *.sh scripts/lib.sh

fmt:
	cd backend && ../.venv/bin/ruff check --fix .

doctor:
	./doctor.sh
