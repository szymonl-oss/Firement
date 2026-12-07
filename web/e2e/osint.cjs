// (etap Y3) Otwarte źródła: jakość powietrza GIOŚ (warstwa i karta wyjazdowa) oraz statki powietrzne ADS-B
// (warstwa wokół kadru i „w 10 km” w karcie). Lokalnie (vite preview bez funkcji Vercel) odpowiedź pośrednika
// /api/osint/aircraft jest składana w teście z prawdziwego zapytania do ADSB.lol — ten sam kształt co web/api/osint/aircraft.js.
// (etap Y5) Wyłączenia prądu PGE/Tauron (warstwa, karta — lokalnie odpowiedź składa funkcja web/api/osint/outages.js
// uruchomiona w teście) i obciążenie śniegiem ECMWF (warstwa siatki, karta w punkcie z największym obciążeniem).
// Uruchom: node e2e/osint.cjs [URL] [katalog_zrzutów]
const { args, ok, summary, launch, page, deckState, settle } = require("./helpers.cjs");
const { base, out } = args("osint");
const SCHOOL = [50.1504, 19.9326];
const LOCAL = /127\.0\.0\.1|localhost/.test(base);
const KEEP = ["hex", "flight", "r", "t", "lat", "lon", "alt_baro", "gs", "track", "category", "squawk", "emergency", "seen_pos"];

async function mockAircraft(p) {
  if (!LOCAL) return;
  await p.route("**/api/osint/aircraft**", async (route) => {
    const u = new URL(route.request().url());
    const lat = +u.searchParams.get("lat"), lon = +u.searchParams.get("lon"), r = Math.round(+u.searchParams.get("r") || 20);
    try {
      const resp = await route.fetch({ url: `https://api.adsb.lol/v2/point/${lat.toFixed(2)}/${lon.toFixed(2)}/${r}` });
      const d = await resp.json();
      const ac = (d.ac || []).filter((a) => a.lat != null).map((a) => Object.fromEntries(KEEP.filter((k) => a[k] !== undefined).map((k) => [k, a[k]])));
      await route.fulfill({ json: { zrodlo: "ADSB.lol (ODbL)", t: new Date(d.now || Date.now()).toISOString(), lat, lon, r, ac } });
    } catch (e) { await route.fulfill({ status: 502, json: { error: String(e) } }); }
  });
}

async function mockOutages(p) {
  if (!LOCAL) return;
  const fn = await import(require("path").resolve(__dirname, "../api/osint/outages.js"));
  let body = null;
  await p.route("**/api/osint/outages**", async (route) => {
    if (!body) {
      let st = 0, js = null;
      await fn.default({ query: {} }, { status(x) { st = x; return this; }, json(x) { js = x; }, setHeader() {} });
      body = { st, js };
    }
    await route.fulfill({ status: body.st, json: body.js });
  });
}

