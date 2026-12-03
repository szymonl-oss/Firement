import React, { useEffect, useMemo, useState } from "react";
import { get, post, send, STATIC, fmt, hexToRgb, RISK_COLORS, csrfHeaders } from "./api";
import { useAuth } from "./auth";
import { AreaBackLink, ProbBar } from "./ui";

/** Panele Delty (komórka, jednostka, siły, rejestr, dziennik decyzji, ocena odtworzenia, nowcast) — używane przez mapę sytuacyjną. */

export const LEVEL_NAMES = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
// poziom zagrożenia = jedna rampa sekwencyjna (ta sama, zwalidowana, co ryzyko pożaru); typ zagrożenia = etykieta
export const levelColor = (l: number, a = 255) => hexToRgb(RISK_COLORS[Math.max(0, Math.min(4, l))], a);
const HZ_ICON: Record<string, string> = { wildfire: "🔥", flood: "🌊", wind: "🌪", heat: "☀", cold: "❄" };
export const STATUS_CLASS: Record<string, string> = { "gotowa": "good", "w akcji": "critical", "ograniczona": "warning", "wyłączona": "off" };
export const STATUS_RGB: Record<string, [number, number, number]> = {
  "gotowa": [10, 172, 35], "w akcji": [220, 60, 61], "ograniczona": [251, 179, 21], "wyłączona": [120, 120, 120] };
export const LIST_LIMIT = 60;

export type Unit = [string, string, string, boolean, string, number, number, Record<string, number>];
export type Sel = { type: "cell"; id: string } | { type: "unit"; id: string } | { type: "rec"; id: string } | null;

export function q(path: string, params: Record<string, string | number | undefined>) {
  const s = Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => `${k}=${v}`).join("&");
  return s ? `${path}?${s}` : path;
}

