# Moodboard infinito + cuaderno — runbook local

Sitio estático generado en el Mac (MacBook Air M3): imágenes optimizadas + manifest paginado (DDR-001) y, en la v2, un cuaderno en `/notes/` alimentado desde el iPhone (DDR-002). Sin base de datos, sin backend; nginx solo lee `moodboard/public/`.

Decisiones: [DDR-001](ddr/DDR-001-moodboard-infinito.md) · [DDR-002](ddr/DDR-002-moodboard-notas-ingesta-movil.md) (ver «Ajustes de implementación»).

**No desplegar** a la RPi, Proxmox, Caddy ni Pi-hole: la publicación es DDR-003.

## Estado por fase

| Fase | Rama | Estado |
|------|------|--------|
| 0 · Esqueleto | `feat/moodboard-skeleton` | ✅ integrada |
| 1 · Pipeline de imágenes | `feat/moodboard-pipeline` | ✅ integrada (gate sintético; fotos reales: ver abajo) |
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

## Alta diaria de imágenes

```bash
# 1. soltar jpg/png/webp/heic en moodboard/inbox/
make add                        # optimiza, quita EXIF/GPS/XMP/ICC, deduplica y publica
# 2. recargar http://127.0.0.1:8080 — la foto nueva aparece la primera
git add data/items.json && git commit -m "feat: curación del día"   # histórico de curación
```

| Comando | Qué hace |
|---------|----------|
| `make add` | Procesa todo `inbox/` y lo deja vacío. Duplicado exacto → `trash/duplicates/`; casi duplicado → aviso (se añade igualmente) |
| `make watch` | Igual que `add`, en cuanto un fichero lleva 3 s sin cambiar |
| `make remove ID=a1b2c3d4` | Original a `trash/` (nunca se borra), derivados fuera del sitio |
| `make rebuild` | Regenera derivados y manifest desde `originals/` (mismo resultado byte a byte con el mismo `uv.lock`) |
| `make check` | Ids contra ficheros, originales presentes, huérfanos, metadatos en `public/`, manifest sincronizado |

Derivados: WebP de 480/960/1600 px (nunca se amplía), color dominante y `w`/`h` del mayor. El manifest (`manifest/index.json` + `page-NNNN.json` de 48) se publica en `public/.gen/` y se activa cambiando el symlink `public/manifest` (atómico; nginx devuelve 404 para `/.gen/`).

Gate de la fase 1 (raíz aislada, fuera del repo):

```bash
.venv/bin/python scripts/bench_pipeline.py --home /Volumes/EXTERNALSTG/Desarrollo/moodboard-bench/f1 -n 20
# 22-12-2026: 20 fotos 12 MP (JPEG+HEIC, con GPS) → 0,42 s/foto, check 0 errores, rebuild idéntico → PASS
```

## Seguridad y privacidad

- nginx `nginx-unprivileged` fijado, `read_only`, sin capabilities, 64 MiB / 0,25 CPU; `public/` montado en solo lectura.
- Puerto en loopback por defecto; LAN solo con `MOODBOARD_BIND=0.0.0.0`. La preview (`:8081`) siempre en loopback.
- `originals/`, `capture/`, `staging/`, `public/`, `preview/` y `.cache/` fuera de git. Van a la copia de seguridad (Time Machine) junto con el repo.
- Cabeceras `noindex` y `X-Robots-Tag` aunque solo se sirva en local.

## Pruebas de Miguel

- [ ] **F1 · 20 fotos reales:** suelta 20 fotos tuyas (mezcla iPhone HEIC y descargas) en `moodboard/inbox/`, ejecuta `make add` cronometrando desde que las arrastras hasta que aparecen en `http://127.0.0.1:8080` (objetivo: < 1 min). Después `make check` debe decir `OK`.
