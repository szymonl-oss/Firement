import React, { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { STATIC, csrfHeaders, del, fmt, get, post } from "./api";
import { useAuth } from "./auth";
import { useApp } from "./context";
import { cleanName, LEVEL_OF } from "./ui";
import { PSP } from "./live/psp";
import { KINDS } from "./live/store";

/** Widok „Służba”: gotowość (obsada zmian, pojazdy, przeglądy), prewencja (karty operacyjne obiektów, czynności
 *  kontrolno-rozpoznawcze, terminy) i zestawienie dobowe z dziennika akcji. Same liczby — bez nazwisk i telefonów prywatnych. */
type Tab = "gotowosc" | "obiekty" | "doba";
const TABS: [Tab, string, string][] = [
  ["gotowosc", "Gotowość", "Obsada zmian, stan pojazdów, przeglądy, gotowość OSP"],
  ["obiekty", "Obiekty", "Karty operacyjne obiektów i czynności kontrolno-rozpoznawcze"],
  ["doba", "Zestawienie dobowe", "Zdarzenia z dziennika akcji, zdarzenia do zameldowania wyżej, czasy dojazdu"]];

export default function Sluzba() {
  const { params, go, area } = useApp();
  const t0 = params.get("t") as Tab | null;
  const tab: Tab = t0 && TABS.some(([k]) => k === t0) ? t0 : "gotowosc";
  return (
    <div className="journal sluzba">
      <div className="sl-head">
        <h2>Służba <span className="muted small">· {area.short} ({LEVEL_OF[area.level]})</span></h2>
        <div className="seg" role="tablist" aria-label="Służba">
          {TABS.map(([k, label, title]) => (
            <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} title={title}
              onClick={() => go("sluzba", { params: { t: k } })}>{label}</button>))}
        </div>
      </div>
      {tab === "gotowosc" ? <Readiness /> : tab === "obiekty" ? <Objects /> : <Daily />}
    </div>
  );
}

const date = (s?: string | null) => (s ? new Date(s.length === 10 ? s + "T12:00:00" : s).toLocaleDateString("pl-PL") : "—");
const useLoad = <T,>(url: string | null, deps: any[] = []) => {
  const [d, setD] = useState<T | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!url) { setD(null); return; }
    let live = true;
    get(url).then((x) => { if (live) { setD(x); setErr(null); } }).catch((e) => live && setErr(String(e.message || e)));
    return () => { live = false; };
  }, [url, n, ...deps]);
  return { d, err, reload: () => setN((x) => x + 1), setD };
};

// ================================================================== gotowość
const STATES = ["sprawny", "w naprawie", "przegląd"];
const VEHICLES = ["GBA", "GCBA", "SCD", "SLRt", "SRt", "SCRt", "GPr"];
const SHIFTS = ["I", "II", "III", "dzień"];
const COUNTS: [string, string][] = [["staff", "obsada"], ["commanders", "dowódcy"], ["drivers", "kierowcy"], ["kpp", "KPP"],
  ["divers", "nurkowie"], ["height", "wysokość"]];
const KITS = ["R1+AED", "hydraulika", "pomiary chem."];
type Veh = { id: string; unit_id?: string; unit_name?: string; type: string; mark: string | null; state: string; inspection_due: string | null;
  kits?: string[]; note?: string | null };
type Unit = { id: string; name: string; kind: string; ksrg: boolean; status: string; staff_ready: number | null; sample: boolean;
  shift: Record<string, any> | null; vehicles: Veh[] };

