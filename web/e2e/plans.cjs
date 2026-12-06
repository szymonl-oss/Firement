// (etap E3) Gotowe plany: plan reagowania z rekomendacji Delty (Pulpit → „Plan reagowania”), zakładka „Plany” w mapie,
// plan działań zdarzenia z karty zdarzenia w ćwiczeniu; raport z „Na podstawie” w sekcjach, warstwa planu, widok druku A4.
// Uruchom: node e2e/plans.cjs [URL] [katalog_zrzutów]
const { args, ok, summary, launch, page, deckState } = require("./helpers.cjs");
const { base, out } = args("plans");

(async () => {
  const b = await launch();
  const p = await page(b);
  const idx = await (await p.request.get(base + "/data/plans.json")).json();
  const pl = idx.items.find((x) => x.static !== false && x.area_id.startsWith("kppsp:"));
  ok(!!pl, `indeks planów: ${idx.items.length} (wydanie ${idx.issued}), z pełną treścią: ${idx.items.filter((x) => x.static !== false).length}`);

  // 1. karta rekomendacji („Zadania”) → „Plan reagowania” otwiera plan tego obszaru i zagrożenia
  await p.goto(`${base}/#/mapa/${pl.area_id}?panel=recs`);
  const rec = p.locator(".recs .rec").first();
  await rec.click({ timeout: 30000 });
  await p.click("[data-testid=rec-plan]", { timeout: 10000 });
  await p.waitForSelector("[data-testid=plan-panel]", { timeout: 15000 });
  ok(/plan=delta__/.test(decodeURIComponent(await p.evaluate(() => location.hash))), "„Plan reagowania” z karty rekomendacji → panel planu: "
    + decodeURIComponent(await p.evaluate(() => location.hash)).split("plan=")[1]);
  // 2. zakładka „Plany” → pełny plan (z treścią w demo)
  await p.goto(`${base}/#/mapa/${pl.area_id}?panel=plans`);
  await p.waitForSelector("[data-testid=plans-list] .plan-items li", { timeout: 15000 });
  const n = await p.locator("[data-testid=plans-list] .plan-items li").count();
  ok(n >= 1, `zakładka „Plany”: ${n} pozycji`);
  await p.locator("[data-testid=plans-list] .plan-items li button:not([disabled])").first().click();
  await p.waitForSelector("[data-testid=plan-panel] [data-testid=plan-summary]", { timeout: 20000 });
  const sum = await p.locator("[data-testid=plan-summary] p").allInnerTexts();
  ok(sum.length === 3, "raport: 3 zdania na górze — " + sum[0].slice(0, 80));
  const secs = await p.locator("[data-testid=plan-panel] .plan-sec").count();
  const withBasis = await p.locator("[data-testid=plan-panel] .plan-sec").evaluateAll((els) => els.filter((e) => /Na podstawie/.test(e.textContent || "")).length);
  ok(secs >= 5 && withBasis >= 4, `sekcje: ${secs}, z „Na podstawie”: ${withBasis}`);
  ok(/Ograniczenia danych/i.test(await p.locator("[data-testid=plan-panel]").innerText()), "sekcja „Ograniczenia danych”");
  await p.waitForTimeout(2500);
  const ds = await deckState(p);
  ok(ds.ids.includes("plan-cells"), "warstwa: strefa planu (komórki) na mapie");
  await p.screenshot({ path: out + "/1_plan_delta.png" });
  await p.click("[data-testid=plan-print]");
  await p.waitForSelector(".plan-print", { timeout: 5000 });
  ok(await p.locator(".plan-print").first().isVisible(), "druk A4: widok wydruku planu");
  await p.screenshot({ path: out + "/2_druk.png" });
  await p.locator(".print-wrap button:has-text('Zamknij')").first().click();
  await p.locator("[data-testid=plan-panel] button[aria-label='Zamknij plan']").click();
  ok(!/plan=/.test(await p.evaluate(() => location.hash)), "zamknięcie planu czyści adres");

  // 3. plan działań zdarzenia (ćwiczenie) z karty zdarzenia
  await p.goto(base + "/#/pulpit/woj:22");
  await p.locator(".live-strip button:has-text('Pożar budynku')").first().click({ timeout: 30000 });
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  await p.click(".exercise-bar button:has-text('×8')");
  await p.waitForSelector(".inc-row", { timeout: 30000 });
  await p.waitForTimeout(8000);
  await p.locator(".inc-row").first().click();
  await p.click("[data-testid=inc-plan]", { timeout: 15000 });
  await p.waitForSelector("[data-testid=plan-panel] [data-testid=plan-summary]", { timeout: 20000 });
  const txt = await p.locator("[data-testid=plan-panel]").innerText();
  ok(/ćwiczenie/.test(txt), "plan zdarzenia: etykieta „ćwiczenie”");
  ok(await p.locator("[data-testid=plan-panel] .plan-sec").count() >= 6, "plan zdarzenia: sekcje (rozpoznanie, warunki, siły, działania…)");
  await p.waitForTimeout(2000);
  ok((await deckState(p)).ids.includes("plan-incident"), "warstwa planu zdarzenia na mapie");
  await p.screenshot({ path: out + "/3_plan_zdarzenia.png" });
  ok(!p.errs.length, "bez błędów konsoli" + (p.errs.length ? ": " + p.errs.slice(0, 3).join(" | ") : ""));
  summary("plans");
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
