/** „Pobierz okolicę do pracy offline” — powiat (KP PSP) wokół punktu karty wyjazdowej: plan z rozmiarem, pobranie
 *  z postępem, data zapisu i usunięcie. Bez obsługi Cache Storage / service workera — jawna informacja. */
import { useEffect, useRef, useState } from "react";
import { areaFor, downloadArea, offlineSupported, planArea, removeArea, LIMIT_MB, type OfflineArea, type OfflinePlan } from "./pack";

const mb = (b: number) => `${(b / 1e6).toFixed(b < 10e6 ? 1 : 0).replace(".", ",")} MB`;
const when = (s: string) => new Date(s).toLocaleString("pl-PL", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });

export default function OfflineBox({ lat, lon, online }: { lat: number; lon: number; online: boolean }) {
  const [saved, setSaved] = useState<OfflineArea | null>(() => areaFor(lat, lon));
  const [plan, setPlan] = useState<OfflinePlan | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [prog, setProg] = useState<[number, number, number] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const ab = useRef<AbortController | null>(null);
  useEffect(() => { setSaved(areaFor(lat, lon)); setPlan(null); setErr(null); }, [lat, lon]);
  if (!offlineSupported()) return <p className="small muted" data-testid="offline-box">Praca offline: przeglądarka nie obsługuje pamięci podręcznej aplikacji.</p>;

  const prepare = async () => {
    setErr(null); setBusy("Liczę zakres…");
    try { setPlan(await planArea(lat, lon)); } catch (e: any) { setErr(String(e?.message || e)); } finally { setBusy(null); }
  };
  const run = async () => {
    if (!plan) return;
    ab.current = new AbortController();
    setBusy("Pobieram…"); setErr(null); setProg([0, plan.urls.length + plan.tiles.length, 0]);
    try {
      const a = await downloadArea(plan, (d, n, b) => setProg([d, n, b]), ab.current.signal);
      setSaved(a); setPlan(null);
    } catch (e: any) { setErr(`Przerwano: ${String(e?.message || e)}`); } finally { setBusy(null); setProg(null); }
  };
  return (
    <div className="offline-box" data-testid="offline-box">
      {saved && !plan && <p className="small" data-testid="offline-saved">Zapisano do pracy offline: <b>{saved.name}</b> · {when(saved.date)} · {mb(saved.bytes)}
        {saved.failed > 0 && <span className="muted"> · {saved.failed} plików niedostępnych</span>}
        {online && <> · <button className="linkish" onClick={prepare} disabled={!!busy}>odśwież</button></>}
        {" · "}<button className="linkish" onClick={() => removeArea(saved.id).then(() => setSaved(null))}>usuń</button></p>}
      {!saved && !plan && (online
        ? <button className="btn small" data-testid="offline-prepare" onClick={prepare} disabled={!!busy}>Zapisz okolicę do pracy offline</button>
        : <p className="small muted">Ta okolica nie jest zapisana w urządzeniu.</p>)}
      {plan && !prog && <div className="small" data-testid="offline-plan">
        <p><b>{plan.name}</b>: {plan.urls.length + plan.tiles.length} plików, ok. <b>{mb(plan.estBytes)}</b> (szacunek){plan.estBytes > LIMIT_MB * 1e6 && <b> — ponad {LIMIT_MB} MB</b>}.</p>
        <p className="muted">Obiekty PSP województwa, zagrożenia i dojazd z modelu w powiecie, SOR, graf dróg województwa, historia KSRG, wody,
          podkład „Szczegółowa” do przybliżenia {plan.maxz} (16 w 3 km od punktu). Bez sieci nie będzie: wiatru (Open-Meteo), działki (ULDK),
          ortofoto i podkładu „Mapa”.</p>
        <button className="btn small primary" data-testid="offline-go" onClick={run}>Pobierz</button>{" "}
        <button className="btn small" onClick={() => setPlan(null)}>Anuluj</button></div>}
      {prog && <div className="small" role="status" data-testid="offline-progress">
        <progress max={prog[1]} value={prog[0]} /> {prog[0]} / {prog[1]} · {mb(prog[2])}{" "}
        <button className="linkish" onClick={() => ab.current?.abort()}>przerwij</button></div>}
      {busy && !prog && <p className="small muted" role="status">{busy}</p>}
      {err && <p className="small err" role="alert">{err}</p>}
    </div>
  );
}
