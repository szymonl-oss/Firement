// (etap Z9) : ćwiczenie „wypadek autobusu” w demo statycznym (zestaw wg wytycznych, START, hazmat, lista działań, IzZ)
// oraz widok Służba w demo (gotowość, karty obiektów, zestawienie z ćwiczenia)
const { chromium } = require("playwright");
const fs = require("fs");
const base = process.argv[2] || "http://localhost:8090";
const out = process.argv[3] || __dirname + "/z9_static_shots";
fs.mkdirSync(out, { recursive: true });
const ok = (c, msg) => { console.log((c ? "OK  " : "FAIL") + " " + msg); if (!c) process.exitCode = 1; };
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
  const p = await ctx.newPage();
  const errs = [];
  p.on("pageerror", (e) => errs.push("PAGEERR " + e.message));
  p.on("console", (m) => { if (m.type() === "error" && !/404|Failed to load resource|ERR_/.test(m.text())) errs.push(m.text()); });
  await p.addInitScript(() => { localStorage.setItem("pozoga.area", "kppsp:1331913"); localStorage.setItem("pozoga.onboarded", "1"); });
  // ---- Służba w demo
  await p.goto(base + "/#/sluzba/kppsp:1331913");
  await p.waitForSelector(".sluzba .sl-kpi", { timeout: 30000 });
  ok(/pojazdów sprawnych/.test(await p.locator(".sluzba").innerText()), "Służba/Gotowość: stan pojazdów");
  await p.waitForSelector(".sl-units tbody tr.clickable");
  ok(await p.locator(".sl-units tbody tr.clickable").count() >= 10, "tabela jednostek komendy: " + await p.locator(".sl-units tbody tr.clickable").count());
  await p.locator(".sl-units tbody tr.clickable").first().click();
  ok(await p.locator("button:has-text('Zapisz obsadę')").count() === 0 && await p.locator(".sl-unit table").count() === 1, "demo: pojazdy tylko do odczytu");
  await p.screenshot({ path: out + "/1_gotowosc.png" });
  await p.click(".sluzba .seg button:has-text('Obiekty')");
  await p.waitForFunction(() => document.querySelectorAll(".sluzba .table tbody tr.clickable").length >= 5, null, { timeout: 15000 }).catch(() => {});
  const nObj = await p.locator(".sluzba .table tbody tr.clickable").count();
  ok(nObj >= 5, `karty obiektów (kandydaci): ${nObj}`);
  await p.locator(".sluzba .table tbody tr.clickable").first().click();
  await p.waitForSelector(".sl-obj h3");
  ok(/do weryfikacji/.test(await p.locator(".sl-obj").innerText()), "karta kandydata: do weryfikacji");
  await p.click(".sluzba .seg button:has-text('Zestawienie dobowe')");
  await p.waitForSelector("label:has-text('Ćwiczenie') select");
  await p.selectOption("label:has-text('Ćwiczenie') select", "wypadek-autobusu");
  await p.waitForTimeout(800);
  const dtxt = await p.locator(".sluzba").innerText();
  ok(/zabrane|rannych/.test(dtxt) && /Do zameldowania wyżej \(1\)/.test(dtxt) && /ewakuacja/.test(dtxt), "zestawienie z ćwiczenia: zdarzenie do zameldowania (ewakuacja)");
  ok(/Czas dojazdu/.test(dtxt) && await p.locator(".sl-hours .bar").count() >= 1, "dojazdy i godziny");
  await p.screenshot({ path: out + "/2_doba.png", fullPage: true });
  // ---- ćwiczenie
  await p.goto(base + "/#/pulpit/kppsp:1331913");
  const start = p.locator(".live-strip button:has-text('Wypadek autobusu')");
  await start.waitFor({ timeout: 30000 });
  await start.click();
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  await p.click(".exercise-bar button:has-text('×8')");
  await p.waitForSelector(".inc-row", { timeout: 20000 });
  await p.locator(".inc-row").first().click();
  await p.waitForSelector(".inc-card", { timeout: 15000 });
  const wg = p.locator(".inc-card .prop:has-text('wytycznych') button:has-text('Przyjmij')");
  await wg.first().waitFor({ timeout: 40000 });
  ok(/MZ-2\.3/.test(await p.locator(".inc-card .prop:has-text('wytycznych')").first().innerText()), "propozycja zestawu: wiersz MZ-2.3");
  await wg.first().click();
  await p.waitForFunction(() => document.querySelectorAll(".inc-card .disp-list li").length >= 1, null, { timeout: 15000 });
  ok(true, "zestaw zadysponowany: " + await p.locator(".inc-card .disp-list li").count() + " zastępy");
  // poszkodowani + przypomnienie o czerwonych
  await p.waitForFunction(() => /Poszkodowani:\s*6\D/.test(document.querySelector(".inc-card details.cas summary")?.textContent || ""), null, { timeout: 120000 });
  const red = p.locator(".inc-card .prop:has-text('czerwonym') button:has-text('Przyjmij')");
  await red.first().waitFor({ timeout: 120000 });
  await red.first().click();
  ok(true, "przypomnienie o poszkodowanych „czerwonych” przyjęte");
  ok(/UN 1202|1202/.test(await p.locator(".inc-card").innerText()), "substancja UN 1202 (Kemler 30) w karcie");
  await p.waitForFunction(() => /Poszkodowani:\s*12/.test(document.querySelector(".inc-card details.cas summary")?.textContent || ""), null, { timeout: 60000 });
  ok(true, "segregacja: 12 kart");
  ok(await p.locator(".inc-card details.acts").count() === 1, "lista działań z nagrania");
  await p.screenshot({ path: out + "/3_akcja.png" });
  // IzZ pod koniec
  await p.waitForSelector(".inc-card details.izz", { timeout: 30000 });
  await p.waitForTimeout(60000);
  await p.click(".inc-card details.izz summary");
  await p.waitForFunction(() => /MZ\/Ś/.test(document.querySelector(".inc-card details.izz")?.textContent || ""), null, { timeout: 60000 });
  const izz = await p.locator(".inc-card details.izz").innerText();
  ok(/4 osoby zabrane przez ZRM/.test(izz), "IzZ: klasa MZ/Ś z uzasadnieniem");
  ok(/502/.test(izz), "IzZ: kod obiektu 502 (autobusy)");
  await p.locator(".inc-card details.izz").screenshot({ path: out + "/4_izz.png" });
  ok(!errs.length, "bez błędów: " + errs.join(" | "));
  await b.close();
})();