function Readiness() {
  const { areaId } = useApp();
  const { can } = useAuth();
  const write = can("units");
  const s = useLoad<any>(`/api/readiness/summary?area=${areaId}`);
  const u = useLoad<Unit[]>(areaId === "pl" ? null : `/api/readiness/units?area=${areaId}`);
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const reload = () => { s.reload(); u.reload(); };
  const units = (u.d || []).filter((x) => !q || x.name.toLowerCase().includes(q.toLowerCase()));
  const sum = s.d;
  const importCsv = async (f: File) => {
    setMsg(null);
    const r = await fetch("/api/readiness/vehicles.csv", { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "text/csv", ...csrfHeaders() }, body: await f.text() });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { setMsg(typeof j.detail === "string" ? j.detail : `błąd ${r.status}`); return; }
    setMsg(`Wczytano ${j.imported} pojazdów${j.errors?.length ? `, błędy: ${j.errors.slice(0, 3).join("; ")}` : ""}.`);
    reload();
  };
  return (
    <>
      <div className="card">
        <h3>Stan gotowości</h3>
        {sum?.sample && <p className="small demo-note">Pojazdy i terminy przeglądów to dane przykładowe (wygenerowane z rejestru sił) —
          wczytaj własny plik CSV albo popraw stan w tabeli jednostek.</p>}
        {s.err && <p className="small login-err">{s.err}</p>}
        {sum && (
          <div className="sl-kpis">
            <Kpi v={sum.vehicles["sprawny"] ?? 0} l={`pojazdów sprawnych z ${sum.vehicles_total}`} />
            <Kpi v={(sum.vehicles["w naprawie"] ?? 0) + (sum.vehicles["przegląd"] ?? 0)} l="w naprawie / na przeglądzie" warn />
            <Kpi v={sum.overdue.length} l="przeglądów po terminie" warn={sum.overdue.length > 0} />
            <Kpi v={sum.due.length} l={`przeglądów w ciągu ${sum.due_days} dni`} />
            {sum.units.map((x: any) => (
              <Kpi key={x.kind + x.ksrg} v={`${x.ready}/${x.n}`} l={`${x.kind}${x.kind === "OSP" ? (x.ksrg ? " w KSRG" : " poza KSRG") : ""} gotowych · ${x.staff} os.`}
                sub={x.declared ? `zgłoszona gotowość dziś: ${x.declared_ready}/${x.declared}` : undefined} />))}
          </div>
        )}
        {sum && (sum.overdue.length > 0 || sum.due.length > 0 || sum.broken.length > 0) && (
          <div className="sl-cols">
            <VehList title="Przeglądy po terminie" rows={sum.overdue} warn />
            <VehList title={`Przeglądy w ciągu ${sum.due_days} dni`} rows={sum.due} />
            <VehList title="Niesprawne (poza dysponowaniem)" rows={sum.broken} state />
          </div>
        )}
        <p className="small muted">Pojazd „w naprawie” albo „przegląd” nie jest liczony do wyposażenia przy dysponowaniu i porównaniu z wytycznymi.
          Obsada zmiany zastępuje stan z rejestru na dany dzień.</p>
      </div>
      <div className="card">
        <h3>Jednostki</h3>
        {areaId === "pl" ? <p className="small muted">Wybierz województwo, komendę albo gminę, by zobaczyć jednostki.</p>
          : STATIC && areaId.startsWith("gmi:") ? <p className="small muted">Wersja demonstracyjna: tabela jednostek dla województw i komend — wybierz komendę.</p> : (
          <>
            <div className="form-row">
              <label className="small">Szukaj <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="nazwa jednostki" /></label>
              {!STATIC && <a className="btn small" href={`/api/readiness/vehicles.csv?area=${areaId}`} download>Pobierz pojazdy (CSV)</a>}
              {write && <label className="btn small">Wczytaj CSV<input type="file" accept=".csv,text/csv" hidden
                onChange={(e) => { const f = e.target.files?.[0]; if (f) importCsv(f); e.target.value = ""; }} /></label>}
            </div>
            {msg && <p className="small" role="status">{msg}</p>}
            {u.err && <p className="small login-err">{u.err}</p>}
            <table className="table small sl-units">
              <thead><tr><th>jednostka</th><th>rodzaj</th><th>obsada dziś</th><th>pojazdy sprawne</th><th>przegląd najbliższy</th><th /></tr></thead>
              <tbody>{units.map((x) => {
                const ok = x.vehicles.filter((v) => v.state === "sprawny");
                const next = x.vehicles.map((v) => v.inspection_due).filter(Boolean).sort()[0];
                const st = x.shift;
                return (
                  <React.Fragment key={x.id}>
                    <tr className="clickable" onClick={() => setOpen(open === x.id ? null : x.id)} aria-expanded={open === x.id}>
                      <td>{cleanName(x.name)}</td>
                      <td>{x.kind}{x.kind === "OSP" && x.ksrg ? " KSRG" : ""}</td>
                      <td>{st ? (st.ready === false ? <span className="sl-bad">niegotowa{st.note ? ` — ${st.note}` : ""}</span>
                        : <>{st.staff ?? x.staff_ready ?? "—"}{st.shift ? <span className="muted"> · zm. {st.shift}</span> : ""}</>)
                        : <span className="muted">{x.staff_ready ?? "—"} (rejestr)</span>}</td>
                      <td>{ok.length}/{x.vehicles.length}
                        {ok.length < x.vehicles.length && <span className="muted"> · {x.vehicles.filter((v) => v.state !== "sprawny").map((v) => `${v.mark || v.type}: ${v.state}`).join(", ")}</span>}</td>
                      <td className={next && next < today() ? "sl-bad" : ""}>{date(next)}</td>
                      <td className="muted">{open === x.id ? "▴" : "▾"}</td>
                    </tr>
                    {open === x.id && <tr className="sl-edit"><td colSpan={6}><UnitEdit u={x} write={write} onSaved={reload} /></td></tr>}
                  </React.Fragment>);
              })}
              {u.d && !units.length && <tr><td colSpan={6} className="muted">Brak jednostek.</td></tr>}
              </tbody>
            </table>
          </>)}
      </div>
    </>
  );
}

const today = () => new Date().toISOString().slice(0, 10);
/** Dzień RRRR-MM-DD przesunięty o n dni (bez strefy czasowej). */
const shift = (iso: string, n: number) => { const t = new Date(iso + "T12:00:00Z"); t.setUTCDate(t.getUTCDate() + n); return t.toISOString().slice(0, 10); };

function Kpi({ v, l, sub, warn }: { v: React.ReactNode; l: string; sub?: string; warn?: boolean }) {
  return <div className={`sl-kpi${warn ? " warn" : ""}`}><b>{v}</b><span>{l}</span>{sub && <small className="muted">{sub}</small>}</div>;
}

function VehList({ title, rows, warn, state }: { title: string; rows: Veh[]; warn?: boolean; state?: boolean }) {
  if (!rows.length) return null;
  return (
    <div>
      <h4 className={warn ? "sl-bad" : ""}>{title} ({rows.length})</h4>
      <ul className="sl-list small">{rows.slice(0, 12).map((v) => (
        <li key={v.id}><b>{v.mark || v.type}</b> <span className="muted">{cleanName(v.unit_name)}</span>
          <span>{state ? v.state + (v.note ? ` — ${v.note}` : "") : date(v.inspection_due)}</span></li>))}
        {rows.length > 12 && <li className="muted">… i {rows.length - 12} więcej</li>}
      </ul>
    </div>
  );
}

