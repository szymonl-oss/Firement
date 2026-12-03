import React, { useEffect, useState } from "react";
import { get, post, del, fmt, pct, STATIC, LC_COLORS, RISK_COLORS, RISK_NAMES } from "./api";
import { BarChart, HBar, LineChart } from "./charts";
import { useAuth } from "./auth";

/* ---------------------------------------------------------------- uwagi analityka */

const FB_LABELS: [string, string, string][] = [
  ["industrial", "Przemysł / źródło stałe", "Komórki trafią do maski, przyszłe wykrycia w tym miejscu będą odfiltrowane."],
  ["not_fire", "Fałszywy alarm", "Wykrycia zostaną wyłączone z analizy (jednorazowo)."],
  ["confirmed_fire", "Potwierdzony pożar", "Etykieta prawdy do walidacji modelu (np. meldunek PSP)."],
  ["landcover", "Popraw klasę terenu", "Nadpisuje klasę z WorldCover."],
];
const LANDCOVERS = ["las", "las/mozaika", "łąki/nieużytki", "uprawy", "mozaika rolna", "torfowisko/mokradło", "zabudowa"];

export function FeedbackBox({ type, id, onChanged }: { type: "incident" | "grid_cell"; id: string; onChanged?: () => void }) {
  const [label, setLabel] = useState<string | null>(null);
  const [lc, setLc] = useState("las");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [hist, setHist] = useState<any[]>([]);
  const load = () => { if (!STATIC) get(`/api/feedback?object_type=${type}&object_id=${id}`).then(setHist).catch(() => setHist([])); };
  useEffect(() => { setLabel(null); setMsg(null); setComment(""); load(); }, [type, id]);
  const options = FB_LABELS.filter(([k]) => type === "incident" || k === "industrial" || k === "not_fire");
  const canFb = useAuth().can("feedback");

  if (STATIC) {
    return (
      <section>
        <h3>Uwagi analityka</h3>
        <p className="muted small">W wersji z serwerem analityk może oznaczyć incydent jako źródło przemysłowe, fałszywy alarm, potwierdzony pożar
          albo poprawić klasę terenu. Uwagi od razu zmieniają maskę i incydenty. Wersja demonstracyjna jest tylko do odczytu.</p>
      </section>
    );
  }
  if (!canFb) {
    return <section><h3>Uwagi analityka</h3><p className="muted small">Uwagi (źródło przemysłowe, fałszywy alarm, potwierdzony pożar)
      wpisują analitycy i dyżurni — Twoja rola ma tylko odczyt.</p></section>;
  }
  const submit = async () => {
    if (!label) return;
    setBusy(true); setMsg(null);
    try {
      const r = await post("/api/feedback", { object_type: type, object_id: id, label, comment: comment || null,
        landcover: label === "landcover" ? lc : null });
      setMsg(`Zapisano: ${r.effect}.`);
      setLabel(null); setComment(""); load(); onChanged?.();
    } catch (e: any) { setMsg(`Błąd: ${e.message}`); }
    setBusy(false);
  };
  return (
    <section>
      <h3>Uwagi analityka</h3>
      <div className="fb-options">
        {options.map(([k, name, hint]) => (
          <button key={k} className={label === k ? "on" : ""} onClick={() => setLabel(label === k ? null : k)} title={hint}>{name}</button>
        ))}
      </div>
      {label && (
        <div className="fb-form">
          <p className="muted small">{options.find(([k]) => k === label)?.[2]}</p>
          {label === "landcover" && (
            <select value={lc} onChange={(e) => setLc(e.target.value)}>{LANDCOVERS.map((l) => <option key={l}>{l}</option>)}</select>
          )}
          <textarea placeholder="Komentarz (opcjonalnie): źródło informacji, nr meldunku…" value={comment} maxLength={1000}
            onChange={(e) => setComment(e.target.value)} />
          <button className="primary" disabled={busy} onClick={submit}>{busy ? "Zapisywanie…" : "Zapisz uwagę"}</button>
        </div>
      )}
      {msg && <p className="small">{msg}</p>}
      {hist.length > 0 && (
        <ul className="fb-hist">
          {hist.map((h) => (
            <li key={h.id} className={h.revoked_at ? "revoked" : ""}>
              <b>{h.label_name}</b>{h.landcover ? ` → ${h.landcover}` : ""} · {h.created_at.slice(0, 16).replace("T", " ")}
              {h.comment && <div className="muted small">{h.comment}</div>}
              {!h.revoked_at && <button className="link" onClick={async () => { await del(`/api/feedback/${h.id}`); load(); onChanged?.(); }}>cofnij</button>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- Sentinel-2 */

const SEV_COLORS: Record<string, string> = {
  "niska": "#8b93a1", "umiarkowanie niska": "#f2d15c", "umiarkowanie wysoka": "#f08c2a", "wysoka": "#d92b3a",
};

export function BurnedBox({ incidentId, footprint, onGeom }: { incidentId: string; footprint: number; onGeom?: (g: any | null) => void }) {
  const [b, setB] = useState<any>(undefined);
  useEffect(() => {
    let live = true;
    setB(undefined);
    get(`/api/burned/${incidentId}`).then((r) => { if (!live) return; setB(r); onGeom?.(r?.geom || null); })
      .catch(() => { if (live) { setB(null); onGeom?.(null); } });
    return () => { live = false; onGeom?.(null); };
  }, [incidentId]);
  if (b === undefined) return null;
  if (b === null || !["ok", "uncertain_cropland", "cloudy"].includes(b.status)) {
    return (
      <section>
        <h3>Spalona powierzchnia (Sentinel-2)</h3>
        <p className="muted small">{b?.status === "no_scenes" ? "Brak bezchmurnych scen Sentinel-2 przed i po pożarze."
          : "Analiza dNBR jest liczona dla incydentów od 100 ha śladu (od 2017 r.)."}</p>
      </section>
    );
  }
  const sev = typeof b.severity_share === "string" ? JSON.parse(b.severity_share) : b.severity_share || {};
  const burned = Object.keys(SEV_COLORS).filter((k) => sev[k] != null).map((k) => [k, +sev[k]] as [string, number]);
  const total = burned.reduce((s, [, v]) => s + v, 0) || 1;
  return (
    <section>
      <h3>Spalona powierzchnia (Sentinel-2)</h3>
      <div className="stat-row three">
        <div className="stat"><div className="stat-val">{fmt(b.burned_ha_low)} ha</div><div className="stat-label">spalone (dNBR ≥ 0,10)</div></div>
        <div className="stat"><div className="stat-val">{fmt(b.burned_ha)} ha</div><div className="stat-label">ciężkość ≥ umiark. (≥ 0,27)</div></div>
        <div className="stat"><div className="stat-val">{fmt(footprint)} ha</div><div className="stat-label">ślad wykryć VIIRS</div></div>
      </div>
      <div className="sevbar" role="img" aria-label="Udział klas ciężkości">
        {burned.map(([k, v]) => <span key={k} style={{ width: `${(v / total) * 100}%`, background: SEV_COLORS[k] }} title={`${k}: ${fmt(v)} ha`} />)}
      </div>
      <div className="legend">{burned.map(([k, v]) => <span key={k}><i style={{ background: SEV_COLORS[k] }} />{k} {pct(v / total)}</span>)}</div>
      <p className="muted small">
        Mozaika scen sprzed pożaru (od {b.pre_date}) i po nim (do {b.post_date}); pikseli bez chmur {pct(b.valid_share)}. Obrys spalenizny na mapie (różowy).
        {b.status === "uncertain_cropland" && " Teren rolniczy: żniwa i orka też obniżają NBR, więc wynik jest niepewny."}
        {b.status === "cloudy" && " Duże zachmurzenie: część obszaru bez danych."}
      </p>
    </section>
  );
}

/* ---------------------------------------------------------------- subskrypcje */

export function SubscribeBox({ areaId, areaName, defaultTopic }: { areaId: string; areaName: string; defaultTopic?: "incident" | "delta" }) {
  const [subs, setSubs] = useState<any[]>([]);
  const [open, setOpen] = useState(false);
  const [channel, setChannel] = useState<"email" | "webhook">("email");
  const [target, setTarget] = useState("");
  const [sev, setSev] = useState("średni");
  const [nearB, setNearB] = useState(false);
  const [topic, setTopic] = useState<"incident" | "delta">(defaultTopic ?? "incident");
  const [minLevel, setMinLevel] = useState(3);
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => { if (!STATIC) get(`/api/subscriptions?area_id=${areaId}`).then(setSubs).catch(() => setSubs([])); };
  useEffect(() => { setOpen(false); setMsg(null); load(); }, [areaId]);
  const auth = useAuth();
  if (!STATIC && !auth.can("subscriptions")) {
    return <section><h3>Alerty</h3><p className="muted small">Subskrypcje alertów zakładają dyżurni i analitycy — Twoja rola ma tylko odczyt.</p></section>;
  }
  if (STATIC) {
    return <section><h3>Alerty</h3><p className="muted small">W wersji z serwerem można subskrybować alerty dla tej jednostki
      (e-mail lub webhook, np. Slack/Teams) przy każdym nowym incydencie albo nowej rekomendacji wyprzedzającej Delta. Wersja demonstracyjna jest tylko do odczytu.</p></section>;
  }
  const save = async () => {
    setMsg(null);
    try {
      await post("/api/subscriptions", { area_id: areaId, channel, target, min_severity: sev, near_buildings: nearB, topic, min_level: minLevel });
      setOpen(false); setTarget(""); load(); setMsg("Subskrypcja zapisana.");
    } catch (e: any) { setMsg(`Błąd: ${e.message}`); }
  };
  return (
    <section>
      <h3>Alerty dla: {areaName}</h3>
      {subs.map((s) => (
        <div key={s.id} className="sub-row">
          <span>{s.channel === "email" ? "✉" : "⇢"} {s.target} · {s.topic === "delta"
            ? `Delta: rekomendacje od poziomu ${["", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"][s.min_level]}`
            : `incydenty od „${s.min_severity}”${s.near_buildings ? " · przy zabudowie" : ""}`} · wysłano {s.sent}</span>
          <span>
            <button className="link" onClick={async () => { const r = await post(`/api/subscriptions/${s.id}/test`, {}); setMsg(`Test: ${r.status} (${r.detail})`); }}>test</button>
            <button className="link" onClick={async () => { await del(`/api/subscriptions/${s.id}`); load(); }}>usuń</button>
          </span>
        </div>
      ))}
      {!open ? <button onClick={() => setOpen(true)}>+ Subskrybuj alerty</button> : (
        <div className="fb-form">
          <div className="seg">
            {(["email", "webhook"] as const).map((c) => <button key={c} className={channel === c ? "on" : ""} onClick={() => setChannel(c)}>{c === "email" ? "e-mail" : "webhook"}</button>)}
          </div>
          <div className="seg">
            <button className={topic === "incident" ? "on" : ""} onClick={() => setTopic("incident")}>nowe incydenty (pożary)</button>
            <button className={topic === "delta" ? "on" : ""} onClick={() => setTopic("delta")}>rekomendacje Delta (72 h)</button>
          </div>
          <input placeholder={channel === "email" ? "adres e-mail" : "https://… (Slack, Teams, n8n, własny system)"} value={target}
            onChange={(e) => setTarget(e.target.value)} />
          {topic === "incident" ? (
            <>
              <label className="small">Minimalna ważność:{" "}
                <select value={sev} onChange={(e) => setSev(e.target.value)}>{["niski", "średni", "wysoki", "bardzo wysoki"].map((x) => <option key={x}>{x}</option>)}</select>
              </label>
              <label className="toggle small"><input type="checkbox" checked={nearB} onChange={() => setNearB(!nearB)} />tylko przy zabudowie (≥ 200 budynków w 2 km)</label>
            </>
          ) : (
            <label className="small">Od poziomu zagrożenia:{" "}
              <select value={minLevel} onChange={(e) => setMinLevel(+e.target.value)}>
                {[[2, "umiarkowane"], [3, "wysokie"], [4, "bardzo wysokie"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
              <span className="muted"> — nowe rekomendacje dla komend w tym obszarze (tylko stan rzeczywisty, bez ćwiczeń); powtórka tej samej najwcześniej po 3 dniach lub przy wzroście poziomu.</span>
            </label>
          )}
          <button className="primary" onClick={save} disabled={!target}>Zapisz</button>
        </div>
      )}
      {msg && <p className="small">{msg}</p>}
    </section>
  );
}

/* ---------------------------------------------------------------- analityka: walidacja i Sentinel-2 */

export function ValidationCard() {
  const [v, setV] = useState<any>(null);
  useEffect(() => { get("/api/stats/validation").then(setV).catch(() => setV(null)); }, []);
  if (!v?.available) return null;
  const f = v.groups.forest, o = v.groups.open;
  const idx = (rows: any[], key: string) => { const m = rows.reduce((s, r) => s + r[key], 0) / rows.length || 1; return rows.map((r) => r[key] / m * 100); };
  const fg = idx(f.national, "gus_n"), fs = idx(f.national, "sat_n"), og = idx(o.national, "gus_n"), os = idx(o.national, "sat_n");
  const series = f.national.map((r: any, k: number) => ({ year: r.year, fg: fg[k], fs: fs[k], og: og[k], os: os[k] }));
  return (
    <div className="card wide">
      <h3>Wiarygodność: satelita a oficjalna statystyka (GUS, dane PSP i LP), {v.years.join("–")}</h3>
      <p className="muted small">Ile pożarów widać z orbity i czy satelita oddaje zmienność między latami. Satelita wykrywa mały ułamek
        zdarzeń (głównie te większe), ale lata z dużą liczbą pożarów są dobrze rozpoznawane.</p>
      <div className="stat-row four">
        <div className="stat"><div className="stat-val">{pct(f.detect_ratio, 1)}</div><div className="stat-label">pożarów lasów widocznych z orbity ({fmt(f.sat_n)} z {fmt(f.gus_n)})</div></div>
        <div className="stat"><div className="stat-val">{fmt(f.rho_years, 2)}</div><div className="stat-label">korelacja rang lat: lasy</div></div>
        <div className="stat"><div className="stat-val">{pct(o.detect_ratio, 1)}</div><div className="stat-label">pożarów upraw, łąk i nieużytków ({fmt(o.sat_n)} z {fmt(o.gus_n)})</div></div>
        <div className="stat"><div className="stat-val">{fmt(o.rho_years, 2)}</div><div className="stat-label">korelacja rang lat: tereny otwarte</div></div>
      </div>
      <div className="two-col">
        <div>
          <h4>Lasy: indeks liczby pożarów (średnia = 100)</h4>
          <LineChart data={series} x="year" refLines={[{ y: 100, label: "średnia" }]}
            series={[{ key: "fg", label: "GUS", color: "#338ced" }, { key: "fs", label: "satelita", color: "#f28c3e" }]} />
        </div>
        <div>
          <h4>Tereny otwarte: indeks liczby pożarów (średnia = 100)</h4>
          <LineChart data={series} x="year" refLines={[{ y: 100, label: "średnia" }]}
            series={[{ key: "og", label: "GUS", color: "#338ced" }, { key: "os", label: "satelita", color: "#f28c3e" }]} />
        </div>
      </div>
      <div className="two-col">
        <div>
          <h4>Wykrywalność pożarów lasów wg województw</h4>
          <HBar rows={f.by_woj} label="name" value="ratio" color="#0aac23" format={(x) => pct(x, 1)} />
        </div>
        <div>
          <h4>Przyczyny pożarów lasów (GUS)</h4>
          <HBar rows={Object.entries(v.forest_causes).map(([k, x]) => ({ k: CAUSES[k] || k, x })).sort((a: any, b: any) => b.x - a.x)}
            label="k" value="x" color="#9887ef" format={(x) => pct(x, 1)} />
          <p className="muted small">Pozostałe przyczyny (wady urządzeń, transport, inne) dopełniają do 100%. Wyładowania to poniżej 1%:
            pożary w Polsce są niemal wyłącznie antropogeniczne, co uzasadnia cechy kalendarzowe i historyczne w modelu.</p>
        </div>
      </div>
    </div>
  );
}
const CAUSES: Record<string, string> = { arson: "podpalenia", unknown: "nieustalone", adults: "nieostrożność dorosłych", lightning: "wyładowania atmosferyczne" };

export function BurnedCard() {
  const [b, setB] = useState<any>(null);
  useEffect(() => { get("/api/stats/burned").then(setB).catch(() => setB(null)); }, []);
  if (!b || !b.incidents?.length) return null;
  const rows = Object.entries(b.by_landcover as Record<string, any>).map(([k, g]) => ({ k, ratio: g.burned / g.footprint, n: g.n }))
    .filter((r) => r.n >= 3).sort((a, c) => c.ratio - a.ratio);
  return (
    <div className="card">
      <h3>Spalona powierzchnia z Sentinel-2 a ślad wykryć</h3>
      <p className="muted small">dNBR dla {fmt(b.status.ok || 0)} incydentów ≥ 100 ha od 2017 r. (bez chmur). Ślad VIIRS (piksel 375 m)
        zawyża powierzchnię małych pożarów i zaniża słabo widoczne. Stosunek spalonej powierzchni do śladu wg terenu:</p>
      <HBar rows={rows} label="k" value="ratio" color="#e24d8b" format={(x) => `${fmt(x, 2)}×`} />
      <table className="table small">
        <thead><tr><th>Incydent</th><th>Teren</th><th>Ślad</th><th>Spalone S2</th></tr></thead>
        <tbody>{b.incidents.filter((r: any) => r.status === "ok").slice(0, 8).map((r: any) => (
          <tr key={r.incident_id}><td>{r.d} · {r.gmina || "—"}</td><td>{r.landcover}</td><td>{fmt(r.footprint_ha)} ha</td><td>{fmt(r.burned_ha)} ha</td></tr>
        ))}</tbody>
      </table>
    </div>
  );
}

/* ---------------------------------------------------------------- raport jednostki */

const MONTHS = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"];

export function ReportView({ unitId, onClose, onOpenIncident }: { unitId: string; onClose: () => void; onOpenIncident: (id: string) => void }) {
  const [r, setR] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setR(null); setErr(null); get(`/api/report/unit/${unitId}`).then(setR).catch((e) => setErr(e.message)); }, [unitId]);
  if (err) return <div className="report"><p>Raport niedostępny: {err}</p><button onClick={onClose}>Wróć</button></div>;
  if (!r) return <div className="report"><p>Przygotowywanie raportu…</p></div>;
  const u = r.unit, t = r.totals, tr = r.terrain;
  const months = MONTHS.map((m, k) => ({ m, n: r.monthly.find((x: any) => x.month === k + 1)?.n || 0 }));
  const peakMonth = months.reduce((a, b) => (b.n > a.n ? b : a), months[0]);
  const fc = r.forecast;
  const worst = fc.reduce((a: any, b: any) => (b.p_max > (a?.p_max ?? -1) ? b : a), null);
  return (
    <div className="report">
      <div className="report-bar no-print">
        <button onClick={onClose}>← Mapa</button>
        <button className="primary" onClick={() => window.print()}>Drukuj / zapisz PDF</button>
      </div>
      <article>
        <header>
          <div className="eyebrow">Pożoga · raport dla jednostki · {r.generated}</div>
          <h1>{u.name}</h1>
          <p className="muted">{u.level_name} · {fmt(u.km2)} km² · dane satelitarne NASA FIRMS 2012–{r.generated.slice(0, 4)}, pogoda IMGW, model Pożoga</p>
        </header>
        <section className="summary">
          <p>
            Od 2012 r. na terenie jednostki satelity zarejestrowały <b>{fmt(t.n)} incydentów</b> pożarowych o łącznym śladzie <b>{fmt(t.ha)} ha</b>
            {t.forest ? <>, w tym <b>{fmt(t.forest)}</b> w lesie</> : null}. Pożary wystąpiły w <b>{t.years_with_fire}</b> z 14 lat,
            najczęściej w miesiącu <b>{peakMonth.m}</b>.
            {r.density && <> Gęstość incydentów to {fmt(r.density.per_100km2, 1)} na 100 km² ({r.density.rank}. miejsce na {r.density.of} jednostek tego szczebla;
              średnia {fmt(r.density.avg, 1)}).</>}
            {" "}{t.near_buildings ? <>{pct(t.near_buildings / Math.max(1, t.n))} incydentów miało ≥ 200 budynków w promieniu 2 km. </> : null}
            {worst && <>W horyzoncie prognozy najwyższe ryzyko przypada na <b>{worst.date}</b> (maks. {fmt(worst.p_max * 100, 2)}% w komórce,
              {" "}{worst.cells_high} komórek w klasie ≥ wysokie).</>}
          </p>
        </section>
        <div className="kpi-grid">
          <div><b>{fmt(t.n)}</b><span>incydenty 2012+</span></div>
          <div><b>{fmt(t.ha)} ha</b><span>ślad łącznie</span></div>
          <div><b>{pct(tr.forest)}</b><span>zadrzewienie (WorldCover)</span></div>
          <div><b>{tr.pine != null ? pct(tr.pine) : "—"}</b><span>sosna jako gatunek panujący (BDL)</span></div>
          <div><b>{fmt(tr.buildings_wui)}</b><span>budynków na styku z lasem (WUI)</span></div>
          <div><b>{r.stations.psp} / {r.stations.osp}</b><span>remizy PSP / OSP</span></div>
        </div>
        <div className="report-grid">
          <section>
            <h2>Incydenty w kolejnych latach</h2>
            <BarChart data={r.yearly.map((y: any) => ({ ...y, yy: `'${String(y.year).slice(2)}` }))} x="yy" height={170} series={[
              { key: "forest", label: "las", color: LC_COLORS["las"] }, { key: "grass", label: "łąki/nieużytki", color: LC_COLORS["łąki/nieużytki"] },
              { key: "crop", label: "uprawy", color: LC_COLORS["uprawy"] }, { key: "wetland", label: "torfowiska", color: LC_COLORS["torfowisko/mokradło"] }]} />
          </section>
          <section>
            <h2>Sezonowość (miesiąc startu)</h2>
            <BarChart data={months} x="m" height={170} series={[{ key: "n", label: "incydenty", color: "#d26326" }]} />
          </section>
          <section>
            <h2>Prognoza ryzyka na najbliższe dni</h2>
            {fc.length ? (
              <table className="table small">
                <thead><tr><th>Dzień</th><th>maks. P(pożar) w komórce</th><th>komórki ≥ wysokie</th><th>maks. FWI</th></tr></thead>
                <tbody>{fc.map((x: any) => (
                  <tr key={x.date}><td>{x.date}</td>
                    <td><span className="sw"><i style={{ background: RISK_COLORS[x.max_class] }} /></span>{fmt(x.p_max * 100, 2)}% ({RISK_NAMES[x.max_class]})</td>
                    <td>{x.cells_high}</td><td>{fmt(x.fwi_max, 1)}</td></tr>
                ))}</tbody>
              </table>
            ) : <p className="muted">Brak prognozy.</p>}
            {r.forecast_cells.length > 0 && (
              <p className="small">Komórki o najwyższym ryzyku: {r.forecast_cells.map((c: any) =>
                `${c.gmina || c.h3} (${RISK_NAMES[c.cls] || "—"}, ${fmt(c.p_max * 100, 2)}%)`).join("; ")}.</p>
            )}
          </section>
          <section>
            <h2>Struktura lasu (BDL, próbka punktów)</h2>
            {tr.bdl_points ? (
              <ul className="list">
                <li>sosna gatunkiem panującym: <b>{pct(tr.pine)}</b></li>
                <li>młode drzewostany iglaste (≤ 40 lat): <b>{pct(tr.young_conif)}</b></li>
                <li>siedliska borowe suche i świeże: <b>{pct(tr.dry_site)}</b></li>
                <li>średni wiek drzewostanu: <b>{fmt(tr.stand_age)} lat</b> ({fmt(tr.bdl_points)} punktów)</li>
              </ul>
            ) : <p className="muted small">Brak lasów PGL LP w próbce.</p>}
          </section>
        </div>
        <section>
          <h2>Miejsca powtarzalne (komórki ~36 km² z pożarami w największej liczbie lat)</h2>
          <table className="table">
            <thead><tr><th>Gmina</th><th>lat z pożarem</th><th>incydenty</th><th>ślad</th><th>teren</th><th>ostatni</th></tr></thead>
            <tbody>{r.recurring.map((c: any) => (
              <tr key={c.h3}><td>{c.gmina}</td><td>{c.years}</td><td>{c.n}</td><td>{fmt(c.ha)} ha</td><td>{c.landcover}</td><td>{c.last}</td></tr>
            ))}</tbody>
          </table>
        </section>
        <section>
          <h2>Największe incydenty</h2>
          <table className="table">
            <thead><tr><th>Data</th><th>Gmina</th><th>Teren</th><th>Ślad</th><th>Dni</th><th>Ważność</th></tr></thead>
            <tbody>{r.largest.map((c: any) => (
              <tr key={c.id} className="clickable" onClick={() => onOpenIncident(String(c.id))}>
                <td>{c.d}</td><td>{c.gmina}</td><td>{c.landcover}</td><td>{fmt(c.ha)} ha</td><td>{c.n_days}</td><td>{c.severity}</td></tr>
            ))}</tbody>
          </table>
        </section>
        {r.gus.length > 0 && (
          <section>
            <h2>Statystyka oficjalna (GUS): pożary lasów w województwie</h2>
            <BarChart data={r.gus.filter((g: any) => g.category === "forest" && g.year >= 2012).map((g: any) => ({ ...g, yy: `'${String(g.year).slice(2)}` }))} x="yy" height={150}
              series={[{ key: "count", label: "pożary lasów (GUS)", color: "#338ced" }]} />
          </section>
        )}
        <footer className="muted small">
          Źródła: NASA FIRMS (VIIRS/MODIS), IMGW-PIB, GUS BDL, Bank Danych o Lasach, ESA WorldCover, OpenStreetMap, GUGiK PRG.
          Satelity rejestrują głównie większe pożary (kilka procent zdarzeń notowanych przez PSP); model prognozuje prawdopodobieństwo wykrycia satelitarnego.
          Klasy ryzyka: {RISK_NAMES.map((n, k) => <span key={n} className="sw"><i style={{ background: RISK_COLORS[k] }} />{n} </span>)}
        </footer>
      </article>
    </div>
  );
}
