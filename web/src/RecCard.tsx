import { createPortal } from "react-dom";
import React, { useEffect, useState } from "react";
import { get, post, STATIC, fmt, people } from "./api";
import { LevelChip, ProbBar, impactText, shortUnit } from "./ui";
import { useAuth } from "./auth";
import { RecThread, useTeamEvents } from "./team";
import { useApp } from "./context";
import { deltaPlanId } from "./plan/planApi";

/** Karta rekomendacji Delty (z decyzją i dziennikiem) oraz briefing do druku — wspólne dla Pulpitu i Zagrożeń. */

export const REC_STATUS = ["nowa", "przyjęta", "odrzucona", "zrealizowana"];
export const KIND_LABEL: Record<string, string> = { "gotowość": "gotowość", "sprzęt": "sprzęt / przesunięcie", "luka pokrycia": "luka pokrycia", "woda": "zaopatrzenie wodne", "infrastruktura": "ochrona infrastruktury", "dojazd": "dojazd przy zalaniu" };
const areaOf = (_o: any) => (location.hash.match(/^#\/[a-z]+\/((?:pl|woj:|kppsp:|gmi:)[^/?]*)/)?.[1] ?? "pl");

export function RecCard({ r, open, onClick, onStatus }: { r: any; open: boolean; onClick: () => void; onStatus: () => void }) {
  const st = r.status || "nowa";
  const { go } = useApp();
  return (
    <div className={`rec ${open ? "open" : ""} rs-${REC_STATUS.indexOf(st)}`} onClick={onClick}>
      <div className="rec-head">
        <span className="rank">{r.rank}</span>
        <span className={`chip rec-status rs-chip-${REC_STATUS.indexOf(st)}`} title={r.status_info ? `${r.status_info.author || "—"} · ${r.status_info.at?.slice(0, 16).replace("T", " ")}` : "bez decyzji"}>{st}</span>
        <LevelChip level={r.level} hazard={r.hazard} />
        <span className="chip">{KIND_LABEL[r.kind] ?? r.kind}</span>
        <span className="small muted">{r.date.slice(5)}</span>
        {r.scope_from && <span className="chip muted-chip" title="rekomendacja wydana dla wyższego szczebla, obejmuje ten obszar">z poziomu: {r.scope_from}</span>}
      </div>
      <div className="rec-title">{r.title}</div>
      {(r.impact || r.prob != null) && <div className="small rec-prob">
        {r.impact && <span title="model skutków: interwencje PSP w komendzie w najgorszym dniu (mediana; zakres 10–90% scenariuszy prognozy zespołowej)">{impactText(r.impact)}</span>}
        {(r.impact?.p2 ?? r.prob) != null && <> <span className="muted">· szansa ≥ umiarkowane</span> <ProbBar p={r.impact?.p2 ?? r.prob} /></>}
      </div>}
      <div className="small muted" title={r.area_name}>{shortUnit(r.area_name)}{r.woj && !r.regional ? ` · ${r.woj}` : ""}{r.people > 0 ? ` · ${people(r.people)}${r.hazard === "flood" ? " w strefie zalewowej" : " w strefie"}` : ""}
        {r.prev_status && <> · <span title="decyzja dla tej samej komendy, zagrożenia i rodzaju w poprzednim wydaniu">poprzednio ({r.prev_status.issued?.slice(5)}): {r.prev_status.status}</span></>}
      </div>
      {open && (
        <div className="rec-body" onClick={(e) => e.stopPropagation()}>
          <div className="rec-plan"><button className="btn small primary" data-testid="rec-plan"
            onClick={() => go("mapa", { keepParams: true, params: { plan: deltaPlanId(r.area_id, r.hazard) } })}>
            Plan reagowania: raport i mapa →</button></div>
          <StatusEditor r={r} onSaved={onStatus} />
          <RecThread r={r} />
          {r.infra?.length > 0 && (
            <>
              <h4>Obiekty w strefie ({r.infra.length})</h4>
              <ul className="small infra-list">
                {r.infra.map((o: any) => (
                  <li key={o.id}><a href={`#/mapa/${areaOf(o)}?obj=${encodeURIComponent(o.id)}`}>{o.name || o.label}</a>
                    <span className="muted"> · {o.label}{o.crit >= 3 ? " · krytyczność 3" : ""}</span></li>
                ))}
              </ul>
            </>
          )}
          <h4>Działania</h4>
          <ul>{r.actions.map((a: string) => <li key={a}>{a}</li>)}</ul>
          {r.units?.length > 0 && (
            <>
              <h4>Proponowane przesunięcia</h4>
              <table className="table small"><tbody>
                {r.units.map((u: any) => <tr key={u.unit_id + u.type}><td>{u.unit}</td><td>{u.type}</td><td>{fmt(u.minutes)} min</td></tr>)}
              </tbody></table>
            </>
          )}
          <h4>Uzasadnienie</h4>
          <ul className="reasons">{r.reasons.map((a: string) => <li key={a}>{a}</li>)}</ul>
          <h4>Dowody</h4>
          <table className="table small"><tbody>
            {Object.entries(r.evidence).map(([key, v]) => (
              <tr key={key}><td>{key.replace(/_/g, " ")}</td><td>{typeof v === "object" ? Object.entries(v as any).map(([a, b]) => `${a}: ${b}`).join(", ") : typeof v === "number" ? fmt(v) : String(v)}</td></tr>
            ))}
          </tbody></table>
        </div>
      )}
    </div>
  );
}


export function StatusEditor({ r, onSaved }: { r: any; onSaved: () => void }) {
  const auth = useAuth();
  const [comment, setComment] = useState("");
  const [author, setAuthor] = useState(() => localStorage.getItem("delta.author") || "");
  const [log, setLog] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [parents, setParents] = useState<{ id: string }[] | null>(null);
  const load = () => get(`/api/delta/recommendations/${encodeURIComponent(r.id)}/log`).then(setLog).catch(() => setLog([]));
  useEffect(() => { if (!STATIC) load(); }, [r.id]);
  useTeamEvents((e) => { if (e.kind === "reco_status" && e.ref_id === r.id) { load(); onSaved(); } }, [r.id]);   // decyzja innej osoby
  useEffect(() => {
    if (STATIC || !auth.enabled || !r.area_id || r.area_id === "pl") { setParents([]); return; }
    get(`/api/area/${r.area_id}`).then((d) => setParents(d.area?.parents || [])).catch(() => setParents([]));
  }, [r.area_id, auth.enabled]);
  const signed = auth.enabled;                        // konta: podpis z konta, bez pola „kto”
  const mayRole = auth.can("reco");
  const mayArea = parents === null || auth.inArea(r.area_id, parents);
  const save = (status: string) => {
    setErr(null);
    if (!signed) localStorage.setItem("delta.author", author);
    post(`/api/delta/recommendations/${encodeURIComponent(r.id)}/status`, { status, comment: comment || null, author: signed ? null : author || null })
      .then(() => { setComment(""); load(); onSaved(); }).catch((e) => setErr(String(e.message || e)));
  };
  const blocked = signed && (!mayRole ? `Rola „${auth.user?.role_label}” nie podpisuje decyzji o rekomendacjach — podgląd i dziennik.`
    : !mayArea ? "Rekomendacja spoza obszaru Twojego konta — tylko odczyt. Decyzję podpisuje dyżurny właściwego obszaru." : null);
  return (
    <div className="status-editor">
      <h4>Decyzja</h4>
      {STATIC ? <p className="small muted">Wersja demonstracyjna jest tylko do odczytu — statusy i dziennik decyzji działają w instalacji z bazą danych
        (z kontami: decyzję podpisuje konto dyżurnego, wpis trafia do dziennika zmian).</p> : (
        <>
          {blocked ? <p className="small muted">{blocked}</p> : (
            <>
              <div className="status-buttons">
                {REC_STATUS.slice(1).map((x) => (
                  <button key={x} className={`btn ${r.status === x ? "primary" : ""}`} onClick={() => save(x)}>{x}</button>
                ))}
              </div>
              <div className="form-row">
                <input placeholder="komentarz (opcjonalnie)" value={comment} maxLength={500} onChange={(e) => setComment(e.target.value)} />
                {!signed && <input placeholder="kto (np. SK KM PSP)" value={author} maxLength={80} onChange={(e) => setAuthor(e.target.value)} style={{ maxWidth: 150 }} />}
              </div>
              {signed && <p className="small muted signer">Podpisze: <b>{auth.signature}</b></p>}
            </>
          )}
          {err && <p className="small" style={{ color: "#dc3c3d" }}>{err}</p>}
          {log && log.length > 0 && (
            <ul className="small decision-log">
              {log.map((l, i) => <li key={i}><b>{l.status}</b> · {l.at.slice(0, 16).replace("T", " ")} · {l.author || "—"}{l.comment ? ` — ${l.comment}` : ""}</li>)}
            </ul>
          )}
        </>
      )}
    </div>
  );
}


export function PrintBriefing({ brief, recs, summary, label, issued, map, onClose }: any) {
  useEffect(() => { document.body.classList.add("printing"); return () => document.body.classList.remove("printing"); }, []);
  const active = (summary?.hazards || []).filter((h: any) => h.max_level >= 2);
  return createPortal(
    <div className="print-wrap">
      <div className="print-toolbar no-print">
        <button className="btn primary" onClick={() => window.print()}>Drukuj / zapisz PDF</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
      </div>
      <article className="print-page">
        <header>
          <div className="eyebrow">Pożoga · Delta · briefing na odprawę</div>
          <h1>Obraz sytuacji i rekomendacje — wydanie {issued}</h1>
          {label && <div className="print-label">{label}</div>}
        </header>
        {map && <figure><img src={map} alt="Mapa zagrożeń w chwili wydruku" /><figcaption>Mapa w chwili wydruku: poziom zagrożenia (rampa niskie → bardzo wysokie), obszary ostrzeżeń, jednostki, rekomendacje (numery = ranga).</figcaption></figure>}
        <section>
          <h2>Zagrożenia (72 h)</h2>
          {active.length === 0 ? <p>Brak zagrożeń na poziomie umiarkowanym lub wyższym.</p> : (
            <table><thead><tr><th>zagrożenie</th><th>najwyższy poziom</th><th>komórki ≥ umiark.</th><th>szczyt</th></tr></thead><tbody>
              {active.map((h: any) => <tr key={h.hazard}><td>{h.name}</td><td>{h.level_name}</td><td>{fmt(h.cells_2plus)}</td><td>{h.peak_date}</td></tr>)}
            </tbody></table>
          )}
        </section>
        <section>
          <h2>Rekomendacje (15 najważniejszych)</h2>
          <table><thead><tr><th>#</th><th>rekomendacja</th><th>obszar</th><th>pierwsze działanie</th><th>status</th></tr></thead><tbody>
            {recs.map((r: any) => (
              <tr key={r.id}><td>{r.rank}</td><td>{r.title}</td><td>{shortUnit(r.area_name)}</td><td>{r.actions?.[0]}</td><td>{r.status || "nowa"}</td></tr>
            ))}
          </tbody></table>
        </section>
        <section>
          <h2>Briefing</h2>
          <pre>{brief?.text ?? "—"}</pre>
        </section>
        <footer className="small">
          Rekomendacje wylicza deterministyczny silnik Delta z jawnych progów; wspierają decyzję, nie zastępują jej.
          Źródła: IMGW-PIB, Open-Meteo, ISOK (Wody Polskie), OpenStreetMap, NASA FIRMS. Wydrukowano {new Date().toLocaleString("pl-PL")}.
        </footer>
      </article>
    </div>,
    document.body,
  );
}

