import React, { useState } from "react";
import { useLive, type Hazmat, type HazmatIn, type SearchIn, type Tactical } from "./store";
import SPEC from "./data/hazmat.json";

/** Substancja niebezpieczna (UN, Kemler, klasa ADR) i strefy od KDR — oraz sektory poszukiwań. Panele w mapie taktycznej. */
const H = SPEC as unknown as { cyfry: Record<string, string>; pierwsza9: string; szczegolne: Record<string, string>; klasy: Record<string, string>;
  un: Record<string, { name: string; kemler: string | null; adr_class: string | null; source: string }>; limity: Record<string, [number, number]>;
  sektor_domyslny: number; uwaga: string };

/** Numer Kemlera → opis (lustro hazmat.kemler, ADR 5.3.2.3). */
export function kemler(code: string): { valid: boolean; water: boolean; text: string } {
  const raw = code.trim().toUpperCase().replace(/\s/g, "");
  if (!raw) return { valid: false, water: false, text: "" };
  const x = raw.startsWith("X"), d = x ? raw.slice(1) : raw;
  if (!/^\d{2,3}$/.test(d)) return { valid: false, water: false, text: "numer Kemlera: 2–3 cyfry, opcjonalnie poprzedzone X" };
  if (!H.cyfry[d[0]]) return { valid: false, water: false, text: "pierwsza cyfra numeru Kemlera: 2–9" };
  if (d.slice(0, -1).includes("0") || (d.endsWith("0") && d.length === 3)) return { valid: false, water: false, text: "zero tylko jako druga cyfra (brak zagrożenia dodatkowego)" };
  const groups: string[] = [];
  for (const c of d) { if (groups.length && groups[groups.length - 1][0] === c) groups[groups.length - 1] += c; else groups.push(c); }
  const parts = groups.map((g, i) => g[0] === "0" ? "brak zagrożenia dodatkowego"
    : ((i === 0 ? (g[0] === "9" ? H.pierwsza9 : H.cyfry[g[0]]) : "dodatkowo: " + H.cyfry[g[0]]) + (g.length > 1 ? " — nasilone" : "")));
  let text = parts.join("; ");
  if (H.szczegolne[d]) text = `${H.szczegolne[d]} (${text})`;
  if (x) text += ". X — reaguje niebezpiecznie z wodą: wody używać tylko za zgodą ekspertów";
  return { valid: true, water: x, text };
}

const num = (s: string) => { const v = parseFloat(s.replace(",", ".")); return isNaN(v) ? undefined : v; };

