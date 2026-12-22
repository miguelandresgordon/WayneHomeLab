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
| 5 · Captura móvil sin agente | `feat/moodboard-capture` | ✅ integrada (gate con `watch` real; iPhone real: ver abajo) |
| 6 · Agente editorial (Ollama) | `feat/moodboard-agent` | ✅ integrada sin modelo (guardas + caída a nivel 0 verificadas; golden real: ver abajo) |
| 7 · Edición desde el móvil | `feat/moodboard-mobile-edit` | ✅ integrada (edición con base + merge, preview, `/#id`, hook real) |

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

## Captura desde el iPhone (fase 5)

Flujo: Atajo de iOS → fichero en la carpeta de Möbius Sync → Syncthing (solo LAN) → `moodboard/capture/inbox/` → `make watch` (o `make notes`) → propuesta en `staging/notes/<id>/` → tú aceptas o rechazas. **Nada llega a `notes/` sin `notes-accept`**, y lo aceptado entra siempre como `draft`.

### Formato de una captura

- Nombre: `AAAAMMDDTHHMMSS-xxxx.md` (`xxxx` = 4 caracteres `[a-z0-9]`, p. ej. un número aleatorio 1000–9999). Las fotos de la misma captura usan el mismo prefijo: `…-xxxx.jpg`, `…-xxxx-2.heic`.
- Cuerpo libre. `#etiqueta` → tag (máx. 5; se quitan del texto). `@a1b2c3d4` → ref a una imagen del moodboard (queda como ⟦n⟧ en el cuerpo). `@hoy` / `@2026-12-15` → propone como candidatas las imágenes añadidas ese día (no las vincula).
- Front matter opcional: `nivel: 0|1|2` (hasta la fase 6 siempre se aplica 0), `private: true` (nunca se publica ni sale a una API), `edit: n-…` (fase 7; hoy se omite con aviso).
- Fotos adjuntas: si ya están en el moodboard (mismo SHA-256) → `refs`; si se parecen (pHash) → candidata en el informe; si son nuevas → copiadas a `inbox/` con su id futuro en `refs` (entran con el siguiente `make add` / `make watch`).

### Qué hace la ingesta

- Espera 10 s sin cambios (`[capture] settle_seconds`) y salta `.syncthing.*`, `~syncthing~*`, `*.tmp`, `*.partial` y ocultos: un fichero a medio sincronizar nunca se ingiere.
- Libro `capture/ledger.jsonl` con dedupe por SHA-256 del contenido: un reintento del Atajo o una reentrega de Syncthing se descarta (y se borra del inbox).
- Archiva en `capture/archive/AAAA/MM/` (fuera de git; va a Time Machine). Nivel 0 determinista: comillas «», espacios, mayúscula de párrafo, título de la primera frase.
- Cada propuesta: `raw.md`, `proposal.md`, `diff.patch`, `report.json` (cambios, dudas, candidatas, datos sensibles detectados, avisos).

```bash
make watch                       # imágenes + capturas en bucle (Ctrl+C para parar)
make notes                       # o a mano: ingest + process una vez
make notes-review                # lista propuestas con avisos
make notes-review ID=n-xxxxxxxx  # diff en VS Code (o diff.patch)
make notes-accept ID=n-xxxxxxxx  # → notes/n-xxxxxxxx.md (draft); luego el flujo de la fase 4
make notes-reject ID=n-xxxxxxxx  # → staging/notes/_rejected/
```

`make check` avisa de ficheros `*.sync-conflict-*` en `capture/inbox/` y de propuestas con más de 14 días en `staging/`.

### Syncthing (por dispositivo, sin tocar opciones globales)

La carpeta `moodboard-capture` se comparte **solo** con el iPhone. Si el iPhone no comparte ninguna otra carpeta, su dispositivo se fija a `tcp://<ip-lan>:22000` (sin relays ni descubrimiento global para él). Las opciones globales (relays, NAT, descubrimiento) no cambian: KeePassSync las sigue usando.

