// Uruchamia wszystkie testy E2E po kolei: node e2e/run.cjs [URL] [filtr]
// Każdy test to osobny proces (własna przeglądarka); kod wyjścia ≠ 0, gdy którykolwiek padł.
const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");
const url = process.argv[2] || "http://localhost:8090";
const filt = process.argv[3] ? new RegExp(process.argv[3]) : null;
const tests = fs.readdirSync(__dirname).filter((f) => f.endsWith(".cjs") && !["helpers.cjs", "run.cjs"].includes(f) && (!filt || filt.test(f))).sort();
const sum = [];
for (const t of tests) {
  console.log(`\n### ${t}`);
  fs.mkdirSync(path.join(__dirname, "..", "..", ".e2e-out", t.replace(/\.cjs$/, "")), { recursive: true });
  const r = spawnSync(process.execPath, [path.join(__dirname, t), url, path.join(__dirname, "..", "..", ".e2e-out", t.replace(/\.cjs$/, ""))], { stdio: ["ignore", "pipe", "inherit"], encoding: "utf8", timeout: 15 * 60 * 1000 });
  process.stdout.write(r.stdout || "");
  const fails = ((r.stdout || "").match(/^FAIL/gm) || []).length, oks = ((r.stdout || "").match(/^OK/gm) || []).length;
  sum.push({ t, oks, fails, code: r.status });
}
console.log("\n### Podsumowanie");
for (const s of sum) console.log(`${s.code === 0 && !s.fails ? "OK  " : "FAIL"} ${s.t}: ${s.oks} OK, ${s.fails} FAIL`);
process.exitCode = sum.some((s) => s.code !== 0 || s.fails) ? 1 : 0;
