/** Silnik intencji wyspy poleceń: polskie polecenia tekstowe (i z rozpoznanej mowy) → intencja.
 *  Działa w przeglądarce bez serwera (reguły + odmiana + dopasowanie przybliżone), więc także w demo statycznym.
 *  Nazwy miejsc rozwiązuje `resolvePlace` przez wyszukiwarkę (ta sama co Ctrl+K) z porównaniem rdzeni wyrazów:
 *  „w Kartuzach” → Kartuzy, „w powiecie kartuskim” → powiat kartuski, „Nowym Sączu” → Nowy Sącz. */

export type Kind = "widok" | "działanie" | "pytanie" | "sterowanie";
export type Intent =
  | { type: "confirm" } | { type: "cancel" } | { type: "undo" } | { type: "help" }
  | { type: "view"; view: string }
  | { type: "zoom"; dir: 1 | -1 }
  | { type: "layers"; on: boolean; ids: string[]; label: string }
  | { type: "preset"; id: string; label: string }
  | { type: "basemap"; id: string; label: string }
  | { type: "place"; q: string; view?: string }
  | { type: "plan"; hazard?: string; q?: string; iid?: number }
  | { type: "print_plan" } | { type: "close_plan" }
  | { type: "incident"; iid: number }
  | { type: "departure"; iid?: number; q?: string }
  | { type: "dispatch"; iid?: number; unit?: string; equipment?: string }
  | { type: "status"; iid?: number; status: string }
  | { type: "ask"; text: string }
  | { type: "unknown"; text: string };

export const KIND_OF: Record<Intent["type"], Kind> = {
  confirm: "sterowanie", cancel: "sterowanie", undo: "sterowanie", help: "sterowanie",
  view: "widok", zoom: "widok", layers: "widok", preset: "widok", basemap: "widok", place: "widok", plan: "widok",
  print_plan: "widok", close_plan: "widok", incident: "widok", departure: "widok",
  dispatch: "działanie", status: "działanie", ask: "pytanie", unknown: "sterowanie",
};

/** Bez polskich znaków, małe litery, bez interpunkcji (Whisper dodaje kropki i przecinki). */
export function norm(s: string): string {
  return s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/ł/g, "l")
    .replace(/[„”"'.,!?;:()]/g, " ").replace(/-/g, " ").replace(/\s+/g, " ").trim();
}

const ENDINGS = ["owie", "ach", "ami", "ach", "ego", "emu", "ich", "ych", "imi", "ymi", "iej", "owi", "om", "ow", "em", "ie", "ej",
  "ym", "im", "ia", "iu", "io", "a", "e", "i", "o", "u", "y", "ą", "ę"].sort((a, b) => b.length - a.length);
/** Rdzeń wyrazu: obcięcie najdłuższej końcówki fleksyjnej, rdzeń ≥ 3 znaki. Wystarcza do nazw miejscowości i powiatów. */
export function stem(w: string): string {
  for (const e of ENDINGS) if (w.length - e.length >= 3 && w.endsWith(e)) return w.slice(0, -e.length);
  return w;
}
/** Odległość Levenshteina (literówki i błędy rozpoznania mowy). */
export function lev(a: string, b: string): number {
  if (a === b) return 0;
  const d = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    let prev = d[0]; d[0] = i;
    for (let j = 1; j <= b.length; j++) {
      const t = d[j];
      d[j] = Math.min(d[j] + 1, d[j - 1] + 1, prev + (a[i - 1] === b[j - 1] ? 0 : 1));
      prev = t;
    }
  }
  return d[b.length];
}
/** Czy dwa rdzenie oznaczają ten sam wyraz (z tolerancją literówki w dłuższych). */
export function sameStem(a: string, b: string): boolean {
  if (a === b) return true;
  const n = Math.min(a.length, b.length);
  if (n >= 4 && (a.startsWith(b) || b.startsWith(a)) && Math.abs(a.length - b.length) <= 2) return true;
  if (n >= 5) return lev(a, b) <= (n >= 8 ? 2 : 1);
  if (n === 4 && a[0] === b[0] && a.length === b.length) return lev(a, b) <= 1;   // „sadz” ↔ „sacz” (Sącz z rozpoznania mowy)
  return false;
}

