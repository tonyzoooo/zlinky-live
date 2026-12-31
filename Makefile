PYTHON := .venv/bin/python
RUFF := .venv/bin/ruff
HA_PYTHON := .venv-ha314/bin/python

.PHONY: install lint format test test-ha check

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

test-ha:
	$(HA_PYTHON) -m pytest -c pytest-ha.ini tests_ha/ -v

check: lint
	$(RUFF) format --check .
	$(PYTHON) -m pytest -q
	$(PYTHON) -m py_compile custom_components/zlinky_live/*.py scripts/*.py tests/*.py tests_ha/*.py
