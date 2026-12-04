/** Warstwa „Akcje”: otwarte zdarzenia dziennika akcji (kolor = status, większy znacznik = pilne, obwódka = zaznaczone). */
import { ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { STATUS_RGB, type Incident } from "./store";
import type { Tip, Pick } from "../map/types";

export function buildLive(incidents: Incident[], o: { on: boolean; selId?: string; tip: Tip; pick: Pick }) {
  if (!o.on || !incidents.length) return [];
  const vis = incidents.filter((i) => i.status !== "zakończone");
  return [
    new ScatterplotLayer({
      id: "live-incidents", data: vis, getPosition: (i: Incident) => [i.lon, i.lat], radiusUnits: "pixels",
      getRadius: (i: Incident) => (i.priority === 1 ? 10 : 8), stroked: true, lineWidthUnits: "pixels",
      getLineWidth: (i: Incident) => (String(i.id) === o.selId ? 3.5 : 2),
      getFillColor: (i: Incident) => [...STATUS_RGB[i.status] || [120, 128, 138], 235],
      getLineColor: (i: Incident) => (String(i.id) === o.selId ? [31, 79, 191, 255] : [255, 255, 255, 255]),
      updateTriggers: { getLineWidth: [o.selId], getLineColor: [o.selId] }, pickable: true,
      onClick: (x: any) => x.object && o.pick({ type: "op", id: String(x.object.id), lat: x.object.lat, lon: x.object.lon }),
      onHover: (x: any) => o.tip(x.object ? `<b>#${x.object.id} ${x.object.title}</b><br/>${x.object.status} · ${x.object.units_active ?? 0} zast.` +
        (x.object.mode === "exercise" ? "<br/>ĆWICZENIE" : "") : null, x),
    }),
    new TextLayer({
      id: "live-incidents-label", data: vis, getPosition: (i: Incident) => [i.lon, i.lat], getText: (i: Incident) => `#${i.id}`,
      getSize: 11, getColor: [26, 30, 35, 255], getPixelOffset: [0, -17], fontWeight: 600, outlineWidth: 3,
      outlineColor: [255, 255, 255, 230], fontSettings: { sdf: true }, characterSet: "auto",
    }),
  ];
}