```bash
# 1. en el iPhone: Möbius Sync → emparejar con el Mac (ID del Mac en http://127.0.0.1:8384)
# 2. en el router: reserva DHCP del iPhone (desactiva «Dirección Wi-Fi privada» para esta red o usa la MAC que muestre)
cd moodboard
.venv/bin/python tools/moodboard.py syncthing-setup --phone-id <ID-del-iPhone> --lan-ip 192.168.1.<x>          # dry run
.venv/bin/python tools/moodboard.py syncthing-setup --phone-id <ID-del-iPhone> --lan-ip 192.168.1.<x> --apply  # aplica
# 3. en Möbius Sync: aceptar la carpeta «moodboard-capture»
```

- Solo añade: crea la carpeta (desde los defaults de carpeta de tu Syncthing, `sendreceive`) o añade el iPhone a sus dispositivos; nunca borra ni toca otras carpetas. Idempotente: la segunda ejecución dice `nothing to do`.
- **Aviso KeePass:** si ese iPhone también sincroniza KeePass, el script **no** fija la dirección (perderías KeePass fuera de casa) y lo avisa con `WARN`. `--force-pin` lo fija igualmente: solo si aceptas que KeePass deje de sincronizar fuera de la LAN.
- La API REST se usa con la clave de `~/Library/Application Support/Syncthing/config.xml` (`--config` para otra ruta); la GUI sigue en `127.0.0.1:8384`.

### Atajo de iOS «Nota al moodboard»

1. *Pedir texto* (multilínea) → variable `Texto`.
2. *Fecha actual* → *Formatear fecha* personalizado `yyyyMMdd'T'HHmmss` → `Fecha`. *Número aleatorio* 1000–9999 → `Sufijo`.
3. *Texto*: `Texto` → *Definir nombre* `Fecha-Sufijo.md` → *Guardar archivo* en `Möbius Sync/moodboard-capture/` sin preguntar, sin sobrescribir.
4. Opcional: *Seleccionar fotos* → por cada una, *Definir nombre* `Fecha-Sufijo-<n>.<ext>` y guardar en la misma carpeta.

Sin red (modo avión) los ficheros se quedan en el iPhone y Möbius Sync los envía al volver a casa; iOS limita la sincronización en segundo plano, así que abre Möbius Sync si tienes prisa.

Gate (`scripts/bench_capture.py --home /Volumes/EXTERNALSTG/Desarrollo/moodboard-bench/f5`, `watch` real en una raíz aislada): 22-12-2026 · 20 capturas de golpe + 5 reintentos + 3 reentregas + temporales + una captura escribiéndose 25 s → 20 propuestas en 10,6 s, 21 entradas únicas en el libro, 0 conflictos, temporales intactos, la lenta solo tras asentarse → PASS.

## Agente editorial (fase 6)

`notes process` pasa cada captura de nivel 1–2 por un modelo local y **después** por guardas deterministas. Si el modelo no responde, contesta algo fuera del esquema o falla una guarda, la propuesta es la de nivel 0 y `report.json` explica por qué (`agent_issues`). Nunca llega a revisión texto que no haya pasado las guardas, y lo aceptado sigue entrando como `draft`.

- Entrada: texto de nivel 0 (refs ya como ⟦n⟧), nivel, vocabulario de etiquetas y hasta 3 notas publicadas como ejemplo de voz. Sin imágenes ni metadatos. Prompt versionado: `prompts/notes-editor.v1.md`.
- Salida (`NoteProposal`, esquema estricto): `title`, `body`, `tags_suggested`, `changes`, `doubts`, `sensitive_hint`.
- Guardas que bloquean: número, URL, ref o dato sensible añadido (también en el título); negaciones distintas; marcadores ⟦n⟧ alterados; estructura nueva en nivel 1; similitud < 0,75 (nivel 1) o < 0,50 (nivel 2). Aviso sin bloqueo: nombre propio nuevo.
- Caché: `.cache/agent/<sha256>.json` por petición completa (modelo, prompt, entrada, esquema). Reintentar una captura: `rm -r staging/notes/<id>` y `make notes-process`.
- Nota aceptada con agente: `agent: {model, prompt: notes-editor.v1, level}` en su front matter privado.

