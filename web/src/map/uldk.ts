/** Działka ewidencyjna z ULDK (GUGiK): TERYT, województwo, powiat, gmina, obręb, numer, obrys — bez danych właściciela. */
export type Parcel = { teryt: string; woj: string; powiat: string; gmina: string; obreb: string; nr: string; geom: any | null };
export const ULDK = "https://uldk.gugik.gov.pl/?request=GetParcelByXY&result=teryt,voivodeship,county,commune,region,parcel,geom_wkt&srid=4326&xy=";


/** WKT POLYGON / MULTIPOLYGON (bez dziur poza pierwszym pierścieniem — wystarczy do obrysu) → GeoJSON. */
export function wktToGeo(wkt: string): any | null {
  const body = wkt.replace(/^SRID=\d+;/, "").trim();
  const rings = (s: string) => s.split(/\)\s*,\s*\(/).map((r) => r.replace(/[()]/g, "").split(",").map((p) => p.trim().split(/\s+/).map(Number) as [number, number]));
  if (body.startsWith("POLYGON")) return { type: "Polygon", coordinates: rings(body.slice(7).trim().replace(/^\(|\)$/g, "")) };
  if (body.startsWith("MULTIPOLYGON")) {
    const inner = body.slice(12).trim().replace(/^\(|\)$/g, "");
    return { type: "MultiPolygon", coordinates: inner.split(/\)\)\s*,\s*\(\(/).map((p) => rings(p.replace(/^\(+|\)+$/g, ""))) };
  }
  return null;
}

export async function parcelAt(lon: number, lat: number): Promise<Parcel | null> {
  const r = await fetch(ULDK + `${lon.toFixed(7)},${lat.toFixed(7)},4326`, { signal: AbortSignal.timeout(15000) });
  if (!r.ok) throw new Error(`ULDK ${r.status}`);
  const t = (await r.text()).trim().split("\n");
  if (t[0].trim() !== "0" || !t[1]) return null;           // −1: brak działki (np. poza Polską, woda)
  const [teryt, woj, powiat, gmina, obreb, nr, wkt] = t[1].split("|");
  return { teryt, woj, powiat, gmina, obreb, nr, geom: wkt ? wktToGeo(wkt) : null };
}

