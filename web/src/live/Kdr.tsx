import React, { useEffect, useRef, useState } from "react";
import { useLive, useIncident, nowMs, type Proposal } from "./store";
import { ProposalCard } from "./ai";
import { Indicators, useSwarm } from "./Swarm";
import { useTacticalData } from "./Tactical";
import { useApp } from "../context";

/** Widok KDR (dowódca na miejscu, tablet / telefon): mapa taktyczna na cały ekran, dolny arkusz z 3 najważniejszymi
 *  propozycjami roju (wg priorytetu: życie → bezpieczeństwo ratowników → rozwój zdarzenia → logistyka → dokumentacja),
 *  wskaźniki (woda, wiatr za 60 min, rota, siły), czynności autopilota z „Cofnij” i szybki meldunek (dyktowanie, gdzie
 *  przeglądarka je ma). Meldunek idzie zwykłą ścieżką dziennika — agent Sytuacja proponuje z niego skutki. */

type SR = { lang: string; interimResults: boolean; continuous: boolean; start(): void; stop(): void;
  onresult: ((e: any) => void) | null; onend: (() => void) | null; onerror: ((e: any) => void) | null };
const speechCtor = (): (new () => SR) | null => (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition || null;

export default function Kdr({ id, onExit, onFocus }: { id: number; onExit: () => void; onFocus: (lat: number, lon: number, zoom?: number) => void }) {
  const { source, proposals, canWrite, bump } = useLive();
  const { go } = useApp();
  const { d } = useIncident(id);
  const { t } = useTacticalData(id);               // obraz taktyczny dla mapy (warstwy planu terenowego i prognozy roju)
  const { s } = useSwarm(id);
  const [more, setMore] = useState(false);
  const [sheet, setSheet] = useState(true);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [rec, setRec] = useState(false);
  const sr = useRef<SR | null>(null);
  const focused = useRef(false);
  useEffect(() => { if (d && !focused.current) { focused.current = true; onFocus(d.lat, d.lon, 14); } }, [d]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => sr.current?.stop(), []);
  // do decyzji najpierw, potem czynności AI czekające na potwierdzenie (z „Potwierdź” / „Cofnij”)
  const mine = proposals.filter((p) => (p.status === "oczekuje" || p.awaiting_confirm) && (p.incident_id === id
    || (p.incident_id == null && (p.params?.incidents || []).includes(id))))
    .sort((a, b) => +(a.status !== "oczekuje") - +(b.status !== "oczekuje") || (b.priority ?? 30) - (a.priority ?? 30) || b.id - a.id);
  const top: Proposal[] = more ? mine : mine.slice(0, 3);
  const autos = (s?.feed || []).filter((f) => f.auto).slice(0, 3);
  const onScene = (d?.dispatches || []).filter((x) => x.status === "na miejscu" && x.onscene_at);
  const rotMax = onScene.length ? Math.max(...onScene.map((x) => Math.round((nowMs() - new Date(x.onscene_at!).getTime()) / 60000))) : null;
  const units = (d?.dispatches || []).filter((x) => x.status !== "zakończony").length;
  const Ctor = speechCtor();
  const dictate = () => {
    if (!Ctor) return;
    if (rec) { sr.current?.stop(); return; }
    const r = new Ctor();
    r.lang = "pl-PL"; r.interimResults = false; r.continuous = false;
    r.onresult = (e: any) => { const x = Array.from(e.results as ArrayLike<any>).map((y: any) => y[0]?.transcript || "").join(" ").trim();
      if (x) setText((v) => (v ? `${v} ${x}` : x)); };
    r.onend = () => setRec(false);
    r.onerror = (e: any) => { setRec(false); setMsg(`Dyktowanie: ${e?.error || "błąd"} — wpisz tekst ręcznie.`); };
    sr.current = r; setRec(true); setMsg(null); r.start();
  };
  const send = async () => {
    const x = text.trim();
    if (!x) return;
    setBusy(true); setMsg(null);
    try { await source.log(id, x, "meldunek"); setText(""); setMsg("Meldunek w osi czasu — rój go odczyta."); bump(); }
    catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
  };
  const undo = async (pid: number) => {
    try { await source.swarm!.undo(pid); bump(); } catch (e: any) { setMsg(e?.message || String(e)); }
  };
  return (
    <div className="kdr" role="region" aria-label="Widok KDR">
      <div className="kdr-top">
        <span className="kdr-title"><span className="eyebrow">KDR · #{id}{d?.mode === "exercise" ? " · ĆWICZENIE" : ""}</span>
          <b>{d?.title || "…"}</b></span>
        <button className="btn small" data-testid="kdr-dep" onClick={() => go("mapa", { keepParams: true, params: { wyjazd: `inc:${id}` } })}
          title="Karta wyjazdowa: obiekt, niebezpieczne w 300 m, woda, wiatr">Karta wyjazdowa</button>
        <button className="btn small" onClick={onExit} title="Wróć do mapy sytuacyjnej z panelem">Zamknij widok KDR</button>
      </div>
      <Indicators f={t?.swarm} units={units} rotMax={rotMax} />
      {t?.swarm?.ogien_za_60 && <p className="kdr-note small">Na mapie: {t.swarm.ogien_za_60.text} — szacunek Prognosty, nie granica pewna.</p>}
      <section className={`kdr-sheet${sheet ? " open" : ""}`} aria-label="Najważniejsze propozycje roju">
        <button className="kdr-grip" onClick={() => setSheet((v) => !v)} aria-expanded={sheet}>
          {mine.length ? `Rój: do decyzji ${mine.filter((p) => p.status === "oczekuje").length}, do potwierdzenia ${mine.filter((p) => p.awaiting_confirm).length}` : "Rój: brak propozycji do decyzji"} {sheet ? "▾" : "▴"}</button>
        {sheet && <>
          {!mine.length && <p className="small muted">Agenci obserwują. Czynności odwracalne wykonują sami — poniżej, z „Cofnij”.</p>}
          <ul className="prop-list kdr-props">{top.map((p) => <ProposalCard key={p.id} p={p} compact />)}</ul>
          {mine.length > 3 && <button className="link small" onClick={() => setMore((v) => !v)}>{more ? "Tylko 3 najważniejsze" : `Pokaż wszystkie (${mine.length})`}</button>}
          {autos.length > 0 && <ul className="kdr-auto small">{autos.map((f) => (
            <li key={f.id} className={`st-${f.status}`}><span className="chip auto-chip">auto</span> {f.agent_name}:{" "}
              <span className={f.status === "cofnięta" ? "struck" : ""}>{f.title}</span>
              {f.status === "przyjęta" && canWrite && source.swarm && <button className="btn small" onClick={() => undo(f.id)}>Cofnij</button>}</li>))}</ul>}
          {canWrite && d?.status !== "zakończone" && (
            <div className="kdr-report">
              <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="Meldunek z miejsca…" aria-label="Szybki meldunek" />
              {Ctor && <button className={`btn${rec ? " primary" : ""}`} onClick={dictate} aria-pressed={rec}
                title="Dyktowanie (rozpoznawanie mowy przeglądarki)">{rec ? "■ Stop" : "🎤 Dyktuj"}</button>}
              <button className="btn primary" disabled={busy || !text.trim()} onClick={send}>Wyślij</button>
            </div>)}
          {canWrite && !Ctor && <p className="small muted">Dyktowanie niedostępne w tej przeglądarce — wpisz meldunek.</p>}
          {msg && <p className="small" role="status">{msg}</p>}
        </>}
      </section>
    </div>
  );
}
