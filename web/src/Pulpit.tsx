import React, { useEffect, useRef, useState } from "react";
import { get, STATIC, fmt, RISK_NAMES, people } from "./api";
import { useApp, modeInfo } from "./context";
import { AreaBreadcrumb, AreaPicker, LevelChip, LevelDot, LEVEL_NAMES, cleanName, hazardLabel } from "./ui";
import { Diamond, Down, HzIcon, Plus, Print, Star, Up } from "./icons";
import { RecCard } from "./RecCard";
import Meldunek from "./Meldunek";
import { snapshot, loadSnap, saveSnap, diff, whenPl, type Snap, type Change } from "./changes";
import type { MapApi } from "./map/SituationMap";
import { SubscribeBox } from "./Ops";
import { SECTOR_COLOR } from "./Infra";
import { WarnCard, VulnerableCard, MiniMap } from "./PulpitCards";
import { useLive } from "./live/store";
import { ExerciseStart } from "./live/player";
import { TerazCard } from "./Teraz";

/** Pulpit obszaru — strona startowa na każdym szczeblu (kraj, województwo, komenda PSP, gmina):
 *  co się dzieje, co nadchodzi, co zrobić, co jest zagrożone, jakie są siły; podjednostki do przejścia niżej. */

/** Kolejność kart wg szczebla: wiersz = kolumny, kolumna = karty z góry na dół. */
const LAYOUT: Record<string, string[][][]> = {
  pl: [[["map"], ["children"]], [["todo", "warn", "nowcast"], ["forces"]], [["infra"], ["fires"]]],
  woj: [[["map"], ["children"]], [["todo", "warn", "nowcast"], ["forces"]], [["infra"], ["fires"]]],
  kppsp: [[["todo", "warn", "nowcast"], ["forces"]], [["infra", "vulnerable"], ["map", "fires"]], [["children"]]],
  gmi: [[["todo", "warn", "nowcast"], ["forces"]], [["vulnerable"], ["map", "fires"]], [["links"]]],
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
    if (areaId.startsWith("gmi:")) { setKids([]); return; }   // gmina nie ma szczebla niżej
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
            <h2>Do zrobienia</h2>
            <span className="small muted">{d.recommendations.open} {otwarte(d.recommendations.open)}</span>
          </div>
          {area.level === "gmi" && <p className="small muted">Zadania komendy PSP obejmujące tę gminę.</p>}
          {d.recommendations.top.length === 0 ? <p className="small muted">Nic otwartego w tym obszarze.</p> : (
            d.recommendations.top.slice(0, 3).map((r: any) => (
              <RecCard key={r.id} r={r} open={open === r.id} onClick={() => setOpen(open === r.id ? null : r.id)} onStatus={load} />
            ))
          )}
          {d.recommendations.open > 3 && <button className="link" onClick={() => go("mapa", { params: { panel: "recs" } })}>Wszystkie zadania ({d.recommendations.open})</button>}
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
          <ReadinessLine areaId={areaId} />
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
      <Head onPick={() => setPicker(true)} mine={myArea === areaId} onMine={() => setMyArea(myArea === areaId ? null : areaId)}
        issued={d?.issue_changes?.issue?.at ? whenPl(d.issue_changes.issue.at) : d?.issued} onPrint={d ? () => setPrinting(miniApi.current?.snapshot() ?? null) : undefined} />
      {picker && <AreaPicker onClose={() => setPicker(false)} />}
      {!d || d.area.id !== areaId || area.id !== areaId ? <p className="muted">Wczytywanie obrazu sytuacji…</p> : (
        <>
          <Situation d={d} />
          <LiveStrip />

          <div className="trio">
            <Changes d={d} kids={kids} />
            <TerazCard />
            <TeamCard areaId={areaId} live={live} />
          </div>

          {LAYOUT[area.level].map((row, i) => (
            <div key={i} className={`pulpit-row cols-${row.length}`}>
              {row.map((col, j) => <div key={j} className="pulpit-col">{col.map((c) => <React.Fragment key={c}>{card(c)}</React.Fragment>)}</div>)}
            </div>
          ))}

          <footer className="pulpit-foot">
            {areaId !== "pl" && !(STATIC && area.level === "gmi") && <a href={`#/raport/${areaId}`}>Analiza historyczna obszaru</a>}
            {!STATIC && live && areaId !== "pl" && <button className="link" onClick={() => setSubscribe(!subscribe)}>Powiadamiaj mnie o zmianach</button>}
            <details className="how-to">
              <summary>Jak czytać pulpit</summary>
              <dl className="glossary">
                <dt>Poziomy</dt><dd>niskie, umiarkowane, wysokie, bardzo wysokie. Liczy je silnik z jawnych progów: prognoza pogody, wodowskazy, ostrzeżenia IMGW, strefy zalewowe. Kolor zawsze idzie w parze ze słowem.</dd>
                <dt>Strefa zalewowa (Q 1%)</dt><dd>teren zalewany średnio raz na 100 lat (tzw. woda stuletnia), według map ISOK.</dd>
                <dt>Zadania</dt><dd>rekomendacje dla tego obszaru i wydane szczebel wyżej, które go obejmują. Decyzje trafiają do dziennika.</dd>
                <dt>Tryb pracy</dt><dd>stan rzeczywisty, ćwiczenie (dane syntetyczne) albo odtworzenie zdarzenia (dane archiwalne). Zmienisz go w menu konta.</dd>
                <dt>Dokładność</dt><dd>siatka ok. 36 km²; dla małych gmin wynik jest przybliżony. Infrastruktura z OpenStreetMap, rejestr sił z danymi przykładowymi.</dd>
              </dl>
            </details>
          </footer>
          {subscribe && <div className="subscribe-wrap"><SubscribeBox areaId={areaId} areaName={area.name} defaultTopic="delta" /></div>}
        </>
      )}
      {printing !== false && <Meldunek map={printing} onClose={() => setPrinting(false)} />}
    </div>
  );
}

