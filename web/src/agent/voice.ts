/** Głos lokalnie: nagranie z mikrofonu (najwyżej 15 s) → 16 kHz mono → Whisper w wątku roboczym → tekst.
 *  Nagranie zostaje w pamięci karty tylko do rozpoznania; nie jest wysyłane ani zapisywane.
 *  Odpowiedź głosem (opcja): speechSynthesis wyłącznie z głosami lokalnymi (localService), żeby tekst nie szedł do sieci. */

export const MAX_SEC = 15;
type Listener = (e: { type: string; [k: string]: any }) => void;

let worker: Worker | null = null;
const listeners = new Set<Listener>();
let seq = 0;
const pending = new Map<number, { ok: (t: { text: string; ms: number }) => void; err: (e: Error) => void }>();

function w(): Worker {
  if (worker) return worker;
  worker = new Worker(new URL("./whisper.worker.ts", import.meta.url), { type: "module" });
  worker.onmessage = (e) => {
    const m = e.data;
    listeners.forEach((f) => f(m));
    if (m.type === "text") { pending.get(m.id)?.ok({ text: m.text, ms: m.ms }); pending.delete(m.id); }
    if (m.type === "error") {
      if (m.id != null) { pending.get(m.id)?.err(new Error(m.error)); pending.delete(m.id); }
      else pending.forEach((p) => p.err(new Error(m.error)));
    }
  };
  return worker;
}
export function onVoice(f: Listener) { listeners.add(f); return () => { listeners.delete(f); }; }
export function preload() { w().postMessage({ type: "load" }); }

export function supported(): string | null {
  if (!navigator.mediaDevices?.getUserMedia) return "Przeglądarka nie udostępnia mikrofonu (wymagane HTTPS).";
  if (typeof Worker === "undefined" || typeof WebAssembly === "undefined") return "Przeglądarka nie obsługuje WebAssembly w wątkach roboczych.";
  if ((navigator as any).deviceMemory && (navigator as any).deviceMemory < 2) return "Urządzenie ma za mało pamięci na lokalny model mowy (potrzeba ≥ 2 GB).";
  return null;
}

/** Nagrywanie: start() → stop() zwraca próbki 16 kHz. Automatyczny koniec po MAX_SEC. */
export class Recorder {
  private rec: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private stream: MediaStream | null = null;
  private timer: any = null;
  private done: Promise<Float32Array> | null = null;
  onauto?: () => void;

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    this.chunks = [];
    this.rec = new MediaRecorder(this.stream);
    this.rec.ondataavailable = (e) => { if (e.data.size) this.chunks.push(e.data); };
    this.done = new Promise((res, rej) => {
      this.rec!.onstop = async () => {
        this.stream?.getTracks().forEach((t) => t.stop());
        try { res(await decode(new Blob(this.chunks, { type: this.rec?.mimeType || "audio/webm" }))); } catch (e) { rej(e); }
        this.chunks = [];   // nagranie nie zostaje w pamięci
      };
    });
    this.rec.start(250);
    this.timer = setTimeout(() => { this.onauto?.(); }, MAX_SEC * 1000);
  }
  get active() { return this.rec?.state === "recording"; }
  async stop(): Promise<Float32Array> {
    clearTimeout(this.timer);
    if (this.rec?.state === "recording") this.rec.stop();
    return this.done ?? new Float32Array();
  }
  cancel() { clearTimeout(this.timer); if (this.rec?.state === "recording") this.rec.stop(); this.stream?.getTracks().forEach((t) => t.stop()); }
}

async function decode(b: Blob): Promise<Float32Array> {
  const ctx = new AudioContext({ sampleRate: 16000 });
  try {
    const buf = await ctx.decodeAudioData(await b.arrayBuffer());
    const x = buf.getChannelData(0);
    return x.length > MAX_SEC * 16000 ? x.slice(0, MAX_SEC * 16000) : x;
  } finally { ctx.close(); }
}

export function transcribe(audio: Float32Array): Promise<{ text: string; ms: number }> {
  const id = ++seq;
  return new Promise((ok, err) => {
    pending.set(id, { ok, err });
    w().postMessage({ type: "transcribe", id, audio }, [audio.buffer]);
  });
}

/** Lokalne głosy polskie (bez usług sieciowych). */
export function localVoice(): SpeechSynthesisVoice | null {
  if (typeof speechSynthesis === "undefined") return null;
  return speechSynthesis.getVoices().find((v) => v.localService && v.lang.toLowerCase().startsWith("pl")) || null;
}
export function speak(text: string) {
  const v = localVoice();
  if (!v) return;
  const u = new SpeechSynthesisUtterance(text);
  u.voice = v; u.lang = v.lang;
  speechSynthesis.cancel(); speechSynthesis.speak(u);
}