function UnitEdit({ u, write, onSaved }: { u: Unit; write: boolean; onSaved: () => void }) {
  const s0 = u.shift || {};
  const [sh, setSh] = useState<Record<string, any>>({ shift: s0.shift ?? (u.kind === "PSP" ? "I" : "dzień"), ready: s0.ready ?? true,
    note: s0.note ?? "", ...Object.fromEntries(COUNTS.map(([k]) => [k, s0[k] ?? ""])) });
  const [msg, setMsg] = useState<string | null>(null);
  const [nv, setNv] = useState<{ type: string; mark: string }>({ type: "GBA", mark: "" });
  const run = (f: () => Promise<any>, ok: string) => { setMsg(null); f().then(() => { setMsg(ok); onSaved(); }).catch((e) => setMsg(String(e.message || e))); };
  const saveShift = () => run(() => post("/api/readiness/shift", { unit_id: u.id, shift: sh.shift || null, ready: !!sh.ready, note: sh.note || null,
    ...Object.fromEntries(COUNTS.map(([k]) => [k, sh[k] === "" ? null : Number(sh[k])])) }), "Zapisano obsadę na dziś.");
  const saveVeh = (v: Veh, patch: Partial<Veh>) => run(() => post("/api/readiness/vehicles", { id: v.id, unit_id: u.id, type: v.type, mark: v.mark,
    state: v.state, inspection_due: v.inspection_due, kits: v.kits || [], note: v.note || null, ...patch }), `Zapisano ${v.mark || v.type}.`);
  return (
    <div className="sl-unit">
      <div>
        <h4>Obsada zmiany — dziś</h4>
        {write ? (
          <div className="sl-shift">
            <label className="small">Zmiana <select value={sh.shift} onChange={(e) => setSh({ ...sh, shift: e.target.value })}>
              {SHIFTS.map((x) => <option key={x}>{x}</option>)}</select></label>
            <label className="small sl-check"><input type="checkbox" checked={!!sh.ready} onChange={(e) => setSh({ ...sh, ready: e.target.checked })} /> gotowa</label>
            {COUNTS.map(([k, l]) => <label key={k} className="small">{l}<input type="number" min={0} max={200} value={sh[k]}
              onChange={(e) => setSh({ ...sh, [k]: e.target.value })} /></label>)}
            <label className="small sl-note">uwaga <input value={sh.note} maxLength={200} onChange={(e) => setSh({ ...sh, note: e.target.value })} /></label>
            <button className="btn small primary" onClick={saveShift}>Zapisz obsadę</button>
          </div>
        ) : <p className="small muted">{u.shift ? COUNTS.filter(([k]) => u.shift![k] != null).map(([k, l]) => `${l}: ${u.shift![k]}`).join(" · ") || "zgłoszona" : "Brak zgłoszonej obsady — liczy się stan z rejestru."}</p>}
        <p className="small muted">Same liczby — bez nazwisk. Liczby uprawnień nie mogą przekraczać obsady.</p>
      </div>
      <div>
        <h4>Pojazdy{u.sample ? <span className="muted small"> (przykładowe)</span> : null}</h4>
        <table className="table small">
          <thead><tr><th>pojazd</th><th>stan</th><th>przegląd do</th><th>zestawy</th></tr></thead>
          <tbody>{u.vehicles.map((v) => (
            <tr key={v.id}>
              <td>{v.mark || v.type} <span className="muted">{v.mark && v.mark !== v.type ? v.type : ""}</span></td>
              <td>{write ? <select value={v.state} aria-label={`stan ${v.mark || v.type}`} onChange={(e) => saveVeh(v, { state: e.target.value })}>
                {STATES.map((x) => <option key={x}>{x}</option>)}</select> : v.state}</td>
              <td className={v.inspection_due && v.inspection_due < today() ? "sl-bad" : ""}>{write
                ? <input type="date" value={v.inspection_due || ""} aria-label={`przegląd ${v.mark || v.type}`}
                  onChange={(e) => saveVeh(v, { inspection_due: e.target.value || null })} /> : date(v.inspection_due)}</td>
              <td>{write ? KITS.map((k) => <label key={k} className="sl-kit"><input type="checkbox" checked={(v.kits || []).includes(k)}
                onChange={(e) => saveVeh(v, { kits: e.target.checked ? [...(v.kits || []), k] : (v.kits || []).filter((x) => x !== k) })} />{k}</label>)
                : (v.kits || []).join(", ") || "—"}</td>
            </tr>))}
          </tbody>
        </table>
        {write && (
          <div className="form-row">
            <label className="small">Nowy pojazd <select value={nv.type} onChange={(e) => setNv({ ...nv, type: e.target.value })}>
              {VEHICLES.map((x) => <option key={x}>{x}</option>)}</select></label>
            <label className="small">oznaczenie <input value={nv.mark} maxLength={40} placeholder="np. 301[G]21" onChange={(e) => setNv({ ...nv, mark: e.target.value })} /></label>
            <button className="btn small" onClick={() => run(() => post("/api/readiness/vehicles", { unit_id: u.id, type: nv.type, mark: nv.mark || null }),
              "Dodano pojazd.")}>Dodaj</button>
          </div>)}
      </div>
      {msg && <p className="small" role="status">{msg}</p>}
    </div>
  );
}

// ================================================================== prewencja: karty obiektów
type Obj = { id: number; name: string; address: string | null; lat: number; lon: number; object_code: string | null; object_label?: string | null;
  floors: number | null; height_m?: number | null; persons: number | null; zl: string | null; pm?: boolean | null; status: string; source: string | null;
  substances: string[] | null; access?: string | null; hydrants?: string | null; connections?: string | null; cutoffs?: string | null;
  hazards?: string | null; phones?: { function: string; phone: string }[] | null; notes?: string | null; area_id?: string;
  next_planned?: string | null; open_findings?: number; inspections?: Insp[] };
type Finding = { text: string; due: string | null; fixed: boolean };
type Insp = { id: number; kind: string; planned: string | null; done: string | null; scope: string | null; status: string; findings: Finding[];
  parent_id: number | null };
const ZL = ["ZL I", "ZL II", "ZL III", "ZL IV", "ZL V"];
const INSP_KIND = ["planowa", "sprawdzająca", "doraźna"];
const INSP_STATUS = ["zaplanowana", "przeprowadzona", "zakończona"];
const CODES = Object.entries(PSP.obiekty);

