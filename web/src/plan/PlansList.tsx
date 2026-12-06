/** Zakładka „Plany” w panelu mapy: gotowy plan dla każdego zagrożenia z prognozy 72 h w obszarze (najgroźniejsze
 *  i najwcześniejsze najpierw) i dla każdego trwającego zdarzenia dziennika akcji. */
import React, { useEffect, useState } from "react";
import { useApp } from "../context";
import { useLive } from "../live/store";
import { LevelChip } from "../ui";
import { STATIC } from "../api";
import { listPlans, incidentPlanId } from "./planApi";

const WHEN = ["dziś", "jutro", "pojutrze", "za 3 dni"];

export default function PlansList() {
  const { areaId, area, scenario, go, params } = useApp();
  const live = useLive();
  const [d, setD] = useState<{ issued: string; items: any[] } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    setD(null); setErr(null);
    listPlans(areaId, scenario).then(setD).catch((e) => setErr(String(e?.message || e)));
  }, [areaId, scenario]);
  const open = (id: string) => go("mapa", { keepParams: true, params: { plan: id } });
  const cur = params.get("plan");
  const incs = live.incidents.filter((i) => i.status !== "zakończone");
  return (
    <section className="plans-list" data-testid="plans-list">
      <p className="small muted">Gotowe plany: raport (sytuacja, skutki, siły, działania wg faz, decyzje) i mapa. Składane z danych systemu —
        każda pozycja ma „Na podstawie”.</p>
      {incs.length > 0 && <>
        <h3>Zdarzenia w toku ({incs.length})</h3>
        <ul className="plan-items">{incs.map((i) => (
          <li key={i.id} className={cur === incidentPlanId(i.id) ? "on" : ""}>
            <button className="link" onClick={() => open(incidentPlanId(i.id))}>Plan działań: #{i.id} {i.title}</button>
            <div className="small muted">{i.kind_label} · {i.status}{i.mode === "exercise" ? " · ćwiczenie" : ""}</div>
          </li>))}</ul>
      </>}
      <h3>Zagrożenia z prognozy 72 h{area.id !== "pl" ? ` — ${area.short}` : ""}{d ? ` (${d.items.length})` : ""}</h3>
      {err && <p className="small err">{err}</p>}
      {!d && !err && <p className="small muted">…</p>}
      {d && d.items.length === 0 && <p className="small muted">Brak zagrożeń z rekomendacjami w tym wydaniu.</p>}
      {d && <ul className="plan-items">{d.items.slice(0, 60).map((x) => {
        const off = STATIC && x.static === false;
        return (
          <li key={x.id} className={cur === x.id ? "on" : ""}>
            <LevelChip level={x.level} hazard={x.hazard} />{" "}
            <button className="link" disabled={off} onClick={() => open(x.id)} title={off ? "W wersji demonstracyjnej pełne plany są dla zagrożeń ≥ wysokie" : undefined}>
              {x.title}</button>
            <div className="small muted">{WHEN[x.day] ?? x.date} · {x.kinds.join(", ")}{x.people ? ` · ok. ${x.people.toLocaleString("pl-PL")} os.` : ""}
              {off ? " · w demo tylko na liście" : ""}</div>
          </li>);
      })}</ul>}
      {d && d.items.length > 60 && <p className="small muted">…i {d.items.length - 60} kolejnych (niższy poziom lub późniejszy termin).</p>}
    </section>
  );
}
