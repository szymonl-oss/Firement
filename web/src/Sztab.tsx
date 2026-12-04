import React, { useCallback, useEffect, useState } from "react";
import { STATIC, get, post } from "./api";
import { useApp } from "./context";
import { useAuth } from "./auth";
import { LevelChip, LEVEL_NAMES, shortUnit, cleanName } from "./ui";
import { StatusEditor } from "./RecCard";
import { KindIcon, RecThread, type TeamEvent, useTeam, useTeamEvents, when } from "./team";
import { Check, Comment } from "./icons";

/** Sztab obszaru: kto jest na dyżurze, tablica zadań (nowe / przyjęte / zrealizowane) z wykonawcami i komentarzami,
 *  strumień zdarzeń zespołu, przekazanie dyżuru z potwierdzeniem przejęcia. */

const plural = (n: number, one: string, few: string, many: string) =>
  n === 1 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many;
const COLS: [string, string][] = [["nowa", "Nowe"], ["przyjęta", "Przyjęte — w toku"], ["zrealizowana", "Zrealizowane"]];

export default function Sztab() {
  const { area, areaId, params } = useApp();
  const auth = useAuth();
  const { live, connected } = useTeam();
  const [board, setBoard] = useState<any | null>(null);
  const [events, setEvents] = useState<TeamEvent[] | null>(null);
  const [ho, setHo] = useState<any | null>(null);
  const [online, setOnline] = useState<any[]>([]);
  const [open, setOpen] = useState<string | null>(params.get("rec"));
  const [err, setErr] = useState<string | null>(null);
  const demoNone = STATIC && !/^(pl|woj:)/.test(areaId);   // demo: Sztab kraju i województw
  const load = useCallback(() => {
    if (demoNone) { setBoard({ columns: {}, counts: {}, missing: true }); setEvents([]); setHo(null); setErr("komenda lub gmina"); return; }
    get(`/api/team/board/${areaId}`).then(setBoard).catch((e) => { setBoard({ columns: {}, counts: {}, missing: true }); setErr(String(e.message || e)); });
    get(`/api/team/events?area=${areaId}&limit=60`).then((d) => setEvents([...(d.events || [])].reverse())).catch(() => setEvents([]));
    get(`/api/team/handover/${areaId}`).then(setHo).catch(() => setHo({ draft: null, handovers: [] }));
    if (!STATIC) get(`/api/team/presence?area=${areaId}`).then((d) => setOnline(d.online || [])).catch(() => setOnline([]));
  }, [areaId, demoNone]);
  useEffect(() => { setBoard(null); setErr(null); load(); }, [load]);
  useEffect(() => { setOpen(params.get("rec")); }, [params.get("rec")]);
  useEffect(() => {
    if (STATIC) return;
    const t = setInterval(() => get(`/api/team/presence?area=${areaId}`).then((d) => setOnline(d.online || [])).catch(() => {}), 30_000);
    return () => clearInterval(t);
  }, [areaId]);
  useEffect(() => {   // własny strumień właśnie się połączył — odśwież obecność
    if (!STATIC && connected) get(`/api/team/presence?area=${areaId}`).then((d) => setOnline(d.online || [])).catch(() => {});
  }, [connected, areaId]);
  useTeamEvents(() => load(), [load]);

  const canHand = !STATIC && auth.enabled && auth.can("reco") && auth.inArea(area.id, area.parents);
  const cards = (k: string) => board?.columns?.[k] || [];
  return (
    <div className="sztab">
      <div className="sztab-head">
        <div>
          <div className="eyebrow">Sztab · {area.level_label}</div>
          <h2>{area.name}</h2>
          <p className="small muted">Zadania wydania {board?.issued ?? "—"}: przydział, komentarze, decyzje i przekazanie dyżuru.
            {STATIC ? " Demo: przykładowy stan kont demo, bez zmian na żywo." : live ? (connected ? " Zmiany zespołu pojawiają się na żywo." : " Łączenie ze strumieniem zdarzeń…") : " Instancja bez kont — podgląd."}</p>
        </div>
        <div className="presence">
          <span className="eyebrow">Na dyżurze (aplikacja otwarta)</span>
          {STATIC ? <span className="small muted">w demo niedostępne</span>
            : online.length === 0 ? <span className="small muted">nikt poza Tobą{live ? "" : " (bez kont)"}</span>
              : <div className="presence-list">{online.map((u) => <span key={u.id} className="chip presence-chip" title={`${u.unit || ""} · ${u.role_label}`}><i className="dot-on" aria-hidden />{cleanName(u.name)}</span>)}</div>}
        </div>
      </div>
      {err && board?.missing && <p className="small muted">Tablica dla tego obszaru niedostępna{STATIC ? " w wersji demonstracyjnej (Sztab demo: kraj i województwa)" : ""}: {err}</p>}

      <div className="sztab-grid">
        <section className="board">
          {COLS.map(([k, label]) => (
            <div key={k} className={`board-col col-${k}`}>
              <h3>{label} <span className="muted">{board ? cards(k).length : "…"}</span></h3>
              {cards(k).length === 0 && board && <p className="small muted">—</p>}
              {cards(k).map((c: any) => (
                <BoardCard key={c.id} c={c} me={auth.user?.login} open={open === c.id} onToggle={() => setOpen(open === c.id ? null : c.id)} onSaved={load} />
              ))}
            </div>
          ))}
          {(board?.counts?.["odrzucona"] ?? 0) > 0 && <p className="small muted board-rejected">Odrzucone: {board.counts["odrzucona"]} — w dzienniku decyzji.</p>}
        </section>

        <aside className="sztab-side">
          <Handover ho={ho} canHand={canHand} areaId={areaId} me={auth.user?.id} onDone={load} />
          <h3>Zdarzenia zespołu</h3>
          {!events ? <p className="small muted">Ładowanie…</p> : events.length === 0 ? <p className="small muted">Brak zdarzeń w obszarze.</p> : (
            <ul className="ev-stream">
              {events.slice(0, 40).map((e) => (
                <li key={e.id} className={`k-${e.kind}`}>
                  <span className="ev-icon" aria-hidden><KindIcon kind={e.kind} /></span>
                  <span><span className="muted small">{when(e.at)} · {e.kind_label}</span><br />
                    {e.ref_type === "reco" ? <a href="#" onClick={(x) => { x.preventDefault(); setOpen(e.ref_id); }}>{cleanName(e.text)}</a> : cleanName(e.text)}</span>
                </li>
              ))}
            </ul>
          )}
        </aside>
      </div>
    </div>
  );
}

