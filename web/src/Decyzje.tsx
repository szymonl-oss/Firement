import React, { useMemo, useState } from "react";
import { useApp } from "./context";
import { useAttention, type Item } from "./attention";
import { useLive, type Proposal } from "./live/store";
import { BasisView } from "./live/ai";

/** Panel „Do decyzji” (pierwsza zakładka panelu mapy): gotowe wnioski zamiast surowych list.
 *  - „Sytuacja” w trzech zdaniach: co się dzieje, co przyjdzie w 72 h, co zrobić teraz;
 *  - najwyżej 5 decyzji naraz (pasmo „Działaj teraz”, potem „Obserwuj”), każda z jednym ruchem: Przyjmij / Odrzuć / Później;
 *  - propozycje AI dla jednego zdarzenia złożone w jeden pakiet („Przyjmij wszystkie”);
 *  - „Później” odkłada pozycję na 30 min (w tej przeglądarce); nic nie znika po cichu — licznik odłożonych i reszty widać. */

const MAX = 5;
const SNOOZE_KEY = "pozoga.snooze";
const SNOOZE_MIN = 30;

function loadSnooze(): Record<string, number> {
  try { const m = JSON.parse(localStorage.getItem(SNOOZE_KEY) || "{}"); const now = Date.now();
    return Object.fromEntries(Object.entries(m).filter(([, t]) => (t as number) > now)) as Record<string, number>; } catch { return {}; }
}

type Pack = { id: string; title: string; why: string; ids: number[]; incident: number | null; t: number; props: Proposal[] };
type Row = { item?: Item & { t: number }; pack?: Pack };

/** Gotowe zalecenie przy pozycji — co zrobić, a nie tylko co się dzieje. Ogólne kroki postępowania (nie normy). */
function advice(it: Item): string | null {
  const id = it.id;
  if (id === "ready:broken") return "ustal termin naprawy; strażnicę bez sprawnego samochodu gaśniczego obsadź zastępem z sąsiedniej.";
  if (id === "ready:low") return "poproś KW o odwód albo przesuń zastęp do pustej strażnicy (propozycję liczy Optymalizator).";
  if (id === "ready:overdue") return "zaplanuj przeglądy na najbliższą zmianę, zaczynając od pojazdów pierwszego wyjazdu.";
  if (id.startsWith("prev:")) return "zaplanuj czynności kontrolno-rozpoznawcze w kolejności terminów.";
  switch (it.kind) {
    case "zagrozenie": return "podnieś gotowość sił w rejonie zagrożenia; zadania dla tego zjawiska są w „Zadaniach”.";
    case "teraz": return "uprzedź zastępy w rejonie i sprawdź trasy dojazdu na najbliższe godziny.";
    case "rekomendacja": return "przyjmij albo odrzuć zadanie — szczegóły i uzasadnienie w karcie.";
    case "ostrzezenie": return "podnieś gotowość w powiatach objętych ostrzeżeniem.";
    case "wodowskaz": return "przygotuj sprzęt przeciwpowodziowy dla odcinka; śledź trend.";
    case "infrastruktura": return "uprzedź zarządców obiektów w strefie i ustal kolejność ochrony.";
    case "ai": return "potwierdź albo cofnij czynności AI w karcie zdarzenia.";
    case "akcja": return "otwórz kartę — pakiet startowy przygotowało AI.";
    case "zgłoszenie": return "przydziel zastęp — AI proponuje najbliższy wolny.";
    default: return null;
  }
}

const plural = (n: number, a: string, b: string, c: string) => n === 1 ? a : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? b : c;