// ------------------------------------------------------------------ panele
export function CellView({ h3, scenario, onClose, onUnit, onInfra }: { h3: string; scenario: string; onClose: () => void; onUnit: (id: string) => void; onInfra: (id: string) => void }) {
  const [d, setD] = useState<any>(null);
  const [e, setE] = useState<string | null>(null);
  useEffect(() => { setD(null); setE(null); get(q(`/api/delta/cell/${h3}`, { scenario })).then(setD).catch((x) => setE(String(x.message || x))); }, [h3, scenario]);
  const byDay: Record<string, any[]> = {};
  (d?.hazards || []).forEach((h: any) => { (byDay[h.date] ||= []).push(h); });
  return (
    <div>
      <div className="panel-head"><div><div className="eyebrow">komórka siatki · {h3}</div><h2>{d?.cell?.pow ?? "…"}</h2></div><button className="icon" onClick={onClose}>×</button></div>
      <AreaBackLink h3={h3} />
      {e && <p className="muted small">{STATIC ? "Szczegóły tej komórki są poza zakresem wersji demonstracyjnej (dostępne dla komórek objętych rekomendacjami lub z zagrożeniem wysokim i bardzo wysokim)." : e}</p>}
      {d && (
        <>
          <table className="table small"><tbody>
            <tr><td>dojazd PSP / OSP</td><td>{fmt(d.cell.t_psp)} / {fmt(d.cell.t_osp)} min</td></tr>
            <tr><td>PSP w 20 min</td><td>{fmt(d.cell.n_psp_20)}</td></tr>
            <tr><td>hydranty (OSM)</td><td>{fmt(d.cell.hydrants)}</td></tr>
            {d.cell.flood_q1_km2 > 0 && <tr><td>strefa zalewowa ISOK</td><td>Q 1%: {fmt(d.cell.flood_q1_km2)} km²; budynki Q 10% ~{fmt(d.cell.bld_q10)} · Q 1% ~{fmt(d.cell.bld_q1)} · Q 0,2% ~{fmt(d.cell.bld_q02)}</td></tr>}
            <tr><td>budynki · las</td><td>{fmt(d.cell.buildings)} · {fmt((d.cell.lc_forest || 0) * 100)}%</td></tr>
            <tr><td>komenda</td><td>{d.cell.kppsp}</td></tr>
            {d.radar24 && <tr><td>opad obserwowany</td><td>1 h {fmt(d.radar24.h1 ?? 0)} · 3 h {fmt(d.radar24.h3 ?? 0)} · 24 h {fmt(d.radar24.mm)} mm{d.radar24.calibrated ? "" : " (radar niekalibrowany)"}</td></tr>}
          </tbody></table>
          <h4>Zagrożenia i powody</h4>
          {Object.keys(byDay).length === 0 && <p className="muted small">Brak zagrożeń w horyzoncie 72 h.</p>}
          {Object.entries(byDay).map(([day, hs]) => (
            <div key={day} className="cell-day">
              <div className="eyebrow">{day}</div>
              {hs.map((h: any) => (
                <div key={h.hazard} className="small"><span className={`chip lvl-chip lvl-${h.level}`}>{HZ_ICON[h.hazard]} {LEVEL_NAMES[h.level]}</span>
                  {h.prob != null && <> <ProbBar p={h.prob} /></>} {h.reasons.join("; ")}</div>
              ))}
            </div>
          ))}
          <h4>Najbliższe jednostki PSP</h4>
          <table className="table small"><tbody>
            {d.nearest_psp.map((u: any) => (
              <tr key={u.id} className="clickable" onClick={() => onUnit(u.id)}>
                <td>{u.name}</td><td>{fmt(u.minutes)} min</td><td><i className={`st st-${STATUS_CLASS[u.status]}`} /> {u.status}</td>
                <td className="muted">{Object.entries(u.equipment).map(([t, n]) => `${t}×${n}`).join(" ")}</td>
              </tr>
            ))}
          </tbody></table>
          {d.infra && (Object.keys(d.infra.counts).length > 0 || d.infra.lines.length > 0) && (
            <>
              <h4>Infrastruktura w komórce</h4>
              {d.infra.objects.length > 0 && (
                <ul className="small infra-list">
                  {d.infra.objects.map((o: any) => (
                    <li key={o.id}><button className="link" style={{ padding: 0 }} onClick={() => onInfra(o.id)}>{o.name || o.label}</button>
                      <span className="muted"> · {o.label}{o.isok >= 2 ? " · strefa ISOK Q 1%" : ""}</span></li>
                  ))}
                </ul>
              )}
              <p className="small muted">
                {Object.entries(d.infra.counts).map(([k, n]) => `${k}: ${n}`).join(" · ")}
                {d.infra.lines.length > 0 && <><br />{d.infra.lines.map((l: any) => `${l.label}: ${fmt(l.km)} km${l.km_q1 ? ` (${fmt(l.km_q1)} km w Q 1%)` : ""}`).join(" · ")}</>}
              </p>
            </>
          )}
        </>
      )}
    </div>
  );
}

export function UnitView({ unit, meta, onClose, onSaved }: { unit: Unit; meta: any; onClose: () => void; onSaved: () => void }) {
  const [status, setStatus] = useState(unit[4]);
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const ro = !useAuth().can("units");
  useEffect(() => { setStatus(unit[4]); setMsg(null); }, [unit]);
  const save = () => post(`/api/delta/units/${encodeURIComponent(unit[0])}/status`, { status, note: note || null })
    .then(() => { setMsg("Zapisano."); onSaved(); }).catch((e) => setMsg(e.message));
  return (
    <div>
      <div className="panel-head"><div><div className="eyebrow">{unit[2]}{unit[2] === "OSP" ? (unit[3] ? " · KSRG" : " · poza KSRG") : ""}</div><h2>{unit[1]}</h2></div><button className="icon" onClick={onClose}>×</button></div>
      {meta?.sample_resources && <p className="sample-note">Dane przykładowe — wyposażenie i gotowość wygenerowane do demonstracji.</p>}
      <h4>Sprzęt</h4>
      <table className="table small"><tbody>
        {Object.entries(unit[7]).map(([t, n]) => <tr key={t}><td>{t}</td><td>{meta?.equipment?.[t]}</td><td>{n}</td></tr>)}
      </tbody></table>
      <h4>Gotowość</h4>
      <div className="form-row">
        <select value={status} onChange={(e) => setStatus(e.target.value)} disabled={ro}>
          {(meta?.unit_status || []).map((s: string) => <option key={s}>{s}</option>)}
        </select>
        <input placeholder="uwaga (np. zastęp w akcji do 18:00)" value={note} onChange={(e) => setNote(e.target.value)} disabled={ro} />
        <button className="btn" onClick={save} disabled={ro}>Zapisz</button>
      </div>
      {ro && <p className="muted small">{STATIC ? "Wersja demonstracyjna jest tylko do odczytu." : "Twoja rola nie zmienia sił i środków — tylko odczyt."}</p>}
      {msg && <p className="small">{msg}</p>}
    </div>
  );
}

