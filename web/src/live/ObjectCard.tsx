import React from "react";
import type { Detail } from "./store";

/** Karta operacyjna obiektu przy zdarzeniu (≤ 75 m): to, czego KDR szuka w pierwszych minutach — zagrożenia, woda,
 *  dojazd, wyłączniki, telefony dyżurne. Kartę „do weryfikacji” pokazujemy z zastrzeżeniem; nie steruje dysponowaniem. */
export function ObjectSection({ d }: { d: Detail }) {
  const o = d.object;
  if (!o) return null;
  const rows: [string, React.ReactNode][] = [
    ["Zagrożenia", o.hazards],
    ["Substancje (UN)", o.substances?.length ? o.substances.join(", ") : null],
    ["Woda", o.hydrants],
    ["Dojazd", o.access],
    ["Przyłącza", o.connections],
    ["Wyłączniki", o.cutoffs],
    ["Telefony", o.phones?.length ? o.phones.map((p, i) => <span key={i}>{i ? " · " : ""}{p.function}: <a href={`tel:${p.phone.replace(/\s/g, "")}`}>{p.phone}</a></span>) : null],
    ["Uwagi", o.notes]];
  const facts = [o.object_code && `${o.object_code} ${o.object_label ?? ""}`.trim(), o.floors != null && `${o.floors} kond.`,
    o.height_m != null && `${o.height_m} m`, o.persons != null && `do ${o.persons} osób`, o.zl].filter(Boolean);
  return (
    <details className="acts inc-object" open>
      <summary>Karta obiektu: <b>{o.name}</b> <span className="small muted">({o.distance_m} m od zgłoszenia{o.status !== "zweryfikowana" ? " · do weryfikacji" : ""})</span></summary>
      {o.status !== "zweryfikowana" && <p className="small demo-note">Karta niezweryfikowana (kandydat z OSM / Seveso) — sprawdź na miejscu.</p>}
      {facts.length > 0 && <p className="small">{facts.join(" · ")}{o.address ? <span className="muted"> · {o.address}</span> : null}</p>}
      <dl className="obj-dl small">{rows.filter(([, v]) => v).map(([k, v]) => <React.Fragment key={k}><dt>{k}</dt><dd>{v}</dd></React.Fragment>)}</dl>
      <a className="small" href={`#/sluzba/pl?t=obiekty&obj=${o.id}`}>Pełna karta i czynności kontrolno-rozpoznawcze →</a>
    </details>
  );
}