function Objects() {
  const { areaId, params, go } = useApp();
  const { can } = useAuth();
  const write = can("objects");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const qs = STATIC ? "" : `${q ? `&q=${encodeURIComponent(q)}` : ""}${status ? `&status=${encodeURIComponent(status)}` : ""}`;
  const list = useLoad<Obj[]>(`/api/objects?area=${areaId}${qs}`);
  const dl = useLoad<any>(`/api/objects/deadlines?area=${areaId}`);
  const sel = params.get("obj");
  const [msg, setMsg] = useState<string | null>(null);
  const pick = (id: number | string | null) => go("sluzba", { params: { t: "obiekty", obj: id == null ? undefined : String(id) } });
  const reload = () => { list.reload(); dl.reload(); };
  const rows = (list.d || []).filter((o) => !STATIC || ((!q || o.name.toLowerCase().includes(q.toLowerCase())) && (!status || o.status === status)));
  const cand = () => { setMsg(null); post("/api/objects/candidates", { area: areaId })
    .then((r) => { setMsg(`Dodano ${r.added} kart „do weryfikacji” (szkoły, przedszkola, szpitale, DPS z OSM, zakłady Seveso).`); reload(); })
    .catch((e) => setMsg(String(e.message || e))); };
  return (
    <>
      <Deadlines d={dl.d} onPick={pick} />
      <div className="card">
        <h3>Karty operacyjne obiektów</h3>
        <p className="small muted">Karta zweryfikowana przy zdarzeniu (do 75 m) pokazuje się w karcie zdarzenia, a kod obiektu i kondygnacje
          wybierają wiersz wytycznych dysponowania i trafiają do pkt 8 Informacji ze zdarzenia. Telefony — dyżurne, wg funkcji, nie osób.</p>
        <div className="form-row">
          <label className="small">Szukaj <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="nazwa lub adres" /></label>
          <label className="small">Stan <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">wszystkie</option><option>zweryfikowana</option><option>do weryfikacji</option></select></label>
          {write && <button className="btn small primary" onClick={() => pick("nowa")}>Nowa karta</button>}
          {write && areaId !== "pl" && <button className="btn small" onClick={cand} title="Szkoły, przedszkola, szpitale, DPS z OSM i zakłady Seveso w obszarze">Kandydaci z OSM i Seveso</button>}
        </div>
        {msg && <p className="small" role="status">{msg}</p>}
        {list.err && (STATIC ? <p className="small demo-note">Wersja demonstracyjna: karty obiektów (kandydaci z OSM i Seveso „do weryfikacji”)
          tylko dla KP PSP w Kościerzynie — wybierz tę komendę, województwo pomorskie albo kraj.</p> : <p className="small login-err">{list.err}</p>)}
        {STATIC && !list.err && <p className="small demo-note">Wersja demonstracyjna: karty to kandydaci z OSM i Seveso „do weryfikacji” (bez danych z rozpoznania);
          zapisywanie, czynności i terminy działają na serwerze z kontami.</p>}
        <table className="table small">
          <thead><tr><th>obiekt</th><th>rodzaj (kod)</th><th>kond.</th><th>osób</th><th>stan</th><th>najbliższa czynność</th><th>nieprawidłowości</th></tr></thead>
          <tbody>{rows.map((o) => (
            <tr key={o.id} className={`clickable${String(o.id) === sel ? " on" : ""}`} onClick={() => pick(o.id)}>
              <td><b>{o.name}</b>{o.address && <><br /><span className="muted">{o.address}</span></>}</td>
              <td>{o.object_code ? <>{o.object_code} <span className="muted">{PSP.obiekty[o.object_code]}</span></> : "—"}</td>
              <td>{o.floors ?? "—"}</td><td>{o.persons ?? "—"}</td>
              <td><span className={`chip ${o.status === "zweryfikowana" ? "ok" : "todo"}`}>{o.status}</span>{o.source && o.source !== "ręcznie" && <span className="muted"> · {o.source}</span>}</td>
              <td>{date(o.next_planned)}</td>
              <td className={o.open_findings ? "sl-bad" : "muted"}>{o.open_findings || "—"}</td>
            </tr>))}
            {list.d && !rows.length && <tr><td colSpan={7} className="muted">Brak kart w obszarze{write ? " — dodaj kartę albo pobierz kandydatów z OSM i Seveso" : ""}.</td></tr>}
          </tbody>
        </table>
      </div>
      {sel && <ObjectCard key={sel} id={sel} write={write} onClose={() => pick(null)} onSaved={(o) => { reload(); if (o && sel === "nowa") pick(o.id); }} />}
    </>
  );
}

function Deadlines({ d, onPick }: { d: any; onPick: (id: number) => void }) {
  if (!d || (!d.planned.length && !d.findings.length)) return null;
  return (
    <div className="card">
      <h3>Terminy w ciągu {d.days} dni</h3>
      <div className="sl-cols">
        {d.planned.length > 0 && <div><h4>Zaplanowane czynności</h4><ul className="sl-list small">{d.planned.map((x: any) => (
          <li key={x.id} className="clickable" onClick={() => onPick(x.object_id)}><b>{x.name}</b> <span className="muted">{x.kind}</span>
            <span className={x.overdue ? "sl-bad" : ""}>{date(x.planned)}{x.overdue ? " (po terminie)" : ""}</span></li>))}</ul></div>}
        {d.findings.length > 0 && <div><h4>Nieprawidłowości do usunięcia</h4><ul className="sl-list small">{d.findings.map((x: any, i: number) => (
          <li key={i} className="clickable" onClick={() => onPick(x.object_id)}><b>{x.name}</b> <span>{x.text}</span>
            <span className={x.overdue ? "sl-bad" : ""}>{date(x.due)}{x.overdue ? " (po terminie)" : ""}</span></li>))}</ul></div>}
      </div>
    </div>
  );
}

const TEXTS: [keyof Obj, string, string][] = [
  ["access", "Drogi pożarowe, dojazd", "np. wjazd od ul. …, brama z kluczem w portierni"],
  ["hydrants", "Hydranty, punkty czerpania wody", "np. H1 DN80 przy wjeździe, zbiornik 100 m³ za budynkiem B"],
  ["connections", "Przyłącza (pion suchy, nawodnienie, SSP)", "np. nasada pionu suchego od strony …"],
  ["cutoffs", "Wyłączniki prądu i gazu", "np. przeciwpożarowy wyłącznik prądu przy wejściu głównym"],
  ["hazards", "Zagrożenia", "np. butle z tlenem, magazyn chemii"],
  ["notes", "Uwagi, plan działań", ""]];

