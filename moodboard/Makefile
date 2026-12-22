# Moodboard (DDR-001/002). Todo corre en el venv del proyecto (uv), nunca con pip del sistema.
PY := .venv/bin/python tools/moodboard.py

.PHONY: setup up down build check test lint add rebuild remove watch

setup:   ; uv sync --locked
up:      ; docker compose up -d
down:    ; docker compose down
build:   ; $(PY) build
check:   ; $(PY) check
add:     ; $(PY) images add
rebuild: ; $(PY) images rebuild && $(PY) build
remove:  ; $(PY) images remove $(ID)
watch:   ; $(PY) images watch
test:    ; .venv/bin/pytest
lint:    ; .venv/bin/ruff check tools tests scripts && .venv/bin/ruff format --check tools tests scripts
