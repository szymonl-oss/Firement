import React, { useEffect, useState } from "react";
import Analytics from "./Analytics";
import { ReportView } from "./Ops";
import Pulpit from "./Pulpit";
import MapWorkspace, { type External } from "./map/MapWorkspace";
import { useApp } from "./context";
import { AreaPicker, ModeBanner, LEVEL_OF } from "./ui";
import { Chart, Chevron, Home, MapIcon, Search as SearchIcon, Star, Team, Truck } from "./icons";
import { STATIC, get } from "./api";
import { UserChip, useAuth } from "./auth";
import Journal from "./Journal";
import Sztab from "./Sztab";
import Sluzba from "./Sluzba";
import { Bell } from "./team";
import { ExerciseRunner } from "./live/player";
import Island from "./agent/Island";

export default function App() {
  const { view, extra, go, area, firstVisit, dismissFirst, myArea } = useApp();
  const [picker, setPicker] = useState(false);
  const [palette, setPalette] = useState(false);
  useEffect(() => {   // Ctrl+K / Cmd+K / „/” — wyszukiwanie z każdego miejsca
    const k = (e: KeyboardEvent) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target as HTMLElement)?.tagName || "");
      if ((e.key.toLowerCase() === "k" && (e.ctrlKey || e.metaKey)) || (e.key === "/" && !typing)) { e.preventDefault(); setPalette(true); }
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
  const [ext, setExt] = useState<External>(null);
  const auth = useAuth();
  const outside = auth.enabled && !!auth.user && !auth.inArea(area.id, area.parents);   // zaznaczenie z wyszukiwarki / analityki → mapa sytuacyjna
  const toMap = (e: Omit<NonNullable<External>, "n">) => {
    setExt((x) => ({ ...e, n: (x?.n ?? 0) + 1 })); go("mapa");
  };

  if (view === "raport" && extra) {
    return <ReportView unitId={extra} onClose={() => go("pulpit")}
      onOpenIncident={(id) => { location.hash = `#/incident/${id}`; }} />;
  }
  const TABS: [typeof view, string, string, React.ReactNode][] = [
    ["pulpit", "Pulpit", "Co się zmieniło, co zrobić i kto to robi w wybranym obszarze", <Home />],
    ["mapa", "Mapa", "Mapa sytuacyjna: zagrożenia na 3 doby, ostrzeżenia i wody, pożary, siły, zadania", <MapIcon />],
    ["sztab", "Sztab", "Tablica zadań zespołu, komentarze, przekazanie dyżuru", <Team />],
    ["sluzba", "Służba", "Gotowość (obsada, pojazdy, przeglądy), karty obiektów i czynności kontrolno-rozpoznawcze, zestawienie dobowe", <Truck />],
    ["analityka", "Analityka", "Trafność prognoz, kalibracja progów, statystyki", <Chart />]];
  const pick = (r: any) => {
    if (r.type === "infra") { go("mapa", { params: { obj: r.id } }); return; }
    if (r.type === "admin_unit" && ["woj", "kppsp", "gmi"].includes(r.sub)) { go("pulpit", { area: r.id }); return; }
    toMap({ sel: { type: r.type, id: r.id }, focus: { lat: r.lat, lon: r.lon, zoom: r.type === "fire_station" ? 13 : 9 } });
  };

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/pulpit" title="Pożoga: wspólny obraz sytuacji">
          <svg viewBox="0 0 32 32" width="20" height="20" aria-hidden><path d="M16 2c2 6 9 9 9 17a9 9 0 0 1-18 0c0-5 3-7 4-11 1 3 3 4 3 4s-1-6 2-10z" fill="#e8590c" /></svg>
          <span>Pożoga</span>
        </a>
        <nav className="tabs" aria-label="Widoki">
          {TABS.map(([v, label, title, icon]) => (
            <button key={v} className={view === v ? "on" : ""} title={title} aria-current={view === v ? "page" : undefined} onClick={() => go(v)}>
              {icon}<span>{label}</span>
            </button>
          ))}
        </nav>
        <button className="area-chip" onClick={() => setPicker(true)} title={`Obszar: ${LEVEL_OF[area.level]}. Kliknij, by zmienić`}>
          {myArea === area.id && <Star filled className="mine-star" title="mój obszar" />}
          <span className="area-name">{area.short}</span><Chevron />
        </button>
        <span className="topbar-gap" />
        {STATIC && <DemoBadge />}
        <button className="search-btn" onClick={() => setPalette(true)} title="Szukaj gminy, komendy, remizy, obiektu (Ctrl+K)">
          <SearchIcon /><span>Szukaj</span><kbd>Ctrl K</kbd>
        </button>
        <Bell onOpen={(e) => go("sztab", { area: STATIC ? "pl" : e.area || undefined, params: { rec: e.rec || undefined } })} />
        <UserChip onJournal={() => go("dziennik")} />
      </header>
      {palette && <Palette onPick={pick} onClose={() => setPalette(false)} />}
      {outside && <div className="area-outside" role="status">Obszar poza obszarem Twojego konta ({auth.user!.area_id}) — podgląd tylko do odczytu; decyzje podpisujesz w swoim obszarze.</div>}
      <ModeBanner />
      <ExerciseRunner />
      {(picker || firstVisit) && <AreaPicker first={firstVisit && !picker} onClose={() => { setPicker(false); dismissFirst(); }} />}

      <main className={`main view-${view}`}>
        {view === "mapa" ? (
          <MapWorkspace ext={ext} />
        ) : view === "pulpit" ? (
          <Pulpit />
        ) : view === "dziennik" ? (
          <Journal />
        ) : view === "sztab" ? (
          <Sztab />
        ) : view === "sluzba" ? (
          <Sluzba />
        ) : (
          <Analytics onSelectRegion={(id) => toMap({ sel: { type: "admin_unit", id } })} />
        )}
      </main>
      <Island />
    </div>
  );
}