function ObjectCard({ id, write, onClose, onSaved }: { id: string; write: boolean; onClose: () => void; onSaved: (o?: Obj) => void }) {
  const isNew = id === "nowa";
  const { area } = useApp();
  const o = useLoad<Obj>(isNew ? null : `/api/objects/${id}`);
  const [f, setF] = useState<Record<string, any> | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    if (isNew) setF({ name: "", address: "", lat: area.lat.toFixed(5), lon: area.lon.toFixed(5), object_code: "", floors: "", height_m: "", persons: "",
      zl: "", pm: false, substances: "", phones: [], status: "zweryfikowana" });
    else if (o.d) setF({ ...o.d, substances: (o.d.substances || []).join(", "), phones: o.d.phones || [] });
  }, [o.d, isNew]);
  if (!f) return o.err ? <div className="card"><p className="small login-err">{o.err}</p></div> : null;
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const n = (v: any) => (v === "" || v == null ? null : Number(v));
  const body = () => ({ name: f.name, address: f.address || null, object_code: f.object_code || null, floors: n(f.floors), height_m: n(f.height_m),
    persons: n(f.persons), zl: f.zl || null, pm: !!f.pm, substances: String(f.substances || "").split(/[,\s]+/).filter(Boolean),
    phones: (f.phones || []).filter((p: any) => p.function || p.phone), status: f.status,
    ...Object.fromEntries(TEXTS.map(([k]) => [k, f[k] || null])), ...(isNew ? { lat: Number(f.lat), lon: Number(f.lon) } : {}) });
  const save = () => { setMsg(null); (isNew ? post("/api/objects", body()) : post(`/api/objects/${id}`, body()))
    .then((r) => { setMsg("Zapisano kartę."); onSaved(r); if (!isNew) o.setD(r); }).catch((e) => setMsg(String(e.message || e))); };
  const remove = () => { if (!confirm(`Usunąć kartę „${f.name}”?`)) return;
    del(`/api/objects/${id}`).then(() => { onSaved(); onClose(); }).catch((e) => setMsg(String(e.message || e))); };
  const ro = !write;
  return (
    <div className="card sl-obj">
      <div className="sl-obj-head">
        <h3>{isNew ? "Nowa karta obiektu" : f.name}</h3>
        <button className="btn small" onClick={onClose}>Zamknij</button>
      </div>
      {!isNew && o.d?.status === "do weryfikacji" && <p className="small demo-note">Karta z kandydatów ({o.d.source}) — do weryfikacji
        w terenie. Dopóki nie jest zweryfikowana, nie wpływa na dysponowanie.</p>}
      <fieldset className="sl-form" disabled={ro}>
        <label>Nazwa <input value={f.name} maxLength={200} onChange={(e) => set("name", e.target.value)} /></label>
        <label>Adres <input value={f.address || ""} maxLength={200} onChange={(e) => set("address", e.target.value)} /></label>
        {isNew && <label>Położenie (szer., dł.) <span className="sl-pair">
          <input value={f.lat} inputMode="decimal" aria-label="szerokość" onChange={(e) => set("lat", e.target.value)} />
          <input value={f.lon} inputMode="decimal" aria-label="długość" onChange={(e) => set("lon", e.target.value)} /></span></label>}
        <label>Rodzaj obiektu (pkt 8 IzZ) <select value={f.object_code || ""} onChange={(e) => set("object_code", e.target.value)}>
          <option value="">—</option>{CODES.map(([c, l]) => <option key={c} value={c}>{c} — {l}</option>)}</select></label>
        <label>Kondygnacje <input type="number" min={0} value={f.floors ?? ""} onChange={(e) => set("floors", e.target.value)} /></label>
        <label>Wysokość [m] <input type="number" min={0} step="0.1" value={f.height_m ?? ""} onChange={(e) => set("height_m", e.target.value)} /></label>
        <label>Osób (maks.) <input type="number" min={0} value={f.persons ?? ""} onChange={(e) => set("persons", e.target.value)} /></label>
        <label>Kategoria ZL <select value={f.zl || ""} onChange={(e) => set("zl", e.target.value)}><option value="">—</option>
          {ZL.map((z) => <option key={z}>{z}</option>)}</select></label>
        <label className="sl-check"><input type="checkbox" checked={!!f.pm} onChange={(e) => set("pm", e.target.checked)} /> część PM (produkcyjno-magazynowa)</label>
        <label>Substancje (numery UN) <input value={f.substances} placeholder="np. 1072, 1965" onChange={(e) => set("substances", e.target.value)} /></label>
        {TEXTS.map(([k, l, ph]) => <label key={k} className="wide">{l}<textarea rows={2} maxLength={2000} value={(f[k] as string) || ""} placeholder={ph}
          onChange={(e) => set(k, e.target.value)} /></label>)}
        <div className="wide">
          <span className="small">Telefony dyżurne (funkcja, nie osoba)</span>
          {(f.phones as any[]).map((p, i) => (
            <div key={i} className="sl-pair">
              <input value={p.function} maxLength={60} placeholder="funkcja, np. portiernia" aria-label="funkcja"
                onChange={(e) => set("phones", f.phones.map((x: any, j: number) => (j === i ? { ...x, function: e.target.value } : x)))} />
              <input value={p.phone} maxLength={24} placeholder="+48 …" aria-label="telefon"
                onChange={(e) => set("phones", f.phones.map((x: any, j: number) => (j === i ? { ...x, phone: e.target.value } : x)))} />
              {write && <button className="btn small" onClick={() => set("phones", f.phones.filter((_: any, j: number) => j !== i))}>usuń</button>}
            </div>))}
          {write && <button className="btn small" onClick={() => set("phones", [...f.phones, { function: "", phone: "" }])}>+ telefon</button>}
        </div>
        <label>Stan karty <select value={f.status} onChange={(e) => set("status", e.target.value)}>
          <option>zweryfikowana</option><option>do weryfikacji</option></select></label>
      </fieldset>
      {write && <div className="row-btns">
        <button className="btn small primary" onClick={save}>{isNew ? "Utwórz kartę" : "Zapisz kartę"}</button>
        {!isNew && <button className="btn small danger" onClick={remove}>Usuń kartę</button>}
      </div>}
      {msg && <p className="small" role="status">{msg}</p>}
      {!isNew && o.d && <Inspections o={o.d} write={write} onSaved={(r) => { o.setD(r); onSaved(); }} />}
    </div>
  );
}

