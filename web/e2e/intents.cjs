// Test jednostkowy silnika intencji wyspy poleceń (src/agent/intents.ts): ≥ 40 poleceń z odmianą i literówkami,
// wynik oczekiwany vs otrzymany. Nazwy miejsc rozwiązywane na indeksie wyszukiwarki demo (public/data/search_index.json).
// Uruchom: node e2e/intents.cjs
const path = require("path");
const fs = require("fs");
const esbuild = require("esbuild");

const root = path.join(__dirname, "..");
const out = esbuild.buildSync({ entryPoints: [path.join(root, "src/agent/intents.ts")], bundle: true, format: "cjs",
  platform: "node", write: false });
const m = { exports: {} };
new Function("module", "exports", out.outputFiles[0].text)(m, m.exports);
const I = m.exports;

const idxPath = path.join(root, "public/data/search_index.json");
const IDX = fs.existsSync(idxPath) ? JSON.parse(fs.readFileSync(idxPath, "utf8")) : null;
// ta sama logika co staticGet("/api/search?q=") w src/api.ts
const search = async (q) => {
  const hits = IDX.filter((r) => (r.label || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/ł/g, "l").includes(q));
  const units = hits.filter((r) => r.type === "admin_unit").sort((a, b) => a.label.length - b.label.length).slice(0, 15);
  return [...units, ...hits.filter((r) => r.type === "fire_station").slice(0, 10),
    ...hits.filter((r) => r.type === "infra").sort((a, b) => a.label.length - b.label.length).slice(0, 10)];
};

// [polecenie, oczekiwany typ, sprawdzenie pól (opcjonalne), oczekiwane miejsce (id lub prefiks etykiety)]
const CASES = [
  ["potwierdzam", "confirm"], ["Potwierdzam.", "confirm"], ["anuluj", "cancel"], ["odrzuć", "cancel"], ["cofnij", "undo"],
  ["wróć", "undo"], ["pomoc", "help"], ["co umiesz?", "help"],
  ["otwórz pulpit", "view", { view: "pulpit" }], ["przejdź do sztabu", "view", { view: "sztab" }],
  ["pokaż analitykę", "view", { view: "analityka" }], ["otworz sluzbe", "view", { view: "sluzba" }], ["pokaż mapę", "view", { view: "mapa" }],
  ["przybliż", "zoom", { dir: 1 }], ["oddal", "zoom", { dir: -1 }], ["Powiększ.", "zoom", { dir: 1 }],
  ["włącz radar", "layers", { on: true, ids: ["radar"] }], ["wyłącz jednostki", "layers", { on: false, ids: ["psp"] }],
  ["pokaż wodowskazy", "layers", { on: true, ids: ["hydro"] }], ["ukryj ostrzeżenia", "layers", { on: false, ids: ["warn"] }],
  ["włącz strefy zalewowe", "layers", { on: true, ids: ["isok"] }], ["wlacz punkty wody", "layers", { on: true, ids: ["water_pts"] }],
  ["pokaż OSP", "layers", { on: true, ids: ["osp"] }], ["włącz warstwę działki", "layers", { on: true, ids: ["parcels"] }],
  ["schowaj wykrycia satelitarne", "layers", { on: false, ids: ["hotspots"] }],
  ["włącz obiekty PSP", "layers", { on: true, ids: ["obj:ludzie", "obj:materialy", "obj:pozar", "obj:dziedzictwo", "obj:krytyczna", "obj:dostep"] }],
  ["pokaż szkoły", "layers", { on: true, ids: ["obj:ludzie"] }], ["włącz zakłady Seveso", "layers", { on: true, ids: ["obj:materialy"] }],
  ["pokaż zabytki", "layers", { on: true, ids: ["obj:dziedzictwo"] }], ["wyłącz budynki wysokie", "layers", { on: false, ids: ["obj:ludzie"] }],
  ["widok obiekty", "preset", { id: "obiekty" }],
  ["ortofoto", "basemap", { id: "orto" }], ["podkład teren", "basemap", { id: "teren" }], ["włącz zdjęcia lotnicze", "basemap", { id: "orto" }],
  ["widok powódź", "preset", { id: "powodz" }], ["tryb wichura", "preset", { id: "wichura" }], ["widok pożary", "preset", { id: "pozary" }],
  ["plan dla wichury w powiecie kartuskim", "plan", { hazard: "wind" }], ["plan powodzi w Nowym Sączu", "plan", { hazard: "flood" }],
  ["plan reagowania na mróz w Bytowie", "plan", { hazard: "cold" }], ["plan zdarzenia 12", "plan", { iid: 12 }],
  ["plan działań dla akcji numer 7", "plan", { iid: 7 }], ["drukuj plan", "print_plan"], ["zamknij plan", "close_plan"],
  ["pokaż zdarzenie 12", "incident", { iid: 12 }], ["zdarzenie numer 3", "incident", { iid: 3 }],
  ["zadysponuj najbliższy zastęp do zdarzenia 12", "dispatch", { iid: 12 }], ["wyślij GBA do zdarzenia 4", "dispatch", { iid: 4, equipment: "GBA" }],
  ["zadysponuj do dwunastki", "dispatch", { iid: 12 }], ["Skieruj SLRR do akcji 9.", "dispatch", { iid: 9, equipment: "SLRR" }],
  ["zakończ zdarzenie 12", "status", { iid: 12, status: "zakończone" }], ["zmień status zdarzenia 5 na w toku", "status", { iid: 5, status: "w toku" }],
  ["jaka pogoda przy dwunastce", "ask"], ["ile szkół jest w strefie?", "ask"], ["Dlaczego poziom jest wysoki?", "ask"],
  ["pokaż powiat kartuski", "place", null, "pow:2205"], ["pokaż Kartuzy", "place", null, "Kartuzy"],
  ["przejdź do pomorskiego", "place", null, "woj:22"], ["pokaż województwo pomorskie", "place", null, "woj:22"],
  ["co się dzieje w Gdańsku", "place", { view: "pulpit" }, "Gdańsk"], ["pokaż Nowy Sącz", "place", null, "Nowy Sącz"],
  ["pokaż komendę w Kartuzach", "place", null, "kppsp:830972"], ["pokaz gdansk", "place", null, "Gdańsk"],
  ["pokaż Kartuzy", "place", null, "Kartuzy"], ["pokaż Kartózy", "place", null, "Kartuzy"],   // literówka z rozpoznania mowy
  ["pokaż Słupsk", "place", null, "Słupsk"], ["pokaż powiat bytowski", "place", null, "powiat bytowski"],
  // błędy rozpoznania mowy (Whisper base na syntezie Piper) — poprawiane do najbliższego polecenia
  ["Płącz Radar.", "layers", { on: true, ids: ["radar"] }], ["Odwórz sztap!", "view", { view: "sztab" }],
  ["Podwierdziam.", "confirm"], ["Pokaż powiet kartuski.", "place", null, "pow:2205"],
  ["Pokaż w dansk.", "place", null, "Gdańsk"], ["Pokaż pobiet kartuski.", "place", null, "pow:2205"],
  // karta wyjazdowa: dla zdarzenia albo dla miejsca
  ["karta wyjazdowa dla zdarzenia 12", "departure", { iid: 12 }], ["karta na wyjazd do dwunastki", "departure", { iid: 12 }],
  ["Karta wyjazdowa.", "departure", { iid: undefined, q: undefined }], ["karta wyjazdowa do Kartuz", "departure", null, "Kartuzy"],
  ["przygotuj kartę wyjazdową dla Słupska", "departure", null, "Słupsk"],
  ["zrób kawę", "unknown"], ["", "unknown"], ["czy pada", "ask"],
];