(async () => {
  const b = await launch();
  // service worker blokowany: page.route nie widzi zapytań obsłużonych przez SW (pamięć offline testuje offline.cjs)
  const p = await page(b, { area: "pl", serviceWorkers: "block", init: { "pozoga.layers.mapa4": JSON.stringify(["airq", "aircraft"]) } });
  await mockAircraft(p);
  const acReq = [];
  p.on("request", (r) => { if (/\/api\/osint\/aircraft/.test(r.url())) acReq.push(r.url()); });

  // 1. kraj: stacje GIOŚ, ADS-B wyłączone poniżej przybliżenia 7
  await p.goto(`${base}/#/mapa/pl?ll=52.0,19.4,6`);
  await settle(p, 20000);
  let s = await deckState(p);
  ok(s.ids.includes("airq"), `warstwa GIOŚ na mapie kraju (${s.ids.filter((x) => /airq/.test(x)).join(", ")}, do kliknięcia ${s.picked})`);
  const note = await p.locator(".map-note", { hasText: "Powietrze GIOŚ" }).innerText().catch(() => "");
  ok(/odczyt stacji .* nie pomiar w miejscu/.test(note), "notka z czasem danych: " + note);
  const n = await p.evaluate(() => fetch(location.pathname.replace(/\/$/, "") + "/data/osint/airq.json").then((r) => r.json()).then((d) => d.s.length).catch(() => -1));
  ok(n > 100 || !LOCAL, `stacje z indeksem w danych demo: ${n}`);
  ok(acReq.length === 0, `ADS-B: brak zapytań przy przybliżeniu 6 (${acReq.length})`);

  // 2. przybliżenie: ADS-B wokół kadru, odświeżanie przy przesunięciu
  await p.goto(`${base}/#/mapa/pl?ll=50.07,19.80,9`);
  await p.waitForFunction(() => [...document.querySelectorAll(".map-note")].some((e) => /ADS-B \d/.test(e.textContent)), null, { timeout: 30000 }).catch(() => {});
  const an = await p.locator(".map-note", { hasText: "ADS-B" }).innerText().catch(() => "");
  ok(/ADSB\.lol \(ODbL\)/.test(an), "notka ADS-B z atrybucją: " + an);
  const r1 = acReq.at(-1) || "";
  const rr = +(r1.match(/r=(\d+)/) || [0, 99])[1];
  ok(acReq.length >= 1 && rr <= 40, `zapytanie ADS-B wokół kadru, promień ${rr} NM ≤ 40`);
  s = await deckState(p);
  ok(s.ids.includes("airq"), "stacje GIOŚ widoczne po przybliżeniu (z indeksem): " + s.ids.filter((x) => /airq|aircraft/.test(x)).join(", "));
  await p.screenshot({ path: out + "/1_krakow.png" });

  // 3. karta wyjazdowa: najbliższa stacja i statki w 10 km
  await p.goto(`${base}/#/mapa/pl?wyjazd=${SCHOOL[0]},${SCHOOL[1]}`);
  await p.waitForSelector("[data-testid=dep-panel] .dep-sec[data-sec=braki]", { timeout: 60000 });
  await p.waitForSelector("[data-testid=dep-airq]:not([data-state=wait])", { timeout: 30000 }).catch(() => {});
  const aq = await p.locator("[data-testid=dep-airq]").innerText().catch(() => "");
  const aqs = await p.locator("[data-testid=dep-airq]").getAttribute("data-state").catch(() => "");
  ok(aqs === "ok" && /Powietrze \(GIOŚ\).*stacja .* dane z .*Odczyt stacji, nie pomiar/s.test(aq), "karta: powietrze — " + aq.slice(0, 160));
  await p.waitForSelector("[data-testid=dep-air]:not([data-state=wait])", { timeout: 30000 }).catch(() => {});
  const air = await p.locator("[data-testid=dep-air]").innerText().catch(() => "");
  ok(/Statki powietrzne w 10 km \(ADS-B \d/.test(air) && /niewidoczne/.test(air), "karta: lotnictwo — " + air.slice(0, 160));
  await p.locator("[data-testid=dep-panel] .dep-sec[data-sec=warunki]").scrollIntoViewIfNeeded();
  await p.screenshot({ path: out + "/2_karta.png" });

  // 4. bez pośrednika (np. offline): jawne „niedostępne”, bez błędów strony
  await p.unroute("**/api/osint/aircraft**").catch(() => {});
  await p.route("**/api/osint/aircraft**", (r) => r.fulfill({ status: 502, json: { error: "test" } }));
  await p.goto(`${base}/#/mapa/pl?wyjazd=${SCHOOL[0] + 0.01},${SCHOOL[1]}`);
  await p.waitForFunction(() => /niedostępne/.test(document.querySelector("[data-testid=dep-air]")?.textContent || ""), null, { timeout: 60000 }).catch(() => {});
  ok(/niedostępne/.test(await p.locator("[data-testid=dep-air]").innerText().catch(() => "")), "karta: ADS-B niedostępne — jawnie");
  ok(p.errs.length === 0, "bez błędów strony " + p.errs.slice(0, 3).join(" | "));

  // 5. wyłączenia prądu: warstwa z obszarami i karta w obszarze awarii / wyłączenia
  const q = await page(b, { area: "pl", serviceWorkers: "block", init: { "pozoga.layers.mapa4": JSON.stringify(["outages", "snow", "obj:ludzie"]) } });
  await mockOutages(q);
  await q.goto(`${base}/#/mapa/pl?ll=51.0,19.5,6`);
  await settle(q, 20000);
  const od = await q.evaluate(() => fetch("/api/osint/outages").then((r) => r.json()).catch((e) => ({ error: String(e) })));
  const nO = od.o?.length ?? -1;
  ok(nO > 0 && /ok/.test(od.op?.PGE || "") && /ok/.test(od.op?.Tauron || "") && /brak otwartego/.test(od.op?.Enea || ""),
    `prąd: ${nO} wyłączeń, operatorzy: ${JSON.stringify(od.op || od.error)}`);
  ok(JSON.stringify(od).indexOf("Ppe") < 0, "prąd: bez numerów punktów poboru w odpowiedzi");
  await q.waitForFunction(() => [...document.querySelectorAll(".map-note")].some((e) => /Prąd: mapy wyłączeń/.test(e.textContent)), null, { timeout: 30000 }).catch(() => {});
  let qs = await deckState(q);
  ok(qs.ids.includes("outages") || qs.ids.includes("outages-pt"), "prąd: warstwa na mapie (" + qs.ids.filter((x) => /outages/.test(x)).join(", ") + ")");
  ok(/nieoficjalne/.test(await q.locator(".map-note", { hasText: "Prąd" }).innerText().catch(() => "")), "prąd: notka „źródło nieoficjalne”");
  const tgt = (od.o || []).find((x) => x.poly && x.k === "awaria") || (od.o || []).find((x) => x.poly);
  if (tgt) {
    await q.goto(`${base}/#/mapa/pl?wyjazd=${tgt.lat},${tgt.lon}`);
    await q.waitForSelector("[data-testid=dep-power]:not([data-state=wait])", { timeout: 60000 }).catch(() => {});
    const pw = await q.locator("[data-testid=dep-power]").innerText().catch(() => "");
    ok((await q.locator("[data-testid=dep-power]").getAttribute("data-state")) === "hit" && /(Awaria prądu|Wyłączenie planowane)/.test(pw) && /nieoficjalne/.test(pw),
      `karta: prąd przy ${tgt.src} ${tgt.k} — ` + pw.replace(/\s+/g, " ").slice(0, 200));
    await q.locator("[data-testid=dep-power]").scrollIntoViewIfNeeded();
    await q.screenshot({ path: out + "/3_prad_karta.png" });
  } else ok(false, "prąd: brak wyłączenia z obszarem do testu karty");

  // 6. śnieg: siatka ECMWF i karta w punkcie z największym obciążeniem
  const sd = await q.evaluate(() => fetch(location.pathname.replace(/\/$/, "") + "/data/osint/snow.json").then((r) => r.json()).catch(() => null)
    .then((d) => d || fetch("/api/osint/snow").then((r) => r.json())).catch(() => null));
  ok(sd && sd.max?.length === sd.nlat * sd.nlon && sd.sk === 0.7, `śnieg: siatka ${sd?.nlat}×${sd?.nlon}, bieg ${sd?.bieg}, s_k ${sd?.sk}`);
  if (sd?.max?.length) {
    const k = sd.max.indexOf(Math.max(...sd.max)), la = sd.lat0 - Math.floor(k / sd.nlon) * sd.d, lo = sd.lon0 + (k % sd.nlon) * sd.d;
    await q.goto(`${base}/#/mapa/pl?ll=${la},${lo},7`);
    await settle(q, 15000);
    qs = await deckState(q);
    const any = Math.max(...sd.max) / 100 / sd.sk >= 0.25;
    ok(!any || qs.ids.includes("snow"), `śnieg: warstwa siatki (${any ? "jest obciążenie ≥ 25%" : "brak obciążenia ≥ 25% — pusto"}): ` + qs.ids.filter((x) => /snow/.test(x)).join(", "));
    const sn = await q.locator(".map-note", { hasText: "Śnieg: ECMWF" }).innerText().catch(() => "");
    ok(/założenie/.test(sn), "śnieg: notka z założeniem — " + sn);
    if (Math.max(...sd.max) >= 5) {
      await q.goto(`${base}/#/mapa/pl?wyjazd=${la},${lo}`);
      await q.waitForSelector("[data-testid=dep-snow]", { timeout: 60000 }).catch(() => {});
      const st = await q.locator("[data-testid=dep-snow]").innerText().catch(() => "");
      ok(/Śnieg na gruncie \(ECMWF\).*kN\/m².*% s_k strefy 1/s.test(st) && /założenie/.test(st), "karta: śnieg — " + st.slice(0, 200));
    }
  }
  ok(q.errs.length === 0, "prąd i śnieg: bez błędów strony " + q.errs.slice(0, 3).join(" | "));
  await b.close();
  summary("osint");
})();
