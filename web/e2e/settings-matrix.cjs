// Macierz konfiguracji: motyw (dzień/noc) × profil widoku (KP, KW, KCKRiOL, prewencja, analityk) × obszar
// (kraj, województwo, KP, gmina) + presety warstw. Na każdej kombinacji: mapa nie jest pusta, brak błędów JS,
// a po zmianie podkładu (Ortofoto → Mapa) zostają te same warstwy deck.gl.
const H = require("./helpers.cjs");
const { base, out } = H.args("settings-matrix");

const THEMES = ["light", "dark"];
const PROFILES = ["kp", "kw", "kg", "prewencja", "analityk"];
const AREAS = ["pl", "woj:22", "kppsp:1331913", "gmi:2206011"];
const PRESETS = ["Przegląd", "Powódź", "Wichura i burze", "Pożary", "Akcje i siły", "Siły"];

async function ready(p) {
  await H.settle(p, 15000);
  let s = await H.deckState(p);
  for (let i = 0; i < 16 && !(s.ready && s.layers > 0); i++) { await p.waitForTimeout(500); s = await H.deckState(p); }
  return s;
}
async function baseSwitch(p, tag, s0) {
  for (const label of ["Ortofoto", "Mapa"]) {
    if (!(await p.locator(".base-bar.open").count()) && await p.locator(".base-bar .base-toggle").isVisible().catch(() => false)) await p.click(".base-bar .base-toggle");
    await p.click(`.base-bar .base-body button:has-text('${label}')`);
  }
  const s = await ready(p);
  return s.layers === s0.layers && s.ids.join() === s0.ids.join();
}

(async () => {
  const b = await H.launch();
  for (const th of THEMES) for (const pr of PROFILES) {
    const p = await H.page(b, { init: { "pozoga.theme": th, "pozoga.profile": pr, "pozoga.basemap": JSON.stringify({ base: "mapa", t3d: false, contours: false }) } });
    for (const a of AREAS) {
      p.errs.length = 0;
      await p.goto(base + `/#/mapa/${a}`);
      await p.waitForSelector(".base-bar", { timeout: 40000 });
      const s0 = await ready(p);
      const same = await baseSwitch(p, `${th}/${pr}/${a}`, s0);
      const dataTheme = await p.evaluate(() => document.documentElement.dataset.theme);
      const good = s0.layers > 0 && same && !p.errs.length && dataTheme === th;
      H.ok(good, `${th} · ${pr} · ${a}: ${s0.layers} warstw, ${s0.picked} obiektów, podkład ${same ? "bez utraty" : "TRACI WARSTWY"}${p.errs.length ? "; " + p.errs[0].slice(0, 200) : ""}`);
      if (!good) await p.screenshot({ path: `${out}/${th}_${pr}_${a.replace(":", "_")}.png` });
    }
    await p.context().close();
  }
  // presety warstw (woj. pomorskie): każdy zestaw daje warstwy i przeżywa zmianę podkładu
  const p = await H.page(b);
  await p.goto(base + "/#/mapa/woj:22");
  await p.waitForSelector(".base-bar", { timeout: 40000 });
  if (!(await p.locator(".lp-presets").count())) await p.click(".map-btn-left").catch(() => {});
  for (const pre of PRESETS) {
    p.errs.length = 0;
    await p.click(`.lp-presets button:has-text('${pre}')`);
    const s0 = await ready(p);
    const same = await baseSwitch(p, pre, s0);
    H.ok(s0.layers > 0 && same && !p.errs.length, `preset „${pre}”: ${s0.layers} warstw (${s0.ids.join(", ")}), podkład ${same ? "bez utraty" : "TRACI WARSTWY"}${p.errs.length ? "; " + p.errs[0].slice(0, 200) : ""}`);
  }
  await p.screenshot({ path: `${out}/presety.png` });
  await b.close();
  H.summary("settings-matrix");
})().catch((e) => { console.error(e); process.exitCode = 1; });
