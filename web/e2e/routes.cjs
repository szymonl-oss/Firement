// Każdy widok aplikacji na każdym szczeblu i w każdym trybie: strona się renderuje (treść, nie pusty ekran),
// bez błędów JS; na mapie nakładka deck.gl ma warstwy. Stare linki (delta, infra, pozary…) działają jako aliasy.
const H = require("./helpers.cjs");
const { base, out } = H.args("routes");

const AREAS = ["pl", "woj:22", "kppsp:1331913", "gmi:2206011"];
const VIEWS = ["pulpit", "mapa", "sztab", "sluzba", "analityka", "dziennik"];
const ALIASES = ["delta", "infra", "pozary", "zagrozenia"];
const MODES = ["orkan", "wezbranie_odra", "powodz2024", "biebrza2020", "susza2022"];

async function check(p, hash, { map = false } = {}) {
  p.errs.length = 0;
  await p.goto(base + "/" + hash);
  // raport dla jednostki to osobna strona do druku (bez <main>) — wtedy treść całego dokumentu
  const sel = () => (document.querySelector("main") || document.body)?.innerText || "";
  await p.waitForFunction((f) => eval(f)().trim().length > 80, sel.toString(), { timeout: 30000 }).catch(() => {});
  await p.waitForTimeout(1500);
  const txt = (await p.evaluate((f) => eval(f)(), sel.toString())).trim();
  let extra = "";
  let good = txt.length > 80 && !p.errs.length;
  if (map) {
    await H.settle(p, 15000);
    let s = await H.deckState(p);
    for (let i = 0; i < 16 && !(s.ready && s.layers > 0); i++) { await p.waitForTimeout(500); s = await H.deckState(p); }
    extra = `, deck.gl ${s.layers} warstw`;
    good = good && s.ready && s.layers > 0;
  }
  H.ok(good, `${hash} — ${txt.length} znaków treści${extra}${p.errs.length ? "; błędy: " + p.errs.slice(0, 2).join(" | ").slice(0, 300) : ""}`);
  if (!good) await p.screenshot({ path: `${out}/${hash.replace(/\W+/g, "_")}.png` });
}

(async () => {
  const b = await H.launch();
  const p = await H.page(b);
  for (const a of AREAS) for (const v of VIEWS) await check(p, `#/${v}/${a}`, { map: v === "mapa" });
  for (const v of ALIASES) await check(p, `#/${v}/woj:22`, { map: true });
  for (const m of MODES) {
    await check(p, `#/mapa/pl?tryb=${m}`, { map: true });
    await check(p, `#/pulpit/woj:22?tryb=${m}`);
  }
  await check(p, "#/raport/kppsp:1331913");
  // telefon: każdy widok na szczeblu KP
  const m = await H.page(b, { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  for (const v of VIEWS) await check(m, `#/${v}/kppsp:1331913`, { map: v === "mapa" });
  await b.close();
  H.summary("routes");
})().catch((e) => { console.error(e); process.exitCode = 1; });
