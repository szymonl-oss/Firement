// Trasowanie w przeglądarce (src/map/route.ts) na syntetycznym grafie w formacie routing/browser.py:
// odczyt pliku, A* = najkrótszy czas, jednokierunkowa, zakaz masy / brodu dla profilu, alternatywa, nazwy ulic.
// Uruchomienie: npm run test:terrain (razem z testami terenu).
import { build } from "esbuild";
import { strict as assert } from "node:assert";

const out = await build({ entryPoints: [new URL("../src/map/route.ts", import.meta.url).pathname], bundle: true, write: false,
  format: "esm", platform: "neutral" });
const M = await import("data:text/javascript;base64," + Buffer.from(out.outputFiles[0].text).toString("base64"));
let n = 0;
const ok = (c, msg) => { assert.ok(c, msg); n++; };

// siatka 4×4 węzłów co 0,001° (~68 m × 111 m na 52°N); drogi poziome „Pozioma i”, pionowe „Pionowa j”
const N = 4, D = 0.001, nodes = [], edges = [];
const id = (i, j) => i * N + j;
for (let i = 0; i < N; i++) for (let j = 0; j < N; j++) nodes.push([19 + j * D, 52 + i * D]);
const hav = (a, b) => M.hav(a, b);
// opcje krawędzi: oneway (tylko u→v), mw (t), ford
const opt = { "0-1": { mw: 5 }, "5-6": { ford: true }, "8-9": { oneway: true } };
for (let i = 0; i < N; i++) for (let j = 0; j < N - 1; j++) edges.push({ u: id(i, j), v: id(i, j + 1), name: i, ...(opt[`${id(i, j)}-${id(i, j + 1)}`] || {}) });
for (let j = 0; j < N; j++) for (let i = 0; i < N - 1; i++) edges.push({ u: id(i, j), v: id(i + 1, j), name: N + j });
const names = [...Array(N).keys()].map((i) => `Pozioma ${i}`).concat([...Array(N).keys()].map((j) => `Pionowa ${j}`));
// sąsiedztwo jak Router: wpis u→v (dir 1) i v→u (dir 0) dla dwukierunkowych
const adj = nodes.map(() => []);
edges.forEach((e, k) => { adj[e.u].push([e.v, k, 1]); if (!e.oneway) adj[e.v].push([e.u, k, 0]); });
const indptr = [0]; const dst = [], ed = [], dir = [];
for (const a of adj) { for (const [v, k, d] of a) { dst.push(v); ed.push(k); dir.push(d); } indptr.push(dst.length); }
const gstart = [0], glon = [], glat = [];
for (const e of edges) { glon.push(nodes[e.u][0], nodes[e.v][0]); glat.push(nodes[e.u][1], nodes[e.v][1]); gstart.push(glon.length); }
const classes = ["residential"], speed = [30];
const profiles = [{ id: "lekki", label: "lekki", mass_t: 3.5, height_m: 2.8, speed_mult: 1, unpaved_mult: 1.15, ford_ok: false },
  { id: "sredni", label: "średni", mass_t: 14, height_m: 3.2, speed_mult: 1, unpaved_mult: 1.25, ford_ok: true }];
const flags = { bridge: 1, tunnel: 2, ford: 4, access: 8, unpaved: 16 };
const arrays = [["node_lon", Float32Array, nodes.map((p) => p[0])], ["node_lat", Float32Array, nodes.map((p) => p[1])],
  ["indptr", Uint32Array, indptr], ["adj_dst", Uint32Array, dst], ["adj_edge", Uint32Array, ed],
  ["e_len", Float32Array, edges.map((e) => hav(nodes[e.u], nodes[e.v]))], ["e_name", Int32Array, edges.map((e) => e.name)],
  ["g_start", Uint32Array, gstart], ["g_lon", Float32Array, glon], ["g_lat", Float32Array, glat],
  ["adj_dir", Uint8Array, dir], ["e_cls", Uint8Array, edges.map(() => 0)], ["e_flags", Uint8Array, edges.map((e) => (e.ford ? 4 : 0))],
  ["e_mw", Uint8Array, edges.map((e) => (e.mw || 0) * 2)], ["e_mh", Uint8Array, edges.map(() => 0)]];
