import React, { useEffect, useRef, useState } from "react";
import { get, STATIC, fmt, RISK_NAMES, people } from "./api";
import { useApp, modeInfo } from "./context";
import { AreaBreadcrumb, AreaPicker, HZ_ICON, LevelChip, LevelDot, LEVEL_NAMES } from "./ui";
import { RecCard } from "./RecCard";
import Meldunek from "./Meldunek";
import { snapshot, loadSnap, saveSnap, diff, whenPl, type Snap, type Change } from "./changes";
import type { MapApi } from "./map/SituationMap";
import { SubscribeBox } from "./Ops";
import { SECTOR_COLOR } from "./Infra";
import { WarnCard, VulnerableCard, MiniMap } from "./PulpitCards";

/** Pulpit obszaru — strona startowa na każdym szczeblu (kraj, województwo, komenda PSP, gmina):
 *  co się dzieje, co nadchodzi, co zrobić, co jest zagrożone, jakie są siły; podjednostki do przejścia niżej. */

/** Kolejność kart wg szczebla: wiersz = kolumny, kolumna = karty z góry na dół. */
const LAYOUT: Record<string, string[][][]> = {
  pl: [[["map"], ["children"]], [["todo"], ["warn", "nowcast"]], [["forces"], ["infra", "fires"]]],
  woj: [[["map"], ["children"]], [["todo"], ["warn", "nowcast"]], [["forces"], ["infra", "fires"]]],
  kppsp: [[["todo"], ["warn", "nowcast"]], [["forces"], ["infra", "vulnerable"]], [["map"], ["children", "fires"]]],
  gmi: [[["warn", "nowcast"], ["forces"]], [["vulnerable"], ["todo"]], [["map"], ["fires", "links"]]],
};

const HZ_NOUN: Record<string, string> = { wind: "wichury i burze", heat: "upał", cold: "mróz i śnieg", wildfire: "zagrożenie pożarowe" };

