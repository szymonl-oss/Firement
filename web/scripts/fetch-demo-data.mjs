// Build Vercel (wersja demonstracyjna): pobiera paczkę dzienną z potoku demo-daily (wskaźnik web/demo-data.json),
// sprawdza sha256 i podmienia public/data. Przy jakimkolwiek błędzie zostają dane z repozytorium (zrzut) — build
// nie jest przerywany. Wynik zapisuje w public/data/demo-source.json (znacznik daty danych w interfejsie).
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const root = new URL("..", import.meta.url).pathname;
const DATA = join(root, "public", "data");
const POINTER = join(root, "demo-data.json");
const ALLOWED = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/releases\/download\/demo-data\/demo-data-\d{4}-\d{2}-\d{2}\.tar\.gz$/;

function snapshotInfo(reason) {
  let issued = null;
  try { issued = JSON.parse(readFileSync(join(DATA, "delta", "meta.json"), "utf8")).issued; } catch { /* brak */ }
  return { source: "snapshot", issued, reason, checked_at: new Date().toISOString() };
}

async function main() {
  if (!existsSync(POINTER)) return snapshotInfo("brak wskaźnika demo-data.json");
  const p = JSON.parse(readFileSync(POINTER, "utf8"));
  if (!p.url) return snapshotInfo("wskaźnik bez paczki (dane z repozytorium)");
  if (!ALLOWED.test(p.url) || !/^[0-9a-f]{64}$/.test(p.sha256 || "")) return snapshotInfo("niepoprawny wskaźnik");
  const r = await fetch(p.url, { redirect: "follow", signal: AbortSignal.timeout(180_000) });
  if (!r.ok) return snapshotInfo(`pobranie: HTTP ${r.status}`);
  const buf = Buffer.from(await r.arrayBuffer());
  const sha = createHash("sha256").update(buf).digest("hex");
  if (sha !== p.sha256) return snapshotInfo("suma sha256 paczki nie zgadza się ze wskaźnikiem");
  // rozpakowanie obok public/ (ten sam wolumen — rename działa atomowo; /tmp bywa innym systemem plików)
  const tmp = join(root, `.demo-data-${process.pid}`);
  rmSync(tmp, { recursive: true, force: true });
  mkdirSync(tmp, { recursive: true });
  try {
    writeFileSync(join(tmp, "data.tar.gz"), buf);
    const out = join(tmp, "data");
    mkdirSync(out);
    execFileSync("tar", ["-xzf", join(tmp, "data.tar.gz"), "-C", out, "--no-same-owner", "--no-same-permissions"], { stdio: "inherit" });
    if (!existsSync(join(out, "delta", "meta.json"))) return snapshotInfo("paczka bez delta/meta.json");
    // podmiana z kopią: przy błędzie zostaje zrzut z repozytorium
    const old = join(tmp, "snapshot");
    renameSync(DATA, old);
    try {
      renameSync(out, DATA);
    } catch (e) {
      renameSync(old, DATA);
      throw e;
    }
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
  return { source: "daily", date: p.date, issued: p.issued, generated_at: p.generated_at, sha256: p.sha256, bytes: buf.length };
}

// Paczki danych rzadko zmienianych (gałąź danych „obiekty-pl-data”, jeden plik albo części .00, .01, …), dokładane
// do public/data/<dest>. Błąd nie przerywa builda — zostaje to, co było (warstwa pokaże „brak danych”).
//  • obiekty PSP całej Polski: wskaźnik web/objects-pl.json → public/data/objects/pl
//  • wody z BDOT10k (kafle MVT): wskaźnik web/wody-pl.json → public/data/hydro
//  • graf dróg województw i historia KSRG gmin (karta wyjazdowa): wskaźnik web/ref-pl.json → public/data/ref
const RAW = String.raw`https:\/\/raw\.githubusercontent\.com\/[\w.-]+\/[\w.-]+\/obiekty-pl-data\/`;
const PACKS = {
  objects: { pointer: "objects-pl.json", dest: ["objects", "pl"],
    allowed: new RegExp(String.raw`^(https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/releases\/download\/obiekty-pl\/|${RAW})obiekty-pl-\d{4}-\d{2}-\d{2}(-\d{4})?\.tar\.gz$`),
    extra: (p) => ({ obiekty: p.obiekty }) },
  hydro: { pointer: "wody-pl.json", dest: ["hydro"],
    allowed: new RegExp(String.raw`^${RAW}wody-pl-\d{4}-\d{2}-\d{2}(-\d{4})?\.tar\.gz(\.\d{2})?$`),
    extra: (p) => ({ kafle: p.kafle }) },
  ref: { pointer: "ref-pl.json", dest: ["ref"],
    allowed: new RegExp(String.raw`^${RAW}ref-pl-\d{4}-\d{2}-\d{2}(-\d{4})?\.tar\.gz(\.\d{2})?$`),
    extra: (p) => ({ ksrg_gminy: p.ksrg_gminy, trasy_woj: p.trasy_woj }) },
};

async function dataPack(name) {
  const cfg = PACKS[name];
  const ptr = join(root, cfg.pointer);
  if (!existsSync(ptr)) return { source: "none", reason: `brak wskaźnika ${cfg.pointer}` };
  const p = JSON.parse(readFileSync(ptr, "utf8"));
  const urls = Array.isArray(p.parts) && p.parts.length ? p.parts : [p.url];
  if (!urls.every((u) => cfg.allowed.test(u || "")) || !/^[0-9a-f]{64}$/.test(p.sha256 || "")) return { source: "none", reason: "niepoprawny wskaźnik" };
  const chunks = [];
  for (const u of urls) {
    const r = await fetch(u, { redirect: "follow", signal: AbortSignal.timeout(300_000) });
    if (!r.ok) return { source: "none", reason: `pobranie: HTTP ${r.status}` };
    chunks.push(Buffer.from(await r.arrayBuffer()));
  }
  const buf = Buffer.concat(chunks);
  if (createHash("sha256").update(buf).digest("hex") !== p.sha256) return { source: "none", reason: "suma sha256 nie zgadza się" };
  const tmp = join(root, `.pack-${name}-${process.pid}`);
  rmSync(tmp, { recursive: true, force: true });
  mkdirSync(join(tmp, "x"), { recursive: true });
  try {
    writeFileSync(join(tmp, "p.tar.gz"), buf);
    execFileSync("tar", ["-xzf", join(tmp, "p.tar.gz"), "-C", join(tmp, "x"), "--no-same-owner", "--no-same-permissions"], { stdio: "inherit" });
    if (!existsSync(join(tmp, "x", "meta.json"))) return { source: "none", reason: "paczka bez meta.json" };
    const dest = join(DATA, ...cfg.dest);
    mkdirSync(join(dest, ".."), { recursive: true });
    rmSync(dest, { recursive: true, force: true });
    renameSync(join(tmp, "x"), dest);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
  return { source: "pack", date: p.date, ...cfg.extra(p), sha256: p.sha256, bytes: buf.length, parts: urls.length };
}

let info;
try {
  info = await main();
} catch (e) {
  info = snapshotInfo(`błąd: ${e?.message || e}`);
}
for (const name of Object.keys(PACKS)) {
  try {
    info[name] = await dataPack(name);
  } catch (e) {
    info[name] = { source: "none", reason: `błąd: ${e?.message || e}` };
  }
}
mkdirSync(DATA, { recursive: true });
writeFileSync(join(DATA, "demo-source.json"), JSON.stringify(info));
console.log("[demo-data]", JSON.stringify(info));
if (!existsSync(join(DATA, "delta", "meta.json"))) {
  // bez danych demo nie wdrażamy — Vercel zostawia poprzednie wdrożenie
  console.error("[demo-data] brak public/data/delta/meta.json — przerywam build");
  process.exit(1);
}
