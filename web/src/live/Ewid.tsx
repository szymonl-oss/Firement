import React, { useEffect, useState } from "react";
import { useLive, type Detail } from "./store";
import { PSP, PARAM_LABEL, sizeClass, type Ewid } from "./psp";

/** Ewidencja zdarzenia (Zasady ewidencjonowania SWD PSP 2024): rodzaj P/MZ/AF, podrodzaj, rodzaje zagrożenia MZ,
 *  parametry wielkości — z wyliczoną klasą (P/M…P/BD, MZ/M…MZ/GlK) i parametrem, który o niej zdecydował. */
const P_PARAMS = ["area_m2", "volume_m3", "area_ha", "streams"];
const MZ_PARAMS = ["fatalities", "zrm", "zastepy", "sgr"];
const CAT_TITLE: Record<string, string> = { P: "Pożar", MZ: "Miejscowe zagrożenie", AF: "Alarm fałszywy" };

export function SizeChip({ e }: { e?: Ewid }) {
  if (!e) return null;
  return (
    <span className={`chip ewid-chip cat-${e.category ?? "x"}`} title={e.size ? `${e.size.label}: ${e.size.why}` : e.label}>
      {e.size ? <b>{e.size.class}</b> : <b>{e.category}</b>}{e.label ? ` · ${e.label.replace(/^(P|MZ|AF) · /, "")}` : ""}
    </span>
  );
}

export function EwidSection({ d, act, busy, closed }: { d: Detail; act: (f: () => Promise<Detail>) => void; busy: boolean; closed: boolean }) {
  const { source, canWrite } = useLive();
  const e = d.ewid;
  const [cat, setCat] = useState(e?.category ?? "MZ");
  const [sub, setSub] = useState(e?.subtype ?? "");
  const [mz, setMz] = useState<string[]>(e?.mz_types ?? []);
  const [af, setAf] = useState(e?.af_type ?? "");
  const [par, setPar] = useState<Record<string, any>>(e?.params ?? {});
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!e) return;
    setCat(e.category ?? "MZ"); setSub(e.subtype ?? ""); setMz(e.mz_types); setAf(e.af_type ?? ""); setPar(e.params ?? {});
  }, [d.id, JSON.stringify(e)]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!e) return null;
  const write = canWrite && !!source.ewid && !closed;
  const preview = sizeClass(cat, { ...e.auto, ...Object.fromEntries(Object.entries(par).filter(([, v]) => v !== "" && v != null)) });
  const keys = cat === "P" ? P_PARAMS : cat === "MZ" ? MZ_PARAMS : [];
  const save = () => act(() => source.ewid!(d.id, {
    category: cat, subtype: cat === "AF" ? null : sub || null, mz_types: cat === "MZ" ? mz : [], af_type: cat === "AF" ? af || null : null,
    params: Object.fromEntries([...P_PARAMS, ...MZ_PARAMS, "limited", "battalion", "object_code", "floors", "persons"]
      .map((k) => [k, par[k] === undefined ? null : par[k]])) }));
  const setP = (k: string, v: any) => setPar((x) => ({ ...x, [k]: v }));
  return (
    <details className="ewid" open={open} onToggle={(ev) => setOpen((ev.target as HTMLDetailsElement).open)}>
      <summary><span className="ewid-sum">Rodzaj i wielkość: <SizeChip e={e} />
        {e.size && <span className="small muted"> — {e.size.why}</span>}</span></summary>
      <div className="ewid-form">
        <div className="seg" role="group" aria-label="Rodzaj zdarzenia">
          {(["P", "MZ", "AF"] as const).map((c) => <button key={c} className={cat === c ? "on" : ""} aria-pressed={cat === c} disabled={!write}
            onClick={() => { setCat(c); if (c !== e.category) setSub(""); }}>{CAT_TITLE[c]}</button>)}
        </div>
        {cat === "AF" ? (
          <label className="small">Podtyp alarmu fałszywego <select value={af} disabled={!write} onChange={(x) => setAf(x.target.value)}>
            <option value="">— wybierz —</option>{Object.entries(PSP.af_typy).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        ) : (
          <label className="small">Podrodzaj <select value={sub} disabled={!write} onChange={(x) => setSub(x.target.value)}>
            <option value="">—</option>{Object.entries(PSP.podrodzaje[cat as "P" | "MZ"]).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        )}
        {cat === "MZ" && (
          <fieldset className="ewid-mz"><legend className="small">Rodzaj zagrożenia (można łączyć)</legend>
            {Object.entries(PSP.rodzaje_mz).map(([k, v]) => (
              <label key={k} className="small"><input type="checkbox" disabled={!write} checked={mz.includes(k)}
                onChange={(x) => setMz((m) => (x.target.checked ? [...m, k] : m.filter((t) => t !== k)))} /> {v}</label>))}
          </fieldset>
        )}
        {keys.length > 0 && (
          <div className="ewid-params">
            {keys.map((k) => (
              <label key={k} className="small">{PARAM_LABEL[k]}
                <input type="number" min={0} step="any" disabled={!write} value={par[k] ?? ""}
                  placeholder={e.auto[k] != null ? `${e.auto[k]} (z akcji)` : ""} onChange={(x) => setP(k, x.target.value === "" ? null : Number(x.target.value))} />
              </label>))}
            {cat === "MZ" && <>
              <label className="small chk"><input type="checkbox" disabled={!write} checked={!!par.limited} onChange={(x) => setP("limited", x.target.checked || null)} />
                ograniczony zakres (rozpoznanie, zabezpieczenie)</label>
              <label className="small chk"><input type="checkbox" disabled={!write} checked={!!par.battalion} onChange={(x) => setP("battalion", x.target.checked || null)} />
                siły ≥ batalionu pod jednym KDR</label>
            </>}
          </div>
        )}
        <label className="small">Kod obiektu <select value={par.object_code ?? ""} disabled={!write} onChange={(x) => setP("object_code", x.target.value || null)}>
          <option value="">—</option>{Object.entries(PSP.obiekty).map(([k, v]) => <option key={k} value={k}>{k} — {v}</option>)}</select></label>
        <p className="small ewid-preview" aria-live="polite">{preview ? <>Wielkość: <b>{preview.class}</b> ({preview.label}) — {preview.why}</>
          : cat === "AF" ? "Alarm fałszywy — bez wielkości." : "Podaj parametry, żeby ustalić wielkość."}
          {cat === "P" && <span className="muted"> Prądy gaśnicze liczą się tylko, gdy nie da się zastosować powierzchni ani kubatury.</span>}</p>
        {write && <button className="btn small primary" disabled={busy || (cat === "AF" && !af)} onClick={save}>Zapisz ewidencję</button>}
        <p className="small muted">Kryteria wg „Zasad ewidencjonowania zdarzeń w SWD PSP” (2024). Zastępy jednocześnie liczone z dysponowania;
          wartość wpisana ręcznie ma pierwszeństwo.</p>
      </div>
    </details>
  );
}