/** Słowa pomijane przy szukaniu nazwy miejsca (przyimki, rzeczowniki typu jednostki, słowa poleceń). */
const STOP = new Set(["w", "we", "na", "dla", "do", "przy", "z", "ze", "o", "i", "pokaz", "przejdz", "otworz", "obszar", "rejon",
  "mape", "mapa", "mapie", "pulpit", "pulpicie", "tam", "sie", "mi", "prosze", "teraz", "jest", "co", "dzieje", "sytuacja", "sytuacje",
  "ustaw", "zmien", "wybierz", "idz", "plan", "planu", "reagowania", "dzialan", "dzialania", "jaka", "jaki", "ten", "ta"]);
/** Formy rzeczowników jednostek → postać z etykiety wyszukiwarki; `kind` zawęża typ wyniku. */
const UNIT_WORDS: [RegExp, string, string][] = [
  [/^powiat(u|em|ie|owi)?$|^powiecie$/, "powiat", "pow"],
  [/^wojewodztw(o|a|ie|em|u)$|^woj$/, "", "woj"],
  [/^gmin(a|y|ie|e|a|ą)?$/, "", "gmi"],
  [/^komend(a|y|zie|e|ą)$|^kp$|^km$|^kppsp$|^kmpsp$|^psp$/, "", "kppsp"],
  [/^miast(o|a|em|u|ie)$/, "", "gmi"],
];

export type PlaceQuery = { stems: string[]; kind?: string; raw: string };
export function placeQuery(text: string): PlaceQuery | null {
  const words = norm(text).split(" ").filter(Boolean);
  let kind: string | undefined;
  const out: string[] = [];
  for (const w of words) {
    const u = UNIT_WORDS.find(([re]) => re.test(w))
      || (w.length >= 5 && w.length <= 8 && (lev(w, "powiat") <= 2 || lev(w, "powiecie") <= 2) ? UNIT_WORDS[0] : undefined);   // „powiet”, „pobiet” z mowy
    if (u) { kind = kind || u[2]; if (u[1]) out.push(u[1]); continue; }
    if (STOP.has(w) || /^\d+$/.test(w)) continue;
    out.push(w);
  }
  const stems = out.map(stem).filter((s) => s.length >= 3);
  return stems.length ? { stems, kind, raw: out.join(" ") } : null;
}

/** Ocena dopasowania etykiety do zapytania: ułamek rdzeni zapytania znalezionych w etykiecie (0–1) z karą za nadmiar. */
export function score(label: string, q: PlaceQuery): number {
  const ls = norm(label).split(" ").filter((w) => !["w", "we", "psp", "km", "kp", "nadl", "woj", "panstwowej", "strazy", "pozarnej",
    "komenda", "powiatowa", "miejska"].includes(w)).map(stem);
  if (!ls.length) return 0;
  let hit = 0;
  for (const s of q.stems) if (ls.some((l) => sameStem(l, s))) hit++;
  if (!hit) return 0;
  const all = norm(label).split(" ").map(stem);   // dokładnie ta nazwa (np. gmina „Kartuzy”) wygrywa z „Komendą … w Kartuzach”
  const exact = all.length === q.stems.length && q.stems.every((s) => all.some((l) => sameStem(l, s))) ? 0.2 : 0;
  return hit / q.stems.length - 0.04 * Math.max(0, ls.length - hit) + exact;
}

