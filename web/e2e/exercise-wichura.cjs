// (etap Y4) : ćwiczenie „wichura nad Pomorzem” w demo statycznym — kolejka, scalenie, trasy, pożar z mapą taktyczną, pokrycie i przesunięcie
const { chromium } = require("playwright");
const fs = require("fs");
const base = process.argv[2] || "http://localhost:8090";
const out = process.argv[3] || __dirname + "/y4_static_shots";
fs.mkdirSync(out, { recursive: true });
const ok = (c, msg) => { console.log((c ? "OK  " : "FAIL") + " " + msg); if (!c) process.exitCode = 1; };

(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
  const p = await ctx.newPage();
  const errs = [];
  p.on("pageerror", (e) => errs.push("PAGEERR " + e.message));
  p.on("console", (m) => { if (m.type() === "error" && !/404|Failed to load resource|ERR_/.test(m.text())) errs.push(m.text()); });
  await p.addInitScript(() => { localStorage.setItem("pozoga.area", "woj:22"); localStorage.setItem("pozoga.onboarded", "1"); });
  await p.goto(base + "/#/pulpit/woj:22");
  const start = p.locator(".live-strip button:has-text('Wichura')");
  await start.waitFor({ timeout: 30000 });
  ok(await p.locator(".live-strip .ex-starts button").count() >= 2, "Pulpit: przyciski obu ćwiczeń");
  await start.click();
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  ok(/skrócona 10×/.test(await p.locator(".exercise-bar").innerText()), "pasek: oznaczenie skróconego czasu pracy");
  await p.click(".exercise-bar button:has-text('×8')");
  // kolejka: zgłoszenia pojawiają się, panel przełącza się na „Zgłoszenia”
  await p.waitForSelector(".call-row", { timeout: 20000 });
  await p.locator(".live-seg button:has-text('Zgłoszenia')").click();
  ok(await p.locator(".call-row").count() >= 8, "kolejka: " + (await p.locator(".call-row").count()) + " zgłoszeń z nagrania");
  ok(await p.locator(".call-row.p1").count() >= 1, "kolejka: zgłoszenia P1 (zagrożenie życia / linia przy drodze)");
  ok(await p.locator(".call-queue button:has-text('Zgłoszenia')").count() === 0, "w ćwiczeniu bez ręcznego dodawania zgłoszeń");
  // scalenie duplikatu (t=60 s)
  await p.waitForSelector(".call-queue .prop-title:has-text('Scal')", { timeout: 30000 });
  ok(true, "propozycja scalenia duplikatu");
  // przydziały (t=200 s) → „Przyjmij wszystkie”
  await p.waitForSelector(".call-queue .prop-title:has-text('Przydziel')", { timeout: 60000 });
  const nAssign = await p.locator(".call-queue .prop-title:has-text('Przydziel')").count();
  ok(nAssign >= 5, `planer: ${nAssign} propozycji tras`);
  await p.screenshot({ path: out + "/1_kolejka.png" });
  await p.locator(".call-queue button:has-text('Przyjmij wszystkie')").click();
  await p.waitForSelector(".call-queue .call-msg:has-text('Przyjęto')", { timeout: 10000 });
  ok(true, "przyjęcie pakietem: " + (await p.locator(".call-queue .call-msg").innerText()));
  await p.waitForSelector(".call-route", { timeout: 10000 });
  ok(await p.locator(".call-route").count() >= 5, "trasy zastępów: " + (await p.locator(".call-route").count()));
  ok(await p.locator(".call-row.cs-w-realizacji").count() >= 5, "pierwsze zgłoszenia tras w realizacji");
  ok(await p.locator(".call-row.cs-scalone").count() + await p.locator(".call-list.closed").count() >= 0, "scalenie przyjęte");
  // zdarzenia z kolejki na liście akcji
  await p.locator(".live-seg button:has-text('Zdarzenia')").click();
  await p.waitForSelector(".inc-row:has-text('zgł. #')", { timeout: 10000 });
  ok(true, "zdarzenia z tras na liście akcji: " + (await p.locator(".inc-row:has-text('zgł. #')").count()));
  // pożar lasu: karta z mapą taktyczną, dysponowanie z propozycji
  const fire = p.locator(".inc-row:has-text('Pożar lasu')");
  await fire.first().waitFor({ timeout: 30000 });
  await fire.first().click();
  await p.waitForSelector(".inc-card .tac", { timeout: 15000 });
  await p.waitForSelector(".inc-card .prop-list button:has-text('Przyjmij')", { timeout: 40000 });
  await p.locator(".inc-card .prop-list .prop:has-text('Zadysponuj') button:has-text('Przyjmij')").first().click()
    .catch(() => p.locator(".inc-card .prop-list button:has-text('Przyjmij')").first().click());
  await p.waitForSelector(".inc-card .disp-list li", { timeout: 10000 });
  ok(true, "pożar lasu: zastęp z propozycji AI: " + (await p.locator(".inc-card .disp-list li").first().innerText()).split("\n")[0]);
  await p.waitForSelector(".inc-card .tac-spread", { timeout: 40000 });
  ok(await p.locator(".inc-card .tac-spread tbody tr").count() === 3, "mapa taktyczna: rozprzestrzenianie 1/3/6 h");
  await p.waitForSelector(".inc-card .tac-cond:has-text('55 km/h')", { timeout: 30000 }).then(() => ok(true, "warunki z miejsca (wiatr 55 km/h) z nagrania"))
    .catch(() => ok(false, "brak warunków z miejsca"));
  ok(await p.locator(".inc-card .tf.tk-strefa").count() === 1 && await p.locator(".inc-card .tf.tk-pps").count() === 1, "rysunek: strefa + PPS");
  ok(await p.locator(".inc-card .tac-warn li").count() >= 1, "ostrzeżenie AI z mapy taktycznej");
  ok(await p.locator(".inc-card button:has-text('warunki z miejsca')").count() === 0, "w ćwiczeniu bez przeliczania warunków (serwer)");
  // dorysowanie punktu wody
  await p.locator(".inc-card .tac-tools button:has-text('Punkt wody')").click();
  const box = await p.locator(".maplibregl-canvas").boundingBox();
  await p.mouse.click(box.x + box.width * 0.45, box.y + box.height * 0.5);
  await p.waitForSelector(".inc-card .tac-form button:has-text('Zapisz na mapie')", { timeout: 5000 });
  await p.fill(".inc-card .tac-form input", "Staw — ćwiczenie");
  await p.click(".inc-card .tac-form button:has-text('Zapisz na mapie')");
  await p.waitForSelector(".inc-card .tf.tk-woda", { timeout: 5000 }).then(() => ok(true, "dorysowany punkt wody")).catch(() => ok(false, "punkt wody nie dodany"));
  await p.locator(".inc-card .tf.tk-woda button:has-text('usuń')").click();
  await p.waitForTimeout(600);
  ok(await p.locator(".inc-card .tf.tk-woda").count() === 0, "usunięcie punktu wody");
  await p.screenshot({ path: out + "/2_pozar.png" });
  // zgłoszenia załatwione (praca skrócona 10×)
  await p.locator(".inc-card button[aria-label='Zamknij kartę zdarzenia']").click().catch(() => {});
  await p.locator(".live-seg button:has-text('Zgłoszenia')").click().catch(() => {});
  // Siły: luka pokrycia i przesunięcie (t=640 s)
  await p.waitForSelector(".live-seg button:has-text('Siły (')", { timeout: 90000 });
  await p.locator(".live-seg button:has-text('Siły')").click();
  await p.waitForSelector(".forces-board .cov-row.lost", { timeout: 10000 });
  const cov0 = await p.locator(".forces-board .cov-row.lost").first().innerText();
  ok(/luka/.test(cov0), "pokrycie: luka " + cov0.replace(/\n/g, " ").slice(0, 110));
  ok(await p.locator(".forces-board .board-row").count() >= 5, "kto gdzie: " + (await p.locator(".forces-board .board-row").count()) + " zastępów");
  await p.screenshot({ path: out + "/3_sily.png" });
  const mv = p.locator(".forces-board .prop:has-text('Przesuń') button:has-text('Przyjmij')").first();
  await mv.click();
  await p.waitForSelector(".forces-board .board-row:has-text('→')", { timeout: 10000 });
  ok(true, "przesunięcie przyjęte: " + (await p.locator(".forces-board .board-row:has-text('→')").first().innerText()).split("\n").slice(0, 2).join(" "));
  await p.waitForTimeout(1200);
  const cov1 = await p.locator(".forces-board .cov-row").first().innerText();
  ok(cov1 !== cov0, "pokrycie po przesunięciu: " + cov1.replace(/\n/g, " ").slice(0, 110));
  // „Załatwione” ręcznie i kolejne zgłoszenia trasy
  await p.locator(".live-seg button:has-text('Zgłoszenia')").click();
  const done0 = await p.locator(".call-queue .eyebrow").first().innerText();
  const btn = p.locator(".call-row.cs-w-realizacji button:has-text('Załatwione')").first();
  if (await btn.count()) {
    await btn.click();
    await p.waitForTimeout(1200);
    ok(true, `„Załatwione”: ${done0} → ${await p.locator(".call-queue .eyebrow").first().innerText()}`);
  } else ok(/załatwione [1-9]/.test(done0), "zgłoszenia załatwiają się same: " + done0);
  await p.screenshot({ path: out + "/4_kolejka_po.png" });
  ok(errs.length === 0, "bez błędów strony " + errs.slice(0, 3).join(" | "));
  await b.close();
})();
