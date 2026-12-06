// (etap W) Wody z BDOT10k: rzeki, strumienie, kanały, jeziora i stawy jako kafle wektorowe (MVT) z /data/hydro.
// Widok kraju (duże rzeki i jeziora), Pojezierze Mazurskie z bliska (wszystkie jeziora i cieki), dymek z nazwą,
// Wisła w Warszawie z bliska, polecenie wyspy „włącz rzeki i jeziora”.
// Uruchom: node e2e/hydro.cjs [URL] [katalog_zrzutów]
const { args, ok, summary, launch, page, settle } = require("./helpers.cjs");
const { base, out } = args("hydro");

async function hydro(p) {
  return p.evaluate(() => {
    const m = window.__pozogaMap;
    if (!m || !m.getSource("hydro")) return { src: false };
    const q = (sl) => m.querySourceFeatures("hydro", { sourceLayer: sl });
    const w = q("woda"), c = q("cieki"), n = q("woda_n");
    const rendered = m.queryRenderedFeatures(undefined, { layers: ["hydro-fill", "hydro-lines"].filter((id) => m.getLayer(id)) });
    return { src: true, woda: w.length, cieki: c.length, nazwy: n.length, rendered: rendered.length,
      rzekiAll: [...new Set(c.filter((f) => f.properties.k === "rzeka" && f.properties.n).map((f) => f.properties.n))],
      jeziora: [...new Set(n.map((f) => f.properties.n).filter(Boolean))].slice(0, 6),
      layers: ["hydro-fill", "hydro-lines", "hydro-line-lbl", "hydro-area-lbl"].filter((id) => m.getLayer(id)) };
  });
}

(async () => {
  const b = await launch();
  const ctx = await b.newContext();
  const meta = await (await ctx.request.get(base + "/data/hydro/meta.json").catch(() => null))?.json?.().catch(() => null);
  ok(meta && meta.kafle > 0, `meta kafli wód: ${meta ? `${meta.kafle} kafli, z${meta.minzoom}–${meta.maxzoom}` : "brak"}`);

  const p = await page(b, { area: "pl", init: { "pozoga.layers.mapa4": JSON.stringify(["wody"]) } });
  // 1. widok kraju: Wisła, Odra, duże jeziora
  await p.goto(`${base}/#/mapa/pl?ll=52.1,19.4,6`);
  await settle(p, 30000);
  await p.waitForFunction(() => { const m = window.__pozogaMap; return m && m.getSource("hydro") && m.querySourceFeatures("hydro", { sourceLayer: "cieki" }).length > 50; }, null, { timeout: 30000 }).catch(() => {});
  const k = await hydro(p);
  ok(k.src && k.layers.length >= 3, `źródło „hydro” i warstwy: ${(k.layers || []).join(", ")}`);
  ok(k.cieki > 50 && k.rzekiAll.some((r) => /Wisła/.test(r)) && k.rzekiAll.some((r) => /Odra/.test(r)),
    `widok kraju: ${k.cieki} odcinków rzek (m.in. ${k.rzekiAll.filter((r) => /^(Wisła|Odra|Warta|Bug|Narew|San)$/.test(r)).join(", ")})`);
  ok(k.woda > 20, `widok kraju: ${k.woda} dużych jezior i zbiorników`);
  await p.screenshot({ path: out + "/1_kraj.png" });

  // 2. Pojezierze Mazurskie z bliska: wszystkie jeziora, strumienie, nazwy
  await p.goto(`${base}/#/mapa/pl?ll=53.80,21.58,11`);
  await settle(p, 30000);
  await p.waitForTimeout(1500);
  const z = await hydro(p);
  ok(z.woda > 100 && z.rendered > 50, `Mazury z bliska: ${z.woda} wód powierzchniowych, ${z.cieki} cieków, ${z.rendered} narysowanych`);
  ok(z.nazwy > 5 && z.jeziora.length > 2, `nazwy jezior: ${z.jeziora.join(", ")}`);
  await p.screenshot({ path: out + "/2_mazury.png" });

  // 3. dymek po najechaniu na jezioro
  const pt = await p.evaluate(() => {
    const m = window.__pozogaMap;
    const c = m.getContainer().getBoundingClientRect();
    for (let y = 200; y < c.height - 150; y += 25) for (let x = 350; x < c.width - 450; x += 25) {
      const f = m.queryRenderedFeatures([x, y], { layers: ["hydro-fill"] });
      if (f.length && f[0].properties.n) return { x: c.left + x, y: c.top + y, n: f[0].properties.n };
    }
    return null;
  });
  if (pt) { await p.mouse.move(pt.x, pt.y); await p.waitForTimeout(600); }
  const pop = await p.locator(".hydro-pop").innerText().catch(() => "");
  ok(pt && /BDOT10k/.test(pop), `dymek wody: ${pop.replace(/\s+/g, " ").slice(0, 90)}`);
  await p.screenshot({ path: out + "/3_dymek.png" });

  // 4. Wisła w Warszawie z bliska — rzeka jako powierzchnia + linia, inny podkład
  await p.goto(`${base}/#/mapa/pl?ll=52.24,21.03,13`);
  await settle(p, 30000);
  await p.waitForTimeout(1500);
  const w = await hydro(p);
  ok(w.rendered > 5 && w.rzekiAll.some((r) => /Wisła/.test(r)), `Warszawa z13: Wisła i ${w.rendered} narysowanych obiektów wód`);
  await p.screenshot({ path: out + "/4_warszawa.png" });

  // 5. wyspa: „pokaż rzeki i jeziora”
  const p2 = await page(b, { area: "pl", init: { "pozoga.layers.mapa4": JSON.stringify(["hz"]) } });
  await p2.goto(`${base}/#/mapa/pl`);
  await settle(p2);
  await p2.fill("[data-testid=island-input]", "włącz rzeki i jeziora");
  await p2.press("[data-testid=island-input]", "Enter");
  await p2.waitForTimeout(2500);
  const lay = await p2.evaluate(() => JSON.parse(localStorage.getItem("pozoga.layers.mapa4") || "[]"));
  ok(lay.includes("wody"), "wyspa: „włącz rzeki i jeziora” → warstwa wód");

  for (const q of [p, p2]) ok(!q.errs.length, "bez błędów strony" + (q.errs.length ? ": " + q.errs.slice(0, 2).join(" | ") : ""));
  await b.close();
  summary("hydro");
})().catch((e) => { console.error(e); process.exit(1); });
