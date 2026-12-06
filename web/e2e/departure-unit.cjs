// Test jednostkowy karty wyjazdowej (src/wyjazd/core.ts + dekodowanie obiektów objectsRows.ts) na danych demo:
// obiekt w obrysie, najbliższy obiekt do 50 m, sąsiedztwo 300 m (Seveso w Płocku) z kierunkiem, kafel wód (MVT),
// tekst do radia, brak danych → „brak w źródłach”.
// Uruchom: node e2e/departure-unit.cjs
const path = require("path");
const fs = require("fs");
const esbuild = require("esbuild");

const root = path.join(__dirname, "..");
const load = (f) => {
  const out = esbuild.buildSync({ entryPoints: [path.join(root, f)], bundle: true, format: "cjs", platform: "node", write: false });
  const m = { exports: {} };
  new Function("module", "exports", "require", out.outputFiles[0].text)(m, m.exports, require);
  return m.exports;
};
const C = load("src/wyjazd/core.ts");
const O = load("src/map/layers/objectsRows.ts");
const D = path.join(root, "public/data");
const J = (p) => JSON.parse(fs.readFileSync(path.join(D, p), "utf8"));

let fails = 0, n = 0;
const ok = (c, msg) => { n++; if (!c) fails++; console.log(`${c ? "OK " : "BŁĄD"} ${msg}`); };

// --- geometria
ok(Math.abs(C.distM(52.0, 19.0, 52.0, 19.001) - 68.5) < 1, `odległość 0,001° długości na 52° N ≈ 68,5 m (${C.distM(52.0, 19.0, 52.0, 19.001).toFixed(1)})`);
ok(C.dir8(C.bearing(52, 19, 52.001, 19.001)) === "NE", "kierunek na północny wschód = NE");
ok(C.dir8(359) === "N" && C.dir8(180) === "S" && C.dir8(270) === "W", "kierunki N / S / W");
ok(C.downwind(270) === 90, "wiatr z zachodu → dym na wschód");
const sq = [[19, 52], [19.01, 52], [19.01, 52.01], [19, 52.01], [19, 52]];
ok(C.inRing(19.005, 52.005, sq) && !C.inRing(19.02, 52.005, sq), "punkt w pierścieniu / poza");

// --- dane demo: obiekty PSP
const metaOk = fs.existsSync(path.join(D, "objects/pl/meta.json"));
if (!metaOk) { console.log("Brak public/data/objects/pl — pomijam testy na danych (uruchom fetch-demo-data)."); process.exit(fails ? 1 : 0); }
const meta = J("objects/pl/meta.json");
const rowsOf = (w, c, shapes = true) => {
  const rows = O.toRows(J(`objects/pl/woj/${w}__cat-${c}.json`), meta, w, c);
  if (shapes) for (const t of ["big", "small"]) {
    const f = `objects/pl/shapes/${w}__cat-${c}_tier-${t}.json`;
    if (fs.existsSync(path.join(D, f))) O.attachShapes(rows, J(f));
  }
  return rows;
};
const CATS = ["ludzie", "materialy", "pozar", "dziedzictwo", "krytyczna", "dostep"];
const all12 = CATS.flatMap((c) => rowsOf("12", c));

// szkoła z obrysem BDOT10k i liczbą uczniów (SIO) — punkt w środku obrysu
const school = all12.find((r) => r.kind === "szkola" && r.pupils && r.shape && r.shape.src === "b" && r.lat > 50.1 && r.lat < 50.2 && r.lon > 19.9 && r.lon < 20);
ok(!!school, `szkoła z obrysem i uczniami w okolicy Krakowa: ${school ? school.name : "brak"}`);
if (school) {
  const ring = school.shape.polys[0];
  const cx = ring.slice(0, -1).reduce((s, p) => s + p[0], 0) / (ring.length - 1), cy = ring.slice(0, -1).reduce((s, p) => s + p[1], 0) / (ring.length - 1);
  // punkt wewnątrz obrysu (siatka po prostokącie; środek wierzchołków i punkt rejestru bywają poza obrysem)
  const xs = ring.map((q) => q[0]), ys = ring.map((q) => q[1]);
  let ip = null;
  for (let i = 1; i < 20 && !ip; i++) for (let j = 1; j < 20 && !ip; j++) {
    const x = Math.min(...xs) + (Math.max(...xs) - Math.min(...xs)) * i / 20, y = Math.min(...ys) + (Math.max(...ys) - Math.min(...ys)) * j / 20;
    if (C.inRing(x, y, ring)) ip = [y, x];
  }
  const here = C.pickHere(all12, ip[0], ip[1]);
  ok(here.length && here[0].inside && here[0].r.key === school.key, `obiekt w obrysie: ${here[0] && here[0].r.name} (${here[0] && here[0].r.pupils} uczniów)`);
  const near = C.pickNear(all12, ip[0], ip[1], here);
  // punkt 8 m od krawędzi obrysu, poza budynkiem — nadal „w miejscu” (≤ HERE_EDGE_M)
  const ring0 = school.shape.polys[0], v0 = ring0[0];
  const dir = [v0[0] - cx, v0[1] - cy], dn = Math.hypot(dir[0] * 111320 * Math.cos(cy * Math.PI / 180), dir[1] * 110540);
  const op = [v0[1] + dir[1] * 8 / dn, v0[0] + dir[0] * 8 / dn];
  if (!C.inShape(school, op[1], op[0])) {
    const he = C.pickHere(all12, op[0], op[1]);
    ok(he.some((h) => h.r.key === school.key && !h.inside && h.m <= C.HERE_EDGE_M), `punkt ${Math.round((he.find((h) => h.r.key === school.key) || {}).m ?? -1)} m za krawędzią obrysu → nadal obiekt w miejscu`);
  }
  ok(!near.some((h) => h.r.key === school.key), "obiekt w miejscu nie powtarza się w sąsiedztwie");
  ok(near.every((h) => h.m <= C.NEAR_M), `sąsiedztwo ≤ ${C.NEAR_M} m (${near.length} obiektów)`);
  // punkt 30 m obok obiektu bez obrysu: najbliższy w 50 m
  const pt = all12.find((r) => !r.shape && r.kind === "szkola");
  if (pt) {
    const h2 = C.pickHere(all12, pt.lat + 0.00027, pt.lon);
    ok(h2.some((h) => h.r.key === pt.key && !h.inside && h.m > 20 && h.m <= C.HERE_M), `bez obrysu: obiekt ${Math.round((h2.find((h) => h.r.key === pt.key) || {}).m || -1)} m od punktu (≤ ${C.HERE_M} m)`);
  }
}