export function Forces({ summary, sample, onOpen }: { summary: any; sample: boolean; onOpen: () => void }) {
  if (!summary) return null;
  return (
    <section>
      <h3>Siły i środki</h3>
      {sample && <p className="sample-note">Rejestr zawiera <b>dane przykładowe</b> — bilans sprzętu i przesunięcia są poglądowe do czasu zasilenia danymi KW/KM PSP.</p>}
      <table className="table small"><tbody>
        {summary.units.map((u: any) => <tr key={u.kind}><td>{u.kind}</td><td>{fmt(u.ready)} / {fmt(u.units)} gotowe</td></tr>)}
      </tbody></table>
      <table className="table small"><thead><tr><th>sprzęt</th><th>gotowy</th><th>razem</th></tr></thead><tbody>
        {summary.equipment.map((e: any) => <tr key={e.type} title={summary.labels[e.type]}><td>{e.type}</td><td>{fmt(e.ready)}</td><td>{fmt(e.n)}</td></tr>)}
      </tbody></table>
      <button className="btn" style={{ marginTop: 8 }} onClick={onOpen}>Rejestr sił i środków…</button>
    </section>
  );
}

// ------------------------------------------------------------------ rejestr
export function Registry({ meta, units, onClose, onChanged }: { meta: any; units: Unit[]; onClose: () => void; onChanged: () => void }) {
  const [filter, setFilter] = useState("");
  const [kind, setKind] = useState("PSP");
  const [edit, setEdit] = useState<any>(null);
  const [csv, setCsv] = useState("");
  const [res, setRes] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const rows = useMemo(() => units.filter((u) => (!kind || u[2] === kind) && (!filter || u[1].toLowerCase().includes(filter.toLowerCase()))), [units, filter, kind]);
  const eqTypes = Object.keys(meta?.equipment || {});
  const ro = !useAuth().can("units");

  const save = () => send("PUT", `/api/delta/units/${encodeURIComponent(edit.id)}`, edit)
    .then(() => { setMsg("Zapisano jednostkę."); setEdit(null); onChanged(); }).catch((e) => setMsg(e.message));
  const remove = (id: string) => send("DELETE", `/api/delta/units/${encodeURIComponent(id)}`)
    .then(() => { setMsg("Usunięto."); onChanged(); }).catch((e) => setMsg(e.message));
  const importCsv = () => fetch("/api/delta/units/import", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "text/csv", ...csrfHeaders() }, body: csv })
    .then(async (r) => { const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.status); setRes(j); onChanged(); })
    .catch((e) => setRes({ imported: 0, errors: [{ line: "-", error: String(e.message || e) }] }));

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="panel-head"><div><div className="eyebrow">Delta</div><h2>Rejestr sił i środków</h2></div><button className="icon" onClick={onClose}>×</button></div>
        {meta?.sample_resources && <p className="sample-note">Rejestr zawiera dane przykładowe (oznaczone w bazie jako <code>sample</code>). Import CSV lub edycja zastępuje je danymi rzeczywistymi.</p>}
        {ro && <p className="muted small">{STATIC ? "Wersja demonstracyjna jest tylko do odczytu — edycja i import działają w instalacji z bazą danych."
          : "Twoja rola nie zmienia rejestru sił i środków — tylko odczyt."}</p>}
        <div className="modal-cols">
          <div>
            <div className="form-row">
              <input placeholder="Szukaj jednostki…" value={filter} onChange={(e) => setFilter(e.target.value)} />
              <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="PSP">PSP</option><option value="OSP">OSP</option><option value="">wszystkie</option></select>
              <button className="btn" disabled={ro} onClick={() => setEdit({ id: "", name: "", kind: "PSP", lat: 52, lon: 19, ksrg: true, staff_ready: null, status: "gotowa", equipment: {} })}>+ Nowa</button>
            </div>
            <div className="small muted">{fmt(rows.length)} jednostek{rows.length > 200 ? " (pokazano 200)" : ""}</div>
            <div className="reg-table">
              <table className="table small"><thead><tr><th>nazwa</th><th>status</th><th>sprzęt</th><th /></tr></thead><tbody>
                {rows.slice(0, 200).map((u) => (
                  <tr key={u[0]}>
                    <td>{u[1]}<div className="muted">{u[2]}{u[3] ? " · KSRG" : ""}</div></td>
                    <td><i className={`st st-${STATUS_CLASS[u[4]]}`} /> {u[4]}</td>
                    <td className="muted">{Object.entries(u[7]).map(([t, n]) => `${t}×${n}`).join(" ")}</td>
                    <td><button className="link" disabled={ro} onClick={() => setEdit({ id: u[0], name: u[1], kind: u[2], ksrg: u[3], status: u[4], lat: u[5], lon: u[6], staff_ready: null, equipment: { ...u[7] } })}>edytuj</button>
                      <button className="link" disabled={ro} onClick={() => remove(u[0])}>usuń</button></td>
                  </tr>
                ))}
              </tbody></table>
            </div>
          </div>
          <div>
            {edit ? (
              <div className="unit-form">
                <h4>{edit.id ? "Edycja jednostki" : "Nowa jednostka"}</h4>
                <label>Identyfikator<input value={edit.id} onChange={(e) => setEdit({ ...edit, id: e.target.value })} /></label>
                <label>Nazwa<input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
                <div className="form-row">
                  <label>Rodzaj<select value={edit.kind} onChange={(e) => setEdit({ ...edit, kind: e.target.value })}><option>PSP</option><option>OSP</option><option>inna</option></select></label>
                  <label>Status<select value={edit.status} onChange={(e) => setEdit({ ...edit, status: e.target.value })}>{(meta?.unit_status || []).map((s: string) => <option key={s}>{s}</option>)}</select></label>
                  <label className="toggle"><input type="checkbox" checked={edit.ksrg} onChange={() => setEdit({ ...edit, ksrg: !edit.ksrg })} /><span>KSRG</span></label>
                </div>
                <div className="form-row">
                  <label>Szer.<input type="number" step="0.0001" value={edit.lat} onChange={(e) => setEdit({ ...edit, lat: +e.target.value })} /></label>
                  <label>Dł.<input type="number" step="0.0001" value={edit.lon} onChange={(e) => setEdit({ ...edit, lon: +e.target.value })} /></label>
                </div>
                <div className="eq-grid">
                  {eqTypes.map((t) => (
                    <label key={t} title={meta.equipment[t]}>{t}<input type="number" min={0} value={edit.equipment[t] ?? 0}
                      onChange={(e) => setEdit({ ...edit, equipment: { ...edit.equipment, [t]: +e.target.value } })} /></label>
                  ))}
                </div>
                <div className="form-row"><button className="btn primary" onClick={save} disabled={ro || !edit.id || !edit.name}>Zapisz</button><button className="btn" onClick={() => setEdit(null)}>Anuluj</button></div>
              </div>
            ) : (
              <div>
                <h4>Import CSV</h4>
                <p className="small muted">Kolumny: <code>{(meta?.csv_columns || ["id", "name", "kind", "lat", "lon", "ksrg", "staff_ready", "status", ...eqTypes]).join(",")}</code>. Separator „,” lub „;”, przecinek dziesiętny dozwolony.</p>
                <input type="file" accept=".csv,text/csv" disabled={ro} onChange={(e) => e.target.files?.[0]?.text().then(setCsv)} />
                <textarea rows={8} placeholder={"id;name;kind;lat;lon;ksrg;status;GBA;GCBA\njrg-1-wawa;JRG 1 Warszawa;PSP;52,2297;21,0122;1;gotowa;2;1"} value={csv} onChange={(e) => setCsv(e.target.value)} disabled={ro} />
                <button className="btn primary" disabled={ro || !csv.trim()} onClick={importCsv}>Importuj</button>
                {res && (
                  <div className="small" style={{ marginTop: 8 }}>
                    Zaimportowano: <b>{res.imported}</b>{res.errors.length ? `, błędy: ${res.errors.length}` : ""}
                    <ul>{res.errors.map((er: any, i: number) => <li key={i}>wiersz {er.line}: {er.error}</li>)}</ul>
                  </div>
                )}
              </div>
            )}
            {msg && <p className="small">{msg}</p>}
          </div>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ pętla decyzji