export default function Pulpit() {
  const { areaId, area, scenario, mode, deltaMeta, go, myArea, setMyArea, rday } = useApp();
  const [d, setD] = useState<any>(null);
  const [kids, setKids] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [picker, setPicker] = useState(false);
  const [printing, setPrinting] = useState<string | null | false>(false);
  const miniApi = useRef<MapApi | null>(null);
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



  const card = (c: string): React.ReactNode => {
    if (!d) return null;
    switch (c) {
      case "todo": return (
        <section className="card todo">
          <div className="card-head">
            <h2>{area.level === "gmi" ? "Zadania komendy dotyczące gminy" : "Do zrobienia"}</h2>
            <span className="small muted">{d.recommendations.open} otwartych z {d.recommendations.total}</span>
          </div>
          {d.recommendations.top.length === 0 ? <p className="small muted">Brak otwartych rekomendacji dla tego obszaru.</p> : (
            d.recommendations.top.map((r: any) => (
              <RecCard key={r.id} r={r} open={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)} onStatus={load} />
            ))
          )}
          <button className="link" onClick={() => go("mapa")}>wszystkie zadania na mapie →</button>
        </section>);
      case "nowcast": return (
        <section className="card">
          <div className="card-head"><h2>Najbliższe godziny</h2><span className="small muted">0–12 h</span></div>
          {!live ? <p className="small muted">Prognoza godzinowa działa tylko w stanie rzeczywistym.</p>
            : !d.nowcast.length || d.nowcast[0].level < 2 ? <p className="small">Bez gwałtownych zjawisk w najbliższych godzinach.</p> : (
            <ul className="plain">
              {d.nowcast.filter((n: any) => n.level >= 2).map((n: any) => (
                <li key={n.hazard}><LevelChip level={n.level} hazard={n.hazard} /> {n.name}{n.first ? ` od ${hourPl(n.first)}` : ""}
                  {n.reason && <div className="small muted">{n.reason}</div>}</li>
              ))}
            </ul>
          )}
          {live && <button className="link" onClick={() => go("mapa", { params: { t: "h0" } })}>godzina po godzinie na mapie →</button>}
        </section>);
      case "warn": return <WarnCard d={d} level={area.level} onMap={() => go("mapa")} />;
      case "infra": return (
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
                  <li key={o.id}><button className="link" onClick={() => go("mapa", { params: { obj: o.id } })}>{o.name || o.label}</button>
                    <span className="muted">{o.name ? ` · ${o.label}` : ""} · {o.hazard_name.toLowerCase()} {LEVEL_NAMES[o.level]}</span></li>
                ))}
              </ul>
            </>
          )}
          {d.infra.crit3_in_q1 != null && <p className="small muted">W strefie zalewowej Q 1% leży {fmt(d.infra.crit3_in_q1)} obiektów o krytyczności 3.</p>}
          <button className="link" onClick={() => go("mapa", { params: { panel: "hot" } })}>infrastruktura na mapie →</button>
        </section>);
      case "vulnerable": return d.vulnerable ? <VulnerableCard v={d.vulnerable} level={area.level} onPick={(id) => go("mapa", { params: { obj: id } })} /> : null;
      case "forces": return (
        <section className="card">
          <div className="card-head"><h2>{area.level === "gmi" ? "Jednostki i dojazd" : "Siły i środki"}</h2>{d.forces.sample && <span className="chip warn-chip" title="rejestr wypełniony danymi przykładowymi">dane przykładowe</span>}</div>
          {d.stations && (
            <p className={area.level === "gmi" ? "" : "small"}>Na terenie: <b>{d.stations.psp}</b> PSP, <b>{d.stations.osp}</b> OSP.
              {d.stations.psp_minutes && <> Dojazd najbliższej PSP: <b>{fmt(d.stations.psp_minutes[0], 0) === fmt(d.stations.psp_minutes[1], 0) ? fmt(d.stations.psp_minutes[0], 0) : `${fmt(d.stations.psp_minutes[0], 0)}–${fmt(d.stations.psp_minutes[1], 0)}`} min</b>.</>}</p>
          )}
          {d.forces.total === 0 ? <p className="small muted">Brak jednostek w rejestrze dla tego obszaru.</p> : (
            <>
              <p className={area.level === "gmi" ? "small" : "big-num"}>{fmt(d.forces.ready)} <small>z {fmt(d.forces.total)} jednostek gotowych</small></p>
              {area.level !== "gmi" && <table className="table small"><tbody>
                {groupUnits(d.forces.units).map(([kind, row]) => (
                  <tr key={kind}><td>{kind}</td><td>{Object.entries(row).map(([s, n]) => `${s}: ${n}`).join(" · ")}</td></tr>
                ))}
              </tbody></table>}
            </>
          )}
          {d.forces.deficits.length > 0 && <><h4>Deficyty sprzętu</h4><ul className="plain small">{d.forces.deficits.map((t: string) => <li key={t}>{t}</li>)}</ul></>}
          {d.stations?.list?.length > 0 && (
            <details className="small" open={area.level === "gmi"}><summary>jednostki w gminie ({d.stations.list.length})</summary>
              <ul className="plain">{d.stations.list.map((s: any, i: number) => <li key={i}>{s.name} <span className="muted">({s.kind})</span></li>)}</ul>
            </details>
          )}
          <button className="link" onClick={() => go("mapa", { params: { rejestr: "1", panel: "forces" } })}>rejestr sił i środków →</button>
        </section>);
      case "fires": return (
        <section className="card">
          <div className="card-head"><h2>Pożary</h2><span className="small muted">{d.fires.day}</span></div>
          <div className="kv-row">
            <div><span className="big-num">{fmt(d.fires.active)}</span><small>aktywne incydenty</small></div>
            <div><span className="big-num">{fmt(d.fires.hs_24h)}</span><small>wykrycia 24 h</small></div>
            <div><span className="big-num small-num">{d.fires.risk_max != null ? RISK_NAMES[d.fires.risk_max] : "—"}</span><small>najwyższe ryzyko (model)</small></div>
          </div>
          <button className="link" onClick={() => go("mapa", { params: { panel: "fires" } })}>pożary na mapie →</button>
        </section>);
      case "map": return <MiniMap d={d} apiRef={miniApi} />;
      case "children": return !d.child_level ? null : (
        <section className="card">
          <div className="card-head">
            <h2>{({ woj: "Województwa", kppsp: "Komendy PSP", gmi: "Gminy" } as any)[d.child_level]}</h2>
            <span className="small muted">od najbardziej zagrożonych · kliknij, by przejść niżej</span>
          </div>
          {!kids ? <p className="small muted">…</p> : (
            <div className="children-scroll">
              <table className="table small children">
                <thead><tr><th>{d.child_label}</th><th>najwyższe zagrożenie 72 h</th><th>zadania</th><th>zagr. obiekty</th><th>pożary</th></tr></thead>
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
            </div>
          )}
        </section>);
      case "links": return (
        <section className="card">
          <div className="card-head"><h2>Źródła urzędowe</h2></div>
          <ul className="plain small">
            <li><a href="https://meteo.imgw.pl/dyn/?osmet=true" target="_blank" rel="noreferrer">IMGW-PIB — ostrzeżenia meteorologiczne</a></li>
            <li><a href="https://hydro.imgw.pl/" target="_blank" rel="noreferrer">IMGW-PIB — stany wód</a></li>
            <li><a href="https://www.gov.pl/web/rcb" target="_blank" rel="noreferrer">Rządowe Centrum Bezpieczeństwa — komunikaty</a></li>
            <li><a href="https://wody.isok.gov.pl/imap_kzgw/?gpmap=gpPDF" target="_blank" rel="noreferrer">Hydroportal ISOK — mapy zagrożenia powodziowego</a></li>
          </ul>
        </section>);
    }
    return null;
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
            {st.people > 0 && <p className="small people-line" title="Szacunek ludności z siatki Kontur Population skalowany do GUS; powódź — tylko część komórek w strefie zalewowej ISOK Q 1%">
              <b>{people(st.people)}</b> {st.hazard === "flood" ? "w strefie zalewowej Q 1% tam, gdzie powódź" : "na obszarze, gdzie " + (HZ_NOUN[st.hazard] || "zagrożenie")} {st.level >= 3 ? "≥ wysokie" : "≥ umiarkowane"}
              {d.population ? <span className="muted"> · ludność obszaru {people(d.population, false)}</span> : null}</p>}
            {d.area.approx && <p className="small muted">Mała gmina: dane z komórki siatki (~36 km²) obejmującej jej środek — wynik przybliżony.</p>}
            <div className="hz-tiles">
              {d.hazards.map((h: any) => (
                <button key={h.hazard} className={`hz-tile lvl-edge-${h.level}`} onClick={() => go("mapa", { params: { hz: h.hazard } })}
                  title={h.reasons?.join("; ") || "brak istotnych sygnałów"}>
                  <span className="hz-name">{HZ_ICON[h.hazard]} {h.name}</span>
                  <LevelChip level={h.level} />
                  <span className="small muted">{h.level >= 2 ? `od ${h.when}` : "w normie"}</span>
                  {h.level >= 2 && h.reasons?.[0] && <span className="small hz-why">{h.reasons[0]}</span>}
                  {h.level >= 2 && (h.people_3plus || h.people_2plus) > 0 && <span className="small muted">{people(h.level >= 3 ? h.people_3plus : h.people_2plus)}</span>}
                </button>
              ))}
            </div>
          </section>

          <Changes d={d} kids={kids} />

          {LAYOUT[area.level].map((row, i) => (
            <div key={i} className={`pulpit-row cols-${row.length}`}>
              {row.map((col, j) => <div key={j} className="pulpit-col">{col.map((c) => <React.Fragment key={c}>{card(c)}</React.Fragment>)}</div>)}
            </div>
          ))}

          <section className="card wide actions-card">
            <button className="btn primary" onClick={() => setPrinting(miniApi.current?.snapshot() ?? null)}>Meldunek (druk / PDF)</button>
            {areaId !== "pl" && !(STATIC && area.level === "gmi") && <a className="btn" href={`#/raport/${areaId}`}>Analiza historyczna obszaru (pożary, sezonowość, ekspozycja)</a>}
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
      {printing !== false && <Meldunek map={printing} onClose={() => setPrinting(false)} />}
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

