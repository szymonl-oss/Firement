import { useEffect, useState } from "react";
import { get, fmt } from "../api";
import { OBJ_CATS, SHAPE_SRC, type ObjRow } from "./layers/objectsPsp";

const MISSING = <span className="muted">brak w źródłach</span>;
const DOK: Record<string, string> = {
  "BDOT10k": "obrys budynku z EGiB (środek obrysu) albo budowla BDOT10k",
  "OSM": "punkt lub środek obrysu z OSM",
  "NID": "adres z rejestru zabytków → punkt adresowy PRG (do numeru)",
  "RSPO/SIO": "adres placówki → punkt adresowy PRG (do numeru)",
  "GIOŚ": "wykaz zakładów Seveso + teren z OSM",
};

/** Karta obiektu PSP: dane taktyczne tylko ze źródeł (brak = „brak w źródłach”), „Na podstawie”, kompletność powiatu. */
export default function ObjectPspCard({ o, onClose, onFocus }: { o: ObjRow; onClose: () => void; onFocus: (lat: number, lon: number) => void }) {
  const [cov, setCov] = useState<any>(null);
  const [covOpen, setCovOpen] = useState(false);
  useEffect(() => { setCov(null); setCovOpen(false); }, [o.key]);
  useEffect(() => {
    if (!covOpen || cov || !o.pow) return;
    get(`/api/objects/pl/coverage/${o.pow}`).then(setCov).catch(() => setCov({ error: true }));
  }, [covOpen, o.pow]);
  const cat = OBJ_CATS.find((c) => c.id === o.cat);
  const isSchool = o.kind === "szkola" || o.kind === "przedszkole";
  return (
    <section className="infra-obj" data-testid="psp-card">
      <button className="link" onClick={onClose}>← zamknij</button>
      <div className="eyebrow"><span className="dot" style={{ background: cat?.color }} /> {cat?.label} · {o.kindLabel}</div>
      <h2>{o.name || o.kindLabel}</h2>
      <p className="small">
        {o.confirmed ? <b data-testid="psp-confirmed">Potwierdzony w {o.sources.length} źródłach</b> : <span>Jedno źródło</span>}: {o.sources.join(" + ")}
        {" · "}<button className="link" onClick={() => onFocus(o.lat, o.lon)}>pokaż</button>
      </p>
      <table className="table small kv" data-testid="psp-tactical"><tbody>
        <tr><td>krytyczność</td><td>{o.crit != null ? <><b>{o.crit}</b> / 3</> : MISSING}</td></tr>
        <tr><td>kondygnacje</td><td>{o.floors ?? MISSING}</td></tr>
        <tr><td>kategoria wysokości</td><td>{o.katWys ? <span title="§ 8 warunków technicznych; z liczby kondygnacji, bez pomiaru wysokości — dla budynków niemieszkalnych przybliżenie">{o.katWys} <span className="muted">(z liczby kondygnacji)</span></span> : MISSING}</td></tr>
        {o.shape && <tr><td>obrys na mapie</td><td>{SHAPE_SRC[o.shape.src]} · {o.shape.areaM2 >= 1e4 ? `${fmt(Math.round(o.shape.areaM2 / 1e3) / 10)} ha` : `${fmt(o.shape.areaM2)} m²`} <span className="muted">(od przybliżenia {String(o.shape.z).replace(".", ",")})</span></td></tr>}
        <tr><td>powierzchnia zabudowy</td><td>{o.areaM2 ? `${fmt(o.areaM2)} m²` : MISSING}</td></tr>
        {o.func && <tr><td>funkcja (EGiB / BDOT10k)</td><td>{o.func}</td></tr>}
        {(isSchool || o.pupils != null) && <tr><td>uczniowie (SIO)</td><td>{o.pupils != null ? <>{fmt(o.pupils)} <span className="muted">zapisanych, nie obecnych w danej chwili</span></> : MISSING}</td></tr>}
        {(o.wood || o.dating) && <tr><td>zabytek (NID)</td><td>{o.wood ? <b>drewniany</b> : null}{o.wood && o.dating ? " · " : ""}{o.dating}</td></tr>}
        <tr><td>strefa zalewowa ISOK</td><td>{({ 3: "Q 10%", 2: "Q 1%", 1: "Q 0,2%" } as Record<number, string>)[o.isok] || "poza strefami"}</td></tr>
        <tr><td>dojazd najbliższej JRG PSP</td><td>{o.tPsp != null ? `~${o.tPsp} min (model dojazdu)` : MISSING}</td></tr>
        <tr><td>najbliższy hydrant (OSM)</td><td>{o.hydrantM != null ? `${fmt(o.hydrantM)} m` : MISSING}{o.hydrants200 ? ` · ${o.hydrants200} w promieniu 200 m` : ""}</td></tr>
        <tr><td>punkt czerpania wody (OSM)</td><td>{o.waterM != null ? `${fmt(o.waterM)} m` : MISSING}</td></tr>
      </tbody></table>
      <details className="prop-basis small" open data-testid="psp-basis">
        <summary>Na podstawie ({o.sources.length} {o.sources.length === 1 ? "źródło" : "źródeł"}){o.date ? ` · dane z ${o.date}` : ""}</summary>
        <ul>
          {o.sources.map((s) => <li key={s}><b>{s}</b> — {DOK[s] || "położenie wg źródła"}</li>)}
          {o.ids && <li>identyfikatory: <code>{o.ids.split("|").join(", ")}</code></li>}
        </ul>
        <p className="muted">Hydranty i punkty wody z OSM — sieć niepełna; brak na mapie ≠ brak w terenie. Łączenie źródeł: ten sam rodzaj w promieniu 150 m (założenie), najwyżej jeden wpis z każdego źródła.</p>
      </details>
      {o.pow && <details className="small" onToggle={(e) => setCovOpen((e.target as HTMLDetailsElement).open)} data-testid="psp-coverage">
        <summary>Kompletność danych w powiecie {o.pow}</summary>
        {!cov ? <p className="muted">wczytywanie…</p> : cov.error ? <p className="muted">brak zestawienia dla tego powiatu</p> : <>
          <p className="muted">BDOT10k: {cov.bdot10k?.status === "ok" ? `wczytany (${cov.bdot10k.fetched || "?"})` : cov.bdot10k?.status === "nie_wczytano" ? "nie wczytano" : cov.bdot10k?.status || "—"}</p>
          <table className="table small"><thead><tr><th>rodzaj</th><th>obiekty</th><th>potw.</th><th>źródła</th></tr></thead><tbody>
            {cov.rodzaje.filter((r: any) => r.obiekty > 0).map((r: any) => <tr key={r.rodzaj}><td>{r.nazwa || r.rodzaj}</td><td>{r.obiekty}</td><td>{r.potwierdzone}</td>
              <td className="muted">{Object.entries(r.wg_zrodel).map(([k, v]) => `${k} ${v}`).join(", ")}</td></tr>)}
          </tbody></table>
          {cov.rejestry_poza_mapa?.length > 0 && <p className="muted">Poza mapą (położenie tylko przybliżone): {cov.rejestry_poza_mapa.map((x: any) => `${x.source} ${x.kind}: ${x.total - x.on_map}`).join(", ")}</p>}
          <p className="muted">Brak otwartych danych: {cov.brak_otwartych_danych.join("; ")}.</p>
        </>}
      </details>}
    </section>
  );
}
