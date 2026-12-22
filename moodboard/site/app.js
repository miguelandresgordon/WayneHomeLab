// Moodboard (DDR-001): scroll infinito sobre el manifest paginado y visor a pantalla completa.
// Sin framework ni bundler: el navegador ejecuta exactamente este fichero.
const grid = document.getElementById("grid");
const BATCH = 24; // celdas por tanda: la primera carga nunca pasa de 24 imágenes
const EAGER = 4; // primera fila: sin lazy para no retrasar el LCP
const SIZES = "(min-width: 1600px) 20vw, (min-width: 1100px) 25vw, (min-width: 700px) 33vw, 50vw";

const items = [];
let pages = [];
let nextPage = 0;
let rendered = 0;
let busy = null;

async function getJSON(path) {
  const res = await fetch(path); // nginx: Cache-Control no-cache → siempre revalida
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

function width(src) {
  return Number(src.match(/-(\d+)\.webp$/)[1]);
}

function srcset(src) {
  const unique = [...new Set([src.sm, src.md, src.lg])];
  return unique.map((s) => `${s} ${width(s)}w`).join(", ");
}

function cell(it, i) {
  const a = document.createElement("a");
  a.className = "cell";
  a.href = it.src.lg;
  a.dataset.i = String(i);
  a.setAttribute("aria-label", "ampliar imagen");
  const img = new Image(it.w, it.h); // width/height: el navegador reserva el hueco
  img.alt = "";
  img.decoding = "async";
  img.loading = i < EAGER ? "eager" : "lazy";
  if (i === 0) img.fetchPriority = "high";
  img.style.backgroundColor = it.color;
  img.sizes = SIZES;
  img.srcset = srcset(it.src);
  img.src = it.src.md;
  img.addEventListener("load", () => img.classList.add("ok"), { once: true });
  a.append(img);
  return a;
}

const done = () => rendered >= items.length && nextPage >= pages.length;

async function fill() {
  while (items.length - rendered < BATCH && nextPage < pages.length) {
    items.push(...(await getJSON(`manifest/${pages[nextPage++]}`)));
  }
}

function render() {
  busy ??= (async () => {
    await fill();
    const frag = document.createDocumentFragment();
    const end = Math.min(items.length, rendered + BATCH);
    for (let i = rendered; i < end; i++) frag.append(cell(items[i], i));
    grid.append(frag);
    rendered = end;
    if (done()) {
      observer.disconnect();
      sentinel.remove();
    } else {
      observer.unobserve(sentinel); // re-observar: si sigue visible, vuelve a disparar
      observer.observe(sentinel);
    }
  })().finally(() => {
    busy = null;
  });
  return busy;
}

// Centinela una pantalla por debajo del final: la siguiente tanda llega antes de verse.
const sentinel = document.createElement("div");
sentinel.className = "sentinel";
sentinel.setAttribute("aria-hidden", "true");
const observer = new IntersectionObserver((entries) => {
  if (entries.some((e) => e.isIntersecting)) render();
}, { rootMargin: "0px 0px 100% 0px" });

// Visor: la versión lg a pantalla completa; Esc o clic cierran, las flechas navegan.
const box = document.createElement("dialog");
box.className = "lightbox";
box.setAttribute("aria-label", "imagen ampliada");
const big = new Image();
big.alt = "";
big.decoding = "async";
big.addEventListener("load", () => (big.style.backgroundColor = "")); // placeholder solo mientras carga
box.append(big);
let current = -1;

function show(i) {
  if (i < 0 || i >= rendered) return;
  current = i;
  const it = items[i];
  big.width = it.w;
  big.height = it.h;
  big.style.backgroundColor = it.color;
  big.src = it.src.lg;
  if (!box.open) box.showModal();
}

grid.addEventListener("click", (e) => {
  const a = e.target.closest("a.cell");
  if (!a) return;
  e.preventDefault();
  show(Number(a.dataset.i));
});
box.addEventListener("click", () => box.close());
box.addEventListener("close", () => grid.querySelector(`[data-i="${current}"]`)?.focus());
document.addEventListener("keydown", async (e) => {
  if (!box.open) return;
  if (e.key === "Escape") box.close();
  else if (e.key === "ArrowLeft") show(current - 1);
  else if (e.key === "ArrowRight") {
    if (current + 1 >= rendered && !done()) await render();
    show(current + 1);
  }
});

// Enlace profundo: /#<id> abre esa imagen en el visor («ver en el moodboard» desde una nota).
async function openFromHash() {
  const id = decodeURIComponent(location.hash.slice(1));
  if (!/^[0-9a-f]{8,12}$/.test(id)) return;
  let i = items.findIndex((it) => it.id === id);
  while ((i < 0 || i >= rendered) && !done()) {
    await render();
    i = items.findIndex((it) => it.id === id);
  }
  if (i >= 0 && i < rendered) show(i);
}

const index = await getJSON("manifest/index.json");
pages = index.pages;
document.body.append(box);
grid.after(sentinel);
await render();
observer.observe(sentinel);
window.addEventListener("hashchange", openFromHash);
await openFromHash();