const TYPE_RANK: Record<string, number> = { kppsp: 6, woj: 5, pow: 5, gmi: 4, fire_station: 3, infra: 1, nadl: 0 };
/** Najlepszy wynik wyszukiwarki dla zapytania; `search` = ta sama funkcja co Ctrl+K (`/api/search?q=`). */
export async function resolvePlace(q: PlaceQuery, search: (s: string) => Promise<any[]>): Promise<any | null> {
  const probe = [...q.stems].sort((a, b) => b.length - a.length);
  const seen = new Map<string, any>();
  // najpierw prawie cały rdzeń, potem krótsze przedrostki (literówka w środku słowa: „Kartózy”)
  const tries = probe.slice(0, 2).flatMap((s) => [s.slice(0, Math.max(4, s.length - 1)), s.slice(0, 4), s.slice(0, 3)]);
  for (const s of [...new Set(tries)].filter((x) => x.length >= 3)) {
    for (const r of await search(s).catch(() => [])) seen.set(`${r.type}:${r.id}`, r);
    if ([...seen.values()].some((r) => score(r.label || "", q) > 0.5)) break;
  }
  let best: any = null, bs = 0;
  for (const r of seen.values()) {
    const sub = r.type === "admin_unit" ? r.sub : r.type;
    let s = score(r.label || "", q);
    if (s <= 0.5) continue;
    if (q.kind && sub === q.kind) s += 0.5;
    s += (TYPE_RANK[sub] ?? 0) * 0.01;
    if (s > bs) { best = r; bs = s; }
  }
  return best;
}

/** Słowniki poleceń widoku. */
export const VIEWS: [RegExp, string][] = [
  [/^pulpi/, "pulpit"], [/^map/, "mapa"], [/^sztab/, "sztab"], [/^sluzb/, "sluzba"], [/^analityk/, "analityka"],
  [/^dziennik/, "dziennik"], [/^zagrozen/, "mapa"],
];
const OBJ_ALL = ["obj:ludzie", "obj:materialy", "obj:pozar", "obj:dziedzictwo", "obj:krytyczna", "obj:dostep"];
export const LAYERS: [RegExp, string[], string][] = [
  [/obiekt\w* (psp|straz\w*|wazn\w*)|wszystkie obiekt|mape obiekt/, OBJ_ALL, "obiekty PSP"],
  [/szkol|przedszkol|szpital|\bdps\b|dom\w* (pomocy|opieki)|hotel|budyn\w* wysok|wiezowc|zaklad\w* karn/, ["obj:ludzie"], "obiekty PSP: ludzie"],
  [/seveso|niebezpieczn|chemi|zbiornik\w* (gaz|paliw|chlor)|stacj\w* (paliw|lpg)/, ["obj:materialy"], "obiekty PSP: materiały niebezpieczne"],
  [/magazyn|silos|tartak|farm\w* (pv|fotowolt)/, ["obj:pozar"], "obiekty PSP: pożar i wybuch"],
  [/zabyt|drewnian\w* kosciol/, ["obj:dziedzictwo"], "obiekty PSP: zabytki"],
  [/infrastruktur\w* krytyczn/, ["obj:krytyczna"], "obiekty PSP: infrastruktura krytyczna"],
  [/zbiornik\w* (ppoz|przeciwpoz)|tunel|most/, ["obj:dostep"], "obiekty PSP: woda i dostęp"],
  [/radar|burz/, ["radar"], "burze z radaru"],
  [/opad/, ["radar24"], "opad obserwowany"],
  [/ostrzezen/, ["warn"], "ostrzeżenia IMGW"],
  [/wodowskaz|stan(y|ow)? wod/, ["hydro"], "wodowskazy"],
  [/rzek|jezior|strumien|staw(y|ow)?\b|ciek|siec\w* wodn/, ["wody"], "rzeki i jeziora"],
  [/zalew\w* z satel|sentinel|zalew\w* obserw/, ["observed"], "zalew z satelity"],
  [/stref\w* zalew|isok/, ["isok"], "strefy zalewowe ISOK"],
  [/ryzyk\w* pozar/, ["risk"], "ryzyko pożaru"],
  [/incydent/, ["incidents"], "incydenty pożarowe"],
  [/wykryc|hotspot|ognisk/, ["hotspots"], "wykrycia satelitarne"],
  [/\bosp\b|ochotnicz/, ["osp"], "OSP KSRG"],
  [/jednost|\bpsp\b|straz|remiz/, ["psp"], "jednostki PSP"],
  [/punkt\w* wod|hydrant|ladowisk/, ["water_pts"], "punkty wody i lądowiska"],
  [/dzialk/, ["parcels"], "działki ewidencyjne"],
  [/adres/, ["addresses"], "punkty adresowe"],
  [/budyn/, ["egib_bld"], "budynki z ewidencji"],
  [/rekomendac|zadan/, ["recs"], "rekomendacje"],
  [/zagrozon\w* (obiekt|infra)|obiekt\w* zagrozon/, ["hotinfra"], "zagrożona infrastruktura"],
  [/duz\w* obiekt|obrys/, ["bigareas"], "duże obiekty"],
  [/prawdopodob|szans/, ["prob"], "szansa zagrożenia"],
  [/siatk|poziom\w* zagroz|zagrozen/, ["hz"], "poziom zagrożenia"],
  [/fwi/, ["fwi"], "FWI"],
];
export const PRESETS: [RegExp, string, string][] = [
  [/powodz|wezbran/, "powodz", "Powódź"], [/wichur|wiatr|burz/, "wichura", "Wichura i burze"], [/pozar/, "pozary", "Pożary"],
  [/obiekt/, "obiekty", "Obiekty PSP"], [/sil(y|a)\b|sil i/, "sily", "Siły"], [/akcj/, "akcje", "Akcje i siły"], [/przeglad|domysl/, "przeglad", "Przegląd"],
];
export const BASEMAPS: [RegExp, string, string][] = [
  [/orto|lotnicz|satelit|zdjeci/, "orto", "Ortofoto"], [/teren|rzezb|nmt/, "teren", "Teren"],
  [/szczegol|budynk/, "szczeg", "Szczegółowa"], [/zwykl|podstaw|lekk/, "mapa", "Mapa"],
];
export const HAZARDS: [RegExp, string][] = [
  [/wichur|wiatr|orkan|burz|nawalnic/, "wind"], [/powodz|wezbran|zalan|podtopien|zalew|ulew/, "flood"],
  [/pozar|ogn|plon/, "wildfire"], [/upal|gorac|skwar/, "heat"], [/mroz|snieg|oblodzen|gololedz|zamiec|zim/, "cold"],
];
export const STATUSES: [RegExp, string][] = [
  [/zakoncz|zamknij|likwidac/, "zakończone"], [/w toku|wznow|otworz ponownie/, "w toku"], [/lokaliz|opanowan/, "zlokalizowane"],
];
const NUMS: Record<string, number> = { jeden: 1, jedynki: 1, jedynka: 1, dwa: 2, dwojki: 2, dwojka: 2, trzy: 3, trojki: 3, trojka: 3,
  cztery: 4, czworki: 4, piec: 5, piatki: 5, szesc: 6, szostki: 6, siedem: 7, siodemki: 7, osiem: 8, osemki: 8, dziewiec: 9,
  dziewiatki: 9, dziesiec: 10, dziesiatki: 10, jedenascie: 11, jedenastki: 11, dwanascie: 12, dwunastki: 12, dwunastka: 12,
  trzynascie: 13, trzynastki: 13, czternascie: 14, pietnascie: 15, dwadziescia: 20 };
