/** Analityka → model skutków (ML), prognoza zespołowa i walidacja zalewu z satelity. Dane z /api/delta/quality. */
import React from "react";
import { fmt, PROB_COLORS } from "./api";

const FEAT: Record<string, string> = {
  gust_max: "poryw (stacja)", gust_nb: "poryw w sąsiedztwie 100 km", precip: "opad dobowy", precip3: "opad 3-dniowy",
  precip_nb: "opad w sąsiedztwie", snow: "świeży śnieg", snow3: "śnieg 3-dniowy", log_pop: "ludność gminy", log_bld: "budynki",
  q1_share: "udział budynków w Q 1%", forest: "udział lasu", urban: "zabudowa", wet: "mokradła", road_km: "drogi (km)",
  hv_km: "linie WN (km)", seveso: "zakłady Seveso", area_km2: "powierzchnia", doy_sin: "pora roku (sin)", doy_cos: "pora roku (cos)",
  g_idw: "opad z posterunków (IDW)", g_max: "maks. posterunek w pobliżu", g_n20: "posterunki ≥ 20 mm", g_idw3: "posterunki 3-dniowo (IDW)",
  g_max3: "maks. posterunek 3-dniowo", stream_dens: "gęstość cieków", culvert_dens: "przepusty", drain_dens: "odwodnienie (OSM)",
};
const LV: Record<number, string> = { 2: "umiarkowane", 3: "wysokie" };
const n2 = (x: any) => x == null ? "—" : (+x).toFixed(2).replace(".", ",");
const pc = (x: any) => x == null ? "—" : `${Math.round(x * 100)}%`;

/** Kalibracja w decylach: prognozowana a obserwowana średnia interwencji (punkt na przekątnej = model trafia w skalę). */
function Deciles({ rows }: { rows: { decile: number; pred: number; obs: number }[] }) {
  const W = 220, H = 150, P = 28;
  // skala pierwiastkowa (ta sama na obu osiach — przekątna zostaje prostą): decyl najwyższy nie spłaszcza pozostałych
  const mx = Math.sqrt(Math.max(...rows.flatMap((r) => [r.pred, r.obs]), 0.01) * 1.05);
  const x = (v: number) => P + (Math.sqrt(v) / mx) * (W - P - 8), y = (v: number) => H - P - (Math.sqrt(v) / mx) * (H - P - 8);
  return (
    <svg width={W} height={H} role="img" aria-label="Kalibracja modelu w decylach">
      <line x1={x(0)} y1={y(0)} x2={x(mx * mx)} y2={y(mx * mx)} stroke="var(--line)" strokeDasharray="3 3" />
      <line x1={x(0)} y1={y(0)} x2={x(mx * mx)} y2={y(0)} stroke="var(--line)" />
      <line x1={x(0)} y1={y(0)} x2={x(0)} y2={y(mx * mx)} stroke="var(--line)" />
      <text x={W / 2} y={H - 6} fontSize="10" fill="var(--text-secondary)" textAnchor="middle">prognoza (śr. interwencji / gminę, skala √)</text>
      <text x={10} y={H / 2 - 10} fontSize="10" fill="var(--text-secondary)" textAnchor="middle" transform={`rotate(-90 10 ${H / 2 - 10})`}>obserwacja</text>
      {rows.map((r) => (
        <g key={r.decile}>
          <circle cx={x(r.pred)} cy={y(r.obs)} r={7} fill="transparent"><title>{`decyl ${r.decile}: prognoza ${n2(r.pred)}, obserwacja ${n2(r.obs)}`}</title></circle>
          <circle cx={x(r.pred)} cy={y(r.obs)} r={4} fill={PROB_COLORS[2]} stroke="var(--surface-1)" strokeWidth={2} pointerEvents="none" />
        </g>
      ))}
    </svg>
  );
}

