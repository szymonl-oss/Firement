/** Gotowe plany reagowania: identyfikatory w adresie (?plan=…), pobieranie i kadr mapy. */
import { get } from "../api";
import type { TacticalSource } from "../live/store";

export type PlanRef = { kind: "delta"; area_id: string; hazard: string } | { kind: "incident"; iid: number };
export type BasisRec = { zrodlo: string; rekord?: string; czas?: string; wartosc?: string; metoda?: string; typ?: string };

/** delta__kppsp_1331823__flood → obszar kppsp:1331823 (pierwsze „_” to dwukropek identyfikatora), incident__63 → zdarzenie 63. */
export function parsePlanId(id: string | null | undefined): PlanRef | null {
  if (!id) return null;
  const p = id.split("__");
  if (p[0] === "incident" && /^\d+$/.test(p[1] || "")) return { kind: "incident", iid: +p[1] };
  if (p[0] === "delta" && p.length === 3) return { kind: "delta", area_id: p[1].replace("_", ":"), hazard: p[2] };
  return null;
}
export const deltaPlanId = (area_id: string, hazard: string) => `delta__${area_id.replace(":", "_")}__${hazard}`;
export const incidentPlanId = (iid: number | string) => `incident__${iid}`;

export async function loadPlan(ref: PlanRef, scenario: string, tactical?: TacticalSource): Promise<any> {
  if (ref.kind === "incident") {
    if (!tactical?.plan) throw new Error("Plan działań zdarzenia jest dostępny przy dzienniku akcji (serwer) albo w ćwiczeniu na żywo.");
    return tactical.plan(ref.iid);
  }
  const q = scenario ? `?scenario=${encodeURIComponent(scenario)}` : "";
  return get(`/api/plans/delta/${ref.area_id}/${ref.hazard}${q}`).catch((e) => {
    throw new Error(/demonstracyjnej|404/.test(String(e?.message || e))
      ? "Pełny plan tego obszaru nie jest w wersji demonstracyjnej (demo zawiera plany dla zagrożeń ≥ wysokie). Na serwerze plan składa się na żądanie."
      : String(e?.message || e));
  });
}

export async function listPlans(scope: string, scenario: string): Promise<{ issued: string; items: any[] }> {
  const p = [scope && scope !== "pl" ? `scope=${scope}` : "", scenario ? `scenario=${encodeURIComponent(scenario)}` : ""].filter(Boolean).join("&");
  return get(`/api/plans${p ? "?" + p : ""}`);
}

/** Kamera dla prostokąta [lon0, lat0, lon1, lat1] (przybliżenie Web Mercator dla okna ~900 px). */
export function bboxFocus(b: number[] | null | undefined): { lat: number; lon: number; zoom: number } | null {
  if (!b || b.length !== 4) return null;
  const [x0, y0, x1, y1] = b;
  const dx = Math.max(1e-4, x1 - x0), dy = Math.max(1e-4, (y1 - y0) / Math.cos(((y0 + y1) / 2) * Math.PI / 180));
  const zoom = Math.max(5, Math.min(16, Math.log2(Math.min(360 * 2.4 / dx, 360 * 1.6 / dy))));
  return { lat: (y0 + y1) / 2, lon: (x0 + x1) / 2, zoom: Math.round(zoom * 10) / 10 };
}