export function HazmatPanel({ id, t, write, busy, run }: { id: number; t: Tactical; write: boolean; busy: boolean;
  run: (f: () => Promise<Tactical>) => Promise<void> }) {
  const { source } = useLive();
  const hz = t.hazmat;
  const [f, setF] = useState<Record<string, string> | null>(null);
  const hzKinds = ["chemiczne", "cbrne", "co_gaz", "mz_drogowe", "pozar_budynku"];
  if (!hz && !(write && source.tactical?.hazmat && hzKinds.includes(t.kind))) return null;
  const open = (h: Hazmat | null | undefined) => setF({ un: h?.un ?? "", kemler: h?.kemler ?? "", adr_class: h?.adr_class ?? "", name: h?.name ?? "",
    zone_m: h?.zone_m != null ? String(h.zone_m) : "", evac_m: h?.evac_m != null ? String(h.evac_m) : "",
    sector_deg: String(h?.sector_deg ?? H.sektor_domyslny), note: h?.note ?? "" });
  const k = f?.kemler ? kemler(f.kemler) : null;
  const known = f?.un ? H.un[f.un] : undefined;
  const save = () => {
    const b: HazmatIn = { un: f!.un || undefined, kemler: f!.kemler || undefined, adr_class: f!.adr_class || undefined, name: f!.name || undefined,
      zone_m: num(f!.zone_m), evac_m: num(f!.evac_m), sector_deg: num(f!.sector_deg), note: f!.note || undefined };
    run(() => source.tactical!.hazmat!(id, b)).then(() => setF(null));
  };
  return (
    <div className="hz">
      <h4>Substancja niebezpieczna</h4>
      {hz && !f && (
        <>
          <p className="small"><b>{[hz.un && `UN ${hz.un}`, hz.name].filter(Boolean).join(" — ") || "nierozpoznana"}</b>
            {hz.kemler && <> · Kemler <b className="hz-kemler">{hz.kemler}</b></>}{hz.adr_class && <> · kl. ADR {hz.adr_class} ({hz.adr_label})</>}</p>
          {hz.kemler_info && <p className={`small ${hz.kemler_info.water ? "err" : ""}`}>{hz.kemler_info.text}</p>}
          {hz.zones.length > 0 && (
            <table className="small hz-zones"><thead><tr><th>strefa</th><th>pow.</th><th>ludność</th><th>budynki</th><th>obiekty</th></tr></thead>
              <tbody>{hz.zones.map((z) => (
                <tr key={z.kind} className={`hz-${z.kind}`}><td>{z.label}{z.toward != null ? ` (na ${z.toward}°)` : ""}</td><td>{z.analysis.ha} ha</td>
                  <td>{z.analysis.population}</td><td>{z.analysis.buildings}</td>
                  <td>{[...new Set(z.analysis.objects.map((o) => `${o.label}${hz.evac_ordered.includes(o.id) ? " ✓" : ""}`))].join(", ") || "—"}</td></tr>))}</tbody></table>
          )}
          <p className="small muted">{hz.note_rules}{hz.evac_ordered.length ? ` ✓ = wydano polecenie ewakuacji.` : ""}</p>
        </>
      )}
      {write && source.tactical?.hazmat && !f && (
        <div className="row-btns">
          <button className="btn small" onClick={() => open(hz)}>{hz ? "Zmień rozpoznanie / strefy" : "Rozpoznanie substancji i strefy"}</button>
          {hz && <button className="link small" disabled={busy} onClick={() => run(() => source.tactical!.hazmat!(id, {}))}>usuń</button>}
        </div>
      )}
      {f && (
        <div className="tac-form hz-form">
          <label className="small">Nr UN <input list="hz-un" inputMode="numeric" maxLength={4} value={f.un} placeholder="np. 1203"
            onChange={(e) => { const un = e.target.value; const x = H.un[un]; setF({ ...f, un, ...(x && !f.kemler ? { kemler: x.kemler ?? "" } : {}),
              ...(x && !f.adr_class ? { adr_class: x.adr_class ?? "" } : {}) }); }} /></label>
          <datalist id="hz-un">{Object.entries(H.un).map(([u, x]) => <option key={u} value={u}>{x.name}</option>)}</datalist>
          <label className="small">Kemler <input maxLength={4} value={f.kemler} placeholder="np. 33" onChange={(e) => setF({ ...f, kemler: e.target.value })} /></label>
          <label className="small">Klasa ADR <select value={f.adr_class} onChange={(e) => setF({ ...f, adr_class: e.target.value })}>
            <option value="">—</option>{Object.entries(H.klasy).map(([c, l]) => <option key={c} value={c}>{c} — {l}</option>)}</select></label>
          <label className="small hz-wide">Nazwa (z dokumentów przewozowych) <input value={f.name} placeholder={known?.name || ""}
            onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
          {known && <p className="small muted hz-wide">UN {f.un}: {known.name} ({known.source})</p>}
          {k && <p className={`small hz-wide ${k.valid ? (k.water ? "err" : "") : "err"}`}>{k.text}</p>}
          <label className="small">Strefa zagrożenia [m] <input inputMode="decimal" value={f.zone_m} onChange={(e) => setF({ ...f, zone_m: e.target.value })} /></label>
          <label className="small">Strefa ewakuacji z wiatrem [m] <input inputMode="decimal" value={f.evac_m} onChange={(e) => setF({ ...f, evac_m: e.target.value })} /></label>
          <label className="small">Szerokość sektora [°] <input inputMode="decimal" value={f.sector_deg} onChange={(e) => setF({ ...f, sector_deg: e.target.value })} /></label>
          <label className="small hz-wide">Skąd (opcjonalnie) <input value={f.note} placeholder="np. pomiar SGRChem 14:05" onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
          <p className="small muted hz-wide">{H.uwaga}</p>
          <div className="row-btns hz-wide">
            <button className="btn primary small" disabled={busy || (k != null && !k.valid)} onClick={save}>Zapisz i przelicz strefy</button>
            <button className="btn small" onClick={() => setF(null)}>Anuluj</button>
          </div>
        </div>
      )}
    </div>
  );
}

const SECTOR_ST = ["nieprzeszukany", "w trakcie", "przeszukany"];

