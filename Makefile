RUFF ?= .venv/bin/ruff

.PHONY: check web e2e
check:
	.venv/bin/python -m compileall -q procurement scripts tests
	$(RUFF) format --check .
	$(RUFF) check .
	.venv/bin/mypy procurement scripts
	.venv/bin/python scripts/guard.py index
	.venv/bin/python scripts/guard.py history
	.venv/bin/python -m scripts.contracts
	.venv/bin/python -m pytest -q

web:
	npm run check --prefix web
	npm run build --prefix web

e2e: web
	.venv/bin/python -m scripts.e2e
