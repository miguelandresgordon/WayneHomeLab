// Gate de la fase 2 (DDR-001): Lighthouse (4G simulada, móvil) + comportamiento en Chromium.
// Lo ejecuta scripts/perf_gate.sh dentro de mcr.microsoft.com/playwright (sin navegador en el Mac).
import lighthouse from "lighthouse";
import * as chromeLauncher from "chrome-launcher";
import { chromium } from "playwright";

const BASE = process.env.BASE_URL;
const EXPECT = Number(process.env.EXPECT_ITEMS || 0);
const T = { lcpMs: 2500, cls: 0.01, a11y: 0.95, firstImagesMobile: 24, firstImagesDesktop: 48, frameP95Ms: 50 };
const fails = [];
const num = (v) => (typeof v === "number" ? v : NaN);
const check = (ok, msg) => { console.log(`${ok ? "ok  " : "FAIL"} ${msg}`); if (!ok) fails.push(msg); };

async function a11yOnly(chrome, url, label) {
  const { lhr } = await lighthouse(url, { port: chrome.port, output: "json", logLevel: "error", onlyCategories: ["accessibility"] });
  const score = num(lhr.categories.accessibility?.score);
  check(score >= T.a11y, `Lighthouse accesibilidad ${label} ${Math.round(score * 100)} ≥ ${T.a11y * 100}`);
  for (const ref of lhr.categories.accessibility.auditRefs) {
    if (lhr.audits[ref.id].score === 0) console.log(`     a11y: ${ref.id}`);
  }
}

// DDR-002 F4: /notes/ accesible y separado del moodboard (sin JS en /notes/, sin notes.css en /).
async function notesGate(browser, chrome) {
  const res = await fetch(new URL("manifest/notes/index.json", BASE)).catch(() => null);
  const list = res && res.ok ? await res.json() : [];
  if (!list.length) {
    console.log("     (sin notas publicadas: se omite el gate de /notes/)");
    return;
  }
  const note = new URL(`notes/${list[0].slug}/`, BASE).href;
  await a11yOnly(chrome, new URL("notes/", BASE).href, "/notes/");
  await a11yOnly(chrome, note, `/notes/${list[0].slug}/`);
  for (const [url, forbidden, label] of [
    [new URL("notes/", BASE).href, /\.js(\?|$)/, "/notes/ no carga JavaScript"],
    [note, /\.js(\?|$)/, "la nota no carga JavaScript"],
    [BASE, /notes\.css|\/notes\//, "/ no carga nada del cuaderno"],
  ]) {
    const page = await browser.newPage();
    const urls = [];
    page.on("request", (r) => urls.push(r.url()));
    await page.goto(url, { waitUntil: "networkidle" });
    const bad = urls.filter((u) => forbidden.test(new URL(u).pathname));
    check(bad.length === 0, `${label}${bad.length ? `: ${bad.join(", ")}` : ""}`);
    await page.close();
  }
  const page = await browser.newPage({ javaScriptEnabled: false });
  await page.goto(note);
  const ok = (await page.locator("article h1").count()) === 1;
  check(ok, "la nota se lee sin JavaScript");
  await page.close();
}

async function runLighthouse() {
  const chrome = await chromeLauncher.launch({
    chromePath: chromium.executablePath(),
    chromeFlags: ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
  });
  try {
    const { lhr } = await lighthouse(BASE, {
      port: chrome.port, output: "json", logLevel: "error", onlyCategories: ["performance", "accessibility"],
    });
    if (lhr.runtimeError) console.log(`     runtimeError: ${lhr.runtimeError.code}`);
    const lcp = num(lhr.audits["largest-contentful-paint"]?.numericValue);
    const cls = num(lhr.audits["cumulative-layout-shift"]?.numericValue);
    const a11y = num(lhr.categories.accessibility?.score);
    const imgs = (lhr.audits["network-requests"].details?.items || []).filter((r) => r.resourceType === "Image").length;
    check(lcp < T.lcpMs, `Lighthouse LCP ${Math.round(lcp)} ms < ${T.lcpMs} (móvil, 4G simulada)`);
    check(cls <= T.cls, `Lighthouse CLS ${cls.toFixed(4)} ≤ ${T.cls}`);
    check(a11y >= T.a11y, `Lighthouse accesibilidad ${Math.round(a11y * 100)} ≥ ${T.a11y * 100}`);
    check(imgs > 0 && imgs <= T.firstImagesMobile, `imágenes en la primera carga (móvil): ${imgs} (1–${T.firstImagesMobile})`);
    for (const [id, a] of Object.entries(lhr.audits)) {
      if (a.score === 0 && lhr.categories.accessibility.auditRefs.some((r) => r.id === id)) console.log(`     a11y: ${id}`);
    }
  } finally {
    await chrome.kill();
  }
}

async function frameP95(page, frames = 90) {
  return page.evaluate(async (n) => {
    const deltas = [];
    let last = performance.now();
    for (let i = 0; i < n; i++) {
      await new Promise((r) => requestAnimationFrame(r));
      window.scrollBy(0, 40);
      const now = performance.now();
      deltas.push(now - last);
      last = now;
    }
    deltas.sort((a, b) => a - b);
    return deltas[Math.floor(n * 0.95)];
  }, frames);
}

async function behaviour(browser, name, viewport, expectCols) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  const images = new Set();
  const pagesFetched = new Set();
  page.on("request", (r) => {
    if (r.resourceType() === "image") images.add(r.url());
    const m = r.url().match(/page-(\d+)\.json/);
    if (m) pagesFetched.add(Number(m[1]));
  });
  await page.goto(BASE, { waitUntil: "networkidle" });
  const first = images.size;
  const limit = name === "móvil" ? T.firstImagesMobile : T.firstImagesDesktop;
  check(first > 0 && first <= limit, `[${name}] imágenes antes de hacer scroll: ${first} (1–${limit})`);
  check((await page.evaluate(() => document.body.innerText.trim())) === "", `[${name}] sin texto visible`);
  const cols = await page.evaluate(() => getComputedStyle(document.getElementById("grid")).gridTemplateColumns.split(" ").length);
  check(expectCols.includes(cols), `[${name}] columnas: ${cols} (esperado ${expectCols.join("/")})`);
  const sized = await page.evaluate(() => [...document.querySelectorAll("#grid img")].every((i) => i.getAttribute("width") && i.getAttribute("height")));
  check(sized, `[${name}] todas las <img> llevan width y height`);

  const base = await frameP95(page);
  // Scroll infinito: bajar hasta que no crezca más el número de celdas.
  let count = 0;
  for (let i = 0; i < 4000; i++) {
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForTimeout(i < 5 ? 300 : 40);
    const n = await page.locator("#grid .cell").count();
    if (n === count && i > 5 && (!EXPECT || n >= EXPECT)) break;
    count = n;
  }
  const idx = await page.evaluate(async () => (await (await fetch("manifest/index.json")).json()).count);
  check(count === idx, `[${name}] scroll infinito llega al final: ${count}/${idx} celdas`);
  if (idx > 48) check(pagesFetched.has(2), `[${name}] carga page-0002.json al hacer scroll`);
  if (idx >= 1000) {
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight / 2));
    const loaded = await frameP95(page);
    const limitMs = Math.max(T.frameP95Ms, 2 * base);
    check(loaded <= limitMs, `[${name}] scroll con ${idx} celdas: p95 ${loaded.toFixed(1)} ms ≤ ${limitMs.toFixed(1)} (base ${base.toFixed(1)})`);
  }

  // Lightbox: clic → lg; flechas navegan; Esc cierra y devuelve el foco.
  await page.evaluate(() => window.scrollTo(0, 0));
  const firstCell = page.locator("#grid .cell").first();
  await firstCell.click({ timeout: 5000 });
  const dlg = page.locator("dialog.lightbox");
  check(await dlg.evaluate((d) => d.open).catch(() => false), `[${name}] clic abre el visor`);
  const src0 = await page.locator("dialog.lightbox img").getAttribute("src").catch(() => null);
  check(/-(1600|\d+)\.webp$/.test(src0 || "") && src0 === (await firstCell.getAttribute("href")), `[${name}] el visor muestra la versión lg`);
  await page.keyboard.press("ArrowRight");
  const src1 = await page.locator("dialog.lightbox img").getAttribute("src").catch(() => null);
  check(src1 && src1 !== src0, `[${name}] flecha derecha pasa a la siguiente`);
  await page.keyboard.press("ArrowLeft");
  check((await page.locator("dialog.lightbox img").getAttribute("src").catch(() => null)) === src0, `[${name}] flecha izquierda vuelve`);
  await page.keyboard.press("Escape");
  check(!(await dlg.evaluate((d) => d.open).catch(() => true)), `[${name}] Esc cierra el visor`);
  const focused = await page.evaluate(() => document.activeElement?.classList.contains("cell"));
  check(focused, `[${name}] el foco vuelve a la celda`);
  await ctx.close();
}

