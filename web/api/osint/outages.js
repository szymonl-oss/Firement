// Wyłączenia prądu PGE i Tauron (etap Y5) — pośrednik dla demo na Vercel. Usługi map wyłączeń operatorów są publiczne,
// ale nieoficjalne (mogą się zmienić) i nie pozwalają na zapytania z innej domeny (CORS). Ten sam kształt odpowiedzi co
// /api/osint/outages na serwerze (backend/pozoga/ingest/outages.py — tam opis pól i testy parserów). Numerów punktów
// poboru (PpeNumbers) ani identyfikatorów adresów nie przekazujemy. Odpowiedź w CDN 15 min.
const HORIZON_H = 48, DESC_MAX = 200;
const SOURCE = "mapy wyłączeń OSD (PGE Dystrybucja, Tauron Dystrybucja) — źródło nieoficjalne, może przestać działać";
const NO_SOURCE = { Enea: "brak otwartego źródła", Energa: "brak otwartego źródła", Stoen: "brak otwartego źródła" };
const UA = { "User-Agent": "pozoga-demo (PSP situational awareness)" };

const r5 = (x) => Math.round(Number(x) * 1e5) / 1e5;
const clip = (s) => { s = String(s || "").split(/\s+/).filter(Boolean).join(" ").replace(/ ([,.])/g, "$1").replace(/^[ ,;]+|[ ,;]+$/g, ""); return s.length <= DESC_MAX ? s : s.slice(0, DESC_MAX - 1).replace(/[ ,;:]+$/, "") + "…"; };
const isoMin = (d) => d.toISOString().slice(0, 16) + "+00:00";
/** Czas polski 'YYYY-MM-DD HH:MM:SS' → ISO UTC (offset strefy Europe/Warsaw w tej chwili). */
function plUtc(s) {
  if (!s) return null;
  const [d, t] = s.slice(0, 19).split(" "), guess = new Date(`${d}T${t}Z`);
  if (isNaN(guess)) return null;
  const off = (new Date(guess.toLocaleString("en-US", { timeZone: "Europe/Warsaw" })) - new Date(guess.toLocaleString("en-US", { timeZone: "UTC" })));
  return isoMin(new Date(guess.getTime() - off));
}
const zUtc = (s) => { const d = s ? new Date(s) : null; return d && !isNaN(d) ? isoMin(d) : null; };
function centroid(poly) {
  const p = poly.length > 2 && poly[0][0] === poly.at(-1)[0] && poly[0][1] === poly.at(-1)[1] ? poly.slice(0, -1) : poly;
  return [r5(p.reduce((a, q) => a + q[1], 0) / p.length), r5(p.reduce((a, q) => a + q[0], 0) / p.length)];
}
const plLocal = (d) => {
  const f = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Warsaw", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return f.format(d).replace("T", " ");
};

function parsePge(items) {
  const out = [];
  for (const x of items || []) {
    if (x.revoked) continue;
    const k = { 1: "awaria", 2: "planowane" }[x.type];
    if (!k) continue;
    const poly = (x.coordinates || []).filter((c) => c.longitude != null && c.latitude != null).map((c) => [r5(c.longitude), r5(c.latitude)]);
    if (!poly.length) continue;
    const by = new Map(); let gm = "";
    for (const a of x.addresses || []) {
      const t = a.teryt || {};
      if (!gm && t.communeName) gm = `gm. ${t.communeName}`;
      if (t.cityName) { const st = by.get(t.cityName) || []; if (t.streetName && !st.includes(t.streetName)) st.push(t.streetName); by.set(t.cityName, st); }
    }
    const addr = [...by].map(([c, s]) => (s.length ? `${c}: ${s.join(", ")}` : c)).join("; ");
    const d0 = (x.description || "").trim();
    const [lat, lon] = centroid(poly);
    out.push({ src: "PGE", id: `pge-${x.id}`, k, s: plUtc(x.startAt), e: plUtc(x.stopAt),
      d: clip(!d0 || addr.includes(d0) ? addr : addr ? `${d0} — ${addr}` : d0), lat, lon, poly: poly.length >= 3 ? poly : null,
      gm: gm ? (x.regionName ? `${gm} (rejon ${x.regionName})` : gm) : (x.regionName || "") });
  }
  return out;
}

function parseTauron(items) {
  const out = [];
  for (const x of items || []) {
    if (x.IsActive === false) continue;
    const k = { 1: "planowane", 2: "awaria" }[x.TypeId];
    if (!k) continue;
    const co = (x.Coordinates || []).filter((c) => c.lat != null && c.lng != null).map((c) => [r5(c.lng), r5(c.lat)]);
    let lat, lon;
    if (x.Center && x.Center.lat != null) { lat = r5(x.Center.lat); lon = r5(x.Center.lng); }
    else if (co.length) [lat, lon] = centroid(co);
    else continue;
    out.push({ src: "Tauron", id: `tauron-${x.OutageId}`, k, s: zUtc(x.OutageStartDate), e: zUtc(x.OutageEndDate),
      d: clip(x.Message), lat, lon, poly: co.length >= 3 ? co : null, gm: "" });
  }
  return out;
}

async function getJson(url) {
  const r = await fetch(url, { headers: UA, signal: AbortSignal.timeout(9000) });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export default async function handler(req, res) {
  const now = new Date(), end = new Date(now.getTime() + HORIZON_H * 3.6e6);
  const pge = `https://power-outage.gkpge.pl/api/power-outage?startAtTo=${encodeURIComponent(plLocal(end))}&stopAtFrom=${encodeURIComponent(plLocal(now))}`;
  const z = (d) => d.toISOString().slice(0, 19) + ".000Z";
  const tauron = `https://www.tauron-dystrybucja.pl/waapi/outages?fromDate=${z(now)}&toDate=${z(end)}`;
  const [p, t] = await Promise.allSettled([getJson(pge).then(parsePge), getJson(tauron).then(parseTauron)]);
  const op = {}, rows = [];
  for (const [name, r] of [["PGE", p], ["Tauron", t]]) {
    if (r.status === "fulfilled") { rows.push(...r.value); op[name] = `ok (${r.value.length})`; }
    else op[name] = `błąd: ${String(r.reason?.message || r.reason).slice(0, 120)}`;
  }
  Object.assign(op, NO_SOURCE);
  const lo = isoMin(now).slice(0, 16), hi = isoMin(end).slice(0, 16);
  const o = rows.filter((r) => (!r.e || r.e >= lo) && (!r.s || r.s <= hi))
    .sort((a, b) => (a.k === "awaria" ? 0 : 1) - (b.k === "awaria" ? 0 : 1) || String(a.s || "").localeCompare(String(b.s || "")));
  if (!rows.length && p.status === "rejected" && t.status === "rejected") { res.status(502).json({ error: "operatorzy nie odpowiadają", op }); return; }
  res.setHeader("Cache-Control", "public, s-maxage=900, stale-while-revalidate=3600, max-age=300");
  res.status(200).json({ zrodlo: SOURCE, pobrano: now.toISOString().slice(0, 19) + "+00:00", okno_h: HORIZON_H, op, o });
}

export const _test = { parsePge, parseTauron, plUtc };