function Head({ onPick, mine, onMine, issued, onPrint }: { onPick: () => void; mine?: boolean; onMine?: () => void; issued?: string; onPrint?: () => void }) {
  const { area } = useApp();
  return (
    <header className="pulpit-head">
      <div className="ph-left">
        <span className="eyebrow">{area.level_label}</span>
        <div className="ph-title">
          <AreaBreadcrumb />
          {onMine && <button className={`star-btn ${mine ? "on" : ""}`} onClick={onMine} aria-pressed={!!mine}
            title={mine ? "Mój obszar: Pożoga otwiera się tutaj. Kliknij, by odznaczyć" : "Ustaw jako mój obszar: Pożoga będzie otwierać się tutaj"}>
            <Star filled={mine} /><span>{mine ? "mój obszar" : "ustaw jako mój"}</span></button>}
          <button className="link change-area" onClick={onPick}>zmień</button>
        </div>
      </div>
      <div className="pulpit-head-actions">
        {issued && <span className="small muted">Wydanie {issued}</span>}
        {onPrint && <button className="btn" onClick={onPrint}><Print /> Meldunek do druku</button>}
      </div>
    </header>
  );
}

/** Sytuacja jednym zdaniem: najwyższe zagrożenie, skąd się bierze, kogo dotyczy; zjawiska w normie zwinięte do jednej linii. */
function Situation({ d }: { d: any }) {
  const { go } = useApp();
  const st = d.status;
  const hz = [...d.hazards].sort((a: any, b: any) => b.level - a.level);
  const hot = hz.filter((h: any) => h.level >= 2);
  const calm = hz.filter((h: any) => h.level < 2);
  const top = hot[0];
  const head = top ? `${hazardLabel(top)}: ${LEVEL_NAMES[top.level]} ${top.when === "dziś" ? "od dziś" : `od ${top.when}`}` : "Bez istotnych zagrożeń w najbliższych 3 dobach";
  return (
    <section className="status-card situation">
      <h1><LevelDot level={top ? top.level : 1} />{head}</h1>
      {top?.reasons?.[0] && <p className="sit-why">{sentence(top.reasons[0])}</p>}
      {st.people > 0 && <p className="people-line">{peopleSentence(st.people, st.hazard, st.level)}{d.population ? <span className="muted"> Obszar liczy {people(d.population, false).replace("~", "ok. ")} mieszkańców.</span> : null}</p>}
      {d.area.approx && <p className="small muted">Mała gmina: wynik z komórki siatki (ok. 36 km²) obejmującej jej środek.</p>}
      {hot.length > 0 && (
        <div className="hz-tiles">
          {hot.map((h: any) => (
            <button key={h.hazard} className={`hz-tile tint-${h.level}`} onClick={() => go("mapa", { params: { hz: h.hazard } })}
              title={h.reasons?.join("; ") || ""}>
              <span className="hz-name"><HzIcon hazard={h.hazard} /> {hazardLabel(h)}</span>
              <LevelChip level={h.level} label={`${LEVEL_NAMES[h.level]}, od ${h.when}`} />
              {h.reasons?.[0] && <span className="small hz-why">{sentence(h.reasons[0])}</span>}
              {(h.level >= 3 ? h.people_3plus : h.people_2plus) > 0 && <span className="small muted">{people(h.level >= 3 ? h.people_3plus : h.people_2plus).replace("~", "ok. ")}</span>}
            </button>
          ))}
        </div>
      )}
      {calm.length > 0 && <p className="hz-calm">W normie: {calm.map((h: any) => h.name.toLowerCase()).join(", ")}.</p>}
    </section>
  );
}

