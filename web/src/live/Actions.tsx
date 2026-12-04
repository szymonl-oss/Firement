import React, { useState } from "react";
import { cleanName } from "../ui";
import { useLive, hm, type Detail } from "./store";
import { PSP } from "./psp";
import DISP from "./data/dysponowanie.json";

/** Lista działań ratowniczych (pkt 16 IzZ): podpowiedź dla rodzaju zdarzenia + dowolne działanie ze słownika.
 *  Odhaczenie → wpis w osi czasu i pkt 16 Informacji ze zdarzenia. Podpowiedzi specjalistyczne: SGR, pkt 18, pompy. */
const NAMES = PSP.dzialania;
const PLACE = PSP.miejsce;
const GROUPS = (DISP as any).grupy as Record<string, string>;

export function ActionsSection({ d, act, busy, closed }: { d: Detail; act: (f: () => Promise<Detail>) => void; busy: boolean; closed: boolean }) {
  const { source, canWrite } = useLive();
  const [other, setOther] = useState("");
  const a = d.actions;
  if (!a) return null;
  const write = canWrite && !!source.action && !closed;
  const done = new Map(a.done.map((x) => [x.code, x]));
  if (!write && !a.done.length && !a.special) return null;
  const codes = [...a.suggested, ...a.done.map((x) => x.code).filter((c) => !a.suggested.includes(c))];
  const sp = a.special;
  return (
    <details className="acts" open={!closed}>
      <summary>Lista działań <span className="small muted">({a.done.length} z {codes.length}{a.done.length ? "" : " — podpowiedź dla rodzaju zdarzenia"})</span></summary>
      {sp && (
        <div className="acts-special small">
          <p>{sp.hint}</p>
          {(sp.groups.length > 0 || sp.p18.length > 0) && <p className="muted">
            {sp.groups.length > 0 && <>Grupy specjalistyczne: {sp.groups.map((g) => `${g} (${GROUPS[g] ?? g})`).join(", ")}. </>}
            {sp.p18.length > 0 && <>Miejsce działań (pkt 18): {sp.p18.map((c) => PLACE[c]).join(", ")}.</>}</p>}
          {sp.pumps && <p>Pompy w wolnych zastępach w pobliżu: <b>PNP {sp.pumps.PNP}</b>, agregaty <b>AGR {sp.pumps.AGR}</b>
            {sp.pumps.units.length > 0 && <span className="muted"> — {sp.pumps.units.map((u) => `${cleanName(u.name)}${u.minutes != null ? ` ${Math.round(u.minutes)} min` : ""}`).join(", ")}</span>}
            <span className="muted"> ({sp.pumps.note})</span></p>}
        </div>
      )}
      <ul className="acts-list">
        {codes.map((c) => {
          const x = done.get(c);
          return (
            <li key={c} className={x ? "on" : ""}>
              <label className="small chk">
                <input type="checkbox" checked={!!x} disabled={!write || busy} onChange={(e) => act(() => source.action!(d.id, c, e.target.checked))} />
                <span>{c}. {NAMES[c]}</span>
              </label>
              {x && <span className="small muted">{hm(x.at)}{x.author ? ` · ${cleanName(x.author)}` : ""}</span>}
            </li>);
        })}
      </ul>
      {write && (
        <div className="row-btns">
          <select className="small" aria-label="Inne działanie (pkt 16)" value={other} onChange={(e) => setOther(e.target.value)}>
            <option value="">inne działanie…</option>
            {Object.entries(NAMES).filter(([c]) => !codes.includes(c)).map(([c, n]) => <option key={c} value={c}>{c}. {n}</option>)}
          </select>
          <button className="btn small" disabled={!other || busy} onClick={() => { act(() => source.action!(d.id, other, true)); setOther(""); }}>Dodaj</button>
        </div>
      )}
      <p className="small muted">Podpowiedź kolejności pracy, nie norma. Odhaczone działania trafiają do pkt 16 Informacji ze zdarzenia.</p>
    </details>
  );
}
