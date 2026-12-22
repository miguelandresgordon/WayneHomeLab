# DDR-001 · Moodboard infinito: arquitectura y despliegue local

14 dic 2026 · @Miguel

## Resumen

El moodboard se construye como un sitio estático sin framework: una carpeta de imágenes optimizadas más un manifest JSON paginado que un script Python regenera cada vez que se añaden fotos. Estado: propuesto. Alcance: implementación en local.

- **Alta diaria:** se sueltan los archivos en `inbox/` y se ejecuta `make add`; el script optimiza, deduplica y publica.
- **Visualización:** una rejilla limpia, sin texto ni interfaz, que carga más fotos al hacer scroll.
- **Local:** un contenedor nginx sirve la carpeta `public/`; sin base de datos, sin API, sin build de Node.
- **Fuera de este DDR:** hosting, dominio, CDN y publicación pública.

## Contexto y objetivos

Jjjjound funciona porque elimina todo salvo la imagen: un flujo continuo, sin texto, curado por una sola persona. Este proyecto replica ese principio como moodboard personal que se actualiza a diario y se contempla sin fricción.

**Objetivos**

- Flujo continuo de imágenes sin texto, títulos ni botones visibles.
- Añadir una imagen al día en menos de un minuto.
- Carga rápida y sin saltos de layout en móvil y escritorio.
- Un sitio que dure años sin mantenimiento: pocas piezas y ninguna con estado oculto.

**No objetivos (v1)**

- Cuentas, comentarios, likes o buscador.
- Pies de foto, etiquetas visibles o categorías en la interfaz.
- Panel de administración web (queda como opción de fase 2).
- Hosting, dominio, CDN y analítica.

## Drivers y requisitos no funcionales

La decisión la gobiernan siete drivers; el primero (fricción diaria) pesa más que el resto, porque un moodboard que cuesta actualizar se abandona.

| Driver | Requisito | Verificación |
| --- | --- | --- |
| Fricción diaria | Alta de una imagen en menos de 1 minuto, sin editar código | Cronometrar `inbox/` → `make add` → recarga |
| Rendimiento | LCP < 2,5 s en 4G simulada; CLS ≈ 0; primera carga de 24 imágenes como máximo | Lighthouse en Chrome |
| Escala | 5.000 imágenes sin degradar el scroll | Dataset sintético |
| Operación | Sin base de datos ni proceso de aplicación; solo servidor de ficheros estáticos | Revisar `docker-compose.yml` |
| Portabilidad | `public/` funciona con cualquier servidor de ficheros, incluidos equipos de poca RAM como una Raspberry Pi 3 | Servir con nginx en otro equipo |
| Reproducibilidad | Manifest y derivados regenerables desde `originals/` | `make rebuild` da el mismo resultado |
| Accesibilidad | Teclado, `prefers-reduced-motion`, contraste suficiente | Lighthouse + revisión manual |

## Opciones evaluadas

Se elige la opción A porque el contenido es de solo lectura para el visitante y cambia una vez al día: precalcularlo es más barato y robusto que servirlo de forma dinámica.

| Opción | Alta diaria | Piezas en operación | Rendimiento | Veredicto |
| --- | --- | --- | --- | --- |
| A. Estático + manifest + script Python | Soltar en carpeta y 1 comando | Servidor de ficheros | Máximo: todo precalculado | **Elegida** |
| B. Astro o Next.js con colecciones de contenido | Soltar archivo y rebuild | Toolchain Node + SSG o servidor | Bueno, con runtime JS extra | Descartada: más dependencias que valor |
| C. CMS headless (Directus, Strapi) | Interfaz web cómoda | CMS + base de datos + API + almacenamiento | Depende de caché o CDN | Descartada: sobredimensionada para un autor |
| D. FastAPI + SQLite + subida desde navegador | Arrastrar al navegador | Proceso Python + SQLite | Bueno con caché | Aplazada: panel de fase 2 sobre el mismo pipeline |
| E. Servicio externo (Are.na, Pinterest, Tumblr) | Muy cómoda | Ninguna | Fuera de tu control | Descartada: sin control de diseño ni de los datos |

Toda la inteligencia (optimizar, dimensionar, deduplicar) ocurre una vez, en el alta, y no en cada visita. La opción D no se descarta: si `make add` resulta incómodo tras unas semanas de uso, se añade una interfaz local encima del mismo script.

## Decisión y arquitectura

Se adopta la opción A: un sitio estático alimentado por un script Python que procesa las imágenes una sola vez, al añadirlas.

