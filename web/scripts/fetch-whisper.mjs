// Build: model rozpoznawania mowy wyspy poleceń (Whisper base, skwantowany ~77 MB) i środowisko ONNX (WASM) do
// public/models/ — przeglądarka pobiera je z tej samej domeny zamiast z Hugging Face / CDN. Rewizja modelu przypięta,
// pliki ONNX sprawdzane sumą sha256 z listy plików tej rewizji. Przy błędzie build trwa dalej: aplikacja pobierze
// model z Hugging Face (zapas w whisper.worker.ts). Nagrania głosu nigdy nie są nigdzie wysyłane — dotyczy to tylko modelu.
import { createHash } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

const root = new URL("..", import.meta.url).pathname;
const REPO = "onnx-community/whisper-base";
const REV = "27a07b4b52b3a4c5886134bb4320e93e1a4bbc7c";
const OUT = join(root, "public", "models", REPO);
const FILES = ["config.json", "generation_config.json", "preprocessor_config.json", "tokenizer.json", "tokenizer_config.json",
  "special_tokens_map.json", "added_tokens.json", "normalizer.json", "vocab.json", "merges.txt",
  "onnx/encoder_model_quantized.onnx", "onnx/decoder_model_merged_quantized.onnx"];

async function lfsSums() {
  const r = await fetch(`https://huggingface.co/api/models/${REPO}/tree/${REV}/onnx`, { signal: AbortSignal.timeout(30_000) });
  if (!r.ok) throw new Error(`lista plików: HTTP ${r.status}`);
  return Object.fromEntries((await r.json()).filter((f) => f.lfs).map((f) => [f.path, f.lfs.oid]));
}

async function main() {
  // środowisko ONNX z pakietu (bez sieci)
  const ortSrc = join(root, "node_modules", "@huggingface", "transformers", "dist");
  const ortOut = join(root, "public", "models", "ort");
  mkdirSync(ortOut, { recursive: true });
  for (const f of ["ort-wasm-simd-threaded.jsep.wasm", "ort-wasm-simd-threaded.jsep.mjs"])
    if (existsSync(join(ortSrc, f))) copyFileSync(join(ortSrc, f), join(ortOut, f));

  const sums = await lfsSums();
  for (const f of FILES) {
    const dst = join(OUT, f);
    if (existsSync(dst) && (!sums[f] || createHash("sha256").update(readFileSync(dst)).digest("hex") === sums[f])) continue;
    const r = await fetch(`https://huggingface.co/${REPO}/resolve/${REV}/${f}`, { redirect: "follow", signal: AbortSignal.timeout(300_000) });
    if (!r.ok) throw new Error(`${f}: HTTP ${r.status}`);
    const buf = Buffer.from(await r.arrayBuffer());
    if (sums[f] && createHash("sha256").update(buf).digest("hex") !== sums[f]) throw new Error(`${f}: suma sha256 się nie zgadza`);
    mkdirSync(dirname(dst), { recursive: true });
    writeFileSync(dst + ".part", buf); renameSync(dst + ".part", dst);
    console.log(`model mowy: ${f} (${(buf.length / 1e6).toFixed(1)} MB)`);
  }
  console.log(`model mowy: gotowy w public/models/${REPO} (rewizja ${REV.slice(0, 8)})`);
}

main().catch((e) => console.warn(`model mowy: pominięto (${e.message}) — przeglądarka pobierze go z Hugging Face`));