const head = { version: 1, name: "test", bbox: [19, 52, 19 + 3 * D, 52 + 3 * D], n: nodes.length, m: edges.length, k: dst.length, g: glon.length,
  names, classes, class_pl: { residential: "ulica" }, speed, profiles, flags, note: "test",
  arrays: arrays.map(([k, T, a]) => [k, { Float32Array: "float32", Uint32Array: "uint32", Int32Array: "int32", Uint8Array: "uint8" }[T.name], a.length]) };
let hb = Buffer.from(JSON.stringify(head)); hb = Buffer.concat([hb, Buffer.alloc((4 - (hb.length % 4)) % 4, 32)]);
const parts = [Buffer.from(new Uint32Array([0x47525a50, hb.length]).buffer), hb];
for (const [, T, a] of arrays) { const b = Buffer.from(new T(a).buffer); parts.push(b, Buffer.alloc((4 - (b.length % 4)) % 4)); }
const buf = Buffer.concat(parts);
const g = M.parseGraph(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
ok(g.head.n === 16 && g.adj_dst.length === dst.length && Math.abs(g.node_lat[15] - (52 + 3 * D)) < 1e-5, "odczyt pliku");

const R = new M.BrowserRouter(g);
// prosto po Poziomej 1 (węzły 4 → 7): 3 odcinki, czas = długość / (30 km/h)
const r = R.route(nodes[4], nodes[7], "sredni");
ok(r && Math.abs(r.length_m - 3 * hav(nodes[4], nodes[5])) < 0.5, "długość prostej " + r?.length_m);
ok(Math.abs(r.time_s - r.length_m / (30 / 3.6)) < 0.01, "czas = długość / prędkość");
ok(r.streets.length === 1 && r.streets[0].name === "Pozioma 1" && r.coords.length === 4, "nazwa ulicy i geometria");
// bród na odcinku 5–6: „lekki” (ford_ok=false) objeżdża, „średni” jedzie prosto
const rl = R.route(nodes[4], nodes[7], "lekki");
ok(rl.length_m > r.length_m + 100 && !rl.edges.includes(edges.findIndex((e) => e.u === 5 && e.v === 6)), "zakaz brodu dla lekkiego");
ok(r.warnings.includes("bród na trasie"), "ostrzeżenie o brodzie");
// limit 5 t na odcinku 0–1: średni (14 t) nie wjedzie, lekki (3,5 t) tak
const k01 = edges.findIndex((e) => e.u === 0 && e.v === 1);
ok(!R.route(nodes[0], nodes[1], "sredni").edges.includes(k01) && R.route(nodes[0], nodes[1], "lekki").edges.includes(k01), "limit masy");
// jednokierunkowa 8→9: z 9 do 8 objazd
const k89 = edges.findIndex((e) => e.u === 8 && e.v === 9);
ok(R.route(nodes[8], nodes[9], "sredni").edges.includes(k89) && !R.route(nodes[9], nodes[8], "sredni").edges.includes(k89), "jednokierunkowa");
// A* = Dijkstra (heurystyka dopuszczalna): czas przez siatkę po przekątnej = 3 poziome + 3 pionowe
const rd = R.route(nodes[0], nodes[15], "lekki");
ok(Math.abs(rd.length_m - (3 * hav(nodes[0], nodes[1]) + 3 * hav(nodes[0], nodes[4]))) < 0.5, "najkrótsza po siatce " + rd.length_m);
// alternatywa po przekątnej: inna trasa o tej samej długości (siatka) — wspólne < 80%
const alts = R.alternatives(nodes[0], nodes[15], "lekki", rd, 1);
ok(alts.length === 1 && alts[0].time_s <= rd.time_s * 1.6, "alternatywa");
// dociąganie: punkt 30 m od węzła 5
const near = R.route([nodes[5][0] + 0.0002, nodes[5][1] + 0.0001], nodes[7], "sredni");
ok(near.snap_m[0] > 5 && near.snap_m[0] < 25, "dociąganie do węzła " + near.snap_m[0]);

console.log(`route: ${n} OK`);
