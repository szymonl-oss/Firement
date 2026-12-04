import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useLive, type Detail, type Report } from "./store";
import { PSP } from "./psp";
import SPEC from "./data/izz_pola.json";

/** Informacja ze zdarzenia (IzZ): pola wg „Zasad ewidencjonowania zdarzeń w SWD PSP” (2024) — wyliczone z akcji,
 *  odczytane z meldunków (AI) albo wpisane ręcznie; walidacja, zatwierdzenie, druk i CSV. To nie jest integracja z SWD-ST. */
type F = { k: string; pkt: string; label: string; type: string; opts?: string | Record<string, string> };
const FIELDS = (SPEC as { pola: F[] }).pola;
const GROUPS: [string, string[]][] = [
  ["Zdarzenie (pkt 2–8)", ["2", "4", "5", "8"]], ["Czasy (pkt 10)", ["10"]], ["Zgłoszenie (pkt 12–13)", ["12", "13"]],
  ["Siły (pkt 14)", ["14"]], ["Działania (pkt 16–21)", ["16", "17", "18", "19", "20", "21"]],
  ["Poszkodowani (pkt 22–24)", ["22", "23", "24"]], ["Wielkość, straty, przyczyna (pkt 25–29)", ["25", "26", "27", "28", "29"]],
  ["Kierowanie i opis (pkt 31–36)", ["31", "32", "33", "36"]],
];

function opts(f: F, cat: string | null): Record<string, string> {
  if (!f.opts) return {};
  if (typeof f.opts !== "string") return f.opts;
  if (f.opts === "przyczyny") return (PSP.przyczyny as any)[cat === "P" ? "P" : "MZ"] ?? {};
  return (PSP as any)[f.opts] ?? {};
}

const hm = (v: string) => (v && /^\d{4}-\d\d-\d\dT/.test(v) ? v.slice(0, 16).replace("T", " ") : v);

export function show(f: F, v: any, cat: string | null): string {
  if (v == null || v === "") return "";
  if (f.k === "p22") return `na terenie ${v.na_terenie}, w tym strażacy ${v.w_tym_strazacy}, przekazano ${v.przekazano}, ewakuowano ${v.ewakuowano}`;
  if (f.k === "p23") {
    const s = (x: any) => `ratownicy ${x.ratownicy} (strażacy ${x.w_tym_strazacy}), inne ${x.inne} (dzieci ${x.w_tym_dzieci})`;
    return `ranni: ${s(v.ranni)}; śmiertelni: ${s(v.smiertelni)}`;
  }
  if (f.k === "p24") return v.map((x: any) => `${x.code} ${x.age ?? "?"} l. ${x.sex ?? "?"} ${x.rodzaj}`).join("; ");
  if (f.type === "multi") return (v as string[]).map((x) => `${x} ${opts(f, cat)[x] ?? ""}`).join("; ");
  if (f.type === "select") return f.opts === "przyczyny" ? `${v} — ${opts(f, cat)[v] ?? ""}` : opts(f, cat)[v] ?? v;
  if (f.type === "bool") return v ? "tak" : "nie";
  if (f.type === "time") return hm(v);
  return String(v);
}

function Input({ f, v, cat, onChange, disabled }: { f: F; v: any; cat: string | null; onChange: (x: any) => void; disabled: boolean }) {
  if (f.type === "auto") return <span className="izz-auto">{show(f, v, cat) || <span className="muted">—</span>}</span>;
  if (f.type === "select") return <select value={v ?? ""} disabled={disabled} onChange={(e) => onChange(e.target.value || null)}>
    <option value="">—</option>{Object.entries(opts(f, cat)).map(([k, l]) => <option key={k} value={k}>{f.opts === "przyczyny" ? `${k} — ${l}` : l}</option>)}</select>;
  if (f.type === "multi") {
    const cur: string[] = v ?? [];
    return <details className="izz-multi"><summary className="small">{cur.length ? `${cur.length} wybrane: ${cur.join(", ")}` : "wybierz…"}</summary>
      <div className="izz-multi-list">{Object.entries(opts(f, cat)).map(([k, l]) => (
        <label key={k} className="small chk"><input type="checkbox" disabled={disabled} checked={cur.includes(k)}
          onChange={(e) => onChange(e.target.checked ? [...cur, k] : cur.filter((x) => x !== k))} /> {k}. {l}</label>))}</div></details>;
  }
  if (f.type === "bool") return <input type="checkbox" disabled={disabled} checked={!!v} onChange={(e) => onChange(e.target.checked)} />;
  if (f.type === "num") return <input type="number" min={0} step="any" disabled={disabled} value={v ?? ""} onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} />;
  if (f.type === "time") return <input type="datetime-local" disabled={disabled} value={v ? hm(v).replace(" ", "T") : ""} onChange={(e) => onChange(e.target.value || null)} />;
  if (f.type === "textarea") return <textarea rows={5} disabled={disabled} value={v ?? ""} onChange={(e) => onChange(e.target.value)} />;
  return <input type="text" disabled={disabled} value={v ?? ""} onChange={(e) => onChange(e.target.value)} />;
}