/** „Kto to robi”: zadania w toku z wykonawcą, bez wykonawcy, ostatnie przekazanie dyżuru (tablica Sztabu). */
/** Skrót gotowości (Służba → Gotowość): pojazdy poza dysponowaniem i terminy przeglądów. */
function ReadinessLine({ areaId }: { areaId: string }) {
  const { go } = useApp();
  const [r, setR] = useState<any>(null);
  useEffect(() => { setR(null); get(`/api/readiness/summary?area=${areaId}`).then(setR).catch(() => setR(null)); }, [areaId]);
  if (!r) return null;
  const broken = r.broken.length;
  return (
    <p className="small">Pojazdy poza dysponowaniem (naprawa, przegląd): <b className={broken ? "sl-bad" : ""}>{broken}</b> ·
      przeglądy po terminie: <b className={r.overdue.length ? "sl-bad" : ""}>{r.overdue.length}</b> · w ciągu {r.due_days} dni: <b>{r.due.length}</b>{" "}
      <button className="link" onClick={() => go("sluzba", { params: { t: "gotowosc" } })}>gotowość →</button></p>
  );
}

function TeamCard({ areaId, live }: { areaId: string; live: boolean }) {
  const { go } = useApp();
  const [b, setB] = useState<any>(undefined);
  const [ho, setHo] = useState<any>(null);
  useEffect(() => {
    setB(undefined); setHo(null);
    if (!live || (STATIC && !/^(pl|woj:)/.test(areaId))) { setB(null); return; }   // demo: tablice tylko kraju i województw
    get(`/api/team/board/${areaId}`).then(setB).catch(() => setB(null));
    get(`/api/team/handover/${areaId}`).then(setHo).catch(() => setHo(null));
  }, [areaId, live]);
  const cols = b?.columns || {};
  const open = [...(cols["nowa"] || []), ...(cols["przyjęta"] || [])];
  const doing = open.filter((c: any) => c.assignee);
  const nobody = open.filter((c: any) => !c.assignee);
  const last = ho?.handovers?.[0];
  return (
    <section className="card team-card">
      <div className="card-head"><h2>Kto to robi</h2><button className="link" onClick={() => go("sztab")}>Sztab</button></div>
      {b === undefined ? <p className="small muted">…</p> : !b ? (
        <p className="small muted">{!live ? "W ćwiczeniu i odtworzeniu zadań się nie przydziela." : STATIC ? "Sztab demo: kraj i województwa." : "Tablica zespołu jest dostępna dla województw i kraju."}</p>
      ) : (
        <>
          <ul className="who-list">
            {doing.slice(0, 3).map((c: any) => (
              <li key={c.id}><span className="avatar sm" aria-hidden>{initials(c.assignee.display_name)}</span>
                <span><b>{cleanName(c.assignee.display_name)}</b><span className="small muted">{c.title}</span></span></li>
            ))}
          </ul>
          <p className={`small ${nobody.length ? "warn-text" : "muted"}`}>{nobody.length ? `${nobody.length} ${zadania(nobody.length).replace(/^otwart\S+ /, "")} bez wykonawcy` : "Każde otwarte zadanie ma wykonawcę."}</p>
          {last && <p className="small muted">Ostatnia zmiana dyżuru: {cleanName(last.from_name || last.from_user || "")} → {last.ack_at ? `${cleanName(last.ack_name || "")} (potwierdzone)` : "czeka na potwierdzenie"}.</p>}
        </>
      )}
    </section>
  );
}

