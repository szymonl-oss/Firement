/** Wyspa poleceń: pływające pole u dołu ekranu (na każdym widoku), w którym dyżurny wydaje polecenia tekstem albo głosem.
 *  Zmiany widoku wykonują się od razu (z „Cofnij”); działania operacyjne tylko jako propozycja do potwierdzenia
 *  (kliknięcie „Potwierdź” albo polecenie „potwierdzam”). Każde polecenie trafia do dziennika poleceń (tekst, źródło,
 *  rodzaj, wynik) — nagrania głosu nie są zapisywane. Ctrl+M: krótko = pole tekstowe, przytrzymaj = mów. */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { useApp } from "../context";
import { useLive } from "../live/store";
import { execute, type Proposal, type Result } from "./actions";
import { EXAMPLES, KIND_OF, parse, type Intent } from "./intents";
import { localVoice, onVoice, preload, Recorder, speak, supported, transcribe } from "./voice";

type Entry = { id: number; at: string; text: string; src: "tekst" | "głos"; intent: Intent["type"]; kind: string; res: Result;
  state?: "czeka" | "wykonano" | "anulowano" | "cofnięto" | "błąd"; ms?: number };
const LOG_KEY = "pozoga.island.log";

/** Dziennik poleceń (lokalnie w przeglądarce, ostatnie 200): tekst, źródło, rodzaj, wynik — bez nagrań. */
function journal(e: Entry) {
  try {
    const log = JSON.parse(localStorage.getItem(LOG_KEY) || "[]");
    log.push({ at: e.at, text: e.text, src: e.src, intent: e.intent, kind: e.kind, result: e.res.text, state: e.state ?? null });
    localStorage.setItem(LOG_KEY, JSON.stringify(log.slice(-200)));
  } catch { /* pamięć przeglądarki niedostępna */ }
}