export function ImpactCard({ q }: { q: any }) {
  const hz = q.impact?.hazards || {};
  const ids = Object.keys(hz);
  if (!ids.length) return null;
  const used = ids.find((h) => hz[h].adopted);
  return (
    <div className="card wide">
      <h3>Model skutków (ML): spodziewane interwencje PSP</h3>
      <p className="muted small">
        LightGBM (rozkład Poissona) przewiduje liczbę interwencji PSP w gminie i dniu z pogody na stacji i w sąsiedztwie, ekspozycji gminy
        (ludność, budynki, strefy Q 1%, las, linie WN, Seveso) i pory roku. Uczony na latach 2021–2024, sprawdzany na 2025 — tą samą miarą
        co progi (zdarzenie: ≥ 2 / ≥ 10 interwencji na 100 tys. mieszkańców w obszarze stacji). Silnik używa modelu tylko dla zjawisk,
        w których jest lepszy od progów na obu poziomach.
      </p>
      <table className="table small">
        <thead><tr><th>zjawisko</th><th>poziom</th><th>zdarzeń 2025</th>
          <th title="Critical Success Index: trafienia / (trafienia + chybienia + fałszywe alarmy)">CSI progi → model</th>
          <th>POD progi → model</th><th>FAR progi → model</th><th>decyzja</th></tr></thead>
        <tbody>{ids.flatMap((h) => (hz[h].eval || []).map((e: any, i: number) => {
          const better = e.csi_model > e.csi_base;
          return (
            <tr key={h + e.level}>
              {i === 0 && <td rowSpan={hz[h].eval.length}>{hz[h].label}</td>}
              <td>{LV[e.level]}</td><td>{fmt(e.events)}</td>
              <td>{n2(e.csi_base)} → <b>{n2(e.csi_model)}</b> <span className="muted">{better ? "▲" : "▼"}</span></td>
              <td>{n2(e.pod_base)} → {n2(e.pod_model)}</td><td>{n2(e.far_base)} → {n2(e.far_model)}</td>
              {i === 0 && <td rowSpan={hz[h].eval.length}>{hz[h].adopted ? <b>model w silniku</b> : <span className="muted">zostają progi</span>}</td>}
            </tr>
          );
        }))}</tbody>
      </table>
      {used && (
        <div className="impact-detail">
          <div>
            <h4>Co decyduje ({hz[used].label})</h4>
            <div className="hbars">
              {Object.entries(hz[used].importance || {}).slice(0, 7).map(([k, v]: any) => (
                <div key={k} className="hbar"><span className="hbar-label">{FEAT[k] ?? k}</span>
                  <span className="hbar-track"><span style={{ width: `${Math.round(v * 100 / Math.max(...Object.values(hz[used].importance) as number[]))}%`, background: PROB_COLORS[2] }} /></span>
                  <span className="hbar-val">{pc(v)}</span></div>
              ))}
            </div>
            <p className="muted small">Udział w zysku informacyjnym drzew (gain).</p>
          </div>
          {hz[used].deciles?.length > 0 && <div>
            <h4>Kalibracja na 2025 (decyle)</h4>
            <Deciles rows={hz[used].deciles} />
          </div>}
        </div>
      )}
      {ids.some((h) => !hz[h].adopted) && <p className="muted small">
        {ids.filter((h) => !hz[h].adopted).map((h) => {
          const worse = (hz[h].eval || []).filter((e: any) => e.csi_model <= e.csi_base);
          return `${hz[h].label.split(" (")[0]}: model nie pobił progów (${worse.map((e: any) => `${LV[e.level]} ${n2(e.csi_base)} → ${n2(e.csi_model)}`).join(", ")} CSI)`;
        }).join("; ")} — skutki opadu i śniegu zależą od lokalnej kanalizacji, rzeźby i odśnieżania, których dane stacyjne nie widzą. Wezbrania rzek prowadzą wodowskazy i GloFAS.</p>}
      {hz.flood?.gauge && <p className="muted small">
        Podtopienia — próba z gęstą siecią opadową IMGW: {fmt(hz.flood.gauge.located)} z {fmt(hz.flood.gauge.stations)} posterunków
        z ustalonym położeniem (~{fmt(hz.flood.gauge.per_day)} dziennie) i cechy miejskie z OSM (gęstość cieków, przepusty, odwodnienie).
        {" "}{(hz.flood.eval || []).map((e: any) => `${LV[e.level]}: CSI ${n2(e.csi_base)} (progi) → ${n2(e.csi_model)} (model)`).join(" · ")}
        {(hz.flood.eval_synop || []).length > 0 && <> · bez posterunków (tylko synop): {hz.flood.eval_synop.map((e: any) => `${LV[e.level]} ${n2(e.csi_model)}`).join(", ")}</>}.
        {" "}{hz.flood.adopted ? "Model przyjęty." : "Reguła wymaga wygranej na obu poziomach, więc zostają progi."}
        {" "}Radar IMGW nie ma publicznego archiwum, więc nie był w treningu — klatki są archiwizowane od XII 2026 pod przyszły retrening.</p>}
    </div>
  );
}