/** Numer zdarzenia z polecenia: „12”, „nr 12”, „#12”, „dwunastki”. */
export function incidentNo(t: string): number | undefined {
  const m = t.match(/(?:#|nr |numer |zdarzen\w* |akcj\w* |^|\s)(\d{1,5})\b/);
  if (m) return +m[1];
  for (const w of t.split(" ")) if (NUMS[w]) return NUMS[w];
  return undefined;
}

/** Czasowniki poleceń — pierwszy wyraz zniekształcony przez rozpoznawanie mowy („płącz” → „włącz”, „odwórz” → „otwórz”,
 *  „podwierdziam” → „potwierdzam”) poprawiany do najbliższego (Levenshtein ≤ 1 dla krótkich, ≤ 2 od 7 liter). */
const VERBS = ["potwierdzam", "zatwierdzam", "anuluj", "odrzuc", "cofnij", "przywroc", "pokaz", "wlacz", "wylacz", "otworz", "przejdz",
  "przybliz", "powieksz", "oddal", "pomniejsz", "zadysponuj", "dysponuj", "wyslij", "skieruj", "drukuj", "wydrukuj", "zamknij",
  "ukryj", "schowaj", "zakoncz", "pomoc", "plan"];
const VIEW_WORDS = ["pulpit", "mape", "mapa", "sztab", "sztabu", "sluzbe", "sluzba", "analityke", "analityka", "dziennik"];
function nearest(w: string, list: string[]): string | null {
  if (w.length < 4 || list.includes(w)) return null;
  let best: string | null = null, bd = 99;
  for (const v of list) { const d = lev(w, v); if (d < bd) { bd = d; best = v; } }
  const max = Math.max(w.length, best?.length ?? 0) >= 7 ? 2 : 1;
  return bd <= max ? best : null;
}
/** Poprawia pierwszy wyraz (czasownik) i — po „otwórz / przejdź do / pokaż” — nazwę widoku. */
export function repair(t: string): string {
  const w = t.split(" ");
  const v = nearest(w[0], VERBS);
  if (v && !/^(co|czy|jak|ile)$/.test(w[0])) w[0] = v;
  const i = w[1] === "do" ? 2 : 1;
  if (w.length === i + 1 && /^(otworz|przejdz|pokaz)$/.test(w[0])) {
    const vw = nearest(w[i], VIEW_WORDS);
    if (vw) w[i] = vw;
  }
  return w.join(" ");
}

/** Główne rozpoznanie polecenia. Kolejność reguł ma znaczenie: sterowanie → działania → plany → warstwy → widoki → miejsca. */
export function parse(text: string): Intent {
  const t = repair(norm(text));
  if (!t) return { type: "unknown", text };
  if (/^(potwierdzam|potwierdz|zatwierdzam|tak wykonaj|wykonaj)\b/.test(t)) return { type: "confirm" };
  if (/^(anuluj|odrzuc|nie wykonuj|rezygnuj|odwolaj)\b/.test(t)) return { type: "cancel" };
  if (/^(cofnij|wroc|przywroc)\b/.test(t)) return { type: "undo" };
  if (/^(pomoc|co umiesz|co potrafisz|jakie polecenia|help)\b/.test(t)) return { type: "help" };

  // działania operacyjne — zawsze tylko propozycja do potwierdzenia
  if (/^(zadysponuj|dysponuj|wyslij|skieruj|zadysponowac|wyslac)\b/.test(t)) {
    const iid = incidentNo(t);
    const eq = t.match(/\b(gba|gcba|gbm|slrr|slop|sh|sd|scrt|scrd|swd|scbn)\b/)?.[1]?.toUpperCase();
    const named = t.match(/\b(?:jrg|osp)\s+([a-z]+(?:\s[a-z]+)?)/);
    return { type: "dispatch", iid, equipment: eq, unit: named ? named[0] : undefined };
  }
  const st = STATUSES.find(([re]) => re.test(t));
  if (st && /(zdarzen|akcj|status)/.test(t) && /^(zakoncz|zamknij|zmien|ustaw|oznacz|wznow)/.test(t))
    return { type: "status", iid: incidentNo(t), status: st[1] };

  // karta wyjazdowa: „karta wyjazdowa”, „karta na wyjazd do Kartuz”, „karta wyjazdowa dla zdarzenia 12”
  if (/\bwyjazd\w*\b/.test(t) && !/^(co|czy|jak|ile|kiedy)\b/.test(t)) {
    const iid = incidentNo(t);
    const rest = t.replace(/\b(kart(a|e|y|ami|om)?|wyjazd\w*|na|do|dla|pokaz|otworz|daj|przygotuj|zrob|wygeneruj|zdarzen\w*|akcj\w*|nr|numer|miejsc\w*|tego|tej|ten)\b/g, " ");
    const pq = iid != null ? null : placeQuery(rest);
    return { type: "departure", iid, q: pq?.raw };
  }
  if (/^(drukuj|wydrukuj|pdf)\b.*plan|^(drukuj|wydrukuj)$/.test(t)) return { type: "print_plan" };
  if (/^(zamknij|ukryj|schowaj) plan/.test(t)) return { type: "close_plan" };
  if (/\bplan\w*\b/.test(t) && !/planszy|planet/.test(t)) {
    const iid = /zdarzen|akcj/.test(t) ? incidentNo(t) : undefined;
    if (iid) return { type: "plan", iid };
    const hz = HAZARDS.find(([re]) => re.test(t))?.[1];
    const rest = t.replace(/\b(plan\w*|reagowania|dzialan|dla|na|wypadek|zagrozeni\w*|pokaz|otworz|przygotuj|daj|gotowy|gotowe)\b/g, " ");
    const pq = placeQuery(HAZARDS.reduce((s, [re]) => s.replace(new RegExp(`\\b\\w*(${re.source})\\w*\\b`, "g"), " "), rest));
    return { type: "plan", hazard: hz, q: pq?.raw };
  }

  const lay = t.match(/^(wlacz|pokaz|dodaj|wylacz|ukryj|schowaj|usun|zgas)\s+(?:warstw\w*\s+)?(.+)$/);
  if (lay) {
    const on = /^(wlacz|pokaz|dodaj)$/.test(lay[1]);
    const b = BASEMAPS.find(([re]) => re.test(lay[2]));
    if (on && b && /podklad|orto|lotnicz|satelit|zdjeci|rzezb/.test(t)) return { type: "basemap", id: b[1], label: b[2] };
    let l = LAYERS.filter(([re]) => re.test(lay[2]));
    // „obiekty PSP / straży”, „budynki wysokie” — warstwa obiektów, nie jednostki ani obrysy z ewidencji
    if (l.some(([, ids]) => ids[0].startsWith("obj:"))) l = l.filter(([, ids]) => ids[0].startsWith("obj:") || (ids[0] === "psp" && /jednost/.test(lay[2])));
    if (l.length && !(on && /^(pulpit|sztab|sluzb|analityk|dziennik|powiat|gmin|wojewodzt|komend)/.test(lay[2])))
      return { type: "layers", on, ids: [...new Set(l.flatMap((x) => x[1]))], label: l.map((x) => x[2]).join(", ") };
  }
  const bm = t.match(/^(?:podklad|tlo|mapa bazowa)\s+(.+)$|^(ortofoto\w*|zdjecia lotnicze)$/);
  if (bm) { const b = BASEMAPS.find(([re]) => re.test(bm[1] || bm[2])); if (b) return { type: "basemap", id: b[1], label: b[2] }; }
  const pr = t.match(/^(?:widok|tryb|preset|uklad)\s+(.+)$/);
  if (pr) { const p = PRESETS.find(([re]) => re.test(pr[1])); if (p) return { type: "preset", id: p[1], label: p[2] }; }

  if (/^(przybliz|powieksz|blizej|zoom in)/.test(t)) return { type: "zoom", dir: 1 };
  if (/^(oddal|pomniejsz|dalej|zoom out)/.test(t)) return { type: "zoom", dir: -1 };

  const iv = t.match(/^(?:otworz|pokaz|przejdz do|idz do|wlacz)\s+(?:widok\s+)?(\w+)$/);
  if (iv) { const v = VIEWS.find(([re]) => re.test(iv[1])); if (v) return { type: "view", view: v[1] }; }
  if (/^(zdarzeni\w*|akcj\w*|karta zdarzenia|pokaz zdarzenie|otworz zdarzenie)\b/.test(t)) {
    const iid = incidentNo(t);
    if (iid) return { type: "incident", iid };
  }
  if (/^(jak|jaka|jaki|jakie|ile|co|gdzie|kiedy|czy|dlaczego|kto|ktora|ktore|ktory|podaj|powiedz|wyjasnij|streszcz|podsumuj)\b/.test(t)) {
    // „co się dzieje w Gdańsku” → widok obszaru + pytanie; pozostałe → asystent AI
    if (/^co sie dzieje (w|we|na)\b/.test(t)) return { type: "place", q: t.replace(/^co sie dzieje\s+/, ""), view: "pulpit" };
    return { type: "ask", text };
  }
  const pl = t.match(/^(?:pokaz|przejdz do|idz do|otworz|obszar|ustaw obszar|zmien obszar na|przelacz na|leć do|lec do)\s+(.+)$/);
  if (pl) return { type: "place", q: pl[1] };
  return { type: "unknown", text };
}

export const EXAMPLES = ["pokaż powiat kartuski", "włącz radar", "plan dla powodzi w Nowym Sączu", "otwórz sztab",
  "zadysponuj najbliższy zastęp do zdarzenia 12", "cofnij"];