(async () => {
  let ok = 0; const bad = [];
  for (const [cmd, type, fields, place] of CASES) {
    const r = I.parse(cmd);
    let good = r.type === type;
    if (good && fields) for (const [k, v] of Object.entries(fields)) {
      if (JSON.stringify(r[k]) !== JSON.stringify(v)) good = false;
    }
    let got = "";
    if (good && place) {
      if (!IDX) { console.log(`  (pominięto rozwiązanie miejsca — brak ${idxPath})`); }
      else {
        const q = I.placeQuery(r.q);
        const res = q ? await I.resolvePlace(q, search) : null;
        got = res ? `${res.id} ${res.label}` : "brak";
        if (!res || !(res.id === place || res.label.startsWith(place))) good = false;
      }
    }
    if (good) ok++; else bad.push(`  ✗ „${cmd}” → oczekiwano ${type}${fields ? " " + JSON.stringify(fields) : ""}${place ? " @" + place : ""}; otrzymano ${JSON.stringify(r)}${got ? " @" + got : ""}`);
  }
  // plan: dopasowanie nazwy obszaru planu (jak w actions.ts)
  const planQ = I.placeQuery(I.parse("plan powodzi w Nowym Sączu").q);
  const planQ2 = I.placeQuery(I.parse("Plan dla powodzi w nowym sądzu.").q);
  const planOk = I.score("KM PSP w Nowym Sączu", planQ) > 0.5 && I.score("KP PSP w Jaśle", planQ) <= 0.5
    && I.score("KM PSP w Nowym Sączu", planQ2) > 0.5;
  if (planOk) ok++; else bad.push("  ✗ dopasowanie planu: „Nowym Sączu” ↔ „KM PSP w Nowym Sączu”");
  console.log(bad.join("\n"));
  console.log(`intencje: ${ok}/${CASES.length + 1} poprawnie`);
  process.exit(bad.length ? 1 : 0);
})();
