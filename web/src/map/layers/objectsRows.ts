/** Wiersze obiektów PSP z plików /api/objects/pl/woj/{w}?cat= i obrysy z /shapes — dekodowanie bez zależności od mapy
 *  (warstwa objectsPsp.ts, karta wyjazdowa, testy jednostkowe). */
export const SRC_NAMES: [number, string][] = [[1, "OSM"], [2, "BDOT10k"], [4, "NID"], [8, "RSPO/SIO"], [16, "GIOŚ"]];
/** Obrys obiektu: z = przybliżenie, od którego obrys ma ≥ 6 px średnicy; src: b = budynek BDOT10k, o = teren OSM,
 *  a = teren przybliżony (zakład Seveso w terenie przemysłowym OSM). */
export type ObjShape = { z: number; src: "b" | "o" | "a"; areaM2: number; polys: [number, number][][] };
export type ObjRow = {
  key: string; cat: string; kind: string; kindLabel: string; lat: number; lon: number; name: string | null; crit: number | null;
  srcBits: number; sources: string[]; confirmed: boolean; ids: string | null; date: string | null; katWys: string | null;
  floors: number | null; areaM2: number | null; pupils: number | null; wood: boolean; dating: string | null; isok: number;
  tPsp: number | null; hydrantM: number | null; hydrants200: number | null; waterM: number | null; func: string | null; pow: string | null;
  shape?: ObjShape;
};

function decodeRing(a: number[]): [number, number][] {
  const out: [number, number][] = [];
  let x = 0, y = 0;
  for (let i = 0; i + 1 < a.length; i += 2) { x += a[i]; y += a[i + 1]; out.push([x / 1e5, y / 1e5]); }
  if (out.length) out.push(out[0]);
  return out;
}

export function attachShapes(rows: ObjRow[], d: any) {
  for (const [i, z, src, area, rings] of d?.rows || []) {
    const r = rows[i];
    if (r) r.shape = { z, src, areaM2: area, polys: rings.map(decodeRing) };
  }
}

const bitsCount = (b: number) => SRC_NAMES.filter(([m]) => b & m).length;

export function toRows(d: any, meta: any, woj: string, cat: string): ObjRow[] {
  const names: Record<string, string> = {};
  for (const c of meta?.kategorie || []) for (const r of c.rodzaje) names[r.kind] = r.nazwa || r.kind;
  return (d?.rows || []).map((r: any[], i: number) => {
    const kind = meta?.rodzaje?.[r[0]] ?? "?";
    return {
      key: `${woj}:${cat}:${i}`, cat, kind, kindLabel: names[kind] || kind, lat: r[1], lon: r[2], name: r[3], crit: r[4],
      srcBits: r[5], sources: SRC_NAMES.filter(([m]) => r[5] & m).map(([, n]) => n), confirmed: bitsCount(r[5]) >= 2,
      ids: r[6], date: r[7], katWys: r[8], floors: r[9], areaM2: r[10], pupils: r[11], wood: !!r[12], dating: r[13], isok: r[14] || 0,
      tPsp: r[15], hydrantM: r[16], hydrants200: r[17], waterM: r[18], func: r[19], pow: r[20],
    } as ObjRow;
  });
}

