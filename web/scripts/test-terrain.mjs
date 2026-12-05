// Testy czystych funkcji terenu (src/map/terrain.ts): terrarium, PUWG 1992, odległość, powierzchnia, próbkowanie.
// Uruchomienie: npm run test:terrain   (esbuild kompiluje moduł w pamięci; punkty kontrolne PUWG 1992 z pyproj EPSG:4326→2180)
import { build } from "esbuild";
import { strict as assert } from "node:assert";

const out = await build({ entryPoints: [new URL("../src/map/terrain.ts", import.meta.url).pathname], bundle: true, write: false,
  format: "esm", platform: "neutral" });
const T = await import("data:text/javascript;base64," + Buffer.from(out.outputFiles[0].text).toString("base64"));
let n = 0;
const ok = (c, msg) => { assert.ok(c, msg); n++; };

// terrarium: 0 m = (128, 0, 0); 1602 m (Śnieżka) = 128+6 / 66 / 0
ok(T.terrarium(128, 0, 0) === 0, "terrarium 0");
ok(Math.abs(T.terrarium(134, 66, 0) - 1602) < 1e-9, "terrarium 1602");
ok(Math.abs(T.terrarium(127, 255, 128) - -0.5) < 1e-9, "terrarium −0,5");

// PUWG 1992 — wzorce z pyproj (EPSG:4326 → EPSG:2180), tolerancja 2 cm
const ref = [[19, 52, 459309.209, 500000.0], [18.55, 54.41, 727423.799, 470802.178], [14.2, 53.9, 681281.286, 184816.095],
  [23.9, 49.1, 148508.343, 857510.834], [21.0122, 52.2297, 486757.209, 637382.204]];
for (const [lon, lat, x, y] of ref) {
  const [px, py] = T.toPuwg92(lon, lat);
  ok(Math.abs(px - x) < 0.02 && Math.abs(py - y) < 0.02, `PUWG92 ${lon},${lat}: ${px.toFixed(3)} ${py.toFixed(3)} ≠ ${x} ${y}`);
}

// odległość: 1° szerokości ≈ 111,195 km; powierzchnia kwadratu 0,01° × 0,01° na równiku ≈ 1,2364 km²
ok(Math.abs(T.haversine([19, 52], [19, 53]) - 111195) < 5, "haversine 1°");
const sq = [[0, 0], [0.01, 0], [0.01, 0.01], [0, 0.01], [0, 0]];
ok(Math.abs(T.ringArea(sq) / 1e6 - 1.2364) < 0.001, "powierzchnia kwadratu " + T.ringArea(sq));
ok(Math.abs(T.lineLength([[19, 52], [19, 52.5], [19, 53]]) - 111195) < 5, "długość łamanej");

// próbkowanie: równe odstępy, końce dokładnie w wierzchołkach
const s = T.samplesAlong([[19, 52], [19, 53]], 11);
ok(s.length === 11 && s[0].d === 0 && Math.abs(s[10].d - 111195) < 5 && Math.abs(s[5].p[1] - 52.5) < 1e-9, "samplesAlong");

// nachylenie Horna: płaszczyzna wznosząca się 1 m na 1 m piksela w kierunku x → 45°
const plane = [0, 1, 2, 0, 1, 2, 0, 1, 2];
ok(Math.abs(T.slopeDeg(plane, 1) - 45) < 1e-9, "nachylenie 45°");
ok(T.slopeDeg([5, 5, 5, 5, 5, 5, 5, 5, 5], 1) === 0, "płasko 0°");

// kafel: Gdańsk z16 / piksel w [0, 512)
const tp = T.tilePixel(18.55, 54.41, 16);
ok(tp.tx === 36144 && tp.ty === 20914 && tp.px >= 0 && tp.px < 512, "tilePixel " + JSON.stringify(tp));
ok(T.pixelMeters(0, 16) > 1.19 && T.pixelMeters(0, 16) < 1.2 && Math.abs(T.pixelMeters(60, 16) / T.pixelMeters(0, 16) - 0.5) < 1e-9, "pixelMeters");
ok(T.dms(52.5, "N", "S") === "52°30′00.0″N", "DMS " + T.dms(52.5, "N", "S"));

console.log(`terrain: ${n} OK`);