export function DecisionPanel({ statusText, onOpenItem, onAllTabs, allLabel }: {
  statusText?: string | null; onOpenItem: (it: Item) => void; onAllTabs: () => void; allLabel?: string }) {
  const { go, areaId } = useApp();
  const live = useLive();
  const a = useAttention();
  const [snooze, setSnooze] = useState(loadSnooze);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const later = (id: string) => {
    const m = { ...loadSnooze(), [id]: Date.now() + SNOOZE_MIN * 60_000 };
    try { localStorage.setItem(SNOOZE_KEY, JSON.stringify(m)); } catch { /* */ }
    setSnooze(m);
  };

  // propozycje AI czekające na decyzję — złożone w pakiety po zdarzeniu (2+ propozycje → jedna pozycja)
  const packs = useMemo(() => {
    const pend = live.available ? live.proposals.filter((p) => p.status === "oczekuje") : [];
    const by = new Map<string, typeof pend>();
    for (const p of pend) { const k = p.incident_id ? `inc${p.incident_id}` : `p${p.id}`; by.set(k, [...(by.get(k) || []), p]); }
    const out: Pack[] = [];
    for (const [k, ps] of by) {
      const inc = ps[0].incident_id ? live.incidents.find((i) => i.id === ps[0].incident_id) : null;
      out.push(ps.length > 1
        ? { id: `pack:${k}`, ids: ps.map((p) => p.id), incident: ps[0].incident_id ?? null, t: 1, props: ps,
            title: `AI: ${ps.length} ${plural(ps.length, "propozycja", "propozycje", "propozycji")}${inc ? ` dla #${inc.id} ${inc.title}` : ""}`,
            why: ps.slice(0, 4).map((p) => p.title).join(" · ") + (ps.length > 4 ? ` · i ${ps.length - 4} więcej` : "") }
        : { id: `prop:${ps[0].id}`, ids: [ps[0].id], incident: ps[0].incident_id ?? null, t: 1, props: ps,
            title: `AI proponuje: ${ps[0].title}`, why: ps[0].reason || ps[0].kind_label || "propozycja asystenta AI" });
    }
    return out;
  }, [live.proposals, live.incidents, live.available]);

  const rows = useMemo((): Row[] => {
    // stan źródeł danych to nie decyzja dyżurnego — idzie do stopki
    const items = [...a.t1, ...a.t2].filter((x) => !x.id.startsWith("prop:") && x.kind !== "zrodlo" && !snooze[x.id]);
    const p = packs.filter((x) => !snooze[x.id]);
    // pakiety AI najpierw w paśmie 1 (od nich zależy dojazd i bezpieczeństwo), potem reszta wg pasma
    const t1 = items.filter((x) => x.t === 1), t2 = items.filter((x) => x.t !== 1);
    return [...t1.slice(0, 2).map((x) => ({ item: x })), ...p.map((x) => ({ pack: x })), ...t1.slice(2).map((x) => ({ item: x })), ...t2.map((x) => ({ item: x }))];
  }, [a.t1, a.t2, packs, snooze]);
  const shown = rows.slice(0, MAX);
  const rest = rows.length - shown.length;
  const snoozedN = Object.keys(snooze).length;
  const srcLate = a.items.filter((x) => x.kind === "zrodlo").length;

  const decide = async (pk: Pack, accept: boolean) => {
    setBusy(pk.id); setMsg(null);
    try {
      const r = await live.source.ai!.decideBatch(pk.ids, accept);
      live.bump();
      const sk = r?.skipped?.length ?? 0;
      setMsg(`${accept ? "Przyjęto" : "Odrzucono"}: ${r?.done?.length ?? pk.ids.length}${sk ? ` · ${sk} wymaga wyboru wariantu — otwórz w asystencie` : ""}`);
    } catch (e: any) { setMsg(`Nie udało się: ${String(e?.message || e)}`); }
    finally { setBusy(null); }
  };

  // sytuacja w trzech zdaniach — z tych samych danych co lista
  const open = live.available ? live.incidents.filter((i) => i.status !== "zakończone") : [];
  const calls = live.available ? live.calls.filter((c) => c.status === "nowe") : [];
  const s1 = open.length || calls.length
    ? `${open.length ? `${open.length} ${plural(open.length, "akcja", "akcje", "akcji")} w toku` : "Brak akcji w toku"}${calls.length ? `, ${calls.length} ${plural(calls.length, "zgłoszenie czeka", "zgłoszenia czekają", "zgłoszeń czeka")} na przydział` : ""}.`
    : "Brak akcji w toku i zgłoszeń w kolejce.";
  const s2 = statusText ? `Najbliższe 72 h: ${statusText.replace(/\.$/, "")}.` : null;
  const first = shown[0];
  const s3 = first ? `Teraz: ${(first.pack?.title ?? first.item!.title).replace(/\.$/, "")}.` : "Nic nie wymaga Twojej decyzji.";

  return (
    <div className="decide" data-testid="do-decyzji">
      <section className="dec-sit" aria-label="Sytuacja">
        <h3 className="eyebrow">Sytuacja</h3>
        <p>{s1}</p>
        {s2 && <p>{s2}</p>}
        <p className={first ? "dec-now" : "dec-calm"}><b>{s3}</b></p>
      </section>
      <h3 className="eyebrow dec-h">Do decyzji {rows.length > 0 && <span className="muted">({rows.length})</span>}</h3>
      {msg && <p className="small dec-msg" role="status">{msg}</p>}
      {shown.length === 0 ? (
        <p className="dec-empty">Spokojnie — nic nie czeka na decyzję. Lista odświeża się sama
          {live.available ? "; nowe zgłoszenia i propozycje AI pojawią się tutaj" : ""}.</p>
      ) : (
        <ol className="dec-list">
          {shown.map((r) => r.pack ? (
            <li key={r.pack.id} className="dec-item t1">
              <div className="dec-title"><span className="ai-tag">AI</span> {r.pack.title}</div>
              <div className="small muted dec-why">{r.pack.why}</div>
              {r.pack.props.length === 1
                ? <BasisView basis={r.pack.props[0].basis} labels={r.pack.props[0].labels} />
                : <details className="prop-basis small dec-basis" data-basis={r.pack.props.reduce((n, p) => n + (p.basis?.length || 0), 0)}>
                    <summary>Na podstawie — każda propozycja osobno</summary>
                    <ul>{r.pack.props.map((p) => <li key={p.id}><b>{p.title}</b><BasisView basis={p.basis} labels={p.labels} /></li>)}</ul>
                  </details>}
              <div className="dec-act">
                <button className="btn primary small" disabled={!live.canWrite || busy === r.pack.id} onClick={() => decide(r.pack!, true)}>
                  {r.pack.ids.length > 1 ? "Przyjmij wszystkie" : "Przyjmij"}</button>
                <button className="btn small" disabled={!live.canWrite || busy === r.pack.id} onClick={() => decide(r.pack!, false)}>Odrzuć</button>
                <button className="link small" onClick={() => r.pack!.incident ? go("mapa", { area: areaId, params: { op: String(r.pack!.incident) } }) : live.openAi(null)}>Szczegóły</button>
                <button className="link small" onClick={() => later(r.pack!.id)}>Później</button>
              </div>
            </li>
          ) : (
            <li key={r.item!.id} className={`dec-item t${r.item!.t}`}>
              <div className="dec-title">{r.item!.title}</div>
              {advice(r.item!) ? <div className="small dec-adv"><b>Zalecenie:</b> {advice(r.item!)}</div> : null}
              <div className="small muted dec-why">dlaczego: {r.item!.why}</div>
              <div className="dec-act">
                {r.item!.link && <button className="btn small" onClick={() => onOpenItem(r.item!)}>Otwórz</button>}
                <button className="link small" onClick={() => later(r.item!.id)}>Później</button>
              </div>
            </li>
          ))}
        </ol>
      )}
      <p className="small muted dec-foot">
        {rest > 0 && <>+{rest} w kolejce (pokażą się po decyzji). </>}
        {snoozedN > 0 && <>{snoozedN} odłożonych na {SNOOZE_MIN} min{" "}
          <button className="link" onClick={() => { try { localStorage.removeItem(SNOOZE_KEY); } catch { /* */ } setSnooze({}); }}>przywróć</button>. </>}
        {a.t3.length > 0 && <>{a.t3.length} w tle (bez decyzji). </>}
        {srcLate > 0 && <>Źródła danych z opóźnieniem: {srcLate}. </>}
        <button className="link dec-all" onClick={onAllTabs}>{allLabel ?? "Wszystkie listy i dane →"}</button>
      </p>
    </div>
  );
}