function PrintView({ r, onClose }: { r: Report; onClose: () => void }) {
  useEffect(() => { document.body.classList.add("printing"); return () => document.body.classList.remove("printing"); }, []);
  return createPortal(
    <div className="print-wrap">
      <div className="print-toolbar no-print">
        <button className="btn primary" onClick={() => window.print()}>Drukuj / zapisz PDF</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
      </div>
      <article className="print-page izz-print">
        <div className="print-label">Informacja ze zdarzenia · zdarzenie #{r.incident_id} · {r.status === "zatwierdzona" ? `zatwierdzona ${hm(r.approved_at || "")}` : "SZKIC"}</div>
        <h1>{r.title}</h1>
        <p className="small">{r.kind_label}. Pola zgodne z „Zasadami ewidencjonowania zdarzeń w SWD PSP” (2024) — to nie jest integracja z SWD-ST.</p>
        {GROUPS.map(([g, pkts]) => {
          const rows = FIELDS.filter((f) => pkts.includes(f.pkt)).map((f) => [f, show(f, r.values[f.k], r.category)] as const).filter(([, v]) => v);
          return rows.length ? (
            <section key={g}><h2>{g}</h2>
              <table className="izz-table"><colgroup><col className="c-pkt" /><col className="c-lbl" /><col /><col className="c-org" /></colgroup>
                <tbody>{rows.map(([f, v]) => <tr key={f.k}><td className="izz-pkt">{f.pkt}</td><td>{f.label}</td><td className="izz-val">{v}</td>
                  <td className="izz-org">{r.origin[f.k]}</td></tr>)}</tbody></table></section>) : null;
        })}
        {r.warnings.length > 0 && <section><h2>Uwagi kontroli</h2><ul>{r.warnings.map((w) => <li key={w}>{w}</li>)}</ul></section>}
      </article>
    </div>, document.body);
}

export function ReportSection({ d }: { d: Detail }) {
  const { source, canWrite, version, bump } = useLive();
  const [open, setOpen] = useState(false);
  const [r, setR] = useState<Report | null>(null);
  const [edit, setEdit] = useState<Record<string, any>>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [print, setPrint] = useState(false);
  const src = source.report;
  useEffect(() => {
    if (!open || !src) return;
    src.get(d.id).then((x) => { setR(x); setMsg(null); }).catch((e) => setMsg(String(e?.message || e)));
  }, [open, d.id, version, src, d.log.length]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!src) return null;
  const write = canWrite;
  const dirty = Object.keys(edit).length > 0;
  const run = async (f: () => Promise<Report>) => {
    setBusy(true); setMsg(null);
    try { setR(await f()); setEdit({}); bump(); } catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
  };
  const val = (k: string) => (k in edit ? edit[k] : r?.values[k]);
  return (
    <details className="izz" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>Informacja ze zdarzenia (IzZ){r && <> <span className={`chip izz-st ${r.status === "zatwierdzona" ? "ok" : ""}`}>{r.status}</span>
        {r.errors.length > 0 && <span className="small muted"> · błędy: {r.errors.length}</span>}</>}</summary>
      {!r ? <p className="small muted">{msg || "…"}</p> : (
        <div className="izz-body">
          {r.errors.length > 0 && <ul className="small izz-err" role="alert">{r.errors.map((x) => <li key={x}>{x}</li>)}</ul>}
          {r.warnings.length > 0 && <ul className="small izz-warn">{r.warnings.map((x) => <li key={x}>{x}</li>)}</ul>}
          {GROUPS.map(([g, pkts]) => (
            <fieldset key={g} className="izz-group"><legend className="small">{g}</legend>
              {FIELDS.filter((f) => pkts.includes(f.pkt)).map((f) => (
                <label key={f.k} className={`small izz-field t-${f.type}`}>
                  <span className="izz-lbl">{f.pkt}. {f.label}
                    {r.origin[f.k] && !(f.k in edit) && <span className={`izz-o o-${r.origin[f.k].startsWith("z meldunku") ? "ai" : r.origin[f.k] === "ręcznie" ? "man" : "auto"}`}>{r.origin[f.k]}</span>}</span>
                  <Input f={f} v={val(f.k)} cat={r.category} disabled={!write || busy} onChange={(x) => setEdit((e) => ({ ...e, [f.k]: x }))} />
                </label>))}
            </fieldset>))}
          {msg && <p className="small err" role="alert">{msg}</p>}
          <div className="row-btns izz-actions">
            {write && <button className="btn small" disabled={busy || !dirty} onClick={() => run(() => src.save(d.id, edit))}>Zapisz szkic</button>}
            {write && <button className="btn small primary" disabled={busy || dirty || r.errors.length > 0 || r.status === "zatwierdzona"}
              title={r.errors.length ? "Najpierw popraw błędy" : dirty ? "Najpierw zapisz zmiany" : ""}
              onClick={() => run(() => src.approve(d.id))}>Zatwierdź IzZ</button>}
            <button className="btn small" onClick={() => setPrint(true)}>Drukuj</button>
            {src.csv && <a className="btn small" href={src.csv(d.id)} download>CSV</a>}
          </div>
          <p className="small muted">Pola zgodne z „Zasadami ewidencjonowania zdarzeń w SWD PSP” (2024) — to nie jest integracja z SWD-ST.
            „z meldunku (AI)” to odczyt z meldunków do sprawdzenia; wpis ręczny ma pierwszeństwo, zatwierdza człowiek.</p>
          {print && <PrintView r={{ ...r, values: { ...r.values, ...edit } }} onClose={() => setPrint(false)} />}
        </div>
      )}
    </details>
  );
}
