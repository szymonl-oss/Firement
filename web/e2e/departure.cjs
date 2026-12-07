// (etap X) Karta wyjazdowa „pierwsze 60 sekund”: z karty miejsca (prawy klik) dla szkoły pod Krakowem, z linku
// ?wyjazd= obok zakładu Seveso w Płocku, z karty zdarzenia w ćwiczeniu, z wyspy poleceń; kopiuj tekst, druk A4, telefon.
// Uruchom: node e2e/departure.cjs [URL] [katalog_zrzutów]
const { args, ok, summary, launch, page, settle, deckState, startExercise, openIncident } = require("./helpers.cjs");
const { base, out } = args("departure");

const SCHOOL = [50.1504, 19.9326];             // szkoła z obrysem BDOT10k i liczbą uczniów (SIO), gm. Zielonki
const PLOCK = [52.5870, 19.6518];              // ok. 200 m na północ od punktu zakładu ZDR w Płocku

async function panelText(p) {
  await p.waitForSelector("[data-testid=dep-panel] .dep-sec[data-sec=braki]", { timeout: 60000 });
  return p.locator("[data-testid=dep-panel]").innerText();
}
const sec = (p, id) => p.locator(`[data-testid=dep-panel] .dep-sec[data-sec=${id}]`).innerText();

