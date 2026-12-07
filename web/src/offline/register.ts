/** Rejestracja service workera (tylko build produkcyjny; w dev Vite go nie ma) i przełączenie podkładu bez sieci:
 *  CARTO („Mapa”, „Teren”) nie jest zapisywany offline, OpenFreeMap („Szczegółowa”) — tak, dla pobranych okolic. */
import { setBase, useBasemap } from "../map/basemap";
import { listAreas } from "./pack";

export function registerSW() {
  if (!(import.meta as any).env?.PROD || !("serviceWorker" in navigator)) return;
  if (new URLSearchParams(location.search).has("nosw")) return;      // diagnostyka: ?nosw
  window.addEventListener("load", () => { navigator.serviceWorker.register("/sw.js").catch(() => { /* bez trybu offline */ }); });
  const toOffline = () => { if (!navigator.onLine && listAreas().length) setBase({ base: "szczeg" }); };
  window.addEventListener("offline", toOffline);
  toOffline();
}
export { useBasemap };