```mermaid
flowchart LR
  subgraph MAC["Mac de desarrollo · solo al añadir"]
    IN["inbox/<br/>fotos nuevas · jpg, png, heic"] --> ADD["moodboard.py add<br/>optimiza, deduplica<br/>genera el manifest"]
    ADD --> PUB["public/<br/>img/ y manifest/<br/>100 % regenerable"]
    ADD -->|guarda el original| ORIG["originals/<br/>fuente de verdad<br/>+ data/items.json"]
  end
  subgraph ON["Siempre activo"]
    NG["nginx en Docker<br/>sirve ficheros<br/>localhost:8080"]
  end
  PUB --> NG
  NG -->|al visitar| BR["Navegador<br/>app.js + scroll<br/>carga bajo demanda"]
```

*Todo se procesa al añadir una foto; servir es solo leer ficheros.*

  + inbox/ · fotos nuevas · jpg, png, heic
  + moodboard.py add · optimiza, deduplica · genera el manifest
  + public/ · img/ y manifest/ · 100 % regenerable
  + originals/ · fuente de verdad · + data/items.json
+ Siempre activo
+ nginx en Docker · sirve ficheros · localhost:8080
+ Navegador · app.js + scroll · carga bajo demanda
+ inbox/ → moodboard.py add
+ moodboard.py add → public/
+ public/ → nginx en Docker
+ moodboard.py add → originals/: guarda el original
+ nginx en Docker → Navegador: al visitar

El script es la única pieza con lógica. nginx solo entrega `public/`, y el navegador pide páginas del manifest y fotos a medida que se hace scroll.

## Modelo de datos

La fuente de verdad son los archivos de `originals/` y `data/items.json`; todo lo que hay en `public/` es derivado y se puede regenerar. Los metadatos privados (origen, notas, hash perceptual) nunca salen a `public/`.

El visitante descarga `manifest/index.json` y después una página de 48 elementos cada vez, de la más reciente a la más antigua:

```json
{
  "id": "a1b2c3d4",
  "added": "2026-12-14",
  "w": 1600,
  "h": 2000,
  "color": "#d9d2c5",
  "src": {
    "sm": "img/a1b2c3d4-480.webp",
    "md": "img/a1b2c3d4-960.webp",
    "lg": "img/a1b2c3d4-1600.webp"
  }
}
```

| Campo | Decisión | Motivo |
| --- | --- | --- |
| `id` | Primeros 8 caracteres hex del SHA-256 del original | El alta es idempotente y los duplicados exactos se rechazan |
| `w`, `h` | Dimensiones del derivado más grande | Reservar el hueco antes de cargar evita saltos de layout |
| `color` | Color dominante | Placeholder mientras llega la imagen |
| Páginas de 48 | Un fichero `page-0001.json`, `page-0002.json`… | Primera carga ligera y escala a miles de imágenes |
| Orden | `added` descendente | Lo nuevo aparece arriba, como un diario |

## Pipeline de imágenes

Un único script, `tools/moodboard.py`, concentra todo el procesado y se ejecuta solo en el Mac de desarrollo; el servidor nunca procesa imágenes. Comandos: `add`, `rebuild`, `remove`, `check` y `watch`. Dependencias: Pillow, `imagehash` y `pillow-heif` para fotos HEIC del iPhone.

Cada alta recorre estos pasos:

1. Leer `inbox/` (jpg, png, webp, heic) y saltar lo que ya está procesado.
2. Corregir la orientación EXIF y **eliminar todos los metadatos**, GPS incluido, antes de generar nada.
3. Calcular el SHA-256 (el `id`) y el hash perceptual; rechazar el duplicado exacto y avisar del casi duplicado con un umbral configurable.
4. Generar tres derivados WebP de 480, 960 y 1600 px de ancho, sin ampliar nunca la imagen.
5. Extraer dimensiones y color dominante.
6. Mover el original a `originals/AAAA/MM/` y registrar la entrada en `data/items.json`.
7. Regenerar las páginas del manifest de forma atómica: escribir en un directorio temporal y renombrar.

`rebuild` repite los pasos 4 a 7 para todo `originals/`, de modo que cambiar tamaños o calidad es un solo comando. AVIF queda como derivado adicional opcional para una fase posterior.

## Frontend

El cliente es HTML, CSS y unas 150 líneas de JavaScript en módulos ES, sin framework ni bundler: el navegador ejecuta exactamente lo que hay en `site/`.

