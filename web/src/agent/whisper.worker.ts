/// <reference lib="webworker" />
/** Rozpoznawanie mowy w przeglądarce: Whisper (base, wielojęzyczny, skwantowany ~77 MB) przez transformers.js / ONNX
 *  w osobnym wątku. Nagranie NIE opuszcza urządzenia — z sieci pobierany jest tylko model (raz; potem pamięć
 *  podręczna przeglądarki). Najpierw z tej samej domeny (/models/, kopiowane przy budowie), zapasowo z Hugging Face. */
import { env, pipeline } from "@huggingface/transformers";

const MODEL = "onnx-community/whisper-base";
let asr: Promise<any> | null = null;

async function localAvailable(): Promise<boolean> {
  try {
    const r = await fetch(`/models/${MODEL}/config.json`, { method: "GET" });
    return r.ok && (r.headers.get("content-type") || "").includes("json");
  } catch { return false; }
}

async function load(): Promise<any> {
  const local = await localAvailable();
  env.allowLocalModels = local;
  env.allowRemoteModels = !local;
  env.localModelPath = "/models/";
  env.useBrowserCache = true;
  // środowisko wykonawcze ONNX (WASM) z tej samej domeny, jeśli skopiowane przy budowie; inaczej domyślne z CDN biblioteki
  if (local && env.backends?.onnx?.wasm) (env.backends.onnx.wasm as any).wasmPaths = "/models/ort/";
  const progress = (p: any) => {
    if (p.status === "progress" && p.total) postMessage({ type: "progress", file: p.file, loaded: p.loaded, total: p.total });
  };
  const t0 = performance.now();
  const pipe = await pipeline("automatic-speech-recognition", MODEL, { dtype: "q8", device: "wasm", progress_callback: progress } as any);
  postMessage({ type: "ready", ms: Math.round(performance.now() - t0), local });
  return pipe;
}

self.onmessage = async (e: MessageEvent) => {
  const m = e.data;
  try {
    if (m.type === "load") { asr = asr || load(); await asr; return; }
    if (m.type === "transcribe") {
      asr = asr || load();
      const pipe = await asr;
      const t0 = performance.now();
      const out = await pipe(m.audio as Float32Array, { language: "polish", task: "transcribe", chunk_length_s: 20 });
      postMessage({ type: "text", id: m.id, text: String(out?.text || "").trim(), ms: Math.round(performance.now() - t0) });
    }
  } catch (err: any) {
    asr = null;
    postMessage({ type: "error", id: m.id, error: String(err?.message || err) });
  }
};
