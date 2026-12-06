/** Wykonanie intencji wyspy poleceń. Dwa rodzaje akcji:
 *  - „widok” (nawigacja, warstwy, podkład, plany): wykonuje się od razu i zawsze ma „Cofnij”;
 *  - „działanie” (dysponowanie, zmiana statusu zdarzenia): NIGDY nie wykonuje się samo — powstaje propozycja z dokładnym
 *    opisem skutku; wykonanie dopiero po „Potwierdź” (kliknięcie) albo poleceniu „potwierdzam”.
 *  Mapa obsługuje zdarzenie okna `pozoga:agent` (warstwy, preset, przybliżenie) i zwraca funkcję cofnięcia. */
import { get, STATIC } from "../api";
import { getBase, setBase } from "../map/basemap";
import { deltaPlanId, incidentPlanId, listPlans } from "../plan/planApi";
import { HZ_SHORT } from "../ui";
import { EXAMPLES, placeQuery, resolvePlace, score, type Intent } from "./intents";

export type Proposal = { title: string; detail: string[]; run: () => Promise<string> };
export type Result = { text: string; ok: boolean; undo?: () => void; proposal?: Proposal; examples?: string[] };
export type Ctx = {
  view: string; areaId: string; scenario: string; params: URLSearchParams;
  go: (view: any, opts?: { area?: string; params?: Record<string, string | undefined>; keepParams?: boolean }) => void;
  live: { available: boolean; canWrite: boolean; incidents: any[]; source: any; bump: () => void; openAi: (iid: number | null, text?: string) => void };
};

const hashUndo = () => { const h = location.hash; return () => { if (location.hash !== h) location.hash = h; }; };
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Polecenie dla mapy (warstwy, preset, przybliżenie). Gdy mapa nie jest otwarta — otwiera ją i ponawia. */
async function toMap(ctx: Ctx, detail: any): Promise<{ undo?: () => void; done: boolean }> {
  const back = ctx.view !== "mapa" ? hashUndo() : null;
  if (ctx.view !== "mapa") { ctx.go("mapa", { keepParams: false }); }
  for (let i = 0; i < 20; i++) {
    const d = { ...detail, done: false, undo: undefined as undefined | (() => void) };
    window.dispatchEvent(new CustomEvent("pozoga:agent", { detail: d }));
    if (d.done) return { done: true, undo: () => { d.undo?.(); back?.(); } };
    await wait(150);
  }
  return { done: false, undo: back ?? undefined };
}

/** Bieżące zdarzenie: wskazane numerem, otwarte na mapie (?op=) albo jedyne trwające. */
function pickIncident(ctx: Ctx, iid?: number): { inc?: any; err?: string } {
  const open = ctx.live.incidents.filter((i) => i.status !== "zakończone");
  if (iid != null) {
    const inc = ctx.live.incidents.find((i) => i.id === iid);
    return inc ? { inc } : { err: `Nie ma zdarzenia nr ${iid}${open.length ? ` (trwające: ${open.slice(0, 5).map((i) => i.id).join(", ")})` : ""}.` };
  }
  const op = ctx.params.get("op") || ctx.params.get("kdr");
  if (op) { const inc = ctx.live.incidents.find((i) => String(i.id) === op); if (inc) return { inc }; }
  if (open.length === 1) return { inc: open[0] };
  return { err: open.length ? `Podaj numer zdarzenia (trwające: ${open.slice(0, 5).map((i) => i.id).join(", ")}).` : "Brak trwających zdarzeń." };
}

const LIVE_OFF = STATIC
  ? "Działania na zdarzeniach w demo działają w ćwiczeniu: uruchom „Ćwiczenie na żywo” (Pulpit lub mapa), potem wydaj polecenie."
  : "Brak uprawnień do działań na zdarzeniach (rola „live”) albo dziennik akcji jest niedostępny.";

