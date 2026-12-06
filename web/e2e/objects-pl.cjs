// (etap O) Obiekty PSP w całej Polsce: heksagony w widoku kraju, punkty po przybliżeniu w 3 województwach
// (Kraków, Białystok, Szczecin), karta obiektu z danymi taktycznymi i „Na podstawie”, filtr „tylko potwierdzone”,
// kompletność powiatu, polecenie wyspy „włącz obiekty PSP”.
// Uruchom: node e2e/objects-pl.cjs [URL] [katalog_zrzutów]
const { args, ok, summary, launch, page, deckState, settle } = require("./helpers.cjs");
const { base, out } = args("objects-pl");

const ALL = ["obj:ludzie", "obj:materialy", "obj:pozar", "obj:dziedzictwo", "obj:krytyczna", "obj:dostep"];
const PLACES = [["Kraków", 50.0614, 19.9372], ["Białystok", 53.1325, 23.1688], ["Szczecin", 53.4285, 14.5528]];

async function objLayer(p, id) {
  return p.evaluate((id) => {
    const deck = (window.__pozogaOverlays || {}).main?._deck;
    const l = (deck?.props.layers || []).flat(Infinity).filter(Boolean).find((x) => x.id === id);
    const d = l?.props.data || [];
    return { n: d.length, first: d[0] ? { lat: d[0].lat, lon: d[0].lon } : null,
      conf: d.filter((r) => r.confirmed).length, srcs: [...new Set(d.flatMap((r) => r.sources || []))] };
  }, id);
}

