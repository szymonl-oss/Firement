// Wspólne funkcje testów E2E Pożogi (Playwright). Użycie: node e2e/<test>.cjs [URL] [katalog_zrzutów]
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

function args(name) {
  const base = (process.argv[2] || "http://localhost:8090").replace(/\/$/, "");
  const out = process.argv[3] || path.join(__dirname, "..", "..", ".e2e-out", name);
  fs.mkdirSync(out, { recursive: true });
  return { base, out };
}

const results = [];
function ok(c, msg) {
  results.push({ ok: !!c, msg });
  console.log((c ? "OK  " : "FAIL") + " " + msg);
  if (!c) process.exitCode = 1;
}
function summary(name) {
  const f = results.filter((r) => !r.ok).length;
  console.log(`== ${name}: ${results.length - f}/${results.length} OK${f ? `, ${f} FAIL` : ""}`);
}

async function launch() {
  return chromium.launch({ args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
}

/** Nowa karta z zebraniem błędów konsoli; domyślny obszar woj. pomorskie, bez okna pierwszej wizyty. */
async function page(browser, opts = {}) {
  const { viewport = { width: 1440, height: 950 }, area = "woj:22", init = {} , ...ctxOpts } = opts;
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1, ...ctxOpts });
  const p = await ctx.newPage();
  p.errs = [];
  p.on("pageerror", (e) => p.errs.push("PAGEERR " + e.message));
  p.on("console", (m) => { if (m.type() === "error" && !/404|Failed to load resource|ERR_|net::|tile|WebGL|GPU stall/i.test(m.text())) p.errs.push(m.text()); });
  await p.addInitScript(([area, init]) => {
    localStorage.setItem("pozoga.area", area); localStorage.setItem("pozoga.onboarded", "1"); localStorage.setItem("pozoga.legend", "0");
    for (const [k, v] of Object.entries(init)) localStorage.setItem(k, v);
  }, [area, init]);
  return p;
}

/** Stan nakładki deck.gl: warstwy z danymi i liczba obiektów do kliknięcia na ekranie. */
async function deckState(p, which = "main") {
  return p.evaluate((which) => {
    const ov = (window.__pozogaOverlays || {})[which];
    const deck = ov && ov._deck;
    if (!deck) return { ready: false, layers: [], ids: [], picked: 0 };
    const layers = (deck.props.layers || []).flat(Infinity).filter(Boolean);
    const withData = layers.filter((l) => {
      const d = l.props && l.props.data;
      return d && (Array.isArray(d) ? d.length > 0 : typeof d === "object" ? (d.features ? d.features.length > 0 : true) : true);
    });
    const cv = deck.getCanvas ? deck.getCanvas() : deck.canvas;
    let picked = 0;
    try {
      const w = cv ? cv.clientWidth : 800, h = cv ? cv.clientHeight : 600;
      picked = deck.pickObjects({ x: 0, y: 0, width: w, height: h, maxObjects: 400 }).length;
    } catch (e) { picked = -1; }
    return { ready: true, layers: withData.length, ids: withData.map((l) => l.id).sort(), picked };
  }, which);
}

async function settle(p, ms = 15000) {
  await p.waitForTimeout(600);
  await p.waitForFunction(() => window.__pozogaMap && window.__pozogaMap.loaded() && window.__pozogaMap.areTilesLoaded(), null, { timeout: ms }).catch(() => {});
  await p.waitForTimeout(1200);
}

async function startExercise(p, base, name, speed = "×8") {
  await p.goto(base + "/#/pulpit/woj:22");
  const start = p.locator(`.live-strip button:has-text('${name}')`);
  await start.waitFor({ timeout: 30000 });
  await start.click();
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  if (speed) await p.click(`.exercise-bar button:has-text('${speed}')`);
}

async function openIncident(p, title) {
  const row = p.locator(`.inc-row:has-text('${title}')`);
  // otwarta karta innego zdarzenia zasłania listę — najpierw ją zamknij
  const close = p.locator("button[aria-label='Zamknij kartę zdarzenia']");
  if (await close.count()) await close.first().click({ timeout: 5000 }).catch(() => {});
  // telefon: panel z listą bywa zwinięty („Panel «”) — rozwiń, zanim zaczniesz szukać zakładki „Zdarzenia”
  const panel = p.locator("button:has-text('Panel')");
  if (!(await p.locator(".live-seg").count()) && await panel.count()) { await panel.first().click().catch(() => {}); await p.waitForTimeout(800); }
  for (let i = 0; i < 40 && !(await row.count()); i++) {
    // panel otwiera się na „Do decyzji” — listę zdarzeń ma zakładka „Akcje”
    if (!(await p.locator(".live-seg").count())) await p.locator(".insp-tabs button:has-text('Akcje')").first().click({ timeout: 2000 }).catch(() => {});
    await p.locator(".live-seg button:has-text('Zdarzenia')").click({ timeout: 2000 }).catch(() => {});
    await p.waitForTimeout(1500);
  }
  for (let i = 0; i < 3 && !(await row.first().isVisible()) && await panel.count(); i++) {
    await panel.first().click().catch(() => {});
    await p.waitForTimeout(800);
  }
  await row.first().click();
  await p.waitForSelector(".inc-card", { timeout: 15000 });
}

async function setTheme(p, label /* "dzień" | "noc" */) {
  await p.click(".user-chip");
  await p.click(`.user-pop button:has-text('${label}')`);
  await p.keyboard.press("Escape").catch(() => {});
  await p.click("body", { position: { x: 5, y: 5 } }).catch(() => {});
}

module.exports = { args, ok, summary, launch, page, deckState, settle, startExercise, openIncident, setTheme, results };
