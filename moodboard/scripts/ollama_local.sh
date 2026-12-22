#!/usr/bin/env bash
# Ollama nativo (Metal) para el agente del moodboard: solo 127.0.0.1, modelos en EXTERNALSTG.
#
#   scripts/ollama_local.sh serve            # arranca en segundo plano (log + pid en el dir de modelos)
#   scripts/ollama_local.sh pull MODEL...    # descarga modelos (≈ 5–9 GB cada uno; gratis)
#   scripts/ollama_local.sh status | list | stop
#
# Variables: OLLAMA_MODELS (por defecto /Volumes/EXTERNALSTG/Desarrollo/ollama-models).
set -euo pipefail

MODELS_DIR="${OLLAMA_MODELS:-/Volumes/EXTERNALSTG/Desarrollo/ollama-models}"
HOST="127.0.0.1:11434"
PID_FILE="${MODELS_DIR}/.moodboard-ollama.pid"
LOG_FILE="${MODELS_DIR}/ollama.log"

die() { echo "ERROR $*" >&2; exit 1; }

require_volume() {
  # never let models land on the internal disk because the external volume is not mounted
  local parent
  parent="$(dirname "${MODELS_DIR}")"
  [[ -d "${parent}" ]] || die "${parent} not found (is the external volume mounted?)"
  mkdir -p "${MODELS_DIR}"
}

running() { curl -fsS "http://${HOST}/api/version" >/dev/null 2>&1; }

cmd_serve() {
  require_volume
  command -v ollama >/dev/null || die "ollama not installed (brew install ollama)"
  if running; then echo "ollama already listening on ${HOST}"; return 0; fi
  OLLAMA_HOST="${HOST}" OLLAMA_MODELS="${MODELS_DIR}" nohup ollama serve >>"${LOG_FILE}" 2>&1 &
  echo $! >"${PID_FILE}"
  for _ in $(seq 1 30); do
    if running; then echo "ollama serving on ${HOST} (models: ${MODELS_DIR}, log: ${LOG_FILE})"; return 0; fi
    sleep 1
  done
  die "ollama did not start; see ${LOG_FILE}"
}

cmd_pull() {
  [[ $# -gt 0 ]] || die "usage: $0 pull MODEL..."
  running || die "ollama is not running: $0 serve"
  local m
  for m in "$@"; do OLLAMA_HOST="${HOST}" ollama pull "${m}"; done
}

cmd_stop() {
  [[ -f "${PID_FILE}" ]] || { echo "no pid file (not started by this script)"; return 0; }
  local pid
  pid="$(cat "${PID_FILE}")"
  if kill -0 "${pid}" 2>/dev/null; then kill "${pid}"; echo "stopped ollama (pid ${pid})"; fi
  rm -f "${PID_FILE}"
}

main() {
  local cmd="${1:-status}"
  shift || true
  case "${cmd}" in
    serve) cmd_serve ;;
    pull) cmd_pull "$@" ;;
    list) OLLAMA_HOST="${HOST}" ollama list ;;
    status) if running; then curl -fsS "http://${HOST}/api/version"; echo; else echo "not running"; fi ;;
    stop) cmd_stop ;;
    *) die "unknown command ${cmd} (serve | pull MODEL... | list | status | stop)" ;;
  esac
}

main "$@"
