import React, { useEffect, useState } from "react";
import Analytics from "./Analytics";
import { ReportView } from "./Ops";
import Pulpit from "./Pulpit";
import MapWorkspace, { type External } from "./map/MapWorkspace";
import { useApp } from "./context";
import { AreaPicker, ModeBanner, ModeSelect, LEVEL_OF } from "./ui";
import { get } from "./api";

const MAP_VIEWS = new Set(["zagrozenia", "pozary", "infra"]);

export default function App() {
  const { view, extra, go, area, firstVisit, dismissFirst } = useApp();
  const [picker, setPicker] = useState(false);
  const [ext, setExt] = useState<External>(null);   // zaznaczenie z wyszukiwarki / analityki → mapa sytuacyjna
  const toMap = (v: "zagrozenia" | "pozary" | "infra", e: Omit<NonNullable<External>, "n">) => {
    setExt((x) => ({ ...e, n: (x?.n ?? 0) + 1 })); go(v);
  };

  if (view === "raport" && extra) {
    return <ReportView unitId={extra} onClose={() => go("pulpit")}
      onOpenIncident={(id) => { location.hash = `#/incident/${id}`; }} />;
  }
  const TABS: [typeof view, string, string][] = [
    ["pulpit", "Pulpit", "Sytuacja, zadania i zagrożenia dla wybranego obszaru"],
    ["zagrozenia", "Zagrożenia", "Mapa sytuacyjna: wszystkie zagrożenia 72 h i najbliższe godziny, ostrzeżenia, siły, zadania"],
    ["pozary", "Pożary", "Mapa sytuacyjna: pożary, wykrycia satelitarne, ryzyko pożaru (model)"],
    ["infra", "Infrastruktura", "Mapa sytuacyjna: energetyka, gaz, woda, drogi, kolej, szpitale… w strefach zagrożeń"],
    ["analityka", "Analityka", "Statystyki, walidacja modelu, porównania jednostek"]];

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg viewBox="0 0 32 32" width="22" height="22"><path d="M16 2c2 6 9 9 9 17a9 9 0 0 1-18 0c0-5 3-7 4-11 1 3 3 4 3 4s-1-6 2-10z" fill="#f28c3e" /></svg>
          <span>POŻOGA</span><small className="brand-sub">wspólny obraz sytuacji · Polska</small>
        </div>
        <nav className="tabs">
          {TABS.map(([v, label, title]) => (
            <button key={v} className={view === v ? "on" : ""} title={title} onClick={() => go(v)}>
              {label}{MAP_VIEWS.has(v) && <span className="tab-map" aria-hidden>◱</span>}
            </button>
          ))}
        </nav>
        <button className="area-chip" onClick={() => setPicker(true)} title="Zmień obszar (kraj, województwo, komenda PSP, gmina)">
          <span className="eyebrow">{LEVEL_OF[area.level]}</span><b>{area.short}</b><span className="caret">▾</span>
        </button>
        <Search onPick={(r) => {
          if (r.type === "infra") { go("infra", { params: { obj: r.id } }); return; }
          if (r.type === "admin_unit" && ["woj", "kppsp", "gmi"].includes(r.sub)) { go("pulpit", { area: r.id }); return; }
          toMap(MAP_VIEWS.has(view) ? (view as any) : "pozary",
            { sel: { type: r.type, id: r.id }, focus: { lat: r.lat, lon: r.lon, zoom: r.type === "fire_station" ? 13 : 9 } });
        }} />
        <ModeSelect />
      </header>
      <ModeBanner />
      {(picker || firstVisit) && <AreaPicker first={firstVisit && !picker} onClose={() => { setPicker(false); dismissFirst(); }} />}

      <main className={`main view-${view}`}>
        {MAP_VIEWS.has(view) ? (
          <MapWorkspace preset={view as any} ext={ext} />
        ) : view === "pulpit" ? (
          <Pulpit />
        ) : (
          <Analytics onSelectRegion={(id) => toMap("pozary", { sel: { type: "admin_unit", id } })} />
        )}
      </main>
    </div>
  );
}

function Search({ onPick }: { onPick: (r: any) => void }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any[]>([]);
  useEffect(() => {
    if (q.length < 2) { setRes([]); return; }
    const t = setTimeout(() => get(`/api/search?q=${encodeURIComponent(q)}`).then(setRes).catch(() => setRes([])), 200);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <div className="search">
      <input placeholder="Szukaj: gmina, nadleśnictwo, komenda PSP, remiza, szpital, zapora…" value={q} onChange={(e) => setQ(e.target.value)} />
      {res.length > 0 && (
        <ul>
          {res.map((r) => (
            <li key={r.type + r.id} onClick={() => { onPick(r); setQ(""); setRes([]); }}>
              {r.label} <small>{r.sub}</small>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