(async () => {
  const b = await launch();
  const meta = await (await (await b.newContext()).request.get(base + "/data/objects/pl/meta.json").catch(() => null))?.json?.().catch(() => null);
  const p = await page(b, { area: "pl", init: { "pozoga.layers.mapa4": JSON.stringify(ALL) } });
  // 1. widok kraju: heksagony z liczbą obiektów
  await p.goto(`${base}/#/mapa/pl`);
  await settle(p);
  await p.waitForFunction(() => {
    const deck = (window.__pozogaOverlays || {}).main?._deck;
    return (deck?.props.layers || []).flat(Infinity).some((l) => l && l.id === "obj-density" && l.props.data.length);
  }, null, { timeout: 30000 }).catch(() => {});
  const ds = await deckState(p);
  const hex = await objLayer(p, "obj-density");
  ok(ds.ids.includes("obj-density") && hex.n > 300, `widok kraju: heksagony H3 z obiektami PSP (${hex.n})`);
  await p.locator(".map-legend b", { hasText: "Co widzisz" }).click().catch(() => {});
  await p.waitForTimeout(300);
  const legend = await p.locator(".map-legend").innerText().catch(() => "");
  ok(/w Polsce \(heksagony\)/.test(legend), "„Co widzisz”: liczba obiektów w Polsce + „od przybliżenia 8”");
  await p.screenshot({ path: out + "/1_kraj.png" });

  // 2. trzy województwa: punkty po przybliżeniu
  let firstCard = null;
  for (const [name, lat, lon] of PLACES) {
    await p.goto(`${base}/#/mapa/pl?ll=${lat},${lon},12`);
    await settle(p);
    await p.waitForFunction(() => {
      const deck = (window.__pozogaOverlays || {}).main?._deck;
      return (deck?.props.layers || []).flat(Infinity).some((l) => l && l.id === "obj-pts" && l.props.data.length);
    }, null, { timeout: 40000 }).catch(() => {});
    const pts = await objLayer(p, "obj-pts");
    ok(pts.n > 50, `${name}: ${pts.n} obiektów PSP w województwie (potwierdzonych ${pts.conf}; źródła: ${pts.srcs.join(", ")})`);
    if (!firstCard && pts.n) firstCard = name;
    await p.screenshot({ path: `${out}/2_${name}.png` });
  }

  // 2b. obrysy zamiast punktów (etap W): duży obiekt (OSM teren) od z12, budynki z BDOT10k od z13–15
  async function shapes(q) {
    return q.evaluate(() => {
      const deck = (window.__pozogaOverlays || {}).main?._deck;
      const m = window.__pozogaMap, b = m.getBounds();
      const l = (deck?.props.layers || []).flat(Infinity).filter(Boolean).find((x) => x.id === "obj-shapes");
      const d = (l?.props.data || []).filter((x) => b.contains([x.r.lon, x.r.lat]));
      return { n: d.length, src: [...new Set(d.map((x) => x.r.shape?.src))], cats: [...new Set(d.map((x) => x.r.cat))] };
    });
  }
  const p4 = await page(b, { area: "pl", init: { "pozoga.layers.mapa4": JSON.stringify(ALL) } });
  for (const [label, ll] of [["Kraków — Stare Miasto z16", "50.0614,19.9372,16"], ["Gdańsk — port i rafineria z13", "54.375,18.70,13"]]) {
    await p4.goto(`${base}/#/mapa/pl?ll=${ll}`);
    await settle(p4);
    let s = await shapes(p4);
    for (let i = 0; i < 40 && s.n <= 3; i++) { await p4.waitForTimeout(1000); s = await shapes(p4); }   // dane nowego województwa
    ok(s.n > 3, `${label}: ${s.n} obiektów w kadrze jako obrysy (źródła obrysu: ${s.src.join(", ")}; kategorie: ${s.cats.join(", ")})`);
    await p4.screenshot({ path: `${out}/2b_${label.split(" ")[0]}.png` });
  }

  // 3. karta obiektu (Szczecin, ostatni kadr): klik w punkt
  const xy = await p.evaluate(() => {
    const deck = (window.__pozogaOverlays || {}).main?._deck;
    const m = window.__pozogaMap;
    const l = (deck?.props.layers || []).flat(Infinity).find((x) => x && x.id === "obj-pts");
    const c = m.getContainer().getBoundingClientRect();
    const near = (l?.props.data || []).map((r) => ({ r, pt: m.project([r.lon, r.lat]) }))
      .filter(({ pt }) => pt.x > 300 && pt.x < c.width - 450 && pt.y > 120 && pt.y < c.height - 160)
      .sort((a, b) => (b.r.crit || 0) - (a.r.crit || 0));
    return near[0] ? { x: c.left + near[0].pt.x, y: c.top + near[0].pt.y } : null;
  });
  if (xy) await p.mouse.click(xy.x, xy.y);
  await p.waitForSelector("[data-testid=psp-card]", { timeout: 10000 }).catch(() => {});
  const card = await p.locator("[data-testid=psp-card]").innerText().catch(() => "");
  ok(/kategoria wysokości/.test(card) && /najbliższy hydrant/.test(card) && /dojazd najbliższej JRG/.test(card),
    "karta obiektu: dane taktyczne (wysokość, hydrant, dojazd JRG) — " + card.split("\n").slice(1, 3).join(" · "));
  ok(/Na podstawie \(\d/.test(card) && /(OSM|BDOT10k|NID|RSPO\/SIO|GIOŚ)/.test(card), "karta: „Na podstawie” ze źródłami i identyfikatorami");
  await p.locator("[data-testid=psp-coverage] summary").click().catch(() => {});
  await p.waitForFunction(() => /BDOT10k:/.test(document.querySelector("[data-testid=psp-coverage]")?.textContent || ""), null, { timeout: 10000 }).catch(() => {});
  ok(/Brak otwartych danych/.test(await p.locator("[data-testid=psp-coverage]").innerText().catch(() => "")), "kompletność powiatu z jawną listą braków");
  await p.screenshot({ path: out + "/3_karta.png" });

  // 4. filtr „tylko potwierdzone”
  const p2 = await page(b, { area: "pl", init: { "pozoga.layers.mapa4": JSON.stringify([...ALL, "objf:potw"]) } });
  await p2.goto(`${base}/#/mapa/pl?ll=50.0614,19.9372,12`);
  await settle(p2);
  await p2.waitForTimeout(4000);
  const f = await objLayer(p2, "obj-pts");
  ok(f.n > 0 && f.conf === f.n, `filtr „tylko potwierdzone”: ${f.n} obiektów, wszystkie w ≥ 2 źródłach`);

  // 5. wyspa: „włącz obiekty PSP”
  const p3 = await page(b, { area: "pl", init: { "pozoga.layers.mapa4": JSON.stringify(["hz"]) } });
  await p3.goto(`${base}/#/mapa/pl`);
  await settle(p3);
  await p3.fill("[data-testid=island-input]", "włącz obiekty PSP");
  await p3.press("[data-testid=island-input]", "Enter");
  await p3.waitForTimeout(3000);
  const lay = await p3.evaluate(() => JSON.parse(localStorage.getItem("pozoga.layers.mapa4") || "[]"));
  ok(ALL.every((x) => lay.includes(x)), "wyspa: „włącz obiekty PSP” → 6 warstw kategorii");

  if (meta) console.log(`INFO dane: ${meta.obiekty} obiektów, źródła: ${(meta.zrodla || []).map((z) => `${z.zrodlo} ${z.n}`).join(", ")}`);
  for (const q of [p, p2, p3, p4]) ok(!q.errs.length, "bez błędów strony" + (q.errs.length ? ": " + q.errs.slice(0, 2).join(" | ") : ""));
  await b.close();
  summary("objects-pl");
})().catch((e) => { console.error(e); process.exit(1); });
