RUFF ?= .venv/bin/ruff

.PHONY: check
check:
	.venv/bin/python -m compileall -q procurement scripts tests
	$(RUFF) format --check .
	$(RUFF) check .
	.venv/bin/mypy procurement
	.venv/bin/python scripts/guard.py index
	.venv/bin/python scripts/guard.py history
	.venv/bin/python -m pytest -q