export function EnsembleCard({ q }: { q: any }) {
  const e = q.ensemble;
  const brier = (q.skill || []).filter((r: any) => r.brier != null);
  return (
    <div className="card">
      <h3>Prognoza zespołowa (ECMWF ENS)</h3>
      <p className="muted small">{e?.members ?? 50} równie prawdopodobnych scenariuszy pogody na 4 dni (ECMWF IFS ENS 0,25°).
        {e?.points ? <> Prawdopodobieństwo liczone w {e.points} punktach siatki 0,25° nad Polską (~25 km) — każda komórka bierze najbliższy punkt;
          model skutków liczy w {e.nodes} węzłach Delty.</> : <> Prawdopodobieństwo w {e?.nodes ?? 168} węzłach Delty.</>}
        {" "}Poziom = najwyższy, którego próg przekracza ≥ {Math.round((q.impact?.p_level ?? 0.4) * 100)}% scenariuszy; szansa 10–40% daje „niskie” z adnotacją.
        Bez świeżej prognozy zespołowej silnik działa na prognozie deterministycznej.</p>
      <p className="small">{e?.fetched_at
        ? <>Źródło: <b>{e.source || "Open-Meteo Ensemble"}</b>{e.run && <>, bieg <b>{new Date(e.run).toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", timeZone: "UTC" })} UTC</b></>}
          {" "}· pobrano {new Date(e.fetched_at).toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "short" })} · {e.members} scenariuszy.
          {e.gust_ratio != null && e.gust_ratio !== 1 && <span className="muted"> Porywy ×{String(e.gust_ratio.toFixed(2)).replace(".", ",")} — korekta próbkowania (dane otwarte podają maksimum z 1 h co 3 h).</span>}</>
        : <span className="muted">Prognoza zespołowa jeszcze nie pobrana — pobranie przy następnym cyklu (codziennie 8:40 UTC, ECMWF Open Data). Do tego czasu poziomy z prognozy deterministycznej.</span>}</p>
      <h4>Rzetelność prawdopodobieństw (Brier)</h4>
      {!brier.length ? <p className="muted small">Ocena co miesiąc z archiwum wydań (prawdopodobieństwa zapisywane w każdym wydaniu) względem ERA5:
        wynik Briera prognozy i klimatologii — prognoza ma wartość, gdy jej wynik jest niższy.</p> : (
        <table className="table small"><thead><tr><th>miesiąc</th><th>zjawisko</th><th>wyprz.</th><th>Brier</th><th>klimatologia</th></tr></thead>
          <tbody>{brier.slice(0, 16).map((r: any) => <tr key={r.month + r.hazard + r.lead}><td>{r.month}</td><td>{r.hazard}</td><td>+{r.lead} d</td>
            <td><b>{n2(r.brier)}</b></td><td>{n2(r.brier_ref)}</td></tr>)}</tbody></table>
      )}
    </div>
  );
}

export function GfmCard({ q }: { q: any }) {
  const g = q.gfm;
  if (!g) return null;
  const rows = (g.by_issue || []).filter((_: any, i: number) => i % 2 === 1 || i === g.by_issue.length - 1);
  return (
    <div className="card">
      <h3>Zalew z satelity a odtworzenie powodzi IX 2024</h3>
      <p className="muted small">Copernicus GFM (radar Sentinel-1), okno {g.window.split("..").map((d: string) => d.slice(8) + "." + d.slice(5, 7)).join("–")}.2024: {fmt(g.obs_km2)} km² zalewu, ~{fmt(g.bld_obs)} budynków
        w {g.cells} komórkach. {pc(g.isok?.q1_share)} zalanej powierzchni leży w strefie ISOK Q 1% — reszta to doliny bez map ISOK, zbiorniki i poldery.</p>
      <p className="small">Odtworzenie Delty oznaczyło ≥ wysokie <b>{pc(g.flagged3_before_obs)}</b> komórek z obserwowanym zalewem jeszcze przed pierwszą
        obserwacją satelitarną (mediana wyprzedzenia <b>{g.lead_days_median} dni</b>); łącznie w którymkolwiek wydaniu — {pc(g.flagged3_any)} komórek,
        w których leży {pc(g.bld_flagged3)} zalanych budynków.</p>
      <table className="table small"><thead><tr><th>wydanie</th><th>≥ umiarkowane</th><th>≥ wysokie</th></tr></thead>
        <tbody>{rows.map((r: any) => <tr key={r.issue}><td>{r.issue.slice(5).split("-").reverse().join(".")}</td><td>{pc(r.pod2)}</td><td>{pc(r.pod3)}</td></tr>)}</tbody></table>
      <p className="muted small">Odsetek komórek z zalewem, które wydanie oznaczyło w horyzoncie 72 h.</p>
    </div>
  );
}