// --- Płock: zakład Seveso w sąsiedztwie, z kierunkiem
const all14 = CATS.flatMap((c) => rowsOf("14", c));
const orlen = all14.find((r) => r.kind === "seveso_zdr" && /ORLEN S\. A\. Zakład Produkcyjny w Płocku/.test(r.name || ""));
ok(!!orlen, `zakład ZDR Orlen w Płocku: ${orlen ? `${orlen.lat}, ${orlen.lon}` : "brak"}`);
if (orlen) {
  const lat = orlen.lat + 0.0018, lon = orlen.lon;          // ok. 200 m na północ od punktu zakładu
  const here = C.pickHere(all14, lat, lon);
  const near = C.pickNear(all14, lat, lon, here);
  const hit = [...here, ...near].find((h) => h.r.kind === "seveso_zdr");
  ok(!!hit, `Seveso ZDR w karcie (${hit ? (hit.inside ? "w obrysie terenu" : `${Math.round(hit.m)} m ${C.dir8(hit.brg)}`) : "brak"})`);
  const first = near[0];
  ok(!first || (first.r.crit ?? 0) >= (near[near.length - 1].r.crit ?? 0), "sąsiedztwo: najpierw najwyższa krytyczność");
  const nz = near.find((h) => h.r.kind === "seveso_zdr" && !h.inside && !h.r.shape);
  if (nz) ok(C.dir8(nz.brg) === "S" || C.dir8(nz.brg) === "SE" || C.dir8(nz.brg) === "SW", `kierunek do zakładu na południe: ${C.dir8(nz.brg)}`);
}

// --- woda: zbiornik ppoż. w 2 km i kafel wód z11
const wp = all12.find((r) => r.kind === "zbiornik_ppoz");
if (wp) { const w = C.pickWaterPoint(all12, wp.lat + 0.005, wp.lon); ok(w && w.m < 700 && w.m > 400, `zbiornik ppoż. ok. 560 m: ${w ? Math.round(w.m) : "brak"} m`); }
const [tx, ty] = C.tileOf(52.2395, 21.035, 11);             // Warszawa, Wisła przy Moście Świętokrzyskim
const tiles = [];
for (const dx of [-1, 0, 1]) for (const dy of [-1, 0, 1]) {
  const f = path.join(D, `hydro/11/${tx + dx}/${ty + dy}.pbf`);
  if (fs.existsSync(f)) tiles.push({ z: 11, x: tx + dx, y: ty + dy, layers: C.decodeMvt(new Uint8Array(fs.readFileSync(f))) });
}
ok(tiles.length > 0 && tiles[0].layers.some((l) => l.name === "cieki"), `kafel wód z11 zdekodowany: ${tiles.length} kafli, warstwy ${tiles[0] ? tiles[0].layers.map((l) => `${l.name}(${l.features.length})`).join(" ") : "—"}`);
const s = C.nearestSurface(tiles, 52.2395, 21.0300);
ok(s.big && /Wisła/.test(s.big.name || "") && s.big.m < 700, `najbliższa duża woda: ${s.big ? `${s.big.name}, ${Math.round(s.big.m)} m ${C.dir8(s.big.brg)}` : "brak"}`);
// punkt przesunięty o zmierzoną odległość w zmierzonym kierunku + 15 m — powinien leżeć na rzece
const go = s.big ? s.big.m + 15 : 0, b = (s.big ? s.big.brg : 0) * Math.PI / 180;
const s2 = C.nearestSurface(tiles, 52.2395 + go * Math.cos(b) / 110540, 21.0300 + go * Math.sin(b) / (111320 * Math.cos(52.2395 * Math.PI / 180)));
ok(s2.big && s2.big.m < 25, `punkt na Wiśle: ${s2.big ? `${s2.big.name} ${Math.round(s2.big.m)} m${s2.big.inside ? " (w wodzie)" : ""}` : "brak"}`);

// --- tekst do radia
const t = C.radioText({ title: "Karta wyjazdowa", address: null, lat: 52.1, lon: 19.1, here: [], near: [], hydrantM: null, waterPoint: null,
  surface: null, wind: { kmh: 22, from: 270 }, hazards: [{ hazard: "wind", level: 3, name: "wichura" }], reach: "Dojazd JRG PSP ok. 9 min (model)" });
const lines = t.split("\n");
ok(lines.length >= 4 && lines.length <= 8, `tekst do radia: ${lines.length} linii`);
ok(/brak obiektu/.test(t) && /Woda: brak w źródłach/.test(t), "brak danych → jawnie „brak w źródłach”");
ok(/Wiatr 22 km\/h z W — dym\/gaz na E/.test(t) && /wichura st\. 3/.test(t), "wiatr z kierunkiem dymu i zagrożenie");

console.log(`\ndeparture-unit: ${n - fails}/${n} OK`);
process.exit(fails ? 1 : 0);