| Aspecto | Decisión | Motivo |
| --- | --- | --- |
| Rejilla | CSS Grid de celdas uniformes; la imagen se muestra entera (`object-fit: contain`) sobre fondo claro; 2 columnas en móvil, 3 en tablet, 4 o 5 en escritorio | Layout predecible sin JavaScript y estética de catálogo limpio |
| Scroll infinito | `IntersectionObserver` sobre un centinela situado una o dos pantallas antes del final; al cruzarlo se carga la siguiente `page-NNNN.json` | Sin listeners de scroll y sin descargar el manifest completo |
| Imágenes | `<img>` con `srcset`, `sizes`, `width`, `height`, `loading=lazy` y `decoding=async`; el color dominante rellena el hueco | CLS ≈ 0 y menos datos descargados |
| Coste de render | `content-visibility: auto` con `contain-intrinsic-size` en cada celda | Mantiene el scroll fluido con miles de nodos; solo se virtualiza si se mide un problema |
| Fin del flujo | Al agotar las páginas, el flujo se detiene | El modo bucle o aleatorio queda como pregunta abierta |
| Ampliación | Clic abre la versión `lg` a pantalla completa; `Esc` o clic la cierran; las flechas navegan | Única interacción y sin ningún texto |
| Accesibilidad | `alt` vacío por defecto (imagen decorativa), foco visible, fundidos desactivados con `prefers-reduced-motion` | Cumple el requisito sin añadir texto a la página |
| Cromo | Sin cabecera, pie, menú ni título visible; solo márgenes | Es el principio de diseño del proyecto |

## Flujo de administración diaria

Añadir una foto es soltar un archivo y ejecutar un comando; el resto es automático.

1. Guardar o arrastrar la imagen a `inbox/`.
2. Ejecutar `make add`: procesa todo `inbox/` y lo deja vacío.
3. Recargar `http://localhost:8080`; el contenedor ya está en marcha y la imagen aparece la primera.
4. Para retirar una imagen, `make remove ID=a1b2c3d4`; el original pasa a `trash/` y no se borra.
5. Confirmar el día en git: `git commit -am` sobre `data/items.json` deja un histórico de curación.

Si el paso 2 resulta una molestia, `make watch` vigila `inbox/` con `watchdog` y ejecuta el alta en cuanto aparece un archivo nuevo: cero comandos diarios.

## Entorno local

El entorno de desarrollo es el MacBook Air M3 (16 GB) con Python 3.12 o superior y Docker Desktop; las imágenes de nginx y Python son multi-arquitectura, así que corren nativas en arm64. Estructura del repositorio:

```text
moodboard/
├── inbox/              # imágenes nuevas; se vacía en cada alta
├── originals/          # originales por AAAA/MM (fuera de git)
├── trash/              # imágenes retiradas (fuera de git)
├── data/items.json     # fuente de verdad de los metadatos (en git)
├── tools/moodboard.py  # CLI: add, rebuild, remove, check, watch
├── site/               # index.html, app.js, styles.css (en git)
├── public/             # salida generada: site/ + img/ + manifest/ (fuera de git)
├── docker-compose.yml
├── nginx.conf
├── Makefile
└── pyproject.toml
```

El servidor local monta `public/` en solo lectura:

```yaml
services:
  web:
    image: nginx:alpine
    ports: ['8080:80']
    volumes:
      - ./public:/usr/share/nginx/html:ro
      - ./nginx.conf:/etc/nginx/conf.d/default.conf:ro
```

Los derivados llevan el hash en el nombre, así que se pueden cachear para siempre; el manifest, no:

```nginx
server {
  listen 80;
  root /usr/share/nginx/html;
  gzip on;
  gzip_types application/json text/css application/javascript;
  location /img/      { add_header Cache-Control 'public, max-age=31536000, immutable'; }
  location /manifest/ { add_header Cache-Control 'no-cache'; }
}
```

Comandos del día a día:

```make
setup:
	python3 -m venv .venv && .venv/bin/pip install -e .
up:
	docker compose up -d
add:
	.venv/bin/python tools/moodboard.py add
rebuild:
	.venv/bin/python tools/moodboard.py rebuild
watch:
	.venv/bin/python tools/moodboard.py watch
check:
	.venv/bin/python tools/moodboard.py check
```

Sin Docker, `python3 -m http.server -d public 8080` sirve el sitio igual de bien durante el desarrollo. En el PC con Windows 11 los mismos comandos funcionan bajo WSL2; fuera de WSL se sustituye `make` por llamadas directas a `python tools\moodboard.py`.

## Consecuencias y riesgos

La arquitectura gana simplicidad y velocidad a cambio de no tener un panel web de alta: la administración es un comando de terminal sobre una carpeta.

| Riesgo | Impacto | Mitigación |
| --- | --- | --- |
| Pérdida de `originals/`, que queda fuera de git | Alto | Copia de seguridad automática (Time Machine o NAS); `make rebuild` demuestra que todo se recupera desde los originales |
| Derechos de autor al publicar imágenes de terceros | Alto al salir de local | No aplica en local; antes de publicar, usar imágenes propias o con licencia y guardar el origen en `data/items.json` para poder retirarlas |
| Metadatos personales (GPS en EXIF) | Medio | Borrado obligatorio en el pipeline y comprobación en `make check` de que ningún archivo de `public/` conserva EXIF |
| Manifest corrupto por un fallo a medias | Medio | Escritura atómica y validación de ids contra ficheros en `make check` |
| Miles de nodos DOM | Medio | `content-visibility: auto`; medir antes de virtualizar |
| Casi duplicados que pasan el filtro exacto | Bajo | Hash perceptual con aviso al añadir |

