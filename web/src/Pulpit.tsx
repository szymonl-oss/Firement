import React, { useEffect, useRef, useState } from "react";
import { get, STATIC, fmt, RISK_NAMES } from "./api";
import { useApp, modeInfo } from "./context";
import { AreaBreadcrumb, AreaPicker, HZ_ICON, LevelChip, LevelDot, LEVEL_NAMES } from "./ui";
import { RecCard, PrintBriefing } from "./RecCard";
import { SubscribeBox } from "./Ops";
import { SECTOR_COLOR } from "./Infra";

/** Pulpit obszaru — strona startowa na każdym szczeblu (kraj, województwo, komenda PSP, gmina):
 *  co się dzieje, co nadchodzi, co zrobić, co jest zagrożone, jakie są siły; podjednostki do przejścia niżej. */

export default function Pulpit() {
  const { areaId, area, scenario, mode, deltaMeta, go, myArea, setMyArea, rday } = useApp();
  const [d, setD] = useState<any>(null);
  const [kids, setKids] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [picker, setPicker] = useState(false);
  const [printing, setPrinting] = useState<any>(null);
  const [subscribe, setSubscribe] = useState(false);
  const replayWaiting = !!mode && deltaMeta?.replays?.some((r: any) => r.id === mode) && !rday;

  const sq = scenario ? `?scenario=${encodeURIComponent(scenario)}` : "";
  const want = useRef("");
  const load = () => {
    if (replayWaiting) return;
    const key = areaId + sq;
    want.current = key;           // przyjmujemy tylko odpowiedź dla bieżącego obszaru i trybu
    setErr(null);
    get(`/api/area/${areaId}${sq}`).then((r) => want.current === key && setD(r))
      .catch((e) => { if (want.current === key) { setD(null); setErr(String(e.message || e)); } });
    get(`/api/area/${areaId}/children${sq}`).then((r) => want.current === key && setKids(r))
      .catch(() => want.current === key && setKids([]));
  };
  useEffect(() => { setD(null); setKids(null); setOpen(null); load(); }, [areaId, scenario]);

  const print = async () => {
    const p = [scenario ? `scenario=${encodeURIComponent(scenario)}` : "", areaId !== "pl" ? `scope=${areaId}` : ""].filter(Boolean).join("&");
    const [brief, recs] = await Promise.all([
      get(`/api/delta/briefing${p ? "?" + p : ""}`).catch(() => null),
      get(`/api/delta/recommendations${p ? "?" + p : ""}`).catch(() => []),
    ]);
    const m = modeInfo(mode, deltaMeta);
    setPrinting({ brief, recs: (recs || []).slice(0, 15),
      summary: { hazards: (d?.hazards || []).map((h: any) => ({ ...h, max_level: h.level, peak_date: h.date })) },
      label: [area.name, mode ? `${m.kind === "replay" ? "ODTWORZENIE" : "ĆWICZENIE"}: ${m.name}` : null].filter(Boolean).join(" · ") });
  };

  if (err) return <div className="pulpit"><Head onPick={() => setPicker(true)} /><p className="muted">{STATIC
    ? "Ten pulpit nie wchodzi do wersji demonstracyjnej: gminy są w niej tylko w stanie rzeczywistym, a odtworzenie powodzi — na poziomie kraju i województw. Wersja z serwerem liczy każdy pulpit na bieżąco."
    : `Pulpit niedostępny dla tego obszaru (${err}).`}</p>{picker && <AreaPicker onClose={() => setPicker(false)} />}</div>;
  const st = d?.status;
  const live = !mode;
  return (
    <div className="pulpit">
      <Head onPick={() => setPicker(true)} mine={myArea === areaId} onMine={() => setMyArea(myArea === areaId ? null : areaId)} />
      {picker && <AreaPicker onClose={() => setPicker(false)} />}
      {!d || d.area.id !== areaId || area.id !== areaId ? <p className="muted">Wczytywanie obrazu sytuacji…</p> : (
        <>
          <section className={`status-card lvl-edge-${st.level}`}>
            <div className="eyebrow">sytuacja · {area.level_label} · wydanie {d.issued} · horyzont 72 h</div>
            <h1><LevelDot level={st.level} />{st.text}</h1>
            {st.also?.length > 0 && <p className="small">Także: {st.also.join(" · ")}</p>}
            {d.area.approx && <p className="small muted">Mała gmina: dane z komórki siatki (~36 km²) obejmującej jej środek — wynik przybliżony.</p>}
            <div className="hz-tiles">
              {d.hazards.map((h: any) => (
                <button key={h.hazard} className={`hz-tile lvl-edge-${h.level}`} onClick={() => go("zagrozenia", { params: { hz: h.hazard } })}
                  title={h.reasons?.join("; ") || "brak istotnych sygnałów"}>
                  <span className="hz-name">{HZ_ICON[h.hazard]} {h.name}</span>
                  <LevelChip level={h.level} />
                  <span className="small muted">{h.level >= 2 ? `od ${h.when}` : "w normie"}</span>
                  {h.level >= 2 && h.reasons?.[0] && <span className="small hz-why">{h.reasons[0]}</span>}
                </button>
              ))}
            </div>
          </section>

          <div className="pulpit-grid">
            <section className="card todo">
              <div className="card-head">
                <h2>Do zrobienia</h2>
                <span className="small muted">{d.recommendations.open} otwartych z {d.recommendations.total}</span>
              </div>
              {d.recommendations.top.length === 0 ? <p className="small muted">Brak otwartych rekomendacji dla tego obszaru.</p> : (
                d.recommendations.top.map((r: any) => (
                  <RecCard key={r.id} r={r} open={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)} onStatus={load} />
                ))
              )}
              <button className="link" onClick={() => go("zagrozenia")}>wszystkie rekomendacje i mapa zagrożeń →</button>
            </section>

            <div className="pulpit-col">
              <section className="card">
                <div className="card-head"><h2>Najbliższe godziny</h2><span className="small muted">0–12 h</span></div>
                {!live ? <p className="small muted">Nowcast działa tylko w stanie rzeczywistym.</p>
                  : !d.nowcast.length || d.nowcast[0].level < 2 ? <p className="small">Bez gwałtownych zjawisk w najbliższych godzinach.</p> : (
                  <ul className="plain">
                    {d.nowcast.filter((n: any) => n.level >= 2).map((n: any) => (
                      <li key={n.hazard}><LevelChip level={n.level} hazard={n.hazard} /> {n.name}{n.first ? ` od ${hourPl(n.first)}` : ""}
                        {n.reason && <div className="small muted">{n.reason}</div>}</li>
                    ))}
                  </ul>
                )}
                {live && <button className="link" onClick={() => go("zagrozenia", { params: { nc: "1" } })}>godzina po godzinie →</button>}
              </section>

              <section className="card">
                <div className="card-head"><h2>Zagrożona infrastruktura</h2><span className="small muted">72 h, poziom ≥ wysokie</span></div>
                {d.infra.total === 0 ? <p className="small">Brak obiektów krytycznych w strefach zagrożenia.</p> : (
                  <>
                    <p className="big-num">{fmt(d.infra.total)} <small>obiektów{d.infra.crit3 ? `, w tym ${fmt(d.infra.crit3)} o krytyczności 3` : ""}</small></p>
                    <div className="sector-chips">
                      {Object.entries(d.infra.by_sector).map(([s, n]: any) => <span key={s} className="chip"><i className="sw" style={{ background: SECTOR_COLOR[s] }} />{s}: {n}</span>)}
                    </div>
                    <ul className="plain small">
                      {d.infra.top.slice(0, 5).map((o: any) => (
                        <li key={o.id}><button className="link" onClick={() => go("infra", { params: { obj: o.id } })}>{o.name || o.label}</button>
                          <span className="muted">{o.name ? ` · ${o.label}` : ""} · {o.hazard_name.toLowerCase()} {LEVEL_NAMES[o.level]}</span></li>
                      ))}
                    </ul>
                  </>
                )}
                {d.infra.crit3_in_q1 != null && <p className="small muted">W strefie zalewowej Q 1% leży {fmt(d.infra.crit3_in_q1)} obiektów o krytyczności 3.</p>}
                <button className="link" onClick={() => go("infra")}>mapa infrastruktury →</button>
              </section>
            </div>

            <section className="card">
              <div className="card-head"><h2>Siły i środki</h2>{d.forces.sample && <span className="chip warn-chip" title="rejestr wypełniony danymi przykładowymi">dane przykładowe</span>}</div>
              {d.forces.total === 0 ? <p className="small muted">Brak jednostek w rejestrze dla tego obszaru.</p> : (
                <>
                  <p className="big-num">{fmt(d.forces.ready)} <small>z {fmt(d.forces.total)} jednostek gotowych</small></p>
                  <table className="table small"><tbody>
                    {groupUnits(d.forces.units).map(([kind, row]) => (
                      <tr key={kind}><td>{kind}</td><td>{Object.entries(row).map(([s, n]) => `${s}: ${n}`).join(" · ")}</td></tr>
                    ))}
                  </tbody></table>
                </>
              )}
              {d.forces.deficits.length > 0 && <><h4>Deficyty sprzętu</h4><ul className="plain small">{d.forces.deficits.map((t: string) => <li key={t}>{t}</li>)}</ul></>}
              {d.stations && (
                <p className="small">Na terenie: {d.stations.psp} PSP, {d.stations.osp} OSP.
                  {d.stations.psp_minutes && <> Dojazd najbliższej PSP: {fmt(d.stations.psp_minutes[0], 0)}–{fmt(d.stations.psp_minutes[1], 0)} min.</>}</p>
              )}
              {d.stations?.list?.length > 0 && (
                <details className="small"><summary>jednostki w gminie ({d.stations.list.length})</summary>
                  <ul className="plain">{d.stations.list.map((s: any, i: number) => <li key={i}>{s.name} <span className="muted">({s.kind})</span></li>)}</ul>
                </details>
              )}
              <button className="link" onClick={() => go("zagrozenia", { params: { rejestr: "1" } })}>rejestr sił i środków →</button>
            </section>

            <section className="card">
              <div className="card-head"><h2>Pożary</h2><span className="small muted">{d.fires.day}</span></div>
              <div className="kv-row">
                <div><span className="big-num">{fmt(d.fires.active)}</span><small>aktywne incydenty</small></div>
                <div><span className="big-num">{fmt(d.fires.hs_24h)}</span><small>wykrycia 24 h</small></div>
                <div><span className="big-num small-num">{d.fires.risk_max != null ? RISK_NAMES[d.fires.risk_max] : "—"}</span><small>najwyższe ryzyko (model)</small></div>
              </div>
              <button className="link" onClick={() => go("pozary")}>mapa pożarów →</button>
            </section>
          </div>

          {d.child_level && (
            <section className="card wide">
              <div className="card-head">
                <h2>{({ woj: "Województwa", kppsp: "Komendy PSP", gmi: "Gminy" } as any)[d.child_level]}</h2>
                <span className="small muted">od najbardziej zagrożonych · kliknij, by przejść niżej</span>
              </div>
              {!kids ? <p className="small muted">…</p> : (
                <table className="table small children">
                  <thead><tr><th>{d.child_label}</th><th>najwyższe zagrożenie 72 h</th><th>otwarte rekom.</th><th>zagrożone obiekty</th><th>pożary</th></tr></thead>
                  <tbody>
                    {kids.map((k) => (
                      <tr key={k.id} className="clickable" onClick={() => go("pulpit", { area: k.id })}>
                        <td><b>{k.short}</b>{k.type && <span className="muted"> · {k.type}</span>}</td>
                        <td>{k.level_max >= 2 ? <><LevelChip level={k.level_max} hazard={k.hazard} /> <span className="muted">{k.when}</span></> : <span className="muted">w normie</span>}</td>
                        <td>{k.open_recs || <span className="muted">0</span>}</td>
                        <td>{k.infra_hot || <span className="muted">0</span>}</td>
                        <td>{k.fires || <span className="muted">0</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
          )}

          <section className="card wide actions-card">
            <button className="btn primary" onClick={print}>Briefing do druku</button>
            {areaId !== "pl" && !(STATIC && area.level === "gmi") && <a className="btn" href={`#/raport/${areaId}`}>Raport obszaru (historia, sezonowość, ekspozycja)</a>}
            {!STATIC && live && areaId !== "pl" && <button className="btn" onClick={() => setSubscribe(!subscribe)}>Powiadamiaj mnie</button>}
            {subscribe && <div className="subscribe-wrap"><SubscribeBox areaId={areaId} areaName={area.name} defaultTopic="delta" /></div>}
          </section>

          <details className="card wide how-to">
            <summary>Jak czytać ten pulpit</summary>
            <ul className="small">
              <li><b>Poziomy</b> (niskie → umiarkowane → wysokie → bardzo wysokie) liczy silnik Delta z jawnych progów: prognozy pogody, wodowskazów i ostrzeżeń IMGW, stref zalewowych ISOK. Kolor zawsze idzie w parze ze słowem.</li>
              <li><b>Do zrobienia</b> to rekomendacje dla tego obszaru i — oznaczone „z poziomu” — wydane dla wyższego szczebla, które go obejmują. Status (przyjęta / odrzucona / zrealizowana) trafia do dziennika decyzji.</li>
              <li><b>Tryb</b> (prawy górny róg): stan rzeczywisty, ćwiczenie (dane syntetyczne) albo odtworzenie zdarzenia (dane archiwalne). Ćwiczenie i odtworzenie są zawsze oznaczone paskiem.</li>
              <li><b>Szczeble</b>: kraj → województwo → komenda PSP → gmina. Rozdzielczość danych to siatka ~36 km²; dla małych gmin wynik jest przybliżony.</li>
              <li>Infrastruktura pochodzi z OpenStreetMap (nie jest urzędowym wykazem IK). Rejestr sił zawiera dane przykładowe, dopóki komenda nie wgra własnych.</li>
            </ul>
          </details>
        </>
      )}
      {printing && <PrintBriefing brief={printing.brief} recs={printing.recs} summary={printing.summary} label={printing.label}
        issued={d?.issued} map={null} onClose={() => setPrinting(null)} />}
    </div>
  );
}

function Head({ onPick, mine, onMine }: { onPick: () => void; mine?: boolean; onMine?: () => void }) {
  const { area } = useApp();
  return (
    <header className="pulpit-head">
      <div>
        <div className="eyebrow">pulpit · {area.level_label}</div>
        <AreaBreadcrumb />
      </div>
      <div className="pulpit-head-actions">
        <button className="btn" onClick={onPick}>Zmień obszar</button>
        {onMine && <button className={`btn ${mine ? "primary" : ""}`} onClick={onMine} title="Pożoga otworzy się na tym obszarze">{mine ? "✓ mój obszar" : "Ustaw jako mój obszar"}</button>}
      </div>
    </header>
  );
}

function groupUnits(units: any[]): [string, Record<string, number>][] {
  const by: Record<string, Record<string, number>> = {};
  for (const u of units) (by[u.kind] ??= {})[u.status] = u.n;
  return Object.entries(by);
}

function hourPl(iso: string) {
  return new Date(iso).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Warsaw" });
}
