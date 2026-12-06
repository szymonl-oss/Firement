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

// Obiekty PSP całej Polski: paczka z gałęzi danych „obiekty-pl-data” albo z wydania „obiekty-pl”
// (wskaźnik web/objects-pl.json), dokładana do
// public/data/objects/pl. Błąd nie przerywa builda — zostaje to, co było (warstwa pokaże „brak danych”).
const OBJ_POINTER = join(root, "objects-pl.json");
const OBJ_ALLOWED = /^https:\/\/(github\.com\/[\w.-]+\/[\w.-]+\/releases\/download\/obiekty-pl|raw\.githubusercontent\.com\/[\w.-]+\/[\w.-]+\/obiekty-pl-data)\/obiekty-pl-\d{4}-\d{2}-\d{2}\.tar\.gz$/;

async function objects() {
  if (!existsSync(OBJ_POINTER)) return { source: "none", reason: "brak wskaźnika objects-pl.json" };
  const p = JSON.parse(readFileSync(OBJ_POINTER, "utf8"));
  if (!OBJ_ALLOWED.test(p.url || "") || !/^[0-9a-f]{64}$/.test(p.sha256 || "")) return { source: "none", reason: "niepoprawny wskaźnik" };
  const r = await fetch(p.url, { redirect: "follow", signal: AbortSignal.timeout(180_000) });
  if (!r.ok) return { source: "none", reason: `pobranie: HTTP ${r.status}` };
  const buf = Buffer.from(await r.arrayBuffer());
  if (createHash("sha256").update(buf).digest("hex") !== p.sha256) return { source: "none", reason: "suma sha256 nie zgadza się" };
  const tmp = join(root, `.objects-pl-${process.pid}`);
  rmSync(tmp, { recursive: true, force: true });
  mkdirSync(join(tmp, "pl"), { recursive: true });
  try {
    writeFileSync(join(tmp, "o.tar.gz"), buf);
    execFileSync("tar", ["-xzf", join(tmp, "o.tar.gz"), "-C", join(tmp, "pl"), "--no-same-owner", "--no-same-permissions"], { stdio: "inherit" });
    if (!existsSync(join(tmp, "pl", "meta.json"))) return { source: "none", reason: "paczka bez meta.json" };
    const dest = join(DATA, "objects", "pl");
    mkdirSync(join(DATA, "objects"), { recursive: true });
    rmSync(dest, { recursive: true, force: true });
    renameSync(join(tmp, "pl"), dest);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
  return { source: "pack", date: p.date, obiekty: p.obiekty, sha256: p.sha256, bytes: buf.length };
}

let info;
try {
  info = await main();
} catch (e) {
  info = snapshotInfo(`błąd: ${e?.message || e}`);
}
try {
  info.objects = await objects();
} catch (e) {
  info.objects = { source: "none", reason: `błąd: ${e?.message || e}` };
}
mkdirSync(DATA, { recursive: true });
writeFileSync(join(DATA, "demo-source.json"), JSON.stringify(info));
console.log("[demo-data]", JSON.stringify(info));
if (!existsSync(join(DATA, "delta", "meta.json"))) {
  // bez danych demo nie wdrażamy — Vercel zostawia poprzednie wdrożenie
  console.error("[demo-data] brak public/data/delta/meta.json — przerywam build");
  process.exit(1);
}
