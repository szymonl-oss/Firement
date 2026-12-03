import React, { useEffect, useState } from "react";
import Analytics from "./Analytics";
import { ReportView } from "./Ops";
import Pulpit from "./Pulpit";
import MapWorkspace, { type External } from "./map/MapWorkspace";
import { useApp } from "./context";
import { AreaPicker, ModeBanner, ModeSelect, LEVEL_OF } from "./ui";
import { STATIC, get } from "./api";
import { UserChip, useAuth } from "./auth";
import Journal from "./Journal";
import Sztab from "./Sztab";
import { Bell } from "./team";

export default function App() {
  const { view, extra, go, area, firstVisit, dismissFirst } = useApp();
  const [picker, setPicker] = useState(false);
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
  const TABS: [typeof view, string, string][] = [
    ["pulpit", "Pulpit", "Sytuacja, zadania i zagrożenia dla wybranego obszaru"],
    ["mapa", "Mapa", "Jedna mapa sytuacyjna: zagrożenia 72 h, ostrzeżenia i wody, pożary, zagrożona infrastruktura, siły i zadania"],
    ["sztab", "Sztab", "Praca zespołu w obszarze: tablica zadań z wykonawcami, komentarze, zdarzenia na żywo, przekazanie dyżuru"],
    ["analityka", "Analityka", "Statystyki, walidacja modelu, porównania jednostek"]];

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg viewBox="0 0 32 32" width="22" height="22"><path d="M16 2c2 6 9 9 9 17a9 9 0 0 1-18 0c0-5 3-7 4-11 1 3 3 4 3 4s-1-6 2-10z" fill="#f28c3e" /></svg>
          <span>POŻOGA</span><small className="brand-sub">wspólny obraz sytuacji · Polska</small>
        </div>
        {STATIC && <DemoBadge />}
        <nav className="tabs">
          {TABS.map(([v, label, title]) => (
            <button key={v} className={view === v ? "on" : ""} title={title} onClick={() => go(v)}>
              {label}
            </button>
          ))}
        </nav>
        <button className="area-chip" onClick={() => setPicker(true)} title="Zmień obszar (kraj, województwo, komenda PSP, gmina)">
          <span className="eyebrow">{LEVEL_OF[area.level]}</span><b>{area.short}</b><span className="caret">▾</span>
        </button>
        <Search onPick={(r) => {
          if (r.type === "infra") { go("mapa", { params: { obj: r.id } }); return; }
          if (r.type === "admin_unit" && ["woj", "kppsp", "gmi"].includes(r.sub)) { go("pulpit", { area: r.id }); return; }
          toMap({ sel: { type: r.type, id: r.id }, focus: { lat: r.lat, lon: r.lon, zoom: r.type === "fire_station" ? 13 : 9 } });
        }} />
        <ModeSelect />
        <Bell onOpen={(e) => go("sztab", { area: STATIC ? "pl" : e.area || undefined, params: { rec: e.rec || undefined } })} />
        <UserChip onJournal={() => go("dziennik")} />
      </header>
      {outside && <div className="area-outside" role="status">Obszar poza obszarem Twojego konta ({auth.user!.area_id}) — podgląd tylko do odczytu; decyzje podpisujesz w swoim obszarze.</div>}
      <ModeBanner />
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
        ) : (
          <Analytics onSelectRegion={(id) => toMap({ sel: { type: "admin_unit", id } })} />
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
      {stale ? "⚠ demo nieaktualne · " : ""}dane z {d.issued.slice(8, 10)}.{d.issued.slice(5, 7)}{d.source === "daily" ? " · codziennie" : ""}
    </span>
  );
}
