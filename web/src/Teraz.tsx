import React, { useEffect, useState } from "react";
import { get, STATIC } from "./api";
import { useApp } from "./context";
import { useAttention, type Item } from "./attention";
import { PROFILES, PROFILE_IDS, setProfile, useProfile, type ProfileId } from "./profile";
import { Bell, Check, Close, Diamond, Flame, HzIcon, Info, Truck, Warn, Waves } from "./icons";
import { LEVEL_NAMES } from "./ui";
import { DecisionPanel } from "./Decyzje";

/** Karta „Teraz” na Pulpicie: trzy pasma ważności dla profilu widoku. „Działaj teraz” zawsze rozwinięte,
 *  „Obserwuj” — 5 pozycji i „pokaż wszystkie”, „Tło” — tylko liczba z „pokaż”. Przy każdej pozycji powód,
 *  źródło i wiek danych. Nic nie znika po cichu: licznik ukrytych zawsze widać. */
const KIND_LABEL: Record<string, string> = { akcja: "akcja", propozycja: "propozycja AI", "zgłoszenie": "zgłoszenie",
  zagrozenie: "zagrożenie 72 h", teraz: "najbliższe godziny", rekomendacja: "zadanie", ostrzezenie: "ostrzeżenie",
  wodowskaz: "wodowskaz", infrastruktura: "infrastruktura", sily: "siły", sluzba: "Służba", zrodlo: "źródło danych" };

function KindIcon({ it }: { it: Item }) {
  const hz = it.id.startsWith("hz:") || it.id.startsWith("nc:") ? it.id.split(":")[1] : null;
  switch (it.kind) {
    case "zagrozenie": case "teraz": return <HzIcon hazard={hz} />;
    case "ostrzezenie": return <Warn />;
    case "wodowskaz": return <Waves />;
    case "rekomendacja": return <Check />;
    case "infrastruktura": return <Diamond />;
    case "sily": case "sluzba": return <Truck />;
    case "akcja": return <Flame />;
    case "zgłoszenie": return <Bell />;
    case "propozycja": return <span className="ai-tag">AI</span>;
    default: return <Info />;
  }
}

export function ageText(at?: string | null): string {
  if (!at) return "";
  const t = Date.parse(at.includes("T") ? at : `${at}T06:00:00Z`);
  if (!Number.isFinite(t)) return "";
  const m = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (m < 2) return "przed chwilą";
  if (m < 90) return `${m} min temu`;
  if (m < 48 * 60) return `${Math.round(m / 60)} h temu`;
  return `${Math.round(m / 1440)} dni temu`;
}

function Row({ it, onOpen }: { it: Item & { t: number }; onOpen: (it: Item) => void }) {
  return (
    <li className={`now-item t${it.t}`}>
      <span className="now-ic" aria-hidden><KindIcon it={it} /></span>
      <div className="now-body">
        <button className="link now-title" onClick={() => onOpen(it)} disabled={!it.link}>{it.title}</button>
        {it.level != null && it.level >= 2 && !it.title.includes(LEVEL_NAMES[it.level]) && <span className={`lvl-word l${it.level}`}> · {LEVEL_NAMES[it.level]}</span>}
        <div className="small muted now-why"><span className="now-k">{KIND_LABEL[it.kind] ?? it.kind}</span> · dlaczego: {it.why}</div>
        <div className="small muted now-src">{it.source}{it.at ? ` · dane ${ageText(it.at)}` : ""}</div>
      </div>
    </li>
  );
}

