// (etap X5) : ćwiczenie na żywo z AI w demo statycznym — start, zdarzenia w czasie, propozycja → przyjęcie → skutek, czat z podpowiedzi
const { chromium } = require("playwright");
const fs = require("fs");
const base = process.argv[2] || "http://localhost:8090";
const out = process.argv[3] || __dirname + "/x_static_shots";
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
  // Pulpit: wejście w ćwiczenie
  const start = p.locator(".live-strip button:has-text('Pożar budynku')");
  await start.waitFor({ timeout: 30000 });
  ok(true, "Pulpit: przycisk ćwiczenia na żywo");
  await p.screenshot({ path: out + "/0_pulpit.png" });
  await start.click();
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  ok(/#\/mapa/.test(p.url()), "start przenosi na mapę: " + p.url());
  ok(/przebieg nagrany/.test(await p.locator(".exercise-bar").innerText()), "uczciwe oznaczenie w pasku");
  await p.click(".exercise-bar button:has-text('×8')");
  // zdarzenie #1 pojawia się na liście akcji
  await p.waitForSelector(".status-strip button:has-text('akcje')", { timeout: 15000 });
  await p.click(".status-strip button:has-text('akcje')");
  await p.waitForSelector(".inc-row", { timeout: 20000 });
  ok(true, "zdarzenie z nagrania na liście akcji");
  // propozycja AI (pierwsze dysponowanie po ~3 min ćwiczenia = ~25 s przy ×8)
  await p.waitForSelector(".status-strip .ss-ai", { timeout: 60000 });
  ok(true, "pasek stanu: propozycje AI");
  await p.locator(".inc-row").first().click();
  await p.waitForSelector(".inc-card .prop-list button:has-text('Przyjmij')", { timeout: 20000 });
  const ptitle = await p.locator(".inc-card .prop-title").first().innerText();
  await p.screenshot({ path: out + "/1_propozycja.png" });
  await p.locator(".inc-card .prop-list button:has-text('Przyjmij')").first().click();
  await p.waitForSelector(".inc-card .disp-list li", { timeout: 10000 });
  const disp = await p.locator(".inc-card .disp-list li").first().innerText();
  ok(/zadysponowany|w drodze|na miejscu/.test(disp), `przyjęcie „${ptitle.slice(0, 60)}” → zastęp w karcie: ${disp.split("\n")[0]}`);
  ok(await p.locator(".inc-card .timeline li:has-text('z propozycji AI')").count() >= 1, "oś czasu: wpis dysponowania z propozycji AI");
  // gałąź zależna od decyzji: zastęp jedzie i dojeżdża (zdarzenia `requires`)
  await p.waitForSelector(".inc-card .disp-list li:has-text('na miejscu')", { timeout: 90000 }).then(() => ok(true, "po przyjęciu: zastęp „na miejscu” (gałąź scenariusza)"))
    .catch(() => ok(false, "zastęp nie dojechał po przyjęciu"));
  // meldunek z potrzebą → propozycja sprzętu
  await p.waitForSelector(".inc-card .timeline li:has-text('potrzeb')", { timeout: 90000 }).catch(() => {});
  ok(await p.locator(".inc-card .timeline li").count() >= 4, "oś czasu rośnie: " + (await p.locator(".inc-card .timeline li").count()) + " wpisów");
  await p.screenshot({ path: out + "/2_karta.png" });
  // odrzucenie z powodem
  const rej = p.locator(".inc-card .prop-list button:has-text('Odrzuć')").first();
  if (await rej.count()) {
    const n0 = await p.locator(".inc-card .prop-list button:has-text('Przyjmij')").count();
    await rej.click();
    await p.fill(".inc-card [aria-label='Powód odrzucenia']", "sprzęt już na miejscu");
    await p.press(".inc-card [aria-label='Powód odrzucenia']", "Enter");
    await p.waitForTimeout(1000);
    ok(await p.locator(".inc-card .prop-list button:has-text('Przyjmij')").count() < n0 || n0 === 0, "odrzucona propozycja znika z oczekujących");
    ok(true, "odrzucenie propozycji (lokalnie)");
  }
  // asystent: podpowiadane pytanie
  await p.click(".inc-card button:has-text('Zapytaj asystenta')");
  await p.waitForSelector(".assistant .ai-sugg button", { timeout: 10000 });
  const q = await p.locator(".assistant .ai-sugg button").first().innerText();
  await p.locator(".assistant .ai-sugg button").first().click();
  await p.waitForSelector(".assistant .msg.ai .msg-text", { timeout: 20000 });
  await p.waitForSelector(".assistant .msg.ai .eyebrow:has-text('z zapisu ćwiczenia')", { timeout: 30000 }).catch(() => {});
  const ans = await p.locator(".assistant .msg.ai .msg-text").last().innerText();
  ok(ans.length > 40, `czat: „${q}” → ${ans.length} znaków: ${ans.slice(0, 80).replace(/\n/g, " ")}`);
  ok(/z zapisu ćwiczenia/.test(await p.locator(".assistant").innerText()), "czat: oznaczenie „z zapisu ćwiczenia”");
  await p.screenshot({ path: out + "/3_asystent.png" });
  // pytanie spoza nagrania → uczciwa notka
  await p.fill(".assistant textarea", "Ile wody zostało w hydrantach?");
  await p.keyboard.press("Enter");
  await p.waitForSelector(".assistant .ai-notice", { timeout: 10000 }).then(() => ok(true, "pytanie spoza nagrania: notka")).catch(() => ok(false, "brak notki dla pytania spoza nagrania"));
  // szkic meldunku
  await p.locator(".status-strip button:has-text('akcje')").click();
  await p.locator(".inc-row").first().click();
  const dr = p.locator(".inc-card button:has-text('Szkic meldunku')");
  if (await dr.count()) {
    await dr.click();
    await p.waitForSelector(".inc-card .draft textarea", { timeout: 10000 });
    ok(/MELDUNEK/.test(await p.locator(".inc-card .draft textarea").inputValue()), "szkic meldunku z osi czasu");
  } else ok(false, "brak przycisku szkicu meldunku");
  // pauza i koniec
  const t1 = await p.locator(".xb-time").innerText();
  await p.click(".exercise-bar button:has-text('Pauza')");
  await p.waitForTimeout(1500);
  const t2 = await p.locator(".xb-time").innerText();
  await p.waitForTimeout(1500);
  ok(t2 === await p.locator(".xb-time").innerText(), `pauza zatrzymuje zegar (${t1} → ${t2})`);
  await p.click(".exercise-bar button:has-text('Zakończ')");
  await p.waitForTimeout(800);
  ok(await p.locator(".exercise-bar").count() === 0, "Zakończ: pasek znika");
  ok(await p.locator(".status-strip .ss-ex").count() === 1, "po zakończeniu: znowu przycisk startu");
  ok(errs.length === 0, "bez błędów strony " + errs.slice(0, 3).join(" | "));
  await b.close();
})();