function BoardCard({ c, me, open, onToggle, onSaved }: { c: any; me?: string; open: boolean; onToggle: () => void; onSaved: () => void }) {
  const a = c.assignee;
  return (
    <div className={`board-card ${open ? "open" : ""} ${a?.login && a.login === me ? "mine" : ""}`}>
      <button className="board-card-head" onClick={onToggle} aria-expanded={open}>
        <span className="rank">{c.rank}</span>
        <LevelChip level={c.level} hazard={c.hazard} />
        {c.comments > 0 && <span className="chip chip-ico" title="komentarze"><Comment /> {c.comments}</span>}
        {a?.login && a.login === me && <span className="chip mine-chip">moje</span>}
      </button>
      <div className="board-title" onClick={onToggle}>{c.title}</div>
      <div className="small muted" title={c.area_name}>{shortUnit(c.area_name)}{c.scope_from ? ` · z poziomu: ${c.scope_from}` : ""}</div>
      <div className="small">{a ? <>Wykonuje: <b>{cleanName(a.display_name)}</b></> : <span className="muted">bez wykonawcy</span>}
        {c.status_info && <span className="muted"> · {c.status_info.author || "—"}, {when(c.status_info.at)}</span>}</div>
      {open && (
        <div className="rec-body" onClick={(e) => e.stopPropagation()}>
          <StatusEditor r={c} onSaved={onSaved} />
          <RecThread r={c} />
          <p className="small"><a href={`#/mapa/${c.area_id || "pl"}?rec=${encodeURIComponent(c.id)}`}>Pokaż na mapie i szczegóły zadania</a></p>
        </div>
      )}
    </div>
  );
}

