// (etap E4) Wyspa poleceń — głos: Chrome z fałszywym mikrofonem (--use-file-for-fake-audio-capture) odtwarza nagranie
// polecenia z polskiej syntezy mowy (espeak-ng); Whisper w przeglądarce → tekst → ta sama intencja co z klawiatury.
// Uczciwie: syntetyczny głos ≠ dyżurny w hałasie — dokładność na prawdziwych nagraniach w docs/testy_reczne.md.
// Synteza: Piper z głosem polskim, gdy ustawione PIPER (program) i PIPER_MODEL (np. pl_PL-gosia-medium.onnx) — brzmi
// naturalniej; inaczej espeak-ng (głos „robotyczny”, Whisper rozumie go gorzej). Wymaga ffmpeg.
// Uruchom: [PIPER=… PIPER_MODEL=…] node e2e/island-voice.cjs [URL] [katalog]
const { execFileSync } = require("child_process");
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");
const { args, ok, summary } = require("./helpers.cjs");
const { base, out } = args("island-voice");

const CASES = [
  ["pokaż powiat kartuski", "place"],
  ["włącz radar", "layers"],
  ["otwórz sztab", "view"],
  ["plan dla powodzi w Nowym Sączu", "plan"],
  ["przybliż", "zoom"],
  ["wyłącz ostrzeżenia", "layers"],
  ["pokaż Gdańsk", "place"],
  ["potwierdzam", "confirm"],
];
const PIPER = process.env.PIPER, PIPER_MODEL = process.env.PIPER_MODEL;

function have(bin) { try { execFileSync("which", [bin], { stdio: "ignore" }); return true; } catch { return false; } }

(async () => {
  const piper = PIPER && PIPER_MODEL && fs.existsSync(PIPER_MODEL);
  if ((!piper && !have("espeak-ng")) || !have("ffmpeg")) { console.log("OK   (pominięto: brak syntezy mowy / ffmpeg)"); return; }
  console.log(`synteza: ${piper ? "Piper " + path.basename(PIPER_MODEL) : "espeak-ng"}`);
  const rows = [];
  for (const [phrase, intent] of CASES) {
    const raw = path.join(out, `cmd_${rows.length}.raw.wav`), wav = path.join(out, `cmd_${rows.length}.wav`);
    if (piper) execFileSync(PIPER, ["-m", PIPER_MODEL, "-f", raw], { input: phrase, stdio: ["pipe", "ignore", "ignore"] });
    else execFileSync("espeak-ng", ["-v", "pl", "-s", "135", "-w", raw, phrase]);
    // 0,6 s ciszy przed i 1,5 s po (fałszywy mikrofon odtwarza plik w pętli — nagranie kończymy w ciszy)
    execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-i", raw, "-af", "adelay=600,apad=pad_dur=1.5", "-ar", "48000", "-ac", "1", wav]);
    const dur = +execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", wav]).toString().trim();
    const b = await chromium.launch({ args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
      `--use-file-for-fake-audio-capture=${wav}`, "--autoplay-policy=no-user-gesture-required"] });
    const ctx = await b.newContext({ viewport: { width: 1280, height: 860 }, permissions: ["microphone"] });
    const p = await ctx.newPage();
    const errs = [];
    p.on("pageerror", (e) => errs.push(e.message));
    await p.addInitScript(() => { localStorage.setItem("pozoga.area", "woj:22"); localStorage.setItem("pozoga.onboarded", "1"); });
    await p.goto(base + "/#/pulpit/woj:22");
    await p.waitForSelector("[data-testid=island-mic]", { timeout: 30000 });
    // model ładowany przed nagraniem (pierwsze użycie: pobranie ~77 MB z tej samej domeny)
    const t0 = Date.now();
    await p.click("[data-testid=island-mic]");
    await p.waitForTimeout(Math.round(dur * 1000) - 300);
    await p.click("[data-testid=island-mic]");
    const entry = p.locator("[data-testid=island-entry]").first();
    let got = null, said = "", res = "";
    try {
      await entry.waitFor({ timeout: 240000 });
      got = await entry.getAttribute("data-intent");
      said = (await entry.locator(".island-cmd").innerText()).replace(/^\S+\s+/, "").replace(/^🎤\s*/, "");
      res = await entry.locator(".island-res").innerText();
    } catch (e) { res = (await p.locator(".island-voice-msg").innerText().catch(() => "")) || String(e.message).split("\n")[0]; }
    const ms = await entry.locator(".island-cmd span[title]").getAttribute("title").catch(() => null);
    rows.push({ tts: piper ? "piper" : "espeak-ng", phrase, said, intent: got, want: intent, total_s: ((Date.now() - t0) / 1000).toFixed(1), stt: ms });
    // intencja musi się zgadzać (test); pełny efekt (właściwe miejsce / widok) — raportowany jako wskaźnik dokładności
    const effect = got === intent && !/^(Nie znaleziono|Nie rozumiem|Brak planu)/.test(res) && !(intent === "view" && !/sztab/i.test(res + said));
    rows[rows.length - 1].effect = effect;
    // pojedyncze polecenie: informacyjnie (rozpoznanie mowy jest niedeterministyczne); o wyniku decyduje próg niżej
    ((c, m) => console.log((c ? "INFO ✓ " : "INFO ✗ ") + m))(got === intent, `głos „${phrase}” → rozpoznano ${said} → ${got || "—"} (${res.split("\n")[0]}) · ${ms || ""} · razem ${((Date.now() - t0) / 1000).toFixed(1)} s`);
    if (errs.length) ok(false, "błędy strony: " + errs.slice(0, 2).join(" | "));
    if (!rows.length || rows.length === 1) await p.screenshot({ path: path.join(out, "1_glos.png") });
    await b.close();
  }
  fs.writeFileSync(path.join(out, "wyniki.json"), JSON.stringify(rows, null, 1));
  const size = (() => { try { const d = path.join(__dirname, "..", "public", "models", "onnx-community", "whisper-base", "onnx");
    return fs.readdirSync(d).reduce((s, f) => s + fs.statSync(path.join(d, f)).size, 0); } catch { return 0; } })();
  const hits = rows.filter((r) => r.intent === r.want).length;
  if (piper) ok(hits >= Math.ceil(rows.length * 0.6), `głos (Piper): intencja trafna w ${hits}/${rows.length} poleceń (próg 60%)`);
  else console.log(`INFO espeak-ng: intencja ${hits}/${rows.length} — głos syntetyczny „robotyczny”, bez progu`);
  ok(rows.every((r) => r.said || r.intent), "każde nagranie dało tekst albo komunikat (cały tor: mikrofon → Whisper → intencja)");
  console.log(`dokładność: intencja ${rows.filter((r) => r.intent === r.want).length}/${rows.length}, pełny efekt ${rows.filter((r) => r.effect).length}/${rows.length}`);
  console.log(`model: ${(size / 1e6).toFixed(0)} MB (Whisper base, q8); wyniki: ${path.join(out, "wyniki.json")}`);
  summary("island-voice");
})().catch((e) => { console.error(e); process.exit(1); });
