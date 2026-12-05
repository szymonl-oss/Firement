// (etap Q)  w wersji demonstracyjnej: karta „Teraz”, profil (Widok jak), stan źródeł, legenda, obrysy, ćwiczenie
const { chromium } = require("playwright");
const fs = require("fs");
const base = process.argv[2] || "http://localhost:8090";
const out = process.argv[3] || __dirname + "/q_static_shots";
fs.mkdirSync(out, { recursive: true });
const ok = (c, msg) => { console.log((c ? "OK  " : "FAIL") + " " + msg); if (!c) process.exitCode = 1; };
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
  const p = await ctx.newPage();
  const errs = [];
  p.on("pageerror", (e) => errs.push("PAGEERR " + e.message));
  await p.addInitScript(() => localStorage.setItem("pozoga.onboarded", "1"));
  for (const [area, prof] of [["pl", "KCKRiOL"], ["woj:22", "dyżurny KW"], ["kppsp:1331913", "dyżurny KP"]]) {
    await p.goto(base + `/#/pulpit/${area}`);
    await p.waitForSelector(".card.now [data-testid=do-decyzji], .card.now .now-band", { timeout: 60000 });   // widok „pełna lista” jest zapamiętany
    if (!(await p.locator(".card.now .now-band").count())) await p.click(".card.now .dec-all");   // pełna lista w pasmach
    await p.waitForSelector(".card.now .now-band", { timeout: 60000 });
    const head = await p.locator(".card.now .card-head").innerText();
    const bands = (await p.locator(".card.now .now-band").allInnerTexts()).map((x) => x.replace(/\s+/g, " "));
    ok(head.includes(prof) && bands.length === 3, `${area}: profil ${prof}; ${bands.join(" | ")}`);
  }
  await p.locator(".card.now").screenshot({ path: out + "/teraz_kp.png" });
  // Widok jak: KW na komendzie
  await p.click(".user-chip"); await p.selectOption("#prof-sel", "kw"); await p.keyboard.press("Escape");
  await p.waitForTimeout(400);
  ok(/dyżurny KW \(zmieniony\)/.test(await p.locator(".card.now .card-head").innerText()), "przełączenie profilu w demo");
  await p.click(".now-prof button");
  // stan źródeł
  await p.click(".now-foot button");
  await p.waitForSelector(".modal.sources table", { timeout: 20000 });
  ok(/demonstracyjnych/.test(await p.locator(".modal.sources").innerText()), "stan źródeł z dopiskiem demo");
  await p.keyboard.press("Escape");
  // mapa: legenda i obrysy
  await p.goto(base + `/#/mapa/pl?ll=54.378,18.466,12`);
  await p.waitForSelector(".map-legend", { timeout: 40000 });
  await p.waitForTimeout(8000);
  if (!(await p.locator(".map-legend.open").count())) await p.click(".map-legend .legend-head");   // legenda domyślnie zwinięta
  const lg = await p.locator(".map-legend").innerText();
  ok(/Duże obiekty \(obrysy\) · \d+ obrysów/.test(lg), "legenda: " + (lg.match(/Duże obiekty[^\n]*/) || [""])[0]);
  await p.screenshot({ path: out + "/map_gdansk.png" });
  await p.goto(base + `/#/mapa/pl?ll=51.26,19.33,10.5`);
  await p.waitForTimeout(7000);
  await p.screenshot({ path: out + "/map_belchatow.png" });
  ok(errs.length === 0, "bez błędów JS " + errs.slice(0, 3).join(" / "));
  await b.close();
})();