// F7: /#<id> abre el visor en esa imagen aunque esté más allá de la primera tanda.
async function deepLink(browser) {
  const index = await (await fetch(new URL("manifest/index.json", BASE))).json();
  const last = await (await fetch(new URL(`manifest/${index.pages.at(-1)}`, BASE))).json();
  const target = last.at(-1);
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await page.goto(new URL(`#${target.id}`, BASE).href, { waitUntil: "networkidle" });
  await page.waitForFunction(() => document.querySelector("dialog.lightbox")?.open, null, { timeout: 15000 });
  const src = await page.locator("dialog.lightbox img").getAttribute("src");
  check(src === target.src.lg, `/#${target.id} abre el visor en esa imagen (${index.pages.length} página/s)`);
  await page.close();
}

const guarded = async (label, fn) => {
  try { await fn(); } catch (e) { check(false, `${label}: ${e.message.split("\n")[0]}`); }
};
await guarded("Lighthouse", runLighthouse);
const browser = await chromium.launch({ args: ["--no-sandbox"] });
try {
  await guarded("móvil", () => behaviour(browser, "móvil", { width: 390, height: 844 }, [2]));
  await guarded("escritorio", () => behaviour(browser, "escritorio", { width: 1440, height: 900 }, [4, 5]));
  await guarded("enlace profundo", () => deepLink(browser));
  const chrome = await chromeLauncher.launch({
    chromePath: chromium.executablePath(),
    chromeFlags: ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
  });
  try {
    await guarded("notas", () => notesGate(browser, chrome));
  } finally {
    await chrome.kill();
  }
} finally {
  await browser.close();
}
console.log(`GATE: ${fails.length ? "FAIL" : "PASS"}`);
process.exit(fails.length ? 1 : 0);