function Inspections({ o, write, onSaved }: { o: Obj; write: boolean; onSaved: (o: Obj) => void }) {
  const blank = { kind: "planowa", planned: "", done: "", status: "zaplanowana", scope: "", findings: [] as Finding[], parent_id: null as number | null };
  const [f, setF] = useState<any | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const save = () => { setMsg(null);
    const b = { kind: f.kind, status: f.status, scope: f.scope || null, parent_id: f.parent_id ?? null, planned: f.planned || null, done: f.done || null,
      findings: f.findings.filter((x: Finding) => x.text.trim()).map((x: Finding) => ({ text: x.text, due: x.due || null, fixed: !!x.fixed })) };
    (f.id ? post(`/api/inspections/${f.id}`, b) : post("/api/inspections", { ...b, object_id: o.id }))
      .then((r) => { setF(null); onSaved(r); }).catch((e) => setMsg(String(e.message || e))); };
  const ins = o.inspections || [];
  return (
    <div className="sl-insp">
      <h4>Czynności kontrolno-rozpoznawcze ({ins.length})</h4>
      <p className="small muted">Rozporządzenie MSWiA z 24.10.2005 r. w sprawie czynności kontrolno-rozpoznawczych (Dz.U. 2023 poz. 1493).
        Zakończenie czynności wymaga usunięcia nieprawidłowości — albo zaplanuj kontrolę sprawdzającą.</p>
      <table className="table small">
        <thead><tr><th>rodzaj</th><th>planowana</th><th>przeprowadzona</th><th>stan</th><th>zakres</th><th>nieprawidłowości</th><th /></tr></thead>
        <tbody>{ins.map((x) => (
          <tr key={x.id}>
            <td>{x.kind}</td><td>{date(x.planned)}</td><td>{date(x.done)}</td><td>{x.status}</td><td>{x.scope || "—"}</td>
            <td>{x.findings.length ? <ul className="sl-find">{x.findings.map((g, i) => <li key={i} className={g.fixed ? "fixed" : g.due && g.due < today() ? "sl-bad" : ""}>
              {g.fixed ? "✔ " : ""}{g.text}{g.due ? ` (do ${date(g.due)})` : ""}</li>)}</ul> : "—"}</td>
            <td>{write && <button className="btn small" onClick={() => setF({ ...x, planned: x.planned || "", done: x.done || "", scope: x.scope || "" })}>edytuj</button>}</td>
          </tr>))}
          {!ins.length && <tr><td colSpan={7} className="muted">Brak czynności.</td></tr>}
        </tbody>
      </table>
      {write && !f && <div className="row-btns">
        <button className="btn small" onClick={() => setF({ ...blank })}>+ czynność</button>
        {ins.some((x) => x.findings.some((g) => !g.fixed)) && <button className="btn small" onClick={() => {
          const p = ins.find((x) => x.findings.some((g) => !g.fixed))!;
          const due = p.findings.filter((g) => !g.fixed).map((g) => g.due).filter(Boolean).sort().pop() || "";
          setF({ ...blank, kind: "sprawdzająca", planned: due, parent_id: p.id, scope: "sprawdzenie usunięcia nieprawidłowości" });
        }}>+ kontrola sprawdzająca</button>}
      </div>}
      {f && (
        <div className="sl-insp-form">
          <label className="small">Rodzaj <select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}>{INSP_KIND.map((k) => <option key={k}>{k}</option>)}</select></label>
          <label className="small">Planowana <input type="date" value={f.planned} onChange={(e) => setF({ ...f, planned: e.target.value })} /></label>
          <label className="small">Przeprowadzona <input type="date" value={f.done} onChange={(e) => setF({ ...f, done: e.target.value })} /></label>
          <label className="small">Stan <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>{INSP_STATUS.map((k) => <option key={k}>{k}</option>)}</select></label>
          <label className="small wide">Zakres <input value={f.scope} maxLength={1000} onChange={(e) => setF({ ...f, scope: e.target.value })} placeholder="np. drogi pożarowe, hydranty, ewakuacja" /></label>
          <div className="wide small">Nieprawidłowości
            {f.findings.map((g: Finding, i: number) => (
              <div key={i} className="sl-pair">
                <input value={g.text} maxLength={400} aria-label="nieprawidłowość" onChange={(e) => setF({ ...f, findings: f.findings.map((x: Finding, j: number) => (j === i ? { ...x, text: e.target.value } : x)) })} />
                <input type="date" value={g.due || ""} aria-label="termin usunięcia" onChange={(e) => setF({ ...f, findings: f.findings.map((x: Finding, j: number) => (j === i ? { ...x, due: e.target.value || null } : x)) })} />
                <label className="sl-check"><input type="checkbox" checked={g.fixed} onChange={(e) => setF({ ...f, findings: f.findings.map((x: Finding, j: number) => (j === i ? { ...x, fixed: e.target.checked } : x)) })} /> usunięta</label>
              </div>))}
            <button className="btn small" onClick={() => setF({ ...f, findings: [...f.findings, { text: "", due: null, fixed: false }] })}>+ nieprawidłowość</button>
          </div>
          <div className="row-btns wide"><button className="btn small primary" onClick={save}>Zapisz czynność</button>
            <button className="btn small" onClick={() => { setF(null); setMsg(null); }}>Anuluj</button></div>
          {msg && <p className="small login-err wide" role="alert">{msg}</p>}
        </div>)}
    </div>
  );
}