```bash
make ollama-serve                         # Ollama nativo (Metal) en 127.0.0.1:11434, modelos en EXTERNALSTG
scripts/ollama_local.sh pull <modelo>     # descarga (gratis, ≈ 5–9 GB cada uno)
make golden MODEL=<modelo>                # golden set → informe en moodboard-bench/golden/review.md
# fijar el elegido en moodboard.toml: [agent] model = "<modelo>"
make notes-process LEVEL=2                # nivel por defecto para capturas sin «nivel:»
make notes-process BACKEND=none           # forzar nivel 0 en esta ejecución
make ollama-stop
```

**Backend remoto (opcional, de pago):** solo con `BACKEND=api` en una ejecución concreta, `[agent.api] endpoint` (https, compatible con OpenAI) y `model` en `moodboard.toml`, y la clave en `MOODBOARD_API_KEY` (nunca en el toml ni en git). Las capturas `private: true` nunca se envían: quedan en nivel 0.

Estado del gate: la parte automática está cubierta por tests (salidas manipuladas del golden set detectadas al 100 %; Ollama parado → nivel 0, comprobado también con la CLI real). Faltan la elección de modelo y las 30 capturas reales (ver «Pruebas de Miguel»).

## Edición desde el móvil, preview y enlace profundo (fase 7)

Una captura con `edit: n-xxxxxxxx` en el front matter **no crea una nota**: propone un cambio sobre esa nota. Se guarda en `staging/notes/e-xxxxxxxx/` con `base.md` (la nota tal y como estaba), `proposal.md`, `diff.patch` y el hash de la base en `report.json`.

```text
---
edit: n-3f9a1c07
---
añade al final: y el suelo de barro como @a1b2c3d4 #barro
```

- Sin agente (nivel 0, determinista): `añade al final: …` / `añade: …` (párrafo nuevo; las `@refs` se renumeran tras las de la nota), `cambia el título a: …` / `título: …`, y `#etiquetas` sueltas. El slug no cambia nunca.
- Cualquier otra instrucción necesita el agente (nivel 1–2, prompt `prompts/notes-edit.v1.md`). Guardas: nada nuevo que no esté en la nota o en la instrucción, marcadores ⟦n⟧ conservados, negaciones solo si las trae la instrucción, y al menos el 75 % de la nota intacta (50 % en nivel 2). Si no se puede, la propuesta queda como «no aplicable» (`make notes-reject ID=e-…`).
- `make notes-accept ID=e-…`: si la nota no ha cambiado desde la captura se aplica tal cual; si la editaste en el Mac entretanto, `git merge-file` a tres bandas. Con conflicto **no se aplica**: deja `staging/notes/e-…/conflict.md` y la nota queda intacta. Lo aplicado pasa a `staging/notes/_applied/` (nunca se vuelve a proponer). El `status` de la nota se mantiene.

```bash
make preview        # build --preview (publicadas + ready) → http://127.0.0.1:8081 (siempre loopback)
docker compose --profile preview down
```

- `preview/` reutiliza las imágenes de `public/img` con enlaces duros (sin copias); `public/` no se toca.
- Enlace profundo: `http://127.0.0.1:8080/#<id-de-imagen>` abre el visor en esa imagen (carga las páginas que hagan falta). Cada imagen de una nota lleva «ver en el moodboard». `/` sigue sin ningún elemento visible nuevo.
- `watch` unificado: `make watch` vigila `inbox/` (imágenes) y `capture/inbox/` (ingesta + propuestas, nuevas y de edición).
- El pre-commit valida siempre el `moodboard/` de ese checkout aunque tengas `MOODBOARD_HOME` exportado.

