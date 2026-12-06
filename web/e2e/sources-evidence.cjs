// (etap K) : „Na podstawie” — każda propozycja AI w ćwiczeniu ma rozwijaną listę źródeł (źródło, rekord, czas, metoda)
// i etykiety („ćwiczenie”, „założenie”, „dane nieaktualne”); ta sama podstawa w liście „Do decyzji”; karta zdarzenia ma
// sekcję pogody i obiektów (w demo — uczciwa informacja, że pogoda pochodzi ze scenariusza).
const H = require("./helpers.cjs");
const { base, out } = H.args("sources-evidence");
const { ok } = H;

(async () => {
  const b = await H.launch();
  const p = await H.page(b);
  p.setDefaultTimeout(45000);
  await H.startExercise(p, base, "Pożar budynku", "×8");
  await p.waitForSelector(".status-strip .ss-ai", { timeout: 60000 });
  await p.waitForSelector(".status-strip button:has-text('akcje')", { timeout: 15000 });
  await p.click(".status-strip button:has-text('akcje')");
  await p.waitForSelector(".inc-row", { timeout: 20000 });
  await p.locator(".inc-row").first().click();
  await p.waitForSelector(".inc-card .prop", { timeout: 30000 });
  await p.waitForTimeout(1500);
  // każda propozycja w karcie: „Na podstawie (n)” z n ≥ 1, żadna bez danych źródłowych
  const props = p.locator(".inc-card .prop");
  const n = await props.count();
  const basisN = await p.locator(".inc-card .prop .prop-basis").count();
  const missing = await p.locator(".inc-card .prop .basis-missing").count();
  ok(n > 0 && basisN === n && missing === 0, `karta: ${n} propozycji, ${basisN} z „Na podstawie”, ${missing} bez danych`);
  const counts = await p.$$eval(".inc-card .prop .prop-basis", (els) => els.map((e) => +e.getAttribute("data-basis")));
  ok(counts.every((c) => c >= 1), "każda podstawa ma ≥ 1 rekord: " + counts.join(","));
  // rozwinięcie: źródło + metoda / typ
  const first = p.locator(".inc-card .prop .prop-basis").first();
  await first.locator("summary").click();
  const txt = await first.innerText();
  ok(/Na podstawie \(\d+/.test(txt) && (await first.locator("li").count()) >= 1, "rozwinięte „Na podstawie”: " + txt.replace(/\s+/g, " ").slice(0, 140));
  ok(/ćwiczenie/.test(await p.locator(".inc-card .prop-list").innerText()), "etykieta „ćwiczenie” przy propozycjach z ćwiczenia");
  await p.locator(".inc-card .prop").first().screenshot({ path: out + "/1_na_podstawie.png" });
  // sekcja pogody/obiektów w karcie zdarzenia (demo: informacja o źródle pogody ćwiczenia)
  const wx = p.locator(".inc-card [data-testid=wx-box]");
  ok(await wx.count() === 1, "karta zdarzenia: sekcja pogody i obiektów");
  await wx.locator("summary").click();
  ok(/scenariusza ćwiczenia|IMGW/.test(await wx.innerText()), "pogoda w demo opisana uczciwie (scenariusz ćwiczenia)");
  // zmierzony błąd prognozy z potoku wx-hourly: tabela albo jawne „jeszcze brak pomiarów”, nigdy wymyślona liczba
  const sk = wx.locator("[data-testid=wx-skill]");
  await sk.waitFor({ timeout: 10000 }).catch(() => {});
  if (await sk.count()) {
    const days = +(await sk.getAttribute("data-days"));
    const t = await sk.innerText();
    ok(days === 0 ? /brak pomiarów/.test(t) : /Zmierzony błąd/.test(t) && (days >= 30 || /wstępna/.test(t)),
       `zmierzony błąd prognozy: ${days} dni` + (days > 0 && days < 30 ? " (miara wstępna)" : ""));
  } else ok(true, "zmierzony błąd prognozy: brak sekcji (stary eksport) — pominięte");
  // lista „Do decyzji” na pulpicie: pozycje AI też mają „Na podstawie”
  await p.goto(base + "/#/pulpit/woj:22");
  const dec = p.locator("[data-testid=do-decyzji]");
  await dec.waitFor({ timeout: 20000 }).catch(() => {});
  if (await dec.count()) {
    const ai = dec.locator(".dec-item:has(.ai-tag)");
    const na = await ai.count();
    const withBasis = await dec.locator(".dec-item:has(.ai-tag):has(.prop-basis)").count();
    const miss = await dec.locator(".dec-item .basis-missing").count();
    ok(na === 0 || (withBasis === na && miss === 0), `„Do decyzji”: ${na} pozycji AI, ${withBasis} z „Na podstawie”, ${miss} bez danych`);
    await dec.screenshot({ path: out + "/2_do_decyzji.png" });
  } else ok(true, "„Do decyzji” niewidoczne w tym układzie — pominięte");
  await b.close();
  H.summary("sources-evidence");
})().catch((e) => { console.log("FAIL wyjątek: " + (e && e.stack || e)); process.exitCode = 1; });
