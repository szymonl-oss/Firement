// (etap E4) Wyspa poleceń — polecenia tekstowe w demo statycznym: obszar → kadr, warstwy z „Cofnij”, plan reagowania
// z prognozy (raport + mapa + druk), plan działań zdarzenia w ćwiczeniu, dysponowanie tylko po „potwierdzam”, dziennik
// poleceń bez nagrań. Uruchom: node e2e/island.cjs [URL] [katalog_zrzutów]
const { args, ok, summary, launch, page, deckState } = require("./helpers.cjs");
const { base, out } = args("island");

async function say(p, text) {
  const n = await p.locator("[data-testid=island-entry]").count();
  await p.fill("[data-testid=island-input]", text);
  await p.press("[data-testid=island-input]", "Enter");
  await p.waitForFunction((n) => document.querySelectorAll("[data-testid=island-entry]").length > n, n, { timeout: 20000 });
  const last = p.locator("[data-testid=island-entry]").nth(n);   // stały wpis (nie „ostatni” — ten przesuwa się z historią)
  return { el: last, intent: await last.getAttribute("data-intent"), text: await last.innerText() };
}
const layers = (p) => p.evaluate(() => JSON.parse(localStorage.getItem("pozoga.layers.mapa4") || "[]"));

(async () => {
  const b = await launch();
  const p = await page(b);
  await p.goto(base + "/#/pulpit/woj:22");
  await p.waitForSelector("[data-testid=island]", { timeout: 30000 });
  ok(true, "wyspa widoczna na pulpicie");
  await p.click("[data-testid=island-input]");
  ok(await p.locator("[data-testid=island-input]").isVisible(), "pole polecenia");

  // 1. widok: obszar → mapa z kadrem
  let r = await say(p, "pokaż powiat kartuski");
  await p.waitForFunction(() => /#\/mapa\/.*ll=54\.3/.test(decodeURIComponent(location.hash)), null, { timeout: 10000 }).catch(() => undefined);
  ok(/ll=54\.3/.test(decodeURIComponent(await p.evaluate(() => location.hash))), "„pokaż powiat kartuski” → mapa z kadrem na powiat: " + r.text.split("\n").slice(-2).join(" "));
  await p.waitForTimeout(1500);

  // 2. warstwy + Cofnij
  ok(!(await layers(p)).includes("radar"), "radar domyślnie wyłączony");
  r = await say(p, "włącz radar");
  ok(r.intent === "layers" && (await layers(p)).includes("radar"), "„włącz radar” → warstwa włączona");
  await r.el.locator("[data-testid=island-undo]").click();
  await p.waitForTimeout(300);
  ok(!(await layers(p)).includes("radar"), "„Cofnij” przywraca warstwy (radar wyłączony)");
  if (!(await layers(p)).includes("warn")) await say(p, "włącz ostrzeżenia");
  r = await say(p, "wyłącz ostrzeżenia");
  ok(!(await layers(p)).includes("warn"), "„wyłącz ostrzeżenia”");
  r = await say(p, "cofnij");
  ok((await layers(p)).includes("warn"), "polecenie „cofnij” przywraca poprzedni stan (ostrzeżenia znów włączone)");

  // 3. plan reagowania z prognozy: raport, warstwa, druk
  const idx = await p.evaluate(() => fetch("/data/plans.json").then((r) => r.json()));
  const pl = idx.items.find((x) => x.static !== false && /Nowym Sączu/.test(x.area_name)) || idx.items.find((x) => x.static !== false);
  const town = pl.area_name.replace(/^K[MP] PSP w /, "");
  const hzWord = { flood: "powodzi", wind: "wichury", cold: "mrozu", heat: "upału", wildfire: "pożarów" }[pl.hazard];
  r = await say(p, `plan dla ${hzWord} w ${town}`);
  await p.waitForSelector("[data-testid=plan-panel] [data-testid=plan-summary]", { timeout: 20000 });
  ok(decodeURIComponent(await p.evaluate(() => location.hash)).includes(`plan=${pl.id}`), `„plan dla ${hzWord} w ${town}” → ${pl.id}`);
  await p.waitForTimeout(2000);
  const ds = await deckState(p);
  ok(ds.ids.some((i) => i.startsWith("plan-")), "warstwa planu na mapie: " + ds.ids.filter((i) => i.startsWith("plan-")).join(", "));
  await p.screenshot({ path: out + "/1_plan_z_wyspy.png" });
  r = await say(p, "drukuj plan");
  ok(await p.locator(".plan-print").first().isVisible().catch(() => false), "„drukuj plan” → widok A4");
  await p.locator(".print-wrap button:has-text('Zamknij')").first().click().catch(() => undefined);
  r = await say(p, "zamknij plan");
  await p.waitForTimeout(500);
  ok(await p.locator("[data-testid=plan-panel]").count() === 0, "„zamknij plan”");

  // 4. działanie bez ćwiczenia → jawny komunikat
  r = await say(p, "zadysponuj najbliższy zastęp do zdarzenia 1");
  ok(r.intent === "dispatch" && /ćwiczeni/.test(r.text) && await p.locator("[data-testid=island-proposal]").count() === 0, "działanie poza ćwiczeniem → komunikat, bez propozycji");

  // 5. ćwiczenie: dysponowanie tylko po potwierdzeniu
  await p.goto(base + "/#/pulpit/woj:22");
  await p.locator(".live-strip button:has-text('Pożar budynku')").first().click({ timeout: 30000 });
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  await p.click(".exercise-bar button:has-text('×8')");
  await p.waitForSelector(".inc-row", { timeout: 30000 });
  await p.waitForTimeout(6000);
  const iid = await p.evaluate(() => { const m = document.querySelector(".inc-row")?.textContent?.match(/#(\d+)/); return m ? +m[1] : null; });
  ok(!!iid, "ćwiczenie: zdarzenie #" + iid);
  r = await say(p, `plan zdarzenia ${iid}`);
  await p.waitForSelector("[data-testid=plan-panel] [data-testid=plan-summary]", { timeout: 20000 }).catch(() => undefined);
  ok(await p.locator("[data-testid=plan-panel] .plan-sec").count() >= 5, `„plan zdarzenia ${iid}” → plan działań z sekcjami`);
  r = await say(p, "zamknij plan");
  r = await say(p, `zadysponuj najbliższy zastęp do zdarzenia ${iid}`);
  const prop = r.el.locator("[data-testid=island-proposal]");
  ok(await prop.count() === 1 && (await r.el.getAttribute("data-state")) === "czeka", "propozycja dysponowania czeka: " + (await prop.innerText().catch(() => "")).split("\n")[0]);
  const unit = ((await prop.innerText()).match(/Zadysponować (.+) do zdarzenia/) || [])[1];
  await p.screenshot({ path: out + "/2_propozycja.png" });
  await p.waitForTimeout(1500);
  const entry = r.el;
  ok((await entry.getAttribute("data-state")) === "czeka", "bez potwierdzenia nic się nie wykonuje");
  r = await say(p, "potwierdzam");
  await p.waitForTimeout(800);
  ok((await entry.getAttribute("data-state")) === "wykonano", "„potwierdzam” → wykonano: " + (await entry.locator(".island-res").innerText()));
  r = await say(p, `pokaż zdarzenie ${iid}`);
  await p.waitForTimeout(1500);
  const card = await p.locator(".panel.right").innerText().catch(() => "");
  ok(!!unit && card.includes(unit), `jednostka ${unit} w karcie zdarzenia`);
  // anulowanie
  r = await say(p, `zadysponuj najbliższy zastęp do zdarzenia ${iid}`);
  const e2 = r.el;
  r = await say(p, "anuluj");
  ok((await e2.getAttribute("data-state")) === "anulowano", "„anuluj” odrzuca propozycję");

  // 6. niezrozumiałe + pytanie
  r = await say(p, "zrób kawę");
  ok(r.intent === "unknown" && await r.el.locator(".chip").count() === 3, "niezrozumiałe → „Nie rozumiem” + 3 przykłady");
  r = await say(p, "otwórz sztab");
  ok(/#\/sztab/.test(await p.evaluate(() => location.hash)), "„otwórz sztab”");
  r = await say(p, "cofnij");
  ok(/#\/mapa/.test(await p.evaluate(() => location.hash)), "„cofnij” → powrót do mapy");

  // 7. dziennik poleceń: tekst i wynik, bez nagrań
  const log = await p.evaluate(() => JSON.parse(localStorage.getItem("pozoga.island.log") || "[]"));
  ok(log.length >= 15 && log.every((x) => x.text && x.result && !("audio" in x)), `dziennik poleceń: ${log.length} wpisów (tekst, rodzaj, wynik; bez nagrań)`);
  ok(log.some((x) => x.kind === "działanie" && x.state === "wykonano"), "dziennik: działanie z potwierdzeniem");

  // 8. Ctrl+M → pole tekstowe; telefon — wyspa nad dolną belką
  await p.click("body", { position: { x: 5, y: 300 } }).catch(() => undefined);
  await p.keyboard.down("Control"); await p.keyboard.down("m"); await p.keyboard.up("m"); await p.keyboard.up("Control");
  ok(await p.evaluate(() => document.activeElement?.getAttribute("data-testid")) === "island-input", "Ctrl+M → fokus pola polecenia");
  ok(!p.errs.length, "bez błędów konsoli" + (p.errs.length ? ": " + p.errs.slice(0, 3).join(" | ") : ""));

  const m = await page(b, { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await m.goto(base + "/#/pulpit/woj:22");
  await m.waitForSelector("[data-testid=island]", { timeout: 30000 });
  const ib = await m.locator(".island-bar").boundingBox(), tb = await m.locator(".tabs").boundingBox();
  ok(ib && tb && ib.y + ib.height <= tb.y + 1, "telefon: wyspa nad dolną belką");
  await m.screenshot({ path: out + "/3_telefon.png" });
  summary("island");
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
