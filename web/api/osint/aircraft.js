// Statki powietrzne (ADS-B) wokół punktu — pośrednik dla demo na Vercel (etap Y3). Źródło: ADSB.lol (dane ODbL), bez klucza;
// usługa nie pozwala na zapytania z przeglądarki z innej domeny (CORS), więc idą przez tę funkcję. Ten sam kształt odpowiedzi
// co /api/osint/aircraft na serwerze (backend/pozoga/ingest/aircraft.py). Promień ≤ 40 NM, odpowiedź w CDN 30 s.
const KEEP = ["hex", "flight", "r", "t", "lat", "lon", "alt_baro", "gs", "track", "category", "squawk", "emergency", "seen_pos"];

export default async function handler(req, res) {
  const q = req.query || {};
  const lat = Number(q.lat), lon = Number(q.lon), r = Math.min(40, Math.max(1, Number(q.r) || 20));
  if (!(lat >= 48 && lat <= 56 && lon >= 13 && lon <= 26)) { res.status(400).json({ error: "punkt poza Polską i pograniczem" }); return; }
  const url = `https://api.adsb.lol/v2/point/${lat.toFixed(2)}/${lon.toFixed(2)}/${Math.round(r)}`;
  try {
    const up = await fetch(url, { headers: { "User-Agent": "pozoga-demo (PSP situational awareness)" }, signal: AbortSignal.timeout(10000) });
    if (!up.ok) { res.status(502).json({ error: `ADSB.lol ${up.status}` }); return; }
    const d = await up.json();
    const ac = (d.ac || []).filter((a) => a.lat != null && a.lon != null)
      .map((a) => Object.fromEntries(KEEP.filter((k) => a[k] !== undefined).map((k) => [k, a[k]])));
    res.setHeader("Cache-Control", "public, s-maxage=30, max-age=20");
    res.status(200).json({ zrodlo: "ADSB.lol (ODbL)", t: new Date(d.now || Date.now()).toISOString(), lat: +lat.toFixed(2), lon: +lon.toFixed(2), r, ac });
  } catch (e) {
    res.status(502).json({ error: "ADSB.lol nie odpowiada" });
  }
}