// ================================================================== zestawienie dobowe
function Daily() {
  const { areaId, area } = useApp();
  const [day, setDay] = useState("");
  const [days, setDays] = useState(1);
  const [mode, setMode] = useState("real");
  const [zast, setZast] = useState("");
  const [print, setPrint] = useState(false);
  // demo: brak zdarzeń rzeczywistych — zestawienie z nagranych ćwiczeń (tryb ćwiczenia, liczone przez backend przy nagraniu)
  const ex = useLoad<{ id: string; title: string }[]>(STATIC ? "/api/live/index" : null);
  const [exId, setExId] = useState("");
  const exSel = exId || ex.d?.[0]?.id || "";
  const url = STATIC ? (exSel ? `/api/daily/exercise/${exSel}` : null)
    : `/api/daily?area=${areaId}&days=${days}&mode=${mode}${day ? `&day=${day}` : ""}${zast ? `&zastepy=${zast}` : ""}`;
  const { d, err } = useLoad<any>(url);
  return (
    <>
      <div className="card">
        <h3>Zestawienie dobowe</h3>
        <div className="form-row">
          {!STATIC && <label className="small">Doba <input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>}
          {STATIC ? <label className="small">Ćwiczenie <select value={exSel} onChange={(e) => setExId(e.target.value)}>
            {(ex.d || []).map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}</select></label>
            : <label className="small">Okres <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
              <option value={1}>doba</option><option value={7}>7 dni</option><option value={31}>31 dni</option></select></label>}
          {!STATIC && <label className="small">Tryb <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="real">rzeczywiste</option><option value="exercise">ćwiczenia</option></select></label>}
          {!STATIC && <label className="small" title="W dokumentach nie ma jednej wartości dla kraju — ustaw próg obowiązujący w komendzie">
            Próg zastępów do zameldowania <input type="number" min={1} max={99} value={zast} placeholder="brak" onChange={(e) => setZast(e.target.value)} /></label>}
          <button className="btn small" disabled={!d} onClick={() => setPrint(true)}>Wydruk / PDF</button>
        </div>
        {err && <p className="small login-err">{err}</p>}
        {STATIC && <p className="small demo-note">Wersja demonstracyjna nie ma zdarzeń rzeczywistych — zestawienie policzone przez backend
          z nagranego przebiegu ćwiczenia (tryb ćwiczenia, obszar ćwiczenia). Na serwerze: dowolna doba, okres do 31 dni i próg zastępów.</p>}
        {d && <DailyBody d={d} />}
      </div>
      {print && d && <DailyPrint d={d} areaName={area.name} onClose={() => setPrint(false)} />}
    </>
  );
}

function DailyBody({ d }: { d: any }) {
  const { go } = useApp();
  const c = d.casualties || {};
  const b = d.baseline;
  return (
    <>
      <p className="small muted">{d.days > 1 ? `${date(shift(d.day, 1 - d.days))} – ` : ""}{date(d.day)}
        {d.mode === "exercise" ? " · ćwiczenia" : ""} · zdarzenia z dziennika akcji Pożogi (nie z SWD PSP).</p>
      <div className="sl-kpis">
        <Kpi v={d.total} l="zdarzeń razem" />
        {["P", "MZ", "AF"].map((k) => <Kpi key={k} v={d.by_category[k] || 0} l={PSP.kategorie[k] || k}
          sub={b && k !== "AF" ? `średnio ${fmt(b[k], 1)} w ${d.days > 1 ? `${d.days} dni` : "dobie"} (KSRG ${b.years})` : undefined} />)}
        <Kpi v={c.ranni || 0} l="rannych" sub={c.ranni_dzieci ? `w tym dzieci: ${c.ranni_dzieci}` : undefined} />
        <Kpi v={c.smiertelni || 0} l="ofiar śmiertelnych" warn={(c.smiertelni || 0) > 0} sub={c.smiertelni_dzieci ? `w tym dzieci: ${c.smiertelni_dzieci}` : undefined} />
        <Kpi v={c.ewakuowani || 0} l="ewakuowanych" />
      </div>
      <h4>Do zameldowania wyżej ({d.report_up.length})</h4>
      <p className="small muted">Kryteria: P/BD, MZ/GlK, ofiara śmiertelna, działania długotrwałe (&gt; {d.long_h} h), ewakuacja
        {d.zastepy_threshold ? `, co najmniej ${d.zastepy_threshold} zastępów` : " (próg zastępów nieustawiony)"}.</p>
      {d.report_up.length ? (
        <table className="table small">
          <thead><tr><th>#</th><th>zdarzenie</th><th>klasa</th><th>stan</th><th>dlaczego</th></tr></thead>
          <tbody>{d.report_up.map((x: any) => (
            <tr key={x.id} className={STATIC ? "" : "clickable"} onClick={() => !STATIC && go("mapa", { params: { op: String(x.id) } })}>
              <td>{x.id}</td><td>{x.title} <span className="muted">· {new Date(x.created_at).toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "short" })}</span></td>
              <td>{x.size || "—"}</td><td>{x.status}</td><td>{x.why.join(", ")}</td></tr>))}</tbody>
        </table>) : <p className="small muted">Brak.</p>}
      <div className="sl-cols">
        <div><h4>Klasy wielkości</h4><Counts rows={Object.entries(d.by_size).map(([k, n]) => [k, n as number])} /></div>
        <div><h4>Rodzaje MZ</h4><Counts rows={d.by_mz.map((x: any) => [x.label, x.n])} /></div>
        <div><h4>Rodzaje zdarzeń</h4><Counts rows={d.by_kind.map((x: any) => [KINDS[x.kind] || x.label, x.n])} /></div>
      </div>
      <h4>Zdarzenia wg godziny zgłoszenia</h4>
      <Hours v={d.by_hour} />
      <div className="sl-cols">
        <div>
          <h4>Przyczyny (z Informacji ze zdarzenia)</h4>
          {d.by_cause.length ? <Counts rows={d.by_cause.map((x: any) => [`${x.category} · ${x.label}`, x.n])} />
            : <p className="small muted">Brak zatwierdzonych przyczyn.</p>}
        </div>
        <div>
          <h4>Czas dojazdu (zadysponowanie → na miejscu)</h4>
          {d.arrivals.length ? (
            <table className="table small">
              <thead><tr><th>gmina</th><th>dojazdów</th><th>mediana</th><th>maks.</th><th>≤ {d.arrival_min} min</th></tr></thead>
              <tbody>{d.arrivals.map((x: any) => (
                <tr key={x.area_id}><td>{x.name}</td><td>{x.n}</td><td>{fmt(x.median_min, 1)} min</td><td>{fmt(x.max_min, 1)} min</td>
                  <td className={x.within < 100 ? "sl-bad" : ""}>{x.within}%</td></tr>))}</tbody>
            </table>) : <p className="small muted">Brak zarejestrowanych przybyć na miejsce.</p>}
        </div>
      </div>
      {b && <p className="small muted">Tło: średnia liczba pożarów i MZ w obszarze w tym samym miesiącu lat {b.years} — {b.source}.</p>}
    </>
  );
}

