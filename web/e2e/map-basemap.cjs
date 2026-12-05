// Regresja I1: zmiana podkładu (Mapa / Szczegółowa / Ortofoto / Teren), 3D, warstwic i motywu nie może usuwać punktów
// z mapy (warstwy deck.gl: zdarzenia, remizy, zgłoszenia, mapa taktyczna, maska obszaru). Desktop, telefon, ćwiczenie,
// mini-mapa pulpitu.
const H = require("./helpers.cjs");
const { base, out } = H.args("map-basemap");

async function waitPicked(p, which = "main", ms = 12000) {
  const t0 = Date.now();
  let s;
  do { s = await H.deckState(p, which); if (s.ready && s.layers > 0 && s.picked > 0) return s; await p.waitForTimeout(500); } while (Date.now() - t0 < ms);
  return s;
}

async function switches(p, tag, { phone = false } = {}) {
  await H.settle(p);
  const s0 = await waitPicked(p);
  H.ok(s0.ready && s0.layers > 0 && s0.picked > 0, `${tag}: start — ${s0.layers} warstw deck.gl z danymi, ${s0.picked} obiektów na ekranie`);
  const click = async (label) => {
    if (!(await p.locator(".base-bar.open").count())) await p.click(".base-bar .base-toggle");
    await p.click(`.base-bar .base-body button:has-text('${label}')`);
  };
  const steps = [["Szczegółowa"], ["Ortofoto"], ["Teren"], ["3D"], ["Warstwice"], ["3D"], ["Warstwice"], ["Mapa"]];
  for (const [label] of steps) {
    await click(label);
    await H.settle(p);
    const s = await waitPicked(p);
    const same = s.ids.join(",") === s0.ids.join(",");
    H.ok(s.layers === s0.layers && same && s.picked > 0,
      `${tag}: po „${label}” — ${s.layers}/${s0.layers} warstw, ${s.picked} obiektów${same ? "" : `; brak: ${s0.ids.filter((x) => !s.ids.includes(x)).join(",")}`}`);
  }
  await p.screenshot({ path: `${out}/${tag.replace(/\W+/g, "_")}_po.png` });
  for (const th of ["dzień", "noc"]) {
    await H.setTheme(p, th);
    await H.settle(p);
    const s = await waitPicked(p);
    H.ok(s.layers === s0.layers && s.picked > 0, `${tag}: po motywie „${th}” — ${s.layers}/${s0.layers} warstw, ${s.picked} obiektów`);
  }
}

(async () => {
  const b = await H.launch();
  // 1. mapa sytuacyjna, desktop
  const p = await H.page(b);
  await p.goto(base + "/#/mapa/woj:22");
  await p.waitForSelector(".base-bar", { timeout: 40000 });
  await switches(p, "mapa desktop");
  H.ok(!p.errs.length, "mapa desktop: brak błędów konsoli " + p.errs.slice(0, 3).join(" | "));

  // 2. telefon
  const m = await H.page(b, { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await m.goto(base + "/#/mapa/woj:22");
  await m.waitForSelector(".base-bar", { timeout: 40000 });
  await switches(m, "mapa telefon", { phone: true });
  H.ok(!m.errs.length, "mapa telefon: brak błędów konsoli " + m.errs.slice(0, 3).join(" | "));

  // 3. ćwiczenie w toku: punkty zdarzeń i mapa taktyczna po zmianie podkładu
  const e = await H.page(b);
  await H.startExercise(e, base, "Pożar budynku");
  await e.waitForTimeout(8000);
  await e.click("nav button:has-text('Mapa')").catch(async () => { await e.goto(base + "/#/mapa/woj:22"); });
  await e.waitForSelector(".base-bar", { timeout: 40000 });
  await switches(e, "ćwiczenie");
  H.ok(!e.errs.length, "ćwiczenie: brak błędów konsoli " + e.errs.slice(0, 3).join(" | "));

  // 4. mini-mapa pulpitu: zmiana motywu
  const q = await H.page(b);
  await q.goto(base + "/#/pulpit/woj:22");
  await q.waitForFunction(() => window.__pozogaOverlays && window.__pozogaOverlays.mini, null, { timeout: 40000 }).catch(() => {});
  await q.waitForTimeout(4000);
  const q0 = await waitPicked(q, "mini");
  H.ok(q0.layers > 0, `pulpit: mini-mapa ${q0.layers} warstw, ${q0.picked} obiektów`);
  for (const th of ["dzień", "noc"]) {
    await H.setTheme(q, th);
    await q.waitForTimeout(4000);
    const s = await waitPicked(q, "mini");
    H.ok(s.layers === q0.layers, `pulpit: po motywie „${th}” mini-mapa ${s.layers}/${q0.layers} warstw`);
  }
  await b.close();
  H.summary("map-basemap");
})().catch((e) => { console.error(e); process.exitCode = 1; });