/** Opad obserwowany: radar skalibrowany na bieżąco do posterunków telemetrycznych IMGW i progi doby 0. */
export function RainObsCard({ q }: { q: any }) {
  const r = q.rain_obs;
  if (!r) return null;
  const c = r.calibration || {};
  const th = r.thresholds || {};
  return (
    <div className="card">
      <h3>Opad obserwowany (radar + posterunki)</h3>
      <p className="muted small">Radar IMGW (klatki CMAX co 5 min, Z = 200 R^1,6) sumowany na komórkach siatki i przeliczany współczynnikiem
        z par godzinowych z automatycznymi posterunkami telemetrycznymi IMGW (Σ posterunki / Σ radar z 72 h, pary z ≥ 0,5 mm).
        Przy posterunku pole jest dodatkowo korygowane jego pomiarem. Posterunki odpytywane są co 10 min — API podaje tylko bieżący pomiar.</p>
      <table className="table small"><tbody>
        <tr><td>kalibracja</td><td>{c.calibrated
          ? <><b>×{n2(c.factor)}</b> · {fmt(c.pairs)} par z {fmt(c.stations)} posterunków ({c.method})</>
          : <>niekalibrowany — {fmt(c.pairs || 0)} mokrych par (potrzeba ≥ 30 z ≥ 10 posterunków; pojawią się przy pierwszym większym opadzie)</>}</td></tr>
        {c.mae_before != null && <tr><td>błąd godzinowy (leave-one-out)</td><td>{n2(c.mae_before)} mm surowy radar → <b>{n2(c.mae_after)} mm</b> po kalibracji</td></tr>}
        <tr><td>posterunki aktywne (24 h)</td><td>{fmt(r.stations_24h)}{r.last ? ` · ostatni pomiar ${new Date(r.last).toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "short" })}` : ""}</td></tr>
        <tr><td>szereg telemetrii</td><td>{fmt(r.days_collected)} {r.days_collected === 1 ? "doba" : "dób"} (zbierany od XII 2026)</td></tr>
      </tbody></table>
      <p className="muted small">Doba 0: opad obserwowany ≥ kryteriów ostrzeżeń IMGW (24 h: {(th["24"] || []).join(" / ")} mm; 12 h: {(th["12"] || []).join(" / ")} mm)
        lub opadów nawalnych (1 h: {(th["1"] || []).join(" / ")} mm; 3 h: {(th["3"] || []).join(" / ")} mm) daje poziom umiarkowany / wysoki / bardzo wysoki
        w komórkach z zabudową, wodą lub strefą ISOK; poryw zmierzony — progi jak w prognozie. Progi są eksperckie: skuteczności nie da się
        sprawdzić na interwencjach PSP, bo radar i telemetria IMGW nie mają publicznego archiwum — ocena od XII 2026.</p>
    </div>
  );
}

