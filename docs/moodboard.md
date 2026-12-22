# Moodboard infinito + cuaderno — runbook local

Sitio estático generado en el Mac (MacBook Air M3): imágenes optimizadas + manifest paginado (DDR-001) y, en la v2, un cuaderno en `/notes/` alimentado desde el iPhone (DDR-002). Sin base de datos, sin backend; nginx solo lee `moodboard/public/`.

Decisiones: [DDR-001](ddr/DDR-001-moodboard-infinito.md) · [DDR-002](ddr/DDR-002-moodboard-notas-ingesta-movil.md) (ver «Ajustes de implementación»).

**No desplegar** a la RPi, Proxmox, Caddy ni Pi-hole: la publicación es DDR-003.

## Estado por fase

| Fase | Rama | Estado |
|------|------|--------|
| 0 · Esqueleto | `feat/moodboard-skeleton` | ✅ integrada |
| 1 · Pipeline de imágenes | `feat/moodboard-pipeline` | ✅ integrada (gate sintético; fotos reales: ver abajo) |
| 2 · Frontend | `feat/moodboard-frontend` | ✅ integrada (gate 60 y 5.000 imágenes) |
| 3 · Uso diario (2 semanas, en paralelo) | — | pendiente (Miguel) |
| 4 · Cuaderno estático | `feat/moodboard-notes` | ✅ integrada (gate con 3 notas sintéticas) |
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

## Frontend (fase 2)

`site/` = `index.html` + `styles.css` + `app.js` (~130 líneas, módulo ES, sin framework). Rejilla de celdas uniformes 4:5 (`object-fit: contain`): 2 columnas en móvil, 3 en tablet, 4–5 en escritorio. Tandas de 24 celdas con un centinela `IntersectionObserver` una pantalla por debajo; `content-visibility: auto`. Clic → visor `<dialog>` con la versión `lg`; `Esc`/clic cierran, flechas navegan; el foco vuelve a la celda. Sin texto visible (los nombres accesibles van en `aria-label`).

Gate de la fase 2 (Docker: nginx del proyecto + `mcr.microsoft.com/playwright:v1.66.1-noble`, Lighthouse 13.9.1):

```bash
scripts/perf_gate.sh <home>/public [n_esperado]
# 22-12-2026 · 60 img:  LCP 977 ms · CLS 0 · a11y 100 · 18 imágenes iniciales (móvil) / 24 (escritorio) → PASS
# 22-12-2026 · 5.000:   LCP 978 ms · scroll hasta 5.000/5.000 · p95 frame 19,9 ms (base 20,0) → PASS
```

El dataset sintético se genera fuera del repo: `scripts/bench_pipeline.py --home /Volumes/EXTERNALSTG/Desarrollo/moodboard-bench/f2-5000 -n 5000 --size 640x800 --no-rebuild` (~8,5 min).

## Cuaderno `/notes/` (fase 4)

Fuente de verdad: `moodboard/notes/<id>.md` (Markdown + front matter, en git). Estados: `draft` → `ready` (a mano) → `published` (solo con `notes-publish`) → `draft` (`notes-unpublish`).

```bash
make notes-new TITLE="Luz de invierno" TAGS="luz,interiores"   # crea notes/n-xxxxxxxx.md (draft)
# editar en VS Code: cuerpo, refs: [a1b2c3d4], ⟦1⟧ en el texto para enlazar la 1.ª ref; status: ready
make notes-publish ID=n-xxxxxxxx    # valida: ready, no private, refs existen, sin datos sensibles
make build                          # site + manifest + /notes/ (bloquea si una nota publicada es inválida)
git add notes && git commit         # el hook de pre-commit ejecuta make check
```

- Público solo `slug`, `date`, `title`, `tags`, `refs`; `source`, `agent`, `private` y `allow` nunca salen.
- Escáner de datos sensibles (email, teléfono, IBAN, DNI/NIE, dirección con número, matrícula); `allow: [email]` en la nota suprime un aviso intencionado.
- Markdown sin HTML crudo; solo enlaces `http(s)` e internos; sin imágenes externas: solo las del moodboard vía `refs`.
- `/notes/` no carga JavaScript; `/` no carga nada del cuaderno. Un slug publicado no puede cambiar (se compara con `HEAD`).
- `make images remove` se niega si una nota referencia la imagen (`--force` para forzarlo).

Gate (`scripts/perf_gate.sh`, mismo comando): 22-12-2026 con 3 notas → a11y 100 en `/notes/` y en una nota, sin JS, `/` sin cambios (LCP 979 ms) → PASS.

## Seguridad y privacidad

- nginx `nginx-unprivileged` fijado, `read_only`, sin capabilities, 64 MiB / 0,25 CPU; `public/` montado en solo lectura.
- Puerto en loopback por defecto; LAN solo con `MOODBOARD_BIND=0.0.0.0`. La preview (`:8081`) siempre en loopback.
- `originals/`, `capture/`, `staging/`, `public/`, `preview/` y `.cache/` fuera de git. Van a la copia de seguridad (Time Machine) junto con el repo.
- Cabeceras `noindex` y `X-Robots-Tag` aunque solo se sirva en local.

## Pruebas de Miguel

- [ ] **F4 · tus 3 primeras notas:** `make notes-new TITLE=…` ×3, escribe, `status: ready`, `make notes-publish ID=…`, `make build`, y revisa `http://127.0.0.1:8080/notes/`. Commit de `notes/` (el hook valida).
- [ ] **F3 · 2 semanas de uso diario** (en paralelo con las fases 4+): `make watch` en una terminal y alta diaria. Al final decide en DDR-004 si la rejilla sigue en celdas uniformes o pasa a masonry (con fotos muy apaisadas se ven márgenes arriba y abajo de la celda 4:5).
- [ ] **F2 · Lighthouse en tu Chrome** sobre `http://127.0.0.1:8080` con tus fotos (el gate usa Chromium en Docker con datos sintéticos).
- [ ] **F1 · 20 fotos reales:** suelta 20 fotos tuyas (mezcla iPhone HEIC y descargas) en `moodboard/inbox/`, ejecuta `make add` cronometrando desde que las arrastras hasta que aparecen en `http://127.0.0.1:8080` (objetivo: < 1 min). Después `make check` debe decir `OK`.