/** „Co się zmieniło”: od poprzedniego wydania (archiwum serwera — to samo dla wszystkich) albo od ostatniej wizyty
 *  w tej przeglądarce (migawka w localStorage). */
function Changes({ d, kids }: { d: any; kids: any[] | null }) {
  const { areaId, mode, go } = useApp();
  const [prev, setPrev] = useState<Snap | null | undefined>(undefined);
  const ic = d.issue_changes;
  const [src, setSrc] = useState<"issue" | "visit">(ic?.prev ? "issue" : "visit");
  useEffect(() => { setSrc(ic?.prev ? "issue" : "visit"); }, [areaId, mode, !!ic?.prev]);
  useEffect(() => {
    if (!kids) return;
    const p = loadSnap(areaId, mode);
    setPrev(p);
    if (!p) saveSnap(areaId, mode, snapshot(d, kids));   // pierwsza wizyta: punkt odniesienia na następny raz
  }, [areaId, mode, d, kids]);
  if (prev === undefined || !kids) return null;
  const cur = snapshot(d, kids);
  const ch: Change[] = src === "issue" ? (ic?.changes || []) : prev ? diff(prev, cur, d) : [];
  const mark = () => { saveSnap(areaId, mode, cur); setPrev(cur); };
  const toggle = ic?.prev && (
    <div className="seg small ch-src" role="group" aria-label="Zmiany liczone od">
      <button className={src === "issue" ? "on" : ""} onClick={() => setSrc("issue")} title="Wspólne dla wszystkich: porównanie dwóch ostatnich wydań z archiwum">od poprzedniego wydania</button>
      <button className={src === "visit" ? "on" : ""} onClick={() => setSrc("visit")} title="Tylko w tej przeglądarce: od chwili „Oznacz jako przejrzane”">od mojej wizyty</button>
    </div>
  );
  if (src === "visit" && !prev) return (
    <section className="changes first"><span className="eyebrow">co się zmieniło</span>{toggle}
      <span>Wydanie z {d.issued}: {d.recommendations.open} {zadania(d.recommendations.open)}. Przy następnej wizycie pokażemy tu zmiany od teraz.</span></section>
  );
  const label = src === "issue" ? `wydanie ${whenPl(ic.issue.at)} wobec ${whenPl(ic.prev.at)}` : `od Twojej ostatniej wizyty · ${whenPl(prev!.at)}`;
  return (
    <section className={`changes ${ch.length ? "has" : ""}`}>
      <span className="eyebrow">{label}</span>{toggle}
      {!ch.length ? <span className="muted">Bez zmian.</span> : (
        <ul className="change-list">
          {ch.map((c, i) => (
            <li key={i} className={`ch-${c.dir}`}>
              <span className="ch-mark" aria-hidden>{c.dir === "up" ? "▲" : c.dir === "down" ? "▼" : c.dir === "new" ? "+" : "•"}</span>
              {c.go ? <button className="link" onClick={() => c.go!.area ? go("pulpit", { area: c.go!.area }) : c.go!.rec ? go("mapa", { params: { rec: c.go!.rec, panel: "recs" } }) : go("mapa", { params: { panel: c.go!.panel } })}>{c.text}</button> : c.text}
            </li>
          ))}
        </ul>
      )}
      {src === "visit" && ch.length > 0 && <button className="btn" onClick={mark}>Oznacz jako przejrzane</button>}
    </section>
  );
}

/** odmiana: 1 otwarte zadanie, 2–4 otwarte zadania, 5+ otwartych zadań */
function zadania(n: number) {
  if (n === 1) return "otwarte zadanie";
  const d = n % 10, t = n % 100;
  return d >= 2 && d <= 4 && (t < 12 || t > 14) ? "otwarte zadania" : "otwartych zadań";
}