export function TerazCard() {
  const { go } = useApp();
  const a = useAttention();
  const [more2, setMore2] = useState(false);
  const [show3, setShow3] = useState(false);
  const [sources, setSources] = useState(false);
  // domyślnie „Do decyzji” (sytuacja w 3 zdaniach + najwyżej 5 decyzji); pełna lista w pasmach — na życzenie
  const [full, setFull] = useState(() => { try { return localStorage.getItem("pozoga.nowFull") === "1"; } catch { return false; } });
  const setFullP = (v: boolean) => { setFull(v); try { localStorage.setItem("pozoga.nowFull", v ? "1" : "0"); } catch { /* */ } };
  const open = (it: Item) => {
    if (!it.link) return;
    if (it.link.view === "zrodla") { setSources(true); return; }
    const params = { ...(it.link.params ?? {}) };
    if (it.link.view === "mapa" && it.lat != null && it.lon != null && !params.op && !params.rec) params.ll = `${it.lat.toFixed(4)},${it.lon.toFixed(4)},10`;
    go(it.link.view as any, { area: it.link.area, params });
  };
  const p = a.profile;
  const t3kinds = Object.entries(a.t3.reduce((m: Record<string, number>, x) => ({ ...m, [x.kind]: (m[x.kind] ?? 0) + 1 }), {}));
  return (
    <section className="card now" aria-label="Teraz">
      <div className="card-head">
        <h2>Teraz</h2>
        <span className="small muted" title={PROFILES[p.id].hint}>widok: {PROFILES[p.id].short}{p.manual ? " (zmieniony)" : ""}</span>
      </div>
      {p.manual && <p className="small now-prof">Widok zmieniony ręcznie na „{PROFILES[p.id].label}”.{" "}
        <button className="link" onClick={() => setProfile(null)}>Przywróć {PROFILES[p.auto].short}</button></p>}
      {!full ? <>
        <DecisionPanel onOpenItem={open} onAllTabs={() => setFullP(true)} allLabel="Pełna lista w pasmach (z powodami i źródłami) →" />
      </> : <>
      <p className="small"><button className="link" onClick={() => setFullP(false)}>← tylko decyzje</button></p>
      {a.err && !a.srv && <p className="small muted">Część pozycji niedostępna ({STATIC ? "poza zakresem demo" : a.err}); widać tylko dziennik akcji.</p>}
      {!a.srv && !a.err ? <p className="small muted">Wczytywanie…</p> : (
        <>
          <h3 className="now-band b1">Działaj teraz <span className="muted small">({a.t1.length})</span></h3>
          {a.t1.length === 0 ? <p className="small muted">Nic, co wymaga działania w tej chwili.</p>
            : <ul className="now-list">{a.t1.map((it) => <Row key={it.id} it={it} onOpen={open} />)}</ul>}
          <h3 className="now-band b2">Obserwuj <span className="muted small">({a.t2.length})</span></h3>
          {a.t2.length === 0 ? <p className="small muted">Brak.</p> : (
            <ul className="now-list">{(more2 ? a.t2 : a.t2.slice(0, 5)).map((it) => <Row key={it.id} it={it} onOpen={open} />)}</ul>)}
          {a.t2.length > 5 && <button className="link small" onClick={() => setMore2(!more2)}>{more2 ? "zwiń" : `pokaż wszystkie (${a.t2.length})`}</button>}
          <h3 className="now-band b3">Tło <span className="muted small">({a.t3.length})</span></h3>
          {a.t3.length > 0 && <p className="small muted">{t3kinds.map(([k, n]) => `${KIND_LABEL[k] ?? k}: ${n}`).join(" · ")}{" "}
            <button className="link" onClick={() => setShow3(!show3)}>{show3 ? "ukryj" : "pokaż"}</button></p>}
          {show3 && <ul className="now-list">{a.t3.map((it) => <Row key={it.id} it={it} onOpen={open} />)}</ul>}
          <p className="small muted now-foot">
            Reguły ważności v{a.srv?.rules_version ?? 1} — jawne, opisane w README. {a.srv?.sources && (
              <button className="link" onClick={() => setSources(true)}>Stan źródeł: {a.srv.sources.counts["aktualne"] ?? 0} aktualnych,
                {" "}{(a.srv.sources.counts["opóźnione"] ?? 0) + (a.srv.sources.counts["nieaktualne"] ?? 0)} opóźnionych</button>)}
          </p>
        </>
      )}
      </>}
      {sources && <SourcesPanel onClose={() => setSources(false)} />}
    </section>
  );
}

/** Przełącznik „Widok jak: …” (menu konta). */
export function ProfileSelect() {
  const p = useProfile();
  return (
    <div className="menu-row">
      <label className="menu-label" htmlFor="prof-sel">Widok jak</label>
      <select id="prof-sel" value={p.manual ? p.id : ""} onChange={(e) => setProfile((e.target.value || null) as ProfileId | null)}
        title={`Automatycznie: ${PROFILES[p.auto].label} — ${p.why}`}>
        <option value="">automatycznie: {PROFILES[p.auto].short}</option>
        {PROFILE_IDS.filter((id) => id !== p.auto).map((id) => <option key={id} value={id}>{PROFILES[id].label}</option>)}
      </select>
    </div>
  );
}

const ST_CLASS: Record<string, string> = { aktualne: "ok", "opóźnione": "late", nieaktualne: "stale", brak: "none" };

/** Stan źródeł danych: ostatnie dane, oczekiwany odstęp, status — i które warstwy mapy z nich korzystają. */
export function SourcesPanel({ onClose }: { onClose: () => void }) {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { get("/api/sources/status").then(setD).catch((e) => setErr(String(e.message || e))); }, []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k); return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  const every = (m: number) => m < 120 ? `${m} min` : m < 2880 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} dni`;
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal sources" role="dialog" aria-label="Stan źródeł danych" onClick={(e) => e.stopPropagation()}>
        <div className="card-head"><h2>Stan źródeł danych</h2><button className="icon-btn" onClick={onClose} aria-label="Zamknij"><Close /></button></div>
        {STATIC && <p className="small muted">Demo: stan z chwili przygotowania danych demonstracyjnych (odświeżane raz na dobę) — nie na żywo.</p>}
        {err ? <p className="small muted">Niedostępne ({err}).</p> : !d ? <p className="small muted">Wczytywanie…</p> : (
          <>
            <p className="small muted">Sprawdzono {new Date(d.checked_at).toLocaleString("pl-PL")}. „Aktualne” — wiek nie przekracza oczekiwanego
              odstępu; „opóźnione” — do 3 odstępów; „nieaktualne” — dłużej. Warstwy z nieaktualnych źródeł są na mapie przygaszone.</p>
            <table className="tbl small">
              <thead><tr><th>Źródło</th><th>Dostawca</th><th>Ostatnie dane</th><th>Oczekiwane co</th><th>Stan</th></tr></thead>
              <tbody>{d.sources.map((s: any) => (
                <tr key={s.id}>
                  <td>{s.name}</td><td>{s.provider}</td><td>{s.at ? ageText(s.at) : "—"}</td><td>{every(s.every_min)}</td>
                  <td><span className={`src-st ${ST_CLASS[s.status]}`}>{s.status}</span></td>
                </tr>))}</tbody>
            </table>
          </>
        )}
      </div>
    </div>
  );
}

/** Liczba pozycji „Działaj teraz” — na dzwonek. */
export function useTier1Count(): number {
  const a = useAttention();
  return a.t1.length;
}
