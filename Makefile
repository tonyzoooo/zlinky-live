PYTHON := .venv/bin/python
RUFF := .venv/bin/ruff

.PHONY: install lint format test check

install:
	python3 -m venv .venv
	.venv/bin/pip install -r requirements-dev.txt

lint:
	$(RUFF) check .

format:
	$(RUFF) format .
	$(RUFF) check --fix .

test:
	$(PYTHON) -m pytest -v

check: lint
	$(RUFF) format --check .
	$(PYTHON) -m pytest -q
	$(PYTHON) -m py_compile custom_components/zlinky_live/*.py scripts/*.py tests/*.py