function Counts({ rows }: { rows: [string, number][] }) {
  if (!rows.length) return <p className="small muted">—</p>;
  const max = Math.max(...rows.map(([, n]) => n));
  return (
    <ul className="sl-counts small">{rows.map(([k, n]) => (
      <li key={k}><span>{k}</span><span className="sl-bar" aria-hidden><i style={{ width: `${(100 * n) / max}%` }} /></span><b>{n}</b></li>))}</ul>
  );
}

/** 24 słupki: jedna seria, jedna barwa, wartość w podpowiedzi i w etykiecie nad niezerowym słupkiem. */
function Hours({ v }: { v: number[] }) {
  const max = Math.max(1, ...v);
  const W = 24 * 22, H = 90;
  return (
    <svg className="sl-hours" viewBox={`0 0 ${W} ${H + 28}`} role="img" aria-label={`Zdarzenia wg godziny: ${v.map((n, h) => (n ? `${h}:00 — ${n}` : "")).filter(Boolean).join(", ") || "brak"}`}>
      <line x1={0} x2={W} y1={H + 0.5} y2={H + 0.5} className="axis" />
      {v.map((n, h) => {
        const bh = (n / max) * (H - 14);
        return (
          <g key={h}>
            <title>{`${String(h).padStart(2, "0")}:00–${String(h).padStart(2, "0")}:59 — ${n}`}</title>
            <rect x={h * 22} y={0} width={22} height={H + 20} fill="transparent" />
            {n > 0 && <rect x={h * 22 + 4} y={H - bh} width={14} height={bh} rx={2} className="bar" />}
            {n > 0 && <text x={h * 22 + 11} y={H - bh - 3} textAnchor="middle" className="val">{n}</text>}
            {h % 3 === 0 && <text x={h * 22 + 11} y={H + 14} textAnchor="middle" className="tick">{h}</text>}
          </g>);
      })}
    </svg>
  );
}

function DailyPrint({ d, areaName, onClose }: { d: any; areaName: string; onClose: () => void }) {
  const c = d.casualties || {};
  const rows = useMemo(() => [...d.by_kind], [d]);
  return createPortal(
    <div className="print-wrap">
      <div className="print-toolbar no-print">
        <button className="btn primary" onClick={() => window.print()}>Drukuj / zapisz PDF</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
      </div>
      <div className="print-page">
        <div className="eyebrow">Zestawienie {d.days > 1 ? `za ${d.days} dni` : "dobowe"} · {areaName}{d.mode === "exercise" ? " · ĆWICZENIA" : ""}</div>
        <h1>Zestawienie zdarzeń — {date(d.day)}</h1>
        <p>Okres: {d.days > 1 ? `${date(shift(d.day, 1 - d.days))} – ` : ""}{date(d.day)} (doby 0:00–24:00 czasu polskiego). Źródło: dziennik akcji Pożoga (nie SWD PSP).</p>
        <h2>Liczby</h2>
        <p>Zdarzeń: <b>{d.total}</b> — pożary {d.by_category.P || 0}, miejscowe zagrożenia {d.by_category.MZ || 0}, alarmy fałszywe {d.by_category.AF || 0}.
          Ranni {c.ranni || 0}{c.ranni_dzieci ? ` (dzieci ${c.ranni_dzieci})` : ""}, ofiary śmiertelne {c.smiertelni || 0}, ewakuowani {c.ewakuowani || 0}.
          {d.baseline && ` Tło (KSRG ${d.baseline.years}, ten sam miesiąc): średnio ${fmt(d.baseline.P, 1)} P i ${fmt(d.baseline.MZ, 1)} MZ.`}</p>
        <p>Klasy wielkości: {Object.entries(d.by_size).map(([k, n]) => `${k} ${n}`).join(", ") || "—"}.
          Rodzaje: {rows.map((x: any) => `${KINDS[x.kind] || x.label} ${x.n}`).join(", ") || "—"}.</p>
        <h2>Do zameldowania wyżej</h2>
        {d.report_up.length ? <table className="table small"><thead><tr><th>#</th><th>zdarzenie</th><th>klasa</th><th>dlaczego</th></tr></thead>
          <tbody>{d.report_up.map((x: any) => <tr key={x.id}><td>{x.id}</td><td>{x.title}</td><td>{x.size || "—"}</td><td>{x.why.join(", ")}</td></tr>)}</tbody></table>
          : <p>Brak.</p>}
        <h2>Czas dojazdu</h2>
        {d.arrivals.length ? <table className="table small"><thead><tr><th>gmina</th><th>n</th><th>mediana</th><th>maks.</th><th>≤ {d.arrival_min} min</th></tr></thead>
          <tbody>{d.arrivals.map((x: any) => <tr key={x.area_id}><td>{x.name}</td><td>{x.n}</td><td>{fmt(x.median_min, 1)}</td><td>{fmt(x.max_min, 1)}</td><td>{x.within}%</td></tr>)}</tbody></table>
          : <p>Brak zarejestrowanych przybyć.</p>}
        <p className="small" style={{ marginTop: 18, color: "#666" }}>Wygenerowano {new Date().toLocaleString("pl-PL")}. Próg zastępów: {d.zastepy_threshold ?? "nieustawiony"}.</p>
      </div>
    </div>,
    document.body,
  );
}