export function SearchPanel({ id, t, write, busy, run }: { id: number; t: Tactical; write: boolean; busy: boolean;
  run: (f: () => Promise<Tactical>) => Promise<void> }) {
  const { source } = useLive();
  const secs = t.features.filter((f) => f.kind === "sektor_p");
  const [g, setG] = useState<{ radius: string; mode: SearchIn["mode"]; rings: string; cell: string } | null>(null);
  if (!secs.length && !(write && source.tactical?.search && t.kind === "poszukiwania")) return null;
  const s = t.search;
  const hasLkp = t.features.some((f) => f.kind === "lkp");
  return (
    <div className="srch">
      <h4>Poszukiwania{s ? <> — przeszukano <b>{s.pct}%</b> obszaru ({s.km2} km²)</> : null}</h4>
      {s && <div className="srch-bar" role="progressbar" aria-valuenow={s.pct} aria-valuemin={0} aria-valuemax={100}
        aria-label="Postęp poszukiwań"><span style={{ width: `${s.pct}%` }} /></div>}
      {s && <p className="small muted">{SECTOR_ST.map((x) => `${x}: ${s.by_status[x] ?? 0}`).join(" · ")}
        {s.unassigned.length ? ` · bez przydziału: ${s.unassigned.slice(0, 10).join(", ")}${s.unassigned.length > 10 ? "…" : ""}` : ""}</p>}
      {write && source.tactical?.search && !g && (
        <button className="btn small" onClick={() => setG({ radius: "1500", mode: "pierscienie", rings: "3", cell: "500" })}>
          {secs.length ? "Nowy podział na sektory" : "Podziel obszar na sektory"}</button>
      )}
      {g && (
        <div className="tac-form">
          <p className="small hz-wide">{hasLkp ? "Środek: LKP z mapy taktycznej." : "Środek: miejsce zdarzenia — narysuj „LKP”, jeśli znane jest ostatnie miejsce widzenia."}</p>
          <label className="small">Promień [m] <input inputMode="numeric" value={g.radius} onChange={(e) => setG({ ...g, radius: e.target.value })} /></label>
          <label className="small">Podział <select value={g.mode} onChange={(e) => setG({ ...g, mode: e.target.value as SearchIn["mode"] })}>
            <option value="pierscienie">pierścienie + ćwiartki</option><option value="siatka">siatka kwadratów</option></select></label>
          {g.mode === "pierscienie" ? <label className="small">Pierścienie <select value={g.rings} onChange={(e) => setG({ ...g, rings: e.target.value })}>
            {[1, 2, 3, 4].map((n) => <option key={n}>{n}</option>)}</select></label>
            : <label className="small">Bok kwadratu [m] <input inputMode="numeric" value={g.cell} onChange={(e) => setG({ ...g, cell: e.target.value })} /></label>}
          <div className="row-btns hz-wide">
            <button className="btn primary small" disabled={busy} onClick={() => run(() => source.tactical!.search!(id, { radius_m: num(g.radius) ?? 0, mode: g.mode,
              rings: Number(g.rings), cell_m: num(g.cell), replace: secs.length > 0 })).then(() => setG(null))}>
              {secs.length ? "Zastąp sektory" : "Utwórz sektory"}</button>
            <button className="btn small" onClick={() => setG(null)}>Anuluj</button>
          </div>
        </div>
      )}
      {secs.length > 0 && (
        <table className="small srch-table"><thead><tr><th>sektor</th><th>przydział</th><th>stan</th><th>%</th></tr></thead>
          <tbody>{secs.map((f) => {
            const p = f.props || {};
            return (
              <tr key={f.id} className={`ss-${(p.status || "nieprzeszukany").replace(" ", "-")}`}>
                <td><b>{f.label}</b></td>
                <td>{write && source.tactical?.sector ? <input aria-label={`Przydział ${f.label}`} defaultValue={p.team ?? ""} placeholder="zastęp / psy / dron"
                  disabled={busy} onBlur={(e) => e.target.value !== (p.team ?? "") && run(() => source.tactical!.sector!(id, f.id, { team: e.target.value }))} />
                  : p.team || "—"}</td>
                <td>{write && source.tactical?.sector ? <select aria-label={`Stan ${f.label}`} value={p.status || "nieprzeszukany"} disabled={busy}
                  onChange={(e) => run(() => source.tactical!.sector!(id, f.id, { status: e.target.value }))}>
                  {SECTOR_ST.map((x) => <option key={x}>{x}</option>)}</select> : p.status}</td>
                <td>{write && source.tactical?.sector ? <select aria-label={`Postęp ${f.label}`} value={String(p.pct ?? 0)} disabled={busy}
                  onChange={(e) => run(() => source.tactical!.sector!(id, f.id, { pct: Number(e.target.value) }))}>
                  {[0, 25, 50, 75, 100].concat([p.pct ?? 0]).filter((v, i, a) => a.indexOf(v) === i).sort((a, b) => a - b)
                    .map((v) => <option key={v} value={v}>{v}%</option>)}</select> : `${p.pct ?? 0}%`}</td>
              </tr>);
          })}</tbody></table>
      )}
    </div>
  );
}