export async function execute(it: Intent, ctx: Ctx): Promise<Result> {
  switch (it.type) {
    case "help":
      return { ok: true, text: "Polecenia: widok (pulpit, mapa, sztab…), obszar („pokaż powiat kartuski”), warstwy („włącz radar”), "
        + "podkład („ortofoto”), plany („plan dla powodzi w Nowym Sączu”, „plan zdarzenia 12”), pytania do AI, "
        + "działania („zadysponuj najbliższy zastęp do zdarzenia 12” — zawsze do potwierdzenia). „Cofnij” przywraca widok.", examples: EXAMPLES };
    case "view": {
      const undo = hashUndo();
      ctx.go(it.view as any);
      return { ok: true, text: `Otwarto: ${it.view}.`, undo };
    }
    case "zoom": case "layers": case "preset": {
      const r = await toMap(ctx, it);
      if (!r.done) return { ok: false, text: "Mapa nie odpowiedziała — spróbuj ponownie po jej wczytaniu.", undo: r.undo };
      const text = it.type === "zoom" ? (it.dir > 0 ? "Przybliżono mapę." : "Oddalono mapę.")
        : it.type === "preset" ? `Widok mapy: ${it.label}.` : `${it.on ? "Włączono" : "Wyłączono"}: ${it.label}.`;
      return { ok: true, text, undo: r.undo };
    }
    case "basemap": {
      const prev = getBase().base;
      const back = ctx.view !== "mapa" ? hashUndo() : null;
      if (ctx.view !== "mapa") ctx.go("mapa");
      setBase({ base: it.id as any });
      return { ok: true, text: `Podkład: ${it.label}.`, undo: () => { setBase({ base: prev }); back?.(); } };
    }
    case "place": {
      const q = placeQuery(it.q);
      if (!q) return { ok: false, text: "Nie rozpoznano nazwy miejsca.", examples: ["pokaż powiat kartuski", "pokaż Gdańsk"] };
      const r = await resolvePlace(q, (s) => get(`/api/search?q=${encodeURIComponent(s)}`));
      if (!r) return { ok: false, text: `Nie znaleziono miejsca „${it.q}”. Spróbuj pełnej nazwy gminy, powiatu albo komendy.` };
      const undo = hashUndo();
      const sub = r.type === "admin_unit" ? r.sub : r.type;
      if (["woj", "kppsp", "gmi"].includes(sub)) {
        ctx.go((it.view || (ctx.view === "raport" || ctx.view === "dziennik" ? "pulpit" : ctx.view)) as any, { area: r.id });
        return { ok: true, text: `Obszar: ${r.label}.`, undo };
      }
      const zoom = sub === "pow" || sub === "nadl" ? 9.5 : r.type === "admin_unit" ? 11 : 14;
      ctx.go("mapa", { params: { ll: `${r.lat},${r.lon},${zoom}`, obj: r.type === "infra" ? r.id : undefined } });
      return { ok: true, text: `Mapa: ${r.label}.`, undo };
    }
    case "incident": {
      const p = pickIncident(ctx, it.iid);
      if (!p.inc) return { ok: false, text: ctx.live.available ? p.err! : LIVE_OFF };
      const undo = hashUndo();
      ctx.go("mapa", { keepParams: true, params: { op: String(p.inc.id), plan: undefined } });
      return { ok: true, text: `Zdarzenie #${p.inc.id}: ${p.inc.title}.`, undo };
    }
    case "departure": {
      const undo = hashUndo();
      if (it.q) {
        const q = placeQuery(it.q);
        const r = q ? await resolvePlace(q, (x) => get(`/api/search?q=${encodeURIComponent(x)}`)) : null;
        if (!r || r.lat == null) return { ok: false, text: `Nie znaleziono miejsca „${it.q}”. Kliknij prawym przyciskiem na mapie → „Karta wyjazdowa”.` };
        const area = r.type === "admin_unit";
        ctx.go("mapa", { keepParams: true, params: { wyjazd: `${(+r.lat).toFixed(6)},${(+r.lon).toFixed(6)}`, wa: area ? undefined : r.label, plan: undefined } });
        return { ok: true, text: `Karta wyjazdowa: ${r.label}${area ? " — środek obszaru; dokładne miejsce wskaż na mapie (prawy klik → Karta wyjazdowa)" : ""}.`, undo };
      }
      const p = pickIncident(ctx, it.iid);
      if (!p.inc) return { ok: false, text: it.iid != null || ctx.live.incidents.some((i) => i.status !== "zakończone") ? (ctx.live.available ? p.err! : LIVE_OFF)
        : "Podaj miejsce („karta wyjazdowa do Kartuz”) albo numer zdarzenia — albo kliknij prawym na mapie → „Karta wyjazdowa”.",
        examples: ["karta wyjazdowa do Kartuz", "karta wyjazdowa dla zdarzenia 12"] };
      ctx.go("mapa", { keepParams: true, params: { wyjazd: `inc:${p.inc.id}`, plan: undefined } });
      return { ok: true, text: `Karta wyjazdowa zdarzenia #${p.inc.id}: ${p.inc.title}.`, undo };
    }
    case "plan": {
      const undo = hashUndo();
      if (it.iid != null || (!it.hazard && !it.q && (ctx.params.get("op") || ctx.params.get("kdr")))) {
        const p = pickIncident(ctx, it.iid ?? undefined);
        if (!p.inc) return { ok: false, text: ctx.live.available ? p.err! : LIVE_OFF };
        ctx.go("mapa", { keepParams: true, params: { plan: incidentPlanId(p.inc.id) } });
        return { ok: true, text: `Plan działań zdarzenia #${p.inc.id}: raport i mapa.`, undo };
      }
      const pq = it.q ? placeQuery(it.q) : null;
      const all = (await listPlans(pq ? "pl" : ctx.areaId, ctx.scenario).catch(() => ({ items: [] as any[] }))).items;
      let cand = all.filter((p: any) => !it.hazard || p.hazard === it.hazard);
      if (pq) cand = cand.map((p: any) => ({ p, s: score(p.area_name || "", pq) })).filter((x: any) => x.s > 0.5)
        .sort((a: any, b: any) => b.s - a.s || b.p.level - a.p.level).map((x: any) => x.p);
      else cand = cand.sort((a: any, b: any) => b.level - a.level || (a.priority ?? 9) - (b.priority ?? 9));
      const hz = it.hazard ? HZ_SHORT[it.hazard] || it.hazard : "";
      if (!cand.length) {
        const have = [...new Set(all.map((p: any) => HZ_SHORT[p.hazard] || p.hazard))].join(", ");
        return { ok: false, text: `Brak planu${hz ? ` dla zagrożenia „${hz}”` : ""}${it.q ? ` w „${it.q}”` : ""} w bieżącym wydaniu prognozy`
          + (have ? ` (są plany dla: ${have}).` : ".") };
      }
      const best = cand[0];
      if (STATIC && best.static === false)
        return { ok: false, text: `Plan „${best.title || best.area_name}” jest na liście, ale w demo nie ma jego pełnej treści (eksport tylko poziomu ≥ wysokie). Zobacz zakładkę „Plany”.` };
      ctx.go("mapa", { keepParams: true, params: { plan: best.id || deltaPlanId(best.area_id, best.hazard), op: undefined } });
      return { ok: true, text: `Plan reagowania: ${best.hazard_name || hz} — ${best.area_name} (poziom: ${best.level_name || best.level}).`, undo };
    }
    case "print_plan": {
      const b = document.querySelector<HTMLButtonElement>("[data-testid=plan-print]");
      if (!b) return { ok: false, text: "Najpierw otwórz plan (np. „plan dla wichury w powiecie kartuskim”)." };
      b.click();
      return { ok: true, text: "Otwarto widok druku planu (A4)." };
    }
    case "close_plan": {
      if (!ctx.params.get("plan")) return { ok: false, text: "Żaden plan nie jest otwarty." };
      const undo = hashUndo();
      ctx.go("mapa", { keepParams: true, params: { plan: undefined } });
      return { ok: true, text: "Zamknięto plan.", undo };
    }
    case "ask": {
      const p = ctx.live.available ? pickIncident(ctx) : {};
      const back = ctx.view !== "mapa" ? hashUndo() : undefined;
      if (ctx.view !== "mapa") ctx.go("mapa", { keepParams: false });
      await wait(ctx.view !== "mapa" ? 300 : 0);
      ctx.live.openAi((p as any).inc?.id ?? null, (it as any).text);
      return { ok: true, text: "Pytanie przekazane asystentowi AI (odpowiedź z danych, z podstawą).", undo: back };
    }
    case "dispatch": {
      if (!ctx.live.available || !ctx.live.canWrite) return { ok: false, text: LIVE_OFF };
      const p = pickIncident(ctx, it.iid);
      if (!p.inc) return { ok: false, text: p.err! };
      const near: any[] = await ctx.live.source.nearest(p.inc.id, { equipment: it.equipment, limit: 8 }).catch(() => []);
      let u = near[0];
      if (it.unit) {
        const q = placeQuery(it.unit.replace(/^(jrg|osp)\s+/, ""));
        const kind = /^osp/.test(it.unit) ? "OSP" : /^jrg/.test(it.unit) ? "PSP" : null;
        const m = q && near.map((x) => ({ x, s: score(x.name, q) + (kind && x.kind === kind ? 0.1 : 0) })).filter((y) => y.s > 0.5)
          .sort((a, b) => b.s - a.s)[0];
        if (!m) return { ok: false, text: `Jednostka „${it.unit}” nie jest wśród wolnych najbliższych${near.length ? ` (${near.slice(0, 4).map((x) => x.name).join(", ")})` : ""}.` };
        u = m.x;
      }
      if (!u) return { ok: false, text: `Brak wolnych jednostek${it.equipment ? ` z ${it.equipment}` : ""} w pobliżu zdarzenia #${p.inc.id}.` };
      const eq = Object.entries(u.equipment || {}).filter(([, n]) => n).map(([k, n]) => `${n} ${k}`).join(", ");
      return { ok: true, text: "Propozycja czeka na potwierdzenie.", proposal: {
        title: `Zadysponować ${u.name} do zdarzenia #${p.inc.id}`,
        detail: [`Zdarzenie: ${p.inc.title}`, `Jednostka: ${u.name} (${u.kind})${eq ? ` · ${eq}` : ""}`,
          u.minutes != null ? `Dojazd ok. ${Math.round(u.minutes)} min${u.estimated ? " (szacunek)" : ""}` : "Czas dojazdu nieznany",
          "Skutek: wpis „dysponowanie” w dzienniku akcji i status jednostki „zadysponowany”."],
        run: async () => {
          await ctx.live.source.dispatch(p.inc.id, u.id, "polecenie z wyspy poleceń (potwierdzone przez dyżurnego)");
          ctx.live.bump();
          return `Zadysponowano ${u.name} do zdarzenia #${p.inc.id}.`;
        } } };
    }
    case "status": {
      if (!ctx.live.available || !ctx.live.canWrite) return { ok: false, text: LIVE_OFF };
      const p = pickIncident(ctx, it.iid);
      if (!p.inc) return { ok: false, text: p.err! };
      if (p.inc.status === it.status) return { ok: false, text: `Zdarzenie #${p.inc.id} ma już status „${it.status}”.` };
      return { ok: true, text: "Propozycja czeka na potwierdzenie.", proposal: {
        title: `Zmienić status zdarzenia #${p.inc.id} na „${it.status}”`,
        detail: [`Zdarzenie: ${p.inc.title}`, `Obecny status: ${p.inc.status}`, "Skutek: wpis „status” w dzienniku akcji."],
        run: async () => {
          await ctx.live.source.status(p.inc.id, it.status, "polecenie z wyspy poleceń (potwierdzone przez dyżurnego)");
          ctx.live.bump();
          return `Status zdarzenia #${p.inc.id}: ${it.status}.`;
        } } };
    }
    case "unknown":
      return { ok: false, text: "Nie rozumiem polecenia. Przykłady:", examples: EXAMPLES.slice(0, 3) };
    default:
      return { ok: false, text: "To polecenie obsługuje sama wyspa." };
  }
}
