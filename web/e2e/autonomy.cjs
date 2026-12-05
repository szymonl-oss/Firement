// (etap I) : autonomia AI w demo — ćwiczenie „Zgłoszenie od zera”: pilne zgłoszenie → AI samo tworzy zdarzenie i wykonuje
// pakiet startowy (siły, strefa wstępna, SD/PPS, lista działań) z „AI — do potwierdzenia”, „Cofnij”, „Potwierdź”;
// znaczniki „AI — do potwierdzenia” na mapie; cofnięcie zastępu; poziom autonomii dla całej komendy; zdarzenie po
// przełączeniu komendy na „propozycje” dostaje tylko propozycje; lista „Teraz”.
const H = require("./helpers.cjs");
const { base, out } = H.args("autonomy");
const { ok } = H;

(async () => {
  const b = await H.launch();
  const p = await H.page(b);
  p.setDefaultTimeout(45000);
  await H.startExercise(p, base, "Zgłoszenie od zera", "×4");
  await H.openIncident(p, "Ćwiczebna 12");
  const pkg = p.locator(".inc-card [data-testid=start-package]");
  await pkg.waitFor({ timeout: 30000 });
  let txt = await pkg.innerText();
  ok(/Pakiet startowy/.test(txt) && /wykonane: [3-9]/.test(txt), "karta „Pakiet startowy”: " + (txt.match(/wykonane:[^\n]*/) || [""])[0]);
  ok(/AI — do potwierdzenia/.test(txt), "znacznik „AI — do potwierdzenia”");
  ok(/okno: \d+ min/.test(txt), "odliczanie okna potwierdzenia");
  ok(/Strefa wstępna/.test(txt) && /Stanowisko dowodzenia/.test(txt) && /PPS/.test(txt), "strefa wstępna, SD i PPS w pakiecie");
  ok(/nieodwracalne|zawsze czekają na człowieka/.test(txt), "notka: ewakuacja / komunikaty / zakończenie czekają na człowieka");
  const disp = () => p.locator(".inc-card .disp-list li").count();
  await p.waitForFunction(() => document.querySelectorAll(".inc-card .disp-list li").length >= 2, null, { timeout: 20000 }).catch(() => {});
  const d0 = await disp();
  ok(d0 >= 2, `siły zadysponowane przez AI od razu: ${d0}`);
  await pkg.screenshot({ path: out + "/1_pakiet.png" });
  // mapa (widok KDR): obiekty z czynności AI z przerywanym konturem i etykietą
  const aiLayers = async (want) => {
    const t0 = Date.now(); let st;
    do { st = await H.deckState(p, "main"); if (st.ready && st.ids.some((i) => /^tac/.test(i)) && st.ids.some((i) => /tac-ai-pending/.test(i)) === want) break; await p.waitForTimeout(500); }
    while (Date.now() - t0 < 15000);
    return st;
  };
  await p.locator(".inc-card button:has-text('Widok KDR')").click();
  await H.settle(p);
  const st = await aiLayers(true);
  ok(st.ids.some((i) => /tac-ai-pending/.test(i)), "mapa KDR: warstwa „AI — do potwierdzenia” (" + st.ids.filter((i) => /tac/.test(i)).join(", ") + ")");
  await p.screenshot({ path: out + "/2_mapa_kdr.png" });
  await p.locator("button:has-text('Zamknij widok KDR')").click();
  await p.waitForSelector(".inc-card [data-testid=start-package]", { timeout: 15000 });
  // „Potwierdź” jednej czynności (lista działań — niskie ryzyko nie ma okna; bierzemy pierwszą z przyciskiem)
  const conf = pkg.locator(".prop:has(button:has-text('Potwierdź'))");
  const nConf0 = await conf.count();
  await conf.first().locator("button:has-text('Potwierdź')").first().click();
  await p.waitForTimeout(800);
  // ≤, bo nagranie samo potwierdza strefę i SD w 60. i 75. s ćwiczenia — przy ×4 może zbiec się z kliknięciem
  ok(await conf.count() <= nConf0 - 1 && /potwierdzone/.test(await pkg.innerText()), `„Potwierdź”: do potwierdzenia ${nConf0} → ${await conf.count()}`);
  // „Cofnij” zastępu (drugi z pakietu)
  const unit = pkg.locator(".prop:has-text('Zadysponuj'):has(button:has-text('Cofnij'))");
  const nu = await unit.count();
  if (nu) {
    const name = ((await unit.last().innerText()).match(/Zadysponuj: ([^(\n]+)/) || [])[1] || "";
    await unit.last().locator("button:has-text('Cofnij')").click();
    await p.waitForTimeout(1200);
    const dtxt = await p.locator(".inc-card .disp-list").innerText().catch(() => "");
    ok(/cofnięte/.test(await pkg.innerText()) && (/odwołany|zakończony/.test(dtxt) || (await disp()) < d0),
       `„Cofnij” zastępu: ${name.trim()} odwołany`);
  } else ok(false, "brak zastępu z „Cofnij” w pakiecie");
  // „Potwierdź wszystko” (gdy czeka więcej niż jedna) albo pojedynczo
  const all = pkg.locator("button:has-text('Potwierdź wszystko')");
  if (await all.count()) await all.click();
  else for (let i = 0; i < 6 && await conf.count(); i++) await conf.first().locator("button:has-text('Potwierdź')").first().click();
  await p.waitForTimeout(800);
  ok(!/AI — do potwierdzenia/.test(await pkg.innerText()), "potwierdzone wszystko: nic nie czeka na potwierdzenie");
  await p.locator(".inc-card button:has-text('Widok KDR')").click();
  await H.settle(p);
  const st2 = await aiLayers(false);
  ok(st2.ready && !st2.ids.some((i) => /tac-ai-pending/.test(i)) && st2.ids.some((i) => /^tac/.test(i)),
     "mapa KDR: po potwierdzeniu znaczniki AI zdjęte, obiekty zostają (" + (st2.ready ? "" : "mapa niegotowa; ") + st2.ids.filter((i) => /tac/.test(i)).join(", ") + ")");
  await p.locator("button:has-text('Zamknij widok KDR')").click();
  await p.waitForSelector(".inc-card [data-testid=start-package]", { timeout: 15000 });
  await pkg.screenshot({ path: out + "/3_potwierdzone.png" });
  // panel Rój: poziom autonomii dla całej komendy
  const sw = p.locator(".inc-card details.swarm");
  await sw.locator("summary").click();
  const kp = sw.locator(".sw-area:has-text('Cała komenda')");
  ok(await kp.count() === 1 && await sw.locator(".sw-area:has-text('Całe województwo')").count() === 1, "Rój: przełączniki poziomu KP i KW");
  await kp.locator("button:has-text('propozycje')").click();
  await p.waitForTimeout(600);
  ok(await kp.locator("button[aria-pressed=true]:has-text('propozycje')").count() === 1, "komenda przełączona na „propozycje”");
  await sw.screenshot({ path: out + "/4_roj.png" });
  // zdarzenie #4 (po zmianie poziomu w nagraniu) — tylko propozycje do decyzji
  await H.openIncident(p, "Pożar budynku — Kościerzyna");
  const pkg4 = p.locator(".inc-card [data-testid=start-package]");
  await pkg4.waitFor({ timeout: 90000 });
  await p.waitForTimeout(800);
  const t4 = await pkg4.innerText();
  ok(/wykonane: 0/.test(t4) && /czeka na decyzję: \d/.test(t4) && await pkg4.locator("button:has-text('Przyjmij')").count() >= 1,
     "poziom „propozycje”: nowe zdarzenie bez czynności AI, " + (t4.match(/czeka na decyzję: \d+/) || [""])[0]);
  await pkg4.screenshot({ path: out + "/5_propozycje.png" });
  // KW / kraj: meldunek zbiorczy i zadania w osi czasu roju
  await p.locator(".inc-card details.swarm summary").click().catch(() => {});
  const swTxt = await p.locator(".inc-card details.swarm").innerText().catch(() => "");
  ok(/Koordynator KW/.test(swTxt), "Rój: agent Koordynator KW");
  ok(!p.errs.length, "bez błędów konsoli: " + p.errs.slice(0, 3).join(" | "));
  // telefon: karta pakietu czytelna
  const m = await H.page(b, { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  m.setDefaultTimeout(30000);
  await H.startExercise(m, base, "Zgłoszenie od zera");
  await H.openIncident(m, "Ćwiczebna 12");
  const mp = m.locator(".inc-card [data-testid=start-package]");
  await mp.waitFor({ timeout: 30000 });
  const box = await mp.boundingBox();
  ok(box && box.width <= 390, `telefon: karta pakietu mieści się (${box && Math.round(box.width)} px)`);
  await mp.screenshot({ path: out + "/6_telefon.png" });
  ok(!m.errs.length, "telefon: bez błędów konsoli: " + m.errs.slice(0, 3).join(" | "));
  H.summary("autonomy");
  await b.close();
})().catch(async (e) => { console.log("FAIL wyjątek: " + e.message.split("\n")[0] + " @ " + ((e.stack || "").split("\n").find((l) => /autonomy\.cjs|helpers\.cjs/.test(l)) || "").trim()); process.exitCode = 1; process.exit(1); });