export function Journal({ scenario, onPick }: { scenario: string; onPick: (id: string) => void }) {
  const [rows, setRows] = useState<any[] | null>(null);
  useEffect(() => { get(q("/api/delta/journal", { scenario })).then(setRows).catch(() => setRows([])); }, [scenario]);
  if (STATIC) return <p className="muted small">Dziennik decyzji (kto, kiedy i dlaczego przyjął lub odrzucił rekomendację) działa w instalacji z bazą danych; wersja demonstracyjna jest tylko do odczytu.</p>;
  if (!rows) return <p className="muted small">…</p>;
  if (!rows.length) return <p className="muted small">Brak decyzji w tym trybie. Rozwiń rekomendację i wybierz: przyjęta / odrzucona / zrealizowana.</p>;
  return (
    <table className="table small journal"><thead><tr><th>kiedy</th><th>status</th><th>rekomendacja</th><th>kto</th></tr></thead><tbody>
      {rows.map((r, i) => (
        <tr key={i} className="clickable" onClick={() => onPick(r.reco_id)}>
          <td>{r.at.slice(5, 16).replace("T", " ")}</td><td><b>{r.status}</b></td>
          <td>{r.title || r.reco_id}<div className="muted">{r.area_name}{r.comment ? ` — ${r.comment}` : ""}</div></td><td>{r.author || "—"}</td>
        </tr>
      ))}
    </tbody></table>
  );
}