## Plan de implementación

La implementación local se hace en cuatro fases secuenciales; no se pasa a la siguiente sin cumplir la puerta de la anterior.

```mermaid
flowchart LR
  F0["0 · Esqueleto<br/>repo, Docker, nginx<br/>página vacía"] -->|"docker compose up<br/>sirve public/ en localhost:8080"| F1["1 · Pipeline<br/>add y derivados WebP<br/>manifest y dedupe"]
  F1 -->|"20 fotos procesadas<br/>make check en verde<br/>rebuild idempotente"| F2["2 · Frontend<br/>rejilla y scroll<br/>lightbox y a11y"]
  F2 -->|"LCP < 2,5 s y CLS ≈ 0<br/>con 5.000 imágenes sintéticas"| F3["3 · Uso diario<br/>2 semanas de uso<br/>con make watch"]
  F3 -->|"alta en menos de 1 min<br/>decidir rejilla y hosting<br/>en DDR-004 y DDR-003"| END(("✓"))
```

*Cuatro fases; cada flecha es la puerta que se comprueba antes de pasar a la siguiente.*

**Tareas inmediatas (fases 0 y 1)**

- [ ] Crear el repositorio con la estructura de la sección Entorno local.
- [ ] Levantar nginx con `docker compose up -d` y comprobar que sirve `public/index.html`.
- [ ] Escribir `moodboard.py add` con borrado de EXIF, derivados WebP y manifest paginado.
- [ ] Preparar 20 fotos de prueba y un generador de 5.000 imágenes sintéticas.
- [ ] Añadir `make check` (ids contra ficheros y ausencia de EXIF en `public/`).

## Decisiones futuras y preguntas abiertas

Ninguna bloquea la fase local; las tres primeras se resuelven al probar el prototipo.

- **Fin del flujo:** ¿se detiene al agotar las páginas, o vuelve a empezar con orden aleatorio?
- **Orden:** ¿cronológico inverso siempre, o mezcla aleatoria en cada visita?
- **Rejilla:** ¿celdas uniformes o masonry? Si las imágenes son muy heterogéneas, DDR-004 compara ambas con el mismo manifest (renumerado por DDR-002).
- **Originales:** ¿disco local con copia, Git LFS o almacenamiento de objetos?
- **Alta desde navegador:** panel local con FastAPI sobre el mismo pipeline si `make add` incomoda tras unas semanas.
- **Publicación:** hosting (Cloudflare Pages, GitHub Pages o servidor propio), dominio y `noindex`; exige resolver antes el asunto de derechos de las imágenes. Es el tema de DDR-003.
- **AVIF:** derivado adicional una vez medido el ahorro real sobre WebP.

## Ajustes de implementación (WayneHomeLab)

El proyecto vive en `moodboard/` dentro del monorepo WayneHomeLab; todas las rutas de este documento son relativas a esa carpeta. Ajustes aplicados al implementar, con su motivo:

- **Entorno:** venv propio gestionado con `uv` (`.python-version` 3.13, `uv.lock`); `make setup` = `uv sync --locked`. Fijar Pillow y libwebp es lo que hace que `make rebuild` dé los mismos bytes.
- **Raíz de datos configurable** (`MOODBOARD_HOME`): los tests y el benchmark de 5.000 imágenes nunca tocan los datos reales.
- **nginx endurecido:** `nginxinc/nginx-unprivileged:1.30-alpine` fijado (multi-arch), `read_only`, `cap_drop: ALL`, `no-new-privileges`, límites de 64 MiB / 0,25 CPU. Escucha en el puerto interno 8080; el publicado se enlaza a `127.0.0.1` salvo `MOODBOARD_BIND=0.0.0.0` en `.env` (opt-in para la LAN).
- **Escritura atómica de directorios:** `rename()` sobre un directorio no vacío falla en POSIX; los subárbolos generados (`manifest/`, `notes/`) se escriben en `public/.gen/<nombre>-<hash>/` y se publican cambiando un symlink relativo con `os.replace`. `public/` nunca se reemplaza (es un bind mount).

Detalle completo y ajustes de la v2 en [DDR-002 · Ajustes de implementación](DDR-002-moodboard-notas-ingesta-movil.md#ajustes-de-implementación-waynehomelab).