function Handover({ ho, canHand, areaId, me, onDone }: { ho: any; canHand: boolean; areaId: string; me?: number; onDone: () => void }) {
  const [note, setNote] = useState("");
  const [form, setForm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [ackNote, setAckNote] = useState("");
  if (!ho) return null;
  const d = ho.draft;
  const act = (p: Promise<any>) => { setBusy(true); setErr(null); p.then(() => { setForm(false); setNote(""); setAckNote(""); onDone(); })
    .catch((e) => setErr(String(e.message || e))).finally(() => setBusy(false)); };
  const pending = (ho.handovers || []).find((h: any) => !h.ack_at);
  return (
    <div className="handover card">
      <h3>Przekazanie dyżuru</h3>
      {d && <p className="small">Od {when(d.since)}: <b>{d.events.length}</b> {plural(d.events.length, "zmiana", "zmiany", "zmian")} (decyzje, przydziały, komentarze, siły i środki) ·
        otwartych zadań <b>{d.open.length}</b>, w tym bez wykonawcy <b>{d.open_unassigned}</b>.</p>}
      {canHand && !form && <button className="btn primary" onClick={() => setForm(true)}>Przekaż dyżur…</button>}
      {canHand && form && (
        <div className="handover-form">
          <textarea rows={note.length > 200 ? 9 : 3} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)}
            placeholder="Najważniejsze dla następnej zmiany: co obserwować, co uzgodniono, co czeka" />
          <div className="form-row"><button className="btn small" type="button" disabled={busy} onClick={() => {
            setBusy(true);
            get(`/api/ai/handover/${areaId}`).then((x: any) => setNote((n) => (n ? n + "\n\n" : "") + x.text))
              .catch((e) => setErr(String(e.message || e))).finally(() => setBusy(false));
          }}><span className="ai-tag">AI</span> Streszczenie zmiany (akcje, propozycje, ryzyka 12 h)</button></div>
          {d?.open?.length > 0 && <ul className="small handover-open">{d.open.slice(0, 8).map((o: any) => (
            <li key={o.id}>{o.title} — <span className="muted">{o.status}{o.assignee ? `, ${o.assignee}` : ", bez wykonawcy"}</span></li>))}
            {d.open.length > 8 && <li className="muted">… i {d.open.length - 8} kolejnych</li>}</ul>}
          <div className="form-row">
            <button className="btn primary" disabled={busy} onClick={() => act(post("/api/team/handover", { area_id: areaId, note: note || null }))}>Przekaż (raport zmiany zostanie zapisany)</button>
            <button className="btn" onClick={() => setForm(false)}>Anuluj</button>
          </div>
        </div>
      )}
      {!canHand && !STATIC && <p className="small muted">Dyżur przekazuje dyżurny lub administrator obszaru.</p>}
      {(ho.handovers || []).length > 0 && (
        <ul className="handover-list small">
          {ho.handovers.map((h: any) => (
            <li key={h.id}>
              <b>{when(h.at)}</b> · przekazanie: {cleanName(h.from_name) || "—"}{h.payload ? ` · otwartych ${h.payload.open?.length ?? "?"}` : ""}
              {h.note && <div className="handover-note">„{h.note}”</div>}
              {h.ack_at ? <div className="muted"><Check /> przyjęcie: {cleanName(h.ack_name)}, {when(h.ack_at)}{h.ack_note ? ` — „${h.ack_note}”` : ""}</div>
                : <div className="handover-wait">czeka na potwierdzenie przejęcia
                  {canHand && pending?.id === h.id && h.from_user !== me && (
                    <div className="form-row">
                      <input placeholder="uwaga przy przejęciu (opcjonalnie)" value={ackNote} maxLength={1000} onChange={(e) => setAckNote(e.target.value)} />
                      <button className="btn primary" disabled={busy} onClick={() => act(post(`/api/team/handover/${h.id}/ack`, { note: ackNote || null }))}>Przejmuję dyżur</button>
                    </div>)}
                </div>}
            </li>
          ))}
        </ul>
      )}
      {STATIC && <p className="small muted">Demo — tylko odczyt. Przekazanie zapisuje raport zmiany i trafia do dziennika zmian; przejęcie potwierdza następna osoba.</p>}
      {err && <p className="small" style={{ color: "#dc3c3d" }}>{err}</p>}
    </div>
  );
}
