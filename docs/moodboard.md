# Moodboard infinito + cuaderno — runbook local

Sitio estático generado en el Mac (MacBook Air M3): imágenes optimizadas + manifest paginado (DDR-001) y, en la v2, un cuaderno en `/notes/` alimentado desde el iPhone (DDR-002). Sin base de datos, sin backend; nginx solo lee `moodboard/public/`.

Decisiones: [DDR-001](ddr/DDR-001-moodboard-infinito.md) · [DDR-002](ddr/DDR-002-moodboard-notas-ingesta-movil.md) (ver «Ajustes de implementación»).

**No desplegar** a la RPi, Proxmox, Caddy ni Pi-hole: la publicación es DDR-003.

## Estado por fase

| Fase | Rama | Estado |
|------|------|--------|
| 0 · Esqueleto | `feat/moodboard-skeleton` | en curso |
| 1 · Pipeline de imágenes | `feat/moodboard-pipeline` | pendiente |
| 2 · Frontend | `feat/moodboard-frontend` | pendiente |
| 3 · Uso diario (2 semanas, en paralelo) | — | pendiente (Miguel) |
| 4 · Cuaderno estático | `feat/moodboard-notes` | pendiente |
| 5 · Captura móvil sin agente | `feat/moodboard-capture` | pendiente |
| 6 · Agente editorial (Ollama) | `feat/moodboard-agent` | pendiente |
| 7 · Edición desde el móvil | `feat/moodboard-mobile-edit` | pendiente |

## Requisitos

- `uv` (gestiona Python 3.13 y el venv del proyecto; nunca `pip` del sistema).
- Docker Desktop en marcha (datos en EXTERNALSTG).

## Arranque

```bash
cd moodboard
make setup                      # uv sync --locked → moodboard/.venv
cp .env.example .env            # MOODBOARD_BIND=127.0.0.1 (0.0.0.0 = visible en la LAN)
make build                      # site/ → public/
make up                         # http://127.0.0.1:8080
make test                       # suite del proyecto (también la lanza ./tests/run_all.sh)
```

Parar: `make down`.

## Seguridad y privacidad

- nginx `nginx-unprivileged` fijado, `read_only`, sin capabilities, 64 MiB / 0,25 CPU; `public/` montado en solo lectura.
- Puerto en loopback por defecto; LAN solo con `MOODBOARD_BIND=0.0.0.0`. La preview (`:8081`) siempre en loopback.
- `originals/`, `capture/`, `staging/`, `public/`, `preview/` y `.cache/` fuera de git. Van a la copia de seguridad (Time Machine) junto con el repo.
- Cabeceras `noindex` y `X-Robots-Tag` aunque solo se sirva en local.