const initials = (n: string) => cleanName(n).split(/\s+/).filter((w) => /^\p{Lu}/u.test(w)).slice(-2).map((w) => w[0]).join("");
/** Pierwsza litera wielka, kropka na końcu, bez technicznych nawiasów z liczbami w środku zdania. */
function sentence(t: string) {
  const x = t.trim().replace(/\s+—\s+/g, ": ");
  return x.charAt(0).toUpperCase() + x.slice(1) + (/[.!?)]$/.test(x) ? "" : ".");
}
function peopleSentence(n: number, hazard: string, level: number) {
  const who = people(n).replace("~", "Ok. ");
  const where = hazard === "flood" ? "w strefie zalewowej (woda stuletnia)" : "na terenie objętym zagrożeniem";
  return `${who} ${where}, gdzie poziom jest ${level >= 3 ? "wysoki lub wyższy" : "co najmniej umiarkowany"}.`;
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
      <button className={src === "issue" ? "on" : ""} onClick={() => setSrc("issue")} title="Wspólne dla wszystkich: porównanie dwóch ostatnich wydań z archiwum">od wydania</button>
      <button className={src === "visit" ? "on" : ""} onClick={() => setSrc("visit")} title="Tylko w tej przeglądarce: od chwili „Oznacz jako przejrzane”">od mojej wizyty</button>
    </div>
  );
  if (src === "visit" && !prev) return (
    <section className="card changes first"><div className="card-head"><h2>Co się zmieniło</h2></div>{toggle}
      <p className="small">Pierwsza wizyta w tym obszarze: {d.recommendations.open} {zadania(d.recommendations.open)}. Następnym razem pokażemy tu zmiany od teraz.</p></section>
  );
  const label = src === "issue" ? `Wydanie ${whenPl(ic.issue.at)} wobec ${whenPl(ic.prev.at)}` : `Od Twojej wizyty ${whenPl(prev!.at)}`;
  return (
    <section className={`card changes ${ch.length ? "has" : ""}`}>
      <div className="card-head"><h2>Co się zmieniło</h2></div>
      {toggle}
      <p className="small muted ch-label">{label}</p>
      {!ch.length ? <p className="small">Bez zmian.</p> : (
        <ul className="change-list">
          {ch.map((c, i) => (
            <li key={i} className={`ch-${c.dir}`}>
              <span className="ch-mark" aria-hidden>{c.dir === "up" ? <Up /> : c.dir === "down" ? <Down /> : c.dir === "new" ? <Plus /> : <Diamond />}</span>
              {c.go ? <button className="link" onClick={() => c.go!.area ? go("pulpit", { area: c.go!.area }) : c.go!.rec ? go("mapa", { params: { rec: c.go!.rec, panel: "recs" } }) : go("mapa", { params: { panel: c.go!.panel } })}>{c.text}</button> : c.text}
            </li>
          ))}
        </ul>
      )}
      {src === "visit" && ch.length > 0 && <button className="btn" onClick={mark}>Oznacz jako przejrzane</button>}
    </section>
  );
}

/** „1 otwarte”, „3 otwarte”, „7 otwartych” */
function otwarte(n: number) {
  const d = n % 10, t = n % 100;
  return n === 1 || (d >= 2 && d <= 4 && (t < 12 || t > 14)) ? "otwarte" : "otwartych";
}

/** odmiana: 1 otwarte zadanie, 2–4 otwarte zadania, 5+ otwartych zadań */
function zadania(n: number) {
  if (n === 1) return "otwarte zadanie";
  const d = n % 10, t = n % 100;
  return d >= 2 && d <= 4 && (t < 12 || t > 14) ? "otwarte zadania" : "otwartych zadań";
}


/** Praca na żywo na Pulpicie: akcje w toku i propozycje AI czekające na decyzję (tylko instancja z kontami / ćwiczenie). */
function LiveStrip() {
  const live = useLive();
  const { go } = useApp();
  if (!live.available) return STATIC ? (
    <section className="card live-strip" aria-label="Praca na żywo">
      <span><b>Praca na żywo z asystentem AI</b><span className="muted"> · zgłoszenia, dysponowanie, meldunki i propozycje AI do decyzji.
        W demo — ćwiczenie z nagranym przebiegiem; Twoje decyzje zmieniają jego dalszy ciąg.</span></span>
      <ExerciseStart all />
    </section>) : null;
  const open = live.incidents.filter((i) => i.status !== "zakończone");
  const pend = live.proposals.filter((p) => p.status === "oczekuje").length;
  const urgent = open.filter((i) => i.priority === 1).length;
  return (
    <section className="card live-strip" aria-label="Praca na żywo">
      <span><b>Akcje w toku: {open.length}</b>{urgent ? <span className="muted"> · pilne {urgent}</span> : ""}
        {open.slice(0, 3).map((i) => <span key={i.id} className="muted"> · #{i.id} {i.title} ({i.status})</span>)}</span>
      {pend > 0 && <span><span className="ai-tag">AI</span> propozycje do decyzji: <b>{pend}</b></span>}
      <button className="link" onClick={() => go("mapa", { params: { panel: pend ? "ai" : "live" } })}>{pend ? "decyduj na mapie →" : "akcje na mapie →"}</button>
    </section>
  );
}
