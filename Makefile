# Главная команда: `make check` — ruff, mypy и тесты. Быстрее: `make -j check`.

RUN := uv run --frozen

.DEFAULT_GOAL := help
.PHONY: help sync check lint format typecheck test hooks

help:
	@echo "make sync       — поставить зависимости (с dev)"
	@echo "make check      — ruff, mypy, тесты с порогом покрытия"
	@echo "make lint       — только ruff, без исправлений"
	@echo "make format     — отформатировать и автоисправить"
	@echo "make typecheck  — только mypy"
	@echo "make test       — тесты с покрытием; выборочно: make test args='-k name --no-cov'"
	@echo "make hooks      — установить pre-commit хуки"

sync:
	uv sync --frozen

check: lint typecheck test

lint: sync
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format: sync
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

typecheck: sync
	$(RUN) mypy

test: sync
	$(RUN) pytest --cov $(args)

hooks: sync
	$(RUN) pre-commit install
