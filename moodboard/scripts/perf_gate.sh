#!/usr/bin/env bash
# perf_gate.sh — Gate de la fase 2 (DDR-001): Lighthouse + comportamiento en Chromium, en Docker.
#
#   scripts/perf_gate.sh <public_dir> [expect_items]
#
# Sirve <public_dir> con el mismo nginx/nginx.conf del moodboard en una red Docker aislada y lo
# recorre con la imagen oficial de Playwright (Lighthouse 4G simulada, móvil y escritorio).
# Umbrales en scripts/gate/browser_gate.mjs. Sale con 1 si alguno falla.
set -euo pipefail

readonly NGINX_IMAGE="nginxinc/nginx-unprivileged:1.30-alpine"
readonly PW_IMAGE="mcr.microsoft.com/playwright:v1.66.1-noble"
readonly NPM_DEPS="lighthouse@13.9.1 playwright@1.66.1"
readonly NET="mb-gate" WEB="mb-gate-web" DEPS_VOLUME="mb-gate-npm"

MB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

usage() { printf 'usage: %s <public_dir> [expect_items]\n' "$0" >&2; exit 2; }

cleanup() {
  docker rm -f "$WEB" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}

main() {
  [[ $# -ge 1 ]] || usage
  local public expect
  public="$(cd "$1" && pwd)"
  expect="${2:-0}"
  [[ -f "$public/index.html" ]] || { printf 'no index.html in %s\n' "$public" >&2; exit 2; }

  trap cleanup EXIT
  cleanup
  docker network create --internal "$NET" >/dev/null
  docker run -d --rm --name "$WEB" --network "$NET" --read-only --tmpfs /tmp \
    -v "$public:/usr/share/nginx/html:ro" \
    -v "$MB_DIR/nginx.conf:/etc/nginx/conf.d/default.conf:ro" \
    "$NGINX_IMAGE" >/dev/null

  # npm deps cached in a named volume (needs internet once); the browser run itself is offline.
  docker run --rm -v "$DEPS_VOLUME:/deps" "$PW_IMAGE" bash -c \
    "cd /deps && { [ -f node_modules/.installed-${NPM_DEPS// /_} ] || { npm init -y >/dev/null && npm i --no-audit --no-fund --silent $NPM_DEPS && touch node_modules/.installed-${NPM_DEPS// /_}; }; }"

  docker run --rm --network "$NET" --ipc=host \
    -v "$DEPS_VOLUME:/deps" -v "$MB_DIR/scripts/gate:/gate:ro" \
    -e BASE_URL="http://$WEB:8080/" -e EXPECT_ITEMS="$expect" \
    "$PW_IMAGE" bash -c "cp /gate/browser_gate.mjs /deps/ && cd /deps && node browser_gate.mjs"
}

main "$@"