// ------------------------------------------------------------------ briefing do druku
// ------------------------------------------------------------------ ocena odtworzenia
export function Evaluation({ replay, onPick }: { replay: any; onPick: (id: string) => void }) {
  const [d, setD] = useState<any>(null);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [hover, setHover] = useState<any>(null);
  useEffect(() => { get(q("/api/delta/eval", { scenario: replay.id })).then(setD).catch(() => setD({ rows: [], summary: {} })); }, [replay.id]);
  if (!d) return <p className="muted small">…</p>;
  const s = d.summary || {};
  const rows = [...(d.rows || [])].sort((a: any, b: any) => (b.lead_days ?? -99) - (a.lead_days ?? -99));
  const ev = rows.filter((r: any) => r.outcome !== "fałszywy alarm");
  const fa = rows.filter((r: any) => r.outcome === "fałszywy alarm");
  const leads = ev.map((r: any) => r.lead_days ?? 0);
  const lo = Math.min(-1, ...leads), hi = Math.max(3, ...leads);
  const W = 300, L = 120, R = 26, bw = (W - L - R) / (hi - lo), zero = L + -lo * bw, rh = 18;
  const color = (o: string) => (o === "trafienie" ? "#0aac23" : o === "spóźnienie" ? "#fbb315" : "#dc3c3d");
  return (
    <div className="eval">
      <p className="small">Czy Delta podniosłaby zagrożenie powodziowe do poziomu <b>wysokiego</b> wcześniej, niż wodowskazy w obszarze komendy przekroczyły stan alarmowy (lub ostrzegawczy)? Liczone dzień po dniu, „rano w dniu wydania”, z danymi znanymi tego dnia.</p>
      <div className="eval-tiles">
        <div><b>{s.trafienie ?? 0}</b><span>trafienia</span></div>
        <div><b>{s["spóźnienie"] ?? 0}</b><span>spóźnienia</span></div>
        <div><b>{s.chybienie ?? 0}</b><span>chybienia</span></div>
        <div><b>{s["fałszywy alarm"] ?? 0}</b><span>fałszywe alarmy</span></div>
        <div><b>{s.mediana_wyprzedzenia_dni ?? "—"}</b><span>mediana wyprzedzenia [dni]</span></div>
      </div>
      <div className="seg" style={{ margin: "8px 0" }}>
        <button className={view === "chart" ? "on" : ""} onClick={() => setView("chart")}>Wykres</button>
        <button className={view === "table" ? "on" : ""} onClick={() => setView("table")}>Tabela</button>
      </div>
      {view === "chart" ? (
        <div className="eval-chart" onMouseLeave={() => setHover(null)}>
          <div className="small muted">Wyprzedzenie sygnału względem przekroczenia [dni] — w prawo: wcześniej. Komendy z przekroczeniem stanu ostrzegawczego lub alarmowego.</div>
          <svg width={W} height={ev.length * rh + 28} role="img" aria-label="Wyprzedzenie per komenda">
            <line x1={zero} x2={zero} y1={0} y2={ev.length * rh} stroke="#8a8f98" strokeWidth={1} />
            {[lo, 0, hi].map((t) => <text key={t} x={zero + t * bw} y={ev.length * rh + 14} fontSize={10} fill="#a0a4ab" textAnchor="middle">{t > 0 ? `+${t}` : t}</text>)}
            {ev.map((r: any, i: number) => {
              const lead = r.lead_days ?? 0, y = i * rh;
              const x0 = lead >= 0 ? zero : zero + lead * bw, w = Math.max(2, Math.abs(lead) * bw);
              return (
                <g key={r.area_id} onMouseEnter={() => setHover({ r, y })}>
                  <rect x={0} y={y} width={W} height={rh} fill="transparent" />
                  <text x={L - 6} y={y + 12} fontSize={10.5} fill="#e6e6e6" textAnchor="end">{r.area_name.replace(/Komenda (Powiatowa|Miejska) Państwowej Straży Pożarnej w /, "")}</text>
                  {r.outcome === "chybienie"
                    ? <text x={zero + 4} y={y + 12} fontSize={10} fill="#dc3c3d">brak sygnału</text>
                    : <rect x={x0} y={y + 3} width={w} height={rh - 6} rx={3} fill={color(r.outcome)} />}
                  {r.outcome !== "chybienie" && <text x={lead >= 0 ? x0 + w + 4 : x0 - 4} y={y + 12} fontSize={10} fill="#e6e6e6" textAnchor={lead >= 0 ? "start" : "end"}>{lead > 0 ? `+${lead}` : lead}</text>}
                </g>
              );
            })}
          </svg>
          <div className="lg-row small"><span><i className="st st-good" />trafienie</span><span><i className="st st-warning" />spóźnienie</span><span><i className="st st-critical" />chybienie</span></div>
          {hover && (
            <div className="eval-tip small">
              <b>{hover.r.area_name}</b><br />
              {hover.r.outcome}{hover.r.lead_days != null ? ` · wyprzedzenie ${hover.r.lead_days} d` : ""}<br />
              pierwszy sygnał: {hover.r.first_signal ?? "—"} · stan ostrzegawczy: {hover.r.obs_warn ?? "—"} · alarmowy: {hover.r.obs_alarm ?? "—"}<br />
              {(hover.r.stations || []).map((st: any) => `${st.name} (${st.river}) max ${fmt(st.max_cm)} cm`).join("; ")}
            </div>
          )}
        </div>
      ) : (
        <table className="table small"><thead><tr><th>komenda</th><th>sygnał</th><th>ostrz.</th><th>alarm.</th><th>wynik</th><th>d</th></tr></thead><tbody>
          {rows.map((r: any) => <tr key={r.area_id}><td>{r.area_name.replace(/Komenda (Powiatowa|Miejska) Państwowej Straży Pożarnej w /, "KP ")}</td><td>{r.first_signal?.slice(5) ?? "—"}</td><td>{r.obs_warn?.slice(5) ?? "—"}</td><td>{r.obs_alarm?.slice(5) ?? "—"}</td><td>{r.outcome}</td><td>{r.lead_days ?? "—"}</td></tr>)}
        </tbody></table>
      )}
      {fa.length > 0 && <p className="small muted">Fałszywe alarmy (sygnał ≥ wysokie, bez przekroczenia nawet stanu ostrzegawczego na wodowskazach komendy): {fa.map((r: any) => r.area_name.replace(/Komenda (Powiatowa|Miejska) Państwowej Straży Pożarnej w /, "KP ")).join(", ")}.</p>}
      <Backtest rows={d.backtest || []} />
      <p className="small muted">Ograniczenia: średnie dobowe stany wód (kulminacje chwilowe wyższe), bieżące stany ostrzegawcze/alarmowe, brak archiwalnych ostrzeżeń IMGW (rzeczywisty system miałby je wcześniej), komendy bez wodowskazów z ustalonymi stanami są nieweryfikowalne.</p>
    </div>
  );
}

