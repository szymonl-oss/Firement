// (etap G) : AI w terenie w demo statycznym — plan terenowy w ćwiczeniu „wichura” (trasy sił, ewakuacja, terminy, SD/PPS,
// zmiana trasy po zamknięciu drogi) oraz trasa A→B liczona w przeglądarce (Web Worker na wycinku grafu)
const { chromium } = require("playwright");
const fs = require("fs");
const base = process.argv[2] || "http://localhost:8090";
const out = process.argv[3] || __dirname + "/g_static_shots";
fs.mkdirSync(out, { recursive: true });
const ok = (c, msg) => { console.log((c ? "OK  " : "FAIL") + " " + msg); if (!c) process.exitCode = 1; };
(async () => {
  const b = await chromium.launch({ args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const ctx = await b.newContext({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
  const p = await ctx.newPage();
  const errs = [];
  p.on("pageerror", (e) => errs.push("PAGEERR " + e.message));
  p.on("console", (m) => { if (m.type() === "error" && !/404|Failed to load resource|ERR_/.test(m.text())) errs.push(m.text()); });
  await p.addInitScript(() => { localStorage.setItem("pozoga.area", "woj:22"); localStorage.setItem("pozoga.onboarded", "1"); });
  // ---- ćwiczenie wichura
  await p.goto(base + "/#/pulpit/woj:22");
  const start = p.locator(".live-strip button:has-text('Wichura')");
  await start.waitFor({ timeout: 30000 });
  await start.click();
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  await p.click(".exercise-bar button:has-text('×8')");
  await p.waitForSelector(".call-row", { timeout: 30000 });
  const fire = p.locator(".inc-row:has-text('Pożar lasu')");
  for (let i = 0; i < 40 && !(await fire.count()); i++) {
    await p.locator(".live-seg button:has-text('Zdarzenia')").click().catch(() => {});
    await p.waitForTimeout(1500);
  }
  await fire.first().waitFor({ timeout: 10000 });
  await fire.first().click();
  await p.waitForSelector(".inc-card .tac", { timeout: 15000 });
  await p.waitForSelector(".inc-card .prop-list .prop:has-text('Zadysponuj') button:has-text('Przyjmij')", { timeout: 60000 });
  await p.locator(".inc-card .prop-list .prop:has-text('Zadysponuj') button:has-text('Przyjmij')").first().click();
  await p.waitForSelector(".inc-card .disp-list li", { timeout: 10000 });
  // plan terenowy z nagrania (t=390 s)
  await p.waitForSelector(".inc-card .tp .tp-routes tbody tr", { timeout: 90000 });
  const tp = await p.locator(".inc-card .tp").innerText();
  ok(/Dojazd sił do/.test(tp) && /\d+ min/.test(tp), "plan terenowy: trasa dojazdu z ETA — " + (await p.locator(".inc-card .tp-routes tbody tr").first().innerText()).replace(/\s+/g, " "));
  ok(/od nawietrznej/.test(tp), "dojazd od nawietrznej (wiatr z nagrania)");
  ok(/Zamknięcia w trasowaniu/.test(tp) && /zgłoszenia „droga zablokowana” — \d+/.test(tp), "zamknięcia: zgłoszenia „droga zablokowana” z kolejki");
  ok(/Ewakuacja/.test(tp) && /\d+ os\./.test(tp) && /min/.test(tp), "ewakuacja: ludność, miejsca zbiórki, szacunek czasu");
  ok(await p.locator(".inc-card .tp-trig li").count() >= 1, "terminy ewakuacji z modelu pożaru: " + await p.locator(".inc-card .tp-trig li").count());
  const trig = await p.locator(".inc-card .tp-trig").innerText();
  const hh = [...trig.matchAll(/decyzja najpóźniej (\d\d:\d\d)/g)].map((m) => m[1]);
  const now = new Date(); const nowM = now.getHours() * 60 + now.getMinutes();
  ok(hh.length && hh.every((h) => { const m = +h.slice(0, 2) * 60 + +h.slice(3); const d = ((m - nowM) % 1440 + 1440) % 1440; return d < 240 || d > 1440 - 600; }),
    "terminy na zegarze ćwiczenia (przesunięte z nagrania): " + hh.join(", "));
  ok(await p.locator(".inc-card .tp-sites").count() >= 1 && /SD1–3/.test(tp), "warianty SD (i PPS) z uzasadnieniem");
  await p.locator(".inc-card .tp").screenshot({ path: out + "/1_plan.png" });
  // propozycja SD: zmień → wariant 2
  const sd = p.locator(".inc-card .prop:has-text('Stanowisko dowodzenia')");
  await sd.first().waitFor({ timeout: 30000 });
  await sd.first().locator("button:has-text('Zmień')").click();
  await sd.first().locator(".prop-opts input[type=radio]").nth(1).check();
  await sd.first().locator("button:has-text('Przyjmij wariant 2')").click();
  await p.waitForSelector(".inc-card .tac-feats li:has-text('wariant 2')", { timeout: 10000 });
  ok(true, "SD: przyjęty wariant 2 → obiekt na mapie taktycznej");
  // plan ewakuacji
  const ev = p.locator(".inc-card .prop:has-text('Plan ewakuacji') button:has-text('Przyjmij')");
  await ev.first().waitFor({ timeout: 30000 });
  await ev.first().click();
  await p.waitForSelector(".inc-card .tac-feats li:has-text('zbiórka')", { timeout: 10000 });
  ok(await p.locator(".inc-card .tac-feats li:has-text('ewakuacja →')").count() >= 1, "plan ewakuacji: miejsca zbiórki + drogi ewakuacji na mapie");
  // zamknięcie drogi na trasie → propozycja zmiany trasy (t=445 s)
  const tr = p.locator(".inc-card .prop:has-text('Zmień trasę') button:has-text('Przyjmij')");
  await tr.first().waitFor({ timeout: 90000 });
  ok(/objazd/.test(await p.locator(".inc-card .prop:has-text('Zmień trasę')").first().innerText()), "zmiana trasy: zamknięcie na trasie, objazd");
  ok(/droga zamknięta/.test(await p.locator(".inc-card .tac-feats").innerText()), "zamknięcie drogi na mapie (meldunek patrolu)");
  await tr.first().click();
  await p.waitForSelector(".inc-card .tac-feats li:has-text('trasa:')", { timeout: 10000 });
  ok(true, "nowa trasa zastępu na mapie");
  await p.waitForTimeout(1500);
  await p.screenshot({ path: out + "/2_akcja.png" });
  // ---- trasa A→B (przeglądarka)
  await p.goto(base + "/#/mapa/pl?ll=54.1200,17.9600,12");
  await p.waitForSelector(".map", { timeout: 40000 });
  await p.waitForTimeout(3000);
  const box = await p.locator(".map").boundingBox();
  await p.mouse.click(box.x + box.width * 0.35, box.y + box.height * 0.5, { button: "right" });
  await p.waitForSelector(".card.place button:has-text('Trasa stąd')", { timeout: 15000 });
  await p.click(".card.place button:has-text('Trasa stąd')");
  ok(/Początek zapamiętany/.test(await p.locator(".card.place").innerText()), "karta miejsca: początek trasy zapamiętany");
  await p.mouse.click(box.x + box.width * 0.7, box.y + box.height * 0.4, { button: "right" });
  await p.waitForSelector(".card.place button:has-text('Trasa tutaj')", { timeout: 15000 });
  await p.click(".card.place button:has-text('Trasa tutaj')");
  await p.waitForSelector(".route-card .route-list li", { timeout: 30000 });
  const rc = await p.locator(".route-card").innerText();
  ok(/\d+ min/.test(rc) && /km/.test(rc), "trasa A→B w przeglądarce: " + (await p.locator(".route-card .route-list li").first().innerText()).replace(/\s+/g, " "));
  ok(/W demo: liczone w przeglądarce/.test(rc), "notka: wycinek obszaru ćwiczeń");
  const t1 = (await p.locator(".route-card .route-list li").first().innerText()).match(/(\d+) min/)[1];
  await p.selectOption(".route-card select", "drabina");
  await p.waitForTimeout(1500);
  await p.waitForSelector(".route-card .route-list li", { timeout: 20000 });
  const t2 = (await p.locator(".route-card .route-list li").first().innerText()).match(/(\d+) min/)[1];
  ok(+t2 >= +t1, `profil drabina: ${t2} min (średni: ${t1} min)`);
  await p.screenshot({ path: out + "/3_trasa.png" });
  // poza obszarem ćwiczeń (Kraków)
  await p.click(".route-card .icon-btn");
  await p.goto(base + "/#/mapa/pl?ll=50.0600,19.9400,12");
  await p.waitForTimeout(5000);
  await p.mouse.click(box.x + box.width * 0.4, box.y + box.height * 0.5, { button: "right" });
  await p.click(".card.place button:has-text('Trasa stąd')");
  await p.mouse.click(box.x + box.width * 0.55, box.y + box.height * 0.25, { button: "right" });   // nad legendą „Co widzisz”
  await p.click(".card.place button:has-text('Trasa tutaj')");
  // (Y1) poza obszarem ćwiczeń — graf województwa z paczki ref-pl (bez dróg leśnych i wewnętrznych)
  const outside = await p.waitForFunction(() => /graf dróg: woj\. małopolskie/.test(document.querySelector(".route-card")?.textContent || "")
    && /\d+ min/.test(document.querySelector(".route-card .route-list")?.textContent || ""), null, { timeout: 60000 }).then(() => true, () => false);
  if (!outside) { await p.screenshot({ path: out + "/fail_outside.png" }); console.log(await p.locator(".card").first().innerText().catch(() => "-")); }
  ok(outside, "poza obszarem ćwiczeń: trasa na grafie województwa (małopolskie)");
  ok(!errs.length, "bez błędów: " + errs.join(" | "));
  await b.close();
})();