Gate (`scripts/perf_gate.sh …/f2-60/public 60`): 22-12-2026 · `/#<última imagen>` abre el visor en ella (2 páginas), `/` sin cambios (LCP 977 ms, sin texto visible), a11y 100 en `/notes/` y en una nota, notas sin JS → PASS. Preview: `make preview` → 200 en `127.0.0.1:8081`, puerto publicado solo en loopback.

## Seguridad y privacidad

- nginx `nginx-unprivileged` fijado, `read_only`, sin capabilities, 64 MiB / 0,25 CPU; `public/` montado en solo lectura.
- Puerto en loopback por defecto; LAN solo con `MOODBOARD_BIND=0.0.0.0`. La preview (`:8081`) siempre en loopback.
- `originals/`, `capture/`, `staging/`, `public/`, `preview/` y `.cache/` fuera de git. Van a la copia de seguridad (Time Machine) junto con el repo.
- Syncthing: carpeta de capturas solo con el iPhone y solo por LAN; GUI en loopback; la ingesta no escribe fuera de `capture/` e `inbox/`, y `process` solo en `staging/` (guarda `write_scope`).
- Agente: Ollama solo en loopback (el cliente rechaza otro host e ignora proxies); el backend `api` exige flag por ejecución y nunca ve capturas `private`; la respuesta se valida y se comprueba antes de tocar `staging/`.
- Cabeceras `noindex` y `X-Robots-Tag` aunque solo se sirva en local.

## Pruebas de Miguel

- [ ] **F7 · editar desde el iPhone:** una captura `edit: <id de una de tus notas>` con `añade al final: …`; `make notes-review`, `make notes-accept ID=e-…`, y `make preview` para verla en `http://127.0.0.1:8081/notes/` antes de publicarla. Prueba también a editar la nota en el Mac antes de aceptar (debe fusionar o avisar del conflicto sin tocarla).
- [ ] **F6 · golden set real:** sustituye/añade en `moodboard/tests/golden/captures/` hasta 30 capturas tuyas **anonimizadas**; `make golden MODEL=…` con cada candidato; en `review.md` marca las que aceptarías (objetivo ≥ 80 %) y comprueba que ninguna aceptada añade un hecho; < 60 s por nota. Fija el ganador en `[agent] model`.
- [ ] **F5 · captura real:** empareja Möbius Sync, reserva DHCP del iPhone, `syncthing-setup` (dry run → `--apply`), crea el Atajo, y con `make watch` en marcha envía 3 capturas (una con foto, una en modo avión y otra al volver). Deben aparecer en `make notes-review` en < 2 min desde que el iPhone está en la Wi-Fi. Acepta una y rechaza otra.
- [ ] **F4 · tus 3 primeras notas:** `make notes-new TITLE=…` ×3, escribe, `status: ready`, `make notes-publish ID=…`, `make build`, y revisa `http://127.0.0.1:8080/notes/`. Commit de `notes/` (el hook valida).
- [ ] **F3 · 2 semanas de uso diario** (en paralelo con las fases 4+): `make watch` en una terminal y alta diaria. Al final decide en DDR-004 si la rejilla sigue en celdas uniformes o pasa a masonry (con fotos muy apaisadas se ven márgenes arriba y abajo de la celda 4:5).
- [ ] **F2 · Lighthouse en tu Chrome** sobre `http://127.0.0.1:8080` con tus fotos (el gate usa Chromium en Docker con datos sintéticos).
- [ ] **F1 · 20 fotos reales:** suelta 20 fotos tuyas (mezcla iPhone HEIC y descargas) en `moodboard/inbox/`, ejecuta `make add` cronometrando desde que las arrastras hasta que aparecen en `http://127.0.0.1:8080` (objetivo: < 1 min). Después `make check` debe decir `OK`.