function Backtest({ rows }: { rows: any[] }) {
  if (!rows.length) return null;
  const VAR: Record<string, string> = { gust_max: "porywy", precip: "opad dobowy", tmin: "Tmin (mróz)", snow: "śnieg", tmax: "Tmax (upał)" };
  const p = (x: number | null) => (x == null ? "—" : `${Math.round(x * 100)}%`);
  return (
    <>
      <h4>Backtest progów ({rows[0]?.period})</h4>
      <p className="small muted">Prognoza z wyprzedzeniem 1–3 dni vs reanaliza ERA5 w tych samych punktach. POD — jaki odsetek zdarzeń prognoza wychwyciła; FAR — jaki odsetek sygnałów był fałszywy; CSI — łączna trafność.</p>
      <table className="table small"><thead><tr><th>zjawisko</th><th>próg</th><th>wyprz.</th><th>zdarzeń</th><th>POD</th><th>FAR</th><th>CSI</th></tr></thead><tbody>
        {rows.filter((r) => r.events > 0 || r.hits + r.false_alarms > 0).map((r) => (
          <tr key={`${r.variable}${r.lead}${r.level}`}><td>{VAR[r.variable] ?? r.variable}</td><td>{r.level === 2 ? "≥ umiark." : "≥ wysokie"} ({fmt(r.threshold)})</td><td>{r.lead} d</td><td>{fmt(r.events)}</td><td>{p(r.pod)}</td><td>{p(r.far)}</td><td>{p(r.csi)}</td></tr>
        ))}
      </tbody></table>
    </>
  );
}

// ------------------------------------------------------------------ nowcast 0–12 h
export function hourLabel(iso: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("pl-PL", { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Warsaw" });
}

export function NowcastRecs({ recs, onPick }: { recs: any[]; onPick: (r: any) => void }) {
  return (
    <section>
      <h3>Najbliższe godziny</h3>
      {!recs?.length ? <p className="small muted">Brak zagrożeń na poziomie wysokim w najbliższych 12 h.</p> : recs.slice(0, 12).map((r) => (
        <div key={r.id} className="rec" onClick={() => onPick(r)}>
          <div className="rec-head"><span className="rank">{r.rank}</span><span className={`chip lvl-chip lvl-${r.level}`}>{HZ_ICON[r.hazard]} {r.hazard_name} — {r.level_name}</span></div>
          <div className="small"><b>{r.area_name}</b> · od {hourLabel(r.first)}, szczyt {hourLabel(r.peak)} · {r.n_cells} kom.</div>
          <div className="small muted">{r.reasons.join("; ")}</div>
          <div className="small">→ {r.actions[0]}</div>
        </div>
      ))}
    </section>
  );
}