export default function Island() {
  const app = useApp();
  const live = useLive();
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [hist, setHist] = useState<Entry[]>([]);
  const [rec, setRec] = useState<"off" | "rec" | "stt">("off");
  const [voiceMsg, setVoiceMsg] = useState<string | null>(null);
  const [dl, setDl] = useState<{ loaded: number; total: number } | null>(null);
  const [tts, setTts] = useState(() => localStorage.getItem("pozoga.island.tts") === "1");
  const input = useRef<HTMLInputElement>(null);
  const histEl = useRef<HTMLOListElement>(null);
  const recorder = useRef<Recorder | null>(null);
  const files = useRef(new Map<string, { loaded: number; total: number }>());
  const seq = useRef(0);
  const ctxRef = useRef<any>(null);
  ctxRef.current = { view: app.view, areaId: app.areaId, scenario: app.scenario, params: app.params, go: app.go,
    live: { available: live.available, canWrite: live.canWrite, incidents: live.incidents, source: live.source, bump: live.bump, openAi: live.openAi } };

  const update = (id: number, f: (e: Entry) => Entry) => setHist((h) => h.map((e) => (e.id === id ? f(e) : e)));
  const pendingP = hist.find((e) => e.state === "czeka");
  useEffect(() => { const el = histEl.current; if (el) el.scrollTop = el.scrollHeight; }, [hist, open]);   // najnowszy wynik zawsze widoczny

  const confirm = useCallback(async (e: Entry) => {
    const p = e.res.proposal!;
    try {
      const msg = await p.run();
      const n = { ...e, state: "wykonano" as const, res: { ...e.res, text: msg } };
      update(e.id, () => n); journal(n);
      if (tts) speak(msg);
    } catch (err: any) {
      const n = { ...e, state: "błąd" as const, res: { ...e.res, text: `Nie wykonano: ${err?.message || err}` } };
      update(e.id, () => n); journal(n);
    }
  }, [tts]);
  const cancel = (e: Entry) => { const n = { ...e, state: "anulowano" as const }; update(e.id, () => n); journal(n); };

  const run = useCallback(async (raw: string, src: "tekst" | "głos", ms?: number) => {
    const t = raw.trim();
    if (!t) return;
    const it = parse(t);
    setOpen(true);
    const base = { id: ++seq.current, at: new Date().toISOString(), text: t, src, intent: it.type, kind: KIND_OF[it.type], ms };
    if (it.type === "confirm" || it.type === "cancel") {
      const p = hist.find((e) => e.state === "czeka");
      const e: Entry = { ...base, res: { ok: !!p, text: p ? (it.type === "confirm" ? "Potwierdzono." : "Anulowano propozycję.") : "Brak propozycji do potwierdzenia." } };
      setHist((h) => [...h, e]); journal(e);
      if (p) it.type === "confirm" ? await confirm(p) : cancel(p);
      return;
    }
    if (it.type === "undo") {
      const last = [...hist].reverse().find((e) => e.res.undo && e.state !== "cofnięto");
      const e: Entry = { ...base, res: { ok: !!last, text: last ? `Cofnięto: „${last.text}”.` : "Nie ma czego cofnąć." } };
      if (last) { last.res.undo!(); update(last.id, (x) => ({ ...x, state: "cofnięto" })); }
      setHist((h) => [...h, e]); journal(e);
      return;
    }
    setBusy(true);
    let res: Result;
    try { res = await execute(it, ctxRef.current); } catch (err: any) { res = { ok: false, text: `Błąd: ${err?.message || err}` }; }
    setBusy(false);
    const e: Entry = { ...base, res, state: res.proposal ? "czeka" : undefined };
    // nowa propozycja zastępuje poprzednią niepotwierdzoną (jedna decyzja naraz)
    setHist((h) => [...h.map((x) => (x.state === "czeka" ? { ...x, state: "anulowano" as const } : x)), e].slice(-30));
    journal(e);
    if (tts) speak(res.proposal ? `${res.proposal.title}. Powiedz: potwierdzam, albo anuluj.` : res.text);
  }, [hist, confirm, tts]);

  const submit = (ev?: React.FormEvent) => { ev?.preventDefault(); const t = text; setText(""); run(t, "tekst"); };

  // ---------------------------------------------------------------- głos
  useEffect(() => onVoice((m) => {
    if (m.type === "progress") {
      files.current.set(m.file, { loaded: m.loaded, total: m.total });
      const v = [...files.current.values()];
      setDl({ loaded: v.reduce((s, x) => s + x.loaded, 0), total: v.reduce((s, x) => s + x.total, 0) });
    }
    if (m.type === "ready") setDl(null);
    if (m.type === "error") { setVoiceMsg(`Rozpoznawanie mowy niedostępne: ${m.error}`); setRec("off"); setDl(null); }
  }), []);
  const startRec = async () => {
    const why = supported();
    if (why) { setVoiceMsg(why); setOpen(true); return; }
    preload();
    try {
      recorder.current = new Recorder();
      recorder.current.onauto = () => stopRec();
      await recorder.current.start();
      setRec("rec"); setVoiceMsg(null); setOpen(true);
    } catch (e: any) { setVoiceMsg(`Mikrofon niedostępny: ${e?.message || e}`); setRec("off"); }
  };
  const stopRec = async () => {
    const r = recorder.current;
    if (!r) return;
    recorder.current = null;
    setRec("stt");
    try {
      const audio = await r.stop();
      if (audio.length < 16000 * 0.3) { setVoiceMsg("Nagranie za krótkie — przytrzymaj przycisk i mów."); setRec("off"); return; }
      const out = await transcribe(audio);
      setRec("off");
      if (!out.text) { setVoiceMsg("Nie rozpoznano mowy."); return; }
      setText("");
      run(out.text, "głos", out.ms);   // rozpoznany tekst jest pokazany dosłownie w historii; działania i tak czekają na potwierdzenie
    } catch (e: any) { setVoiceMsg(`Błąd rozpoznawania: ${e?.message || e}`); setRec("off"); }
  };
  const micDown = () => { if (rec === "off") startRec(); else if (rec === "rec") stopRec(); };

  // Ctrl+M: krótko — pole tekstowe; przytrzymane — mów (puszczenie M kończy nagranie)
  const holdT = useRef<any>(null);
  const held = useRef(false);
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "m") return;
      e.preventDefault();
      if (e.repeat || holdT.current) return;
      held.current = false;
      holdT.current = setTimeout(() => { held.current = true; startRec(); }, 350);
    };
    const up = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== "m" || !holdT.current) return;
      clearTimeout(holdT.current); holdT.current = null;
      if (held.current) stopRec(); else { setOpen(true); input.current?.focus(); }
    };
    window.addEventListener("keydown", down); window.addEventListener("keyup", up);
    return () => { window.removeEventListener("keydown", down); window.removeEventListener("keyup", up); };
  });

  // widok KDR: wyspa tuż pod paskiem KDR (dolny arkusz meldunku zostaje wolny) — pozycja z układu, nie na sztywno
  useEffect(() => {
    const f = () => {
      const k = document.querySelector(".kdr-top");
      if (k) document.documentElement.style.setProperty("--island-kdr-top", `${Math.round(k.getBoundingClientRect().bottom + 8)}px`);
    };
    f();
    const t = setInterval(f, 800);
    window.addEventListener("resize", f);
    return () => { clearInterval(t); window.removeEventListener("resize", f); };
  }, []);

  const voiceOk = !!localVoice();
  return (
    <section className={`island${open ? " open" : ""}`} data-testid="island" aria-label="Wyspa poleceń">
      {open && (
        <div className="island-body">
          <div className="island-head">
            <b>Polecenia</b>
            <label className="island-tts" title={voiceOk ? "Odpowiedź głosem — tylko głos zainstalowany lokalnie" : "Brak lokalnego głosu polskiego w systemie"}>
              <input type="checkbox" checked={tts && voiceOk} disabled={!voiceOk}
                onChange={(e) => { setTts(e.target.checked); localStorage.setItem("pozoga.island.tts", e.target.checked ? "1" : "0"); }} /> odpowiedź głosem
            </label>
            <button className="icon" onClick={() => setOpen(false)} aria-label="Zwiń wyspę">▾</button>
          </div>
          <ol className="island-hist" aria-live="polite" ref={histEl}>
            {!hist.length && <li className="island-hint">Przykłady: {EXAMPLES.map((x) => (
              <button key={x} className="chip" onClick={() => run(x, "tekst")}>{x}</button>))}
              <p className="muted">Zmiany widoku wykonują się od razu i można je cofnąć. Działania (dysponowanie, status) — dopiero po potwierdzeniu.
                Głos rozpoznawany lokalnie w przeglądarce; nagranie nie opuszcza urządzenia.</p></li>}
            {hist.map((e) => (
              <li key={e.id} className={`island-e k-${KIND_OF[e.intent] === "działanie" ? "act" : "view"}${e.res.ok ? "" : " bad"}`} data-testid="island-entry" data-intent={e.intent} data-state={e.state || ""}>
                <div className="island-cmd"><span className="badge">{e.kind}</span> {e.src === "głos" && <span className="muted" title={e.ms ? `rozpoznano w ${e.ms} ms` : undefined}>🎤 </span>}„{e.text}”</div>
                <div className="island-res">{e.res.text}</div>
                {e.res.examples && <div className="island-ex">{e.res.examples.map((x) => <button key={x} className="chip" onClick={() => run(x, "tekst")}>{x}</button>)}</div>}
                {e.res.proposal && <ProposalBox p={e.res.proposal} state={e.state} onOk={() => confirm(e)} onNo={() => cancel(e)} />}
                {e.res.undo && e.state !== "cofnięto" && <button className="link" data-testid="island-undo" onClick={() => { e.res.undo!(); update(e.id, (x) => ({ ...x, state: "cofnięto" })); journal({ ...e, state: "cofnięto" }); }}>Cofnij</button>}
                {e.state === "cofnięto" && <span className="muted"> · cofnięto</span>}
              </li>))}
          </ol>
        </div>
      )}
      {voiceMsg && <div className="island-voice-msg" role="status">{voiceMsg}</div>}
      {dl && <div className="island-dl" role="status">Pobieranie modelu mowy (jednorazowo): {Math.round(dl.loaded / 1e6)} / {Math.round(dl.total / 1e6)} MB
        <progress max={dl.total} value={dl.loaded} /></div>}
      <form className="island-bar" onSubmit={submit}>
        <input ref={input} value={text} onChange={(e) => setText(e.target.value)} onFocus={() => hist.length && setOpen(true)}
          placeholder={rec === "rec" ? "Mów… (puść, by zakończyć)" : rec === "stt" ? "Rozpoznaję…" : pendingP ? "Powiedz „potwierdzam” albo „anuluj”…" : "Powiedz albo wpisz polecenie…  (Ctrl+M)"}
          aria-label="Polecenie" data-testid="island-input" disabled={busy || rec !== "off"}
          onKeyDown={(e) => { if (e.key === "Escape") { setOpen(false); input.current?.blur(); } }} />
        <button type="button" className={`island-mic ${rec}`} data-testid="island-mic" onClick={micDown}
          aria-label={rec === "rec" ? "Zakończ nagrywanie" : "Mów (rozpoznawanie lokalne)"} title="Mów — rozpoznawanie w przeglądarce (Whisper); nagranie nie opuszcza urządzenia">
          {rec === "stt" ? "…" : <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden><path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zm-7 9a7 7 0 0 0 14 0M12 19v3" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>}
        </button>
        <button type="submit" className="btn small primary" disabled={!text.trim() || busy}>Wykonaj</button>
      </form>
    </section>
  );
}

function ProposalBox({ p, state, onOk, onNo }: { p: Proposal; state?: string; onOk: () => void; onNo: () => void }) {
  return (
    <div className="island-prop" data-testid="island-proposal">
      <b>{p.title}</b>
      <ul>{p.detail.map((d) => <li key={d}>{d}</li>)}</ul>
      {state === "czeka" ? (
        <div className="row"><button className="btn small primary" data-testid="island-confirm" onClick={onOk}>Potwierdź</button>
          <button className="btn small" data-testid="island-cancel" onClick={onNo}>Anuluj</button>
          <span className="muted">albo powiedz „potwierdzam” / „anuluj”</span></div>
      ) : <span className={`muted st-${state}`}>{state}</span>}
    </div>
  );
}