const KIND_LABEL: Record<string, string> = { admin_unit: "obszar", infra: "obiekt", fire_station: "jednostka", incident: "incydent",
  forest_district: "nadleśnictwo", hydro_station: "wodowskaz" };

/** Paleta wyszukiwania (Ctrl+K): obszary, komendy, remizy, obiekty; strzałki + Enter, Esc zamyka. */
function Palette({ onPick, onClose }: { onPick: (r: any) => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any[]>([]);
  const [i, setI] = useState(0);
  useEffect(() => {
    if (q.trim().length < 2) { setRes([]); return; }
    const t = setTimeout(() => get(`/api/search?q=${encodeURIComponent(q.trim())}`).then((r) => { setRes(r); setI(0); }).catch(() => setRes([])), 160);
    return () => clearTimeout(t);
  }, [q]);
  const choose = (r: any) => { onPick(r); onClose(); };
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") { e.preventDefault(); setI((x) => Math.min(res.length - 1, x + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setI((x) => Math.max(0, x - 1)); }
    else if (e.key === "Enter" && res[i]) choose(res[i]);
  };
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="palette search" role="dialog" aria-label="Szukaj" onClick={(e) => e.stopPropagation()}>
        <div className="palette-input"><SearchIcon /><input autoFocus value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={key}
          placeholder="Gmina, komenda PSP, remiza, szpital, zapora…" aria-label="Szukaj" /><kbd>Esc</kbd></div>
        {res.length > 0 ? (
          <ul role="listbox">
            {res.map((r, k) => (
              <li key={r.type + r.id} role="option" aria-selected={k === i} className={k === i ? "on" : ""} onMouseEnter={() => setI(k)} onClick={() => choose(r)}>
                <span>{r.label}</span><small>{r.sub && r.type !== "admin_unit" ? r.sub : KIND_LABEL[r.type] || r.sub}</small>
              </li>
            ))}
          </ul>
        ) : <p className="palette-hint">{q.trim().length < 2 ? "Wpisz co najmniej 2 litery." : "Brak wyników."}</p>}
      </div>
    </div>
  );
}

/** Wersja demonstracyjna: data danych (paczka dzienna z potoku demo-daily albo zrzut z repozytorium) i ostrzeżenie,
 *  gdy dane są starsze niż 36 h (potok nie zadziałał). */
function DemoBadge() {
  const [d, setD] = useState<any | null>(null);
  useEffect(() => {
    fetch("/data/demo-source.json").then((r) => (r.ok ? r.json() : null)).catch(() => null)
      .then((x) => x ? setD(x) : get("/api/delta/meta").then((m) => setD({ source: "snapshot", issued: m.issued })).catch(() => {}));
  }, []);
  if (!d?.issued) return null;
  const at = d.generated_at ? new Date(d.generated_at) : new Date(`${d.issued}T09:00:00`);
  const stale = Date.now() - at.getTime() > 36 * 3600e3;
  const when = at.toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const title = (d.source === "daily" ? `Dane odświeżane codziennie ok. 09:00 UTC (potok demo-daily). Ostatnie: ${when}.`
    : `Dane ze zrzutu w repozytorium (${d.issued})${d.reason ? ` — ${d.reason}` : ""}.`)
    + " Pożary (ryzyko z modelu, wykrycia FIRMS) pochodzą ze zrzutu referencyjnego; radar w demo bez kalibracji na bieżąco.";
  return (
    <span className={`demo-badge ${stale ? "stale" : ""}`} title={title} role="status">
      {stale ? "Demo nieaktualne: " : "Demo, "}dane z {d.issued.slice(8, 10)}.{d.issued.slice(5, 7)}
    </span>
  );
}
