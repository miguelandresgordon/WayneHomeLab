# Moodboard (DDR-001/002). Todo corre en el venv del proyecto (uv), nunca con pip del sistema.
PY := .venv/bin/python tools/moodboard.py

.PHONY: setup up down build test lint

setup: ; uv sync --locked
up:    ; docker compose up -d
down:  ; docker compose down
build: ; $(PY) build
test:  ; .venv/bin/pytest
lint:  ; .venv/bin/ruff check tools tests && .venv/bin/ruff format --check tools tests
