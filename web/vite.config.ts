import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

/** precache.json dla service workera (public/sw.js): pliki builda bez modelu mowy (onnx wasm, worker Whisper) —
 *  te są opcjonalne i duże; wersja = czas builda (nowy build = nowa pamięć skorupy). */
const precache = (): Plugin => ({
  name: "pozoga-precache",
  apply: "build",
  generateBundle(_o, bundle) {
    const files = Object.keys(bundle).filter((f) => !/ort-wasm|whisper|\.map$/.test(f)).map((f) => "/" + f);
    const extra = ["/", "/manifest.webmanifest", "/icons/icon.svg", "/icons/icon-192.png"];
    this.emitFile({ type: "asset", fileName: "precache.json", source: JSON.stringify({ v: Date.now(), files: [...extra, ...files] }) });
  },
});

export default defineConfig({
  plugins: [react(), precache()],
  server: { port: 5173, proxy: { "/api": "http://localhost:8000" } },
});