/** Zima na skutkach: trzy mechanizmy (gołoledź, mróz, śnieg), reguła dawna i nowa, szerokość „umiarkowanego” w spokojne dni. */
const MECH_NAME: Record<string, string> = { golo: "gołoledź", mroz: "mróz", snieg: "śnieg", cold: "zima łącznie" };
const pct = (x: any) => x == null ? "—" : `${Math.round(+x * 100)}%`;
const c2 = (x: any) => x == null ? "—" : (+x).toFixed(2).replace(".", ",");
export function WinterCard({ q }: { q: any }) {
  const w = q.winter;
  const [src, setSrc] = React.useState<"pomiary" | "prognoza">("pomiary");
  if (!w?.eval?.length) return null;
  const rows = w.eval.filter((r: any) => r.source === src && r.level === 2);
  const get_ = (mech: string, rule: string) => rows.find((r: any) => r.mech === mech && r.rule === rule);
  const all = (rule: string, s: string) => w.eval.find((r: any) => r.source === s && r.mech === "cold" && r.level === 2 && r.rule === rule);
  const hasFc = w.eval.some((r: any) => r.source === "prognoza");
  const o = all("dawna", src), n = all("nowa", src);
  const fr = w.freezing || {};
  return (
    <div className="card wide winter-card">
      <h3>Zima: trafność</h3>
      {o && n && <p className="lead-line">W dni bez nadwyżki skutków poziom „umiarkowane” obejmował dawniej <b>{pct(o.pofd)}</b>{" "}
        województw, teraz <b>{pct(n.pofd)}</b>; trafność łączna (CSI) {c2(o.csi)} → <b>{c2(n.csi)}</b>.</p>}
      <p className="muted small">
        Skutek zimowy = dzień, w którym straż w województwie miała wyraźnie więcej pracy niż zwykle w tym miesiącu
        (nadwyżka ponad medianę województwa i miesiąca, meldunki KSRG XI–III 2021–2025): gołoledź — zdarzenia drogowe, mróz — pożary od
        ogrzewania i sadzy oraz wyjazdy do czadu, śnieg — miejscowe zagrożenia „opady śniegu”.
      </p>
      {hasFc && (
        <div className="seg small" role="group" aria-label="Źródło pogody">
          <button className={src === "pomiary" ? "on" : ""} aria-pressed={src === "pomiary"} onClick={() => setSrc("pomiary")}>pomiary IMGW, 5 zim</button>
          <button className={src === "prognoza" ? "on" : ""} aria-pressed={src === "prognoza"} onClick={() => setSrc("prognoza")}>prognoza na jutro, zima 2024/25</button>
        </div>
      )}
      <table className="table small">
        <thead><tr><th>mechanizm</th><th>dni ze skutkami</th>
          <th title="Critical Success Index: trafienia / (trafienia + chybienia + fałszywe alarmy), poziom ≥ umiarkowane">CSI dawna → nowa</th>
          <th title="wykrywalność (POD) i odsetek fałszywych alarmów (FAR), reguła nowa">POD · FAR</th>
          <th title="udział województwo-dni z poziomem ≥ umiarkowane wśród dni bez nadwyżki skutków">„umiarkowane” w spokojne dni</th></tr></thead>
        <tbody>{["golo", "mroz", "snieg", "cold"].map((m) => {
          const a = get_(m, "dawna"), b = get_(m, "nowa");
          if (!a || !b) return null;
          return (
            <tr key={m} className={m === "cold" ? "total" : ""}>
              <td>{MECH_NAME[m]}</td><td>{fmt(b.events)}</td>
              <td>{c2(a.csi)} → <b>{c2(b.csi)}</b></td><td>{c2(b.pod)} · {c2(b.far)}</td>
              <td>{pct(a.pofd)} → <b>{pct(b.pofd)}</b></td>
            </tr>
          );
        })}</tbody>
      </table>
      <p className="small">
        Progi w użyciu: Tmin ≤ {w.tmin.slice(0, 3).map((t: number) => `${fmt(t)}`).join(" / ")} °C (niskie / umiarkowane / wysokie; dawniej
        {" "}{w.tmin_expert.slice(0, 3).join(" / ")} °C). Opady marznące z prognozy: {fr.precip_hi != null
          ? <>samo „marznące” → niskie, z opadem ≥ {fmt(fr.precip_hi)} mm → umiarkowane</> : <>umiarkowane (jak dotąd)</>}.
        {" "}Ostrzeżenie zimowe IMGW 1. stopnia daje „umiarkowane” tylko tam, gdzie prognoza pokazuje to samo zjawisko; gdzie indziej — „niskie”
        z adnotacją „bez potwierdzenia w prognozie”.
      </p>
      <p className="muted small">
        Zastrzeżenia: ostrzeżeń IMGW nie da się ocenić wstecz (brak ich archiwum), więc regułę potwierdzenia sprawdzamy tylko na
        prognozach. Gołoledź w pomiarach to opad marznący lub lód na gruncie w depeszy synoptycznej — zjawisko lokalne, a skutki liczone
        dla całego województwa (pogoda: średnia lub udział stacji w województwie). Archiwum prognoz obejmuje jedną, łagodną zimę.
      </p>
    </div>
  );
}