(async () => {
  const b = await launch();
  const p = await page(b, { area: "pl", permissions: ["clipboard-read", "clipboard-write"] });

  // 1. karta miejsca (prawy klik w obrysie szkoły) → „Karta wyjazdowa”
  await p.goto(`${base}/#/mapa/pl?ll=${SCHOOL[0]},${SCHOOL[1]},17`);
  await settle(p, 30000);
  const xy = await p.evaluate(([lat, lon]) => {
    const m = window.__pozogaMap, r = m.getContainer().getBoundingClientRect(), q = m.project([lon, lat]);
    return { x: r.left + q.x, y: r.top + q.y };
  }, SCHOOL);
  await p.mouse.click(xy.x, xy.y, { button: "right" });
  await p.waitForSelector("[data-testid=place-dep]", { timeout: 15000 });
  await p.click("[data-testid=place-dep]");
  const t1 = await panelText(p);
  ok(/wyjazd=50\.150/.test(decodeURIComponent(await p.evaluate(() => location.hash))), "„Karta wyjazdowa” z karty miejsca → adres ?wyjazd=");
  const obj = await sec(p, "obiekt");
  ok(/Szkoła/i.test(obj) && /uczniów/.test(obj) && /w obrysie/.test(obj), "obiekt w miejscu: " + obj.split("\n").slice(1, 3).join(" · ").slice(0, 120));
  const gdzie = await sec(p, "gdzie");
  ok(/PUWG 1992/.test(gdzie) && /(gm\.|powiat)/.test(gdzie), "gdzie: współrzędne i obszar — " + gdzie.split("\n").slice(2, 3).join(""));
  const woda = await sec(p, "woda");
  ok(/Hydrant: \d/.test(woda) || /Hydrant: brak w źródłach/.test(woda), "woda: " + woda.split("\n").slice(1, 2).join(""));
  ok(/Woda powierzchniowa: (punkt na wodzie|[\d,]+ k?m)/.test(woda), "woda powierzchniowa z kafli BDOT10k: " + (woda.match(/Woda powierzchniowa:[^\n]*/) || [""])[0].slice(0, 90));
  const dojazd = await sec(p, "dojazd");
  ok(/JRG PSP: ok\. \d+ min/.test(dojazd), "dojazd JRG z modelu: " + (dojazd.match(/Najbliższa JRG PSP[^\n]*/) || [""])[0]);
  ok(/(km\/h z|niedostępna)/.test(await sec(p, "warunki")), "wiatr (Open-Meteo) albo jawna niedostępność");
  ok(/Czego karta nie wie/i.test(t1) && /AVL/.test(t1), "sekcja „Czego karta nie wie”");
  const nBasis = await p.locator("[data-testid=dep-panel] .dep-sec details.prop-basis").count();
  ok(nBasis >= 6, `„Na podstawie” w sekcjach: ${nBasis}`);
  await p.waitForTimeout(1500);
  const ds = await deckState(p);
  ok(ds.ids.includes("dep-ring") && ds.ids.includes("dep-here") && ds.ids.includes("dep-pt"), "mapa: okrąg 300 m, obrys obiektu, punkt — " + ds.ids.filter((x) => x.startsWith("dep-")).join(", "));
  // (Y1) trasa z najbliższej JRG (graf województwa w przeglądarce), historia KSRG gminy, SOR i LPR
  await p.waitForSelector("[data-testid=dep-route]:not([data-state=wait])", { timeout: 90000 }).catch(() => {});
  const rt = p.locator("[data-testid=dep-route]");
  const rState = await rt.getAttribute("data-state").catch(() => null), rTxt = (await rt.innerText().catch(() => "")).replace(/\s+/g, " ");
  ok(rState === "ok" && /\d+,\d km, ok\. \d+ min/.test(rTxt) && /graf dróg: woj\. małopolskie|obszar|api/.test(rTxt + rState), "trasa JRG → miejsce: " + rTxt.slice(0, 160));
  await p.waitForTimeout(800);
  ok((await deckState(p)).ids.includes("dep-route"), "mapa: linia trasy");
  const hist = await sec(p, "historia");
  ok(/średnio na rok \(2021–2025\)/.test(hist) && /pożary/.test(hist) && /miejscowe zagrożenia/.test(hist), "KSRG gminy: " + hist.split("\n").slice(2, 5).join(" · ").slice(0, 140));
  const aid = await p.locator("[data-testid=dep-aid]").innerText();
  ok(/SOR|Szpital|szpital/i.test(aid) && /LPR Kraków/.test(aid) && /lot ok\. \d+ min/.test(aid), "SOR i LPR: " + aid.replace(/\n/g, " | ").slice(0, 180));
  await p.screenshot({ path: out + "/1_szkola.png" });

  // 2. kopiuj tekst do radia
  await p.click("[data-testid=dep-copy]");
  await p.waitForTimeout(400);
  const clip = await p.evaluate(() => navigator.clipboard.readText()).catch(() => "");
  const lines = clip.split("\n").filter(Boolean);
  ok(lines.length >= 4 && lines.length <= 8 && /^Obiekt: .*Szkoła/im.test(clip), `„Kopiuj tekst”: ${lines.length} linii — ${lines[1] || ""}`);

  // 3. druk A4
  await p.click("[data-testid=dep-print]");
  await p.waitForSelector("[data-testid=dep-print-page]", { timeout: 8000 });
  ok(await p.locator("[data-testid=dep-print-page] .dep-sec").count() >= 9, "druk A4: 9 sekcji karty");
  await p.screenshot({ path: out + "/2_druk.png", fullPage: true });
  await p.locator(".print-wrap button:has-text('Zamknij')").first().click();

  // 4. link ?wyjazd= obok zakładu Seveso (Płock): niebezpieczne w 300 m z odległością i kierunkiem
  await p.goto(`${base}/#/mapa/pl?wyjazd=${PLOCK[0]},${PLOCK[1]}`);
  await panelText(p);
  const near = await sec(p, "sasiedztwo");
  ok(/(ZDR|dużego ryzyka|Seveso|ORLEN)/i.test(near) && /\d+ m (N|NE|E|SE|S|SW|W|NW)\b|w obrysie/.test(near), "Płock: zakład Seveso w sąsiedztwie — " + near.split("\n").slice(1, 4).join(" · ").slice(0, 140));
  const radio = await p.locator("[data-testid=dep-radio]").textContent();
  ok(/Uwaga 300 m:|Obiekt: .*(ORLEN|Seveso|zakład)/i.test(radio), "tekst radiowy: " + radio.split("\n").slice(1, 3).join(" | ").slice(0, 140));
  await p.waitForTimeout(1500);
  ok((await deckState(p)).ids.includes("dep-near") || /w obrysie/.test(near), "mapa: numerowane obiekty sąsiedztwa");
  await p.screenshot({ path: out + "/3_plock.png" });
  await p.locator("button[aria-label='Zamknij kartę wyjazdową']").click();
  ok(!/wyjazd=/.test(await p.evaluate(() => location.hash)), "zamknięcie karty czyści adres");

  // 5. telefon: link na tablet / telefon w kabinie
  const ph = await page(b, { area: "pl", viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await ph.goto(`${base}/#/mapa/pl?wyjazd=${SCHOOL[0]},${SCHOOL[1]}`);
  await panelText(ph);
  const box = await ph.locator("[data-testid=dep-panel]").boundingBox();
  ok(box && box.width >= 360 && box.width <= 390, `telefon 390×844: panel ${box ? Math.round(box.width) + "×" + Math.round(box.height) : "—"}`);
  await ph.screenshot({ path: out + "/4_telefon.png" });

  // 6. ćwiczenie: karta zdarzenia → „Karta wyjazdowa” (zastępy, wiatr z obrazu taktycznego) i wyspa
  const e = await page(b);
  await startExercise(e, base, "Pożar budynku");
  await e.waitForSelector(".inc-row", { timeout: 30000 });
  await e.waitForTimeout(6000);
  await openIncident(e, "");
  await e.click("[data-testid=inc-dep]", { timeout: 15000 });
  const t6 = await panelText(e);
  ok(/^#\d+/m.test(await e.locator("[data-testid=dep-panel] .plan-title").innerText()), "karta zdarzenia → karta wyjazdowa: " + (await e.locator("[data-testid=dep-panel] .plan-title").innerText()).slice(0, 80));
  ok(/ĆWICZENIE/.test(t6), "etykieta ćwiczenia");
  const w6 = await sec(e, "warunki");
  ok(/km\/h z/.test(w6) && /obraz taktyczny/.test(await e.locator("[data-testid=dep-panel] .dep-sec[data-sec=warunki]").textContent()), "wiatr z obrazu taktycznego: " + w6.split("\n")[1]);
  await e.screenshot({ path: out + "/5_zdarzenie.png" });
  await e.locator("button[aria-label='Zamknij kartę wyjazdową']").click();
  await e.fill("[data-testid=island-input]", "karta wyjazdowa");
  await e.press("[data-testid=island-input]", "Enter");
  await e.waitForTimeout(2500);
  ok(/wyjazd=inc(:|%3A)\d+/.test(await e.evaluate(() => location.hash)), "wyspa: „karta wyjazdowa” przy otwartym zdarzeniu → karta zdarzenia");

  for (const q of [p, ph, e]) ok(!q.errs.length, "bez błędów strony" + (q.errs.length ? ": " + q.errs.slice(0, 2).join(" | ") : ""));
  await b.close();
  summary("departure");
})().catch((e) => { console.error(e); process.exit(1); });
