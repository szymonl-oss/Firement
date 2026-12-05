// (etap T) : podkład i teren — ortofoto, 3D, warstwice, karta „Co tu jest?”, pomiar z profilem, zachowanie kamery
const { chromium } = require("playwright");
const base = process.argv[2] || "http://localhost:8090", out = process.argv[3] || "t_out";
require("fs").mkdirSync(out, { recursive: true });
// menu „Mapa ▾” (podkład, 3D, warstwice, pomiar) jest zwinięte — rozwiń przed kliknięciem
async function baseClick(p, label) {
  if (!(await p.locator(".base-bar.open").count())) await p.click(".base-bar .base-toggle");
  await p.click(`.base-bar .base-body button:has-text('${label}')`);
}
const res = []; const ok = (c, m) => { res.push(c); console.log(c ? "OK  " : "FAIL", m); };
(async () => {
  const b = await chromium.launch({ args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  const errs = []; p.on("pageerror", (e) => errs.push(e.message));
  const net = {}; p.on("response", (r) => { const h = new URL(r.url()).host; (net[h] ||= []).push(r.status()); });
  await p.addInitScript(() => { try { localStorage.setItem("pozoga.basemap", JSON.stringify({ base: "mapa", t3d: false, contours: false })); localStorage.setItem("pozoga.legend", "0"); } catch {} });
  const M = (f) => p.evaluate(f);
  const settle = async (ms = 6000) => { await p.waitForTimeout(800); await p.waitForFunction(() => window.__pozogaMap?.loaded() && window.__pozogaMap.areTilesLoaded(), null, { timeout: ms }).catch(() => {}); await p.waitForTimeout(600); };
  await p.goto(base + "/#/mapa/pl?ll=54.4000,18.5600,16");
  await p.waitForSelector(".base-bar", { timeout: 40000 });
  await settle(15000);
  ok(true, "pasek podkładu");
  // ortofoto
  const c0 = await M(() => window.__pozogaMap.getCenter());
  await baseClick(p, "Ortofoto");
  await p.waitForTimeout(1500); await settle(20000); await p.waitForTimeout(3000);
  const c1 = await M(() => window.__pozogaMap.getCenter());
  ok(Math.abs(c0.lng - c1.lng) < 1e-4 && Math.abs(c0.lat - c1.lat) < 1e-4 && Math.round(await M(() => window.__pozogaMap.getZoom())) === 16, "zmiana podkładu zachowuje kamerę");
  const gp = net["mapy.geoportal.gov.pl"] || [];
  ok(gp.length > 0 && gp.every((s) => s === 200), `ortofoto GUGiK: ${gp.length} kafli, statusy ${[...new Set(gp)].join(",")}`);
  await p.screenshot({ path: out + "/1_orto_gdansk_z16.png" });
  // karta miejsca (prawy klik w środek mapy)
  const box = await p.locator(".map").boundingBox();
  await p.mouse.click(box.x + box.width / 2, box.y + box.height / 2, { button: "right" });
  await p.waitForSelector(".card.place", { timeout: 10000 });
  await p.waitForFunction(() => /m n\.p\.m\./.test(document.querySelector(".card.place")?.textContent || "") && /nr |brak działki|niedostępna/.test(document.querySelector(".card.place")?.textContent || ""), null, { timeout: 30000 }).catch(() => {});
  const pt = await p.locator(".card.place").innerText();
  const el = +((pt.match(/([\d.,-]+) m n\.p\.m\./) || [])[1] || "NaN").replace(",", ".");
  ok(el > -5 && el < 250, `wysokość Gdańsk: ${el} m`);
  ok(/PUWG 1992[\s\S]*x 7\d{5}/.test(pt), "współrzędne PUWG 1992");
  ok(/nr \S+/.test(pt), "działka z ULDK: " + ((pt.match(/nr [^\n]*/) || [""])[0]));
  await p.screenshot({ path: out + "/2_place.png" });
  await p.click(".card.place .icon-btn");
  // pomiar linii
  await baseClick(p, "Zmierz");
  await p.mouse.click(box.x + box.width * 0.3, box.y + box.height * 0.5);
  await p.mouse.click(box.x + box.width * 0.55, box.y + box.height * 0.35);
  await p.mouse.click(box.x + box.width * 0.7, box.y + box.height * 0.6);
  await p.keyboard.press("Enter");
  await p.waitForSelector(".card.measure", { timeout: 10000 });
  await p.waitForSelector(".card.measure svg.profile path.ln", { timeout: 30000 }).catch(() => {});
  const mt = await p.locator(".card.measure").innerText();
  ok(/Długość: [\d ,]+ (m|km)/.test(mt) && /podejścia/.test(mt), "pomiar: " + (mt.match(/Długość[^\n]*/) || [""])[0] + " · " + (mt.match(/Wysokość [^\n]*/) || [""])[0]);
  await p.screenshot({ path: out + "/3_measure.png" });
  await p.click(".card.measure .icon-btn");
  // 3D: Morskie Oko
  await p.goto(base + "/#/mapa/pl?ll=49.2000,20.0720,13.6"); await p.waitForSelector(".base-bar"); await settle(15000);
  await baseClick(p, "Teren"); await p.waitForTimeout(1500); await settle(15000);
  await baseClick(p, "3D");
  await p.waitForTimeout(2500); await settle(20000); await p.waitForTimeout(2500);
  const t3 = await M(() => ({ pitch: window.__pozogaMap.getPitch(), terr: !!window.__pozogaMap.getTerrain(), hs: !!window.__pozogaMap.getLayer("hillshade") }));
  ok(t3.pitch > 30 && t3.terr && t3.hs, "3D: " + JSON.stringify(t3));
  await p.screenshot({ path: out + "/4_tatry_3d.png" });
  // warstwice: Bełchatów (odkrywka)
  await baseClick(p, "3D"); await p.waitForTimeout(1000);
  await p.evaluate(() => window.__pozogaMap.jumpTo({ center: [19.30, 51.235], zoom: 13.2 }));
  await baseClick(p, "Warstwice");
  await p.waitForTimeout(2500); await settle(20000); await p.waitForTimeout(2000);
  const nC = await M(() => window.__pozogaMap.queryRenderedFeatures({ layers: ["contour-lines"] }).length);
  ok(nC > 20, `warstwice: ${nC} odcinków w widoku`);
  await p.screenshot({ path: out + "/5_belchatow_warstwice.png" });
  // szczegółowa + działki
  await baseClick(p, "Warstwice");
  await baseClick(p, "Szczegółowa"); await p.waitForTimeout(1500);
  await p.evaluate(() => window.__pozogaMap.jumpTo({ center: [21.0122, 52.2297], zoom: 17, pitch: 55, bearing: -20 }));
  await settle(20000); await p.waitForTimeout(2500);
  const nB = await M(() => window.__pozogaMap.queryRenderedFeatures({ layers: ["building-3d"] }).length);
  ok(nB > 10, `budynki 3D (Warszawa): ${nB}`);
  await p.screenshot({ path: out + "/6_warszawa_budynki.png" });
  ok(errs.length === 0, "bez błędów JS " + errs.slice(0, 3).join(" / "));
  console.log("hosty:", Object.entries(net).filter(([h]) => !h.startsWith("localhost")).map(([h, s]) => `${h}:${s.length}${s.some((x) => x >= 400) ? "(" + [...new Set(s.filter((x) => x >= 400))].join(",") + ")" : ""}`).join(" "));
  await b.close();
  process.exit(res.every(Boolean) ? 0 : 1);
})();
