# Moodboard (DDR-001/002). Todo corre en el venv del proyecto (uv), nunca con pip del sistema.
PY := .venv/bin/python tools/moodboard.py

.PHONY: preview golden ollama-serve ollama-stop setup up down build check test lint add rebuild remove watch notes notes-ingest notes-process notes-review notes-accept notes-reject notes-new notes-publish notes-unpublish

setup:   ; uv sync --locked && git config core.hooksPath .githooks
up:      ; docker compose up -d
preview: ; $(PY) build --preview && docker compose --profile preview up -d
down:    ; docker compose down
build:   ; $(PY) build
check:   ; $(PY) check
add:     ; $(PY) images add
rebuild: ; $(PY) images rebuild && $(PY) build
remove:  ; $(PY) images remove $(ID)
watch:   ; $(PY) watch
notes-ingest:    ; $(PY) notes ingest
notes-process:   ; $(PY) notes process $(if $(LEVEL),--level $(LEVEL)) $(if $(BACKEND),--backend $(BACKEND))
notes:           notes-ingest notes-process
notes-review:    ; $(PY) notes review $(ID)
notes-accept:    ; $(PY) notes accept $(ID)
notes-reject:    ; $(PY) notes reject $(ID)
notes-new:       ; $(PY) notes new --title "$(TITLE)" --tags "$(TAGS)"
notes-publish:   ; $(PY) notes publish $(ID)
notes-unpublish: ; $(PY) notes unpublish $(ID)
ollama-serve: ; scripts/ollama_local.sh serve
ollama-stop:  ; scripts/ollama_local.sh stop
golden:  ; .venv/bin/python scripts/golden_agent.py --out $(or $(OUT),/Volumes/EXTERNALSTG/Desarrollo/moodboard-bench/golden) $(if $(MODEL),--model $(MODEL))
test:    ; .venv/bin/pytest
lint:    ; .venv/bin/ruff check tools tests scripts && .venv/bin/ruff format --check tools tests scripts
