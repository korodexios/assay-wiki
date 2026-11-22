# assay-wiki developer shortcuts (uv-first, venv fallback, same shape as the chassis).
UV := $(shell command -v uv 2>/dev/null)
VENV_BIN := $(if $(filter Windows_NT,$(OS)),.venv/Scripts/,.venv/bin/)
RUN ?= $(if $(UV),$(UV) run ,$(VENV_BIN))
PY ?= $(if $(PYTHON),$(PYTHON),$(RUN)python)

.PHONY: help check check-all lint typecheck test run doctor contracts config pin stats chaos clean

help:
	@echo "assay-wiki targets:"
	@echo "  make check       ruff + mypy --strict + pytest (the CI bar)"
	@echo "  make check-all   check + contracts check + node --check (local stand-in for CI, any OS/WSL)"
	@echo "  make verify     check + kdx config check + contracts check + doctor + run --once"
	@echo "  make lint        ruff check"
	@echo "  make typecheck   mypy --strict over src, tests, tools"
	@echo "  make test        pytest"
	@echo "  make pin         regenerate contracts pins from the files on disk"
	@echo "  make doctor      kdx doctor"
	@echo "  make contracts   kdx contracts check"

check: lint typecheck test
	@echo "assay-wiki: ruff, mypy --strict, pytest all green"

lint:
	$(RUN)ruff check src tests tools

typecheck:
	$(RUN)mypy

test:
	$(PY) -m pytest -q

verify: check
	$(RUN)kdx config check
	$(RUN)kdx contracts check
	$(RUN)kdx doctor
	$(RUN)kdx run --once

check-all:
	$(PY) tools/check_all.py

stats:
	$(PY) tools/stats.py

chaos:
	$(PY) tools/chaos.py

pin:
	$(PY) tools/pin_contracts.py

run:
	$(RUN)kdx run

doctor:
	$(RUN)kdx doctor

contracts:
	$(RUN)kdx contracts check

config:
	$(RUN)kdx config show

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage dist build
