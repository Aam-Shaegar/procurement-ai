RUFF ?= .venv/bin/ruff

.PHONY: check
check:
	.venv/bin/python -m compileall -q scripts tests
	$(RUFF) format --check .
	$(RUFF) check .
	.venv/bin/python scripts/guard.py index
	.venv/bin/python scripts/guard.py history
	.venv/bin/python -m pytest -q
