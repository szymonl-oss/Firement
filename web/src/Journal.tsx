import React, { useEffect, useState } from "react";
import { STATIC, get, patch, post } from "./api";
import { useAuth } from "./auth";

/** Dziennik zmian: kto, kiedy i co zmienił (decyzje o rekomendacjach, siły i środki, uwagi, subskrypcje, logowania).
 *  Każdy wpis zawiera skrót sha256 poprzedniego — edycja lub usunięcie wpisu wstecz rozrywa łańcuch. */
export default function Journal() {
  const { enabled, user, can } = useAuth();
  const [q, setQ] = useState<{ object_type: string; login: string; since: string }>({ object_type: "", login: "", since: "" });
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => {
    const p = STATIC ? "" : Object.entries(q).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
    get(`/api/auth/audit${p ? "?" + p : ""}`).then((d) => { setData(d); setErr(null); }).catch((e) => setErr(String(e.message || e)));
  };
  useEffect(load, [q.object_type, q.login, q.since]);
  const devNoAccounts = !STATIC && !enabled;
  const rows: any[] = (data?.rows || []).filter((r: any) => !STATIC || ((!q.object_type || r.object_type === q.object_type)
    && (!q.login || r.login === q.login)));
  const types = Array.from(new Set((data?.rows || []).map((r: any) => r.object_type).filter(Boolean))) as string[];
  const logins = Array.from(new Set((data?.rows || []).map((r: any) => r.login).filter(Boolean))) as string[];
  const chain = data?.chain;
  return (
    <div className="journal">
      <div className="card">
        <h2>Dziennik zmian</h2>
        <p className="muted small">Każda decyzja o rekomendacji, zmiana sił i środków, uwaga analityka, subskrypcja i logowanie — z podpisem konta.
          Wpisy tworzą łańcuch skrótów sha256: zmiana lub usunięcie wpisu wstecz jest wykrywane przy sprawdzeniu.
          {user && user.role !== "admin" && " Widzisz wpisy dotyczące obszaru Twojego konta i własne."}</p>
        {STATIC && <p className="small demo-note">Wersja demonstracyjna: przykładowe wpisy kont demo z lokalnej instalacji (logowanie i zapisy są wyłączone).</p>}
        {devNoAccounts && <p className="small muted">Instancja bez kont (POZOGA_AUTH=0) — zapisy nie są podpisywane ani rejestrowane.</p>}
        {chain && (
          <p className={`chain ${chain.ok ? "ok" : "bad"}`} role="status">
            <span className="chain-icon" aria-hidden>{chain.ok ? "✔" : "✖"}</span>
            {chain.ok ? <>Łańcuch spójny · {chain.entries} wpisów</> : <>Łańcuch naruszony przy wpisie #{chain.broken_at} — {chain.reason}</>}
          </p>
        )}
        <div className="form-row journal-filters">
          <label className="small">Obiekt <select value={q.object_type} onChange={(e) => setQ({ ...q, object_type: e.target.value })}>
            <option value="">wszystkie</option>{types.map((t) => <option key={t} value={t}>{OBJ[t] || t}</option>)}</select></label>
          <label className="small">Konto <select value={q.login} onChange={(e) => setQ({ ...q, login: e.target.value })}>
            <option value="">wszystkie</option>{logins.map((t) => <option key={t}>{t}</option>)}</select></label>
          {!STATIC && <label className="small">Od <input type="date" value={q.since} onChange={(e) => setQ({ ...q, since: e.target.value })} /></label>}
        </div>
        {err && <p className="small login-err">{err}</p>}
        <table className="table small journal-table">
          <thead><tr><th>czas</th><th>kto</th><th>czynność</th><th>obiekt</th><th>szczegóły</th><th title="początek skrótu sha256 wpisu">skrót</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.id}>
              <td className="nowrap">{new Date(r.ts).toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "medium" })}</td>
              <td>{r.display_name ? <><b>{r.display_name}</b><br /><span className="muted">{r.unit || r.login}</span></> : <span className="muted">{r.login || (r.action === "login_failed" ? "—" : "konsola (CLI)")}</span>}</td>
              <td>{r.action_label}</td>
              <td className="obj">{r.object_type ? `${OBJ[r.object_type] || r.object_type}${r.object_id ? ": " + r.object_id : ""}` : "—"}</td>
              <td>{details(r.payload)}</td>
              <td className="mono muted">{r.hash}</td>
            </tr>))}
            {data && !rows.length && <tr><td colSpan={6} className="muted">Brak wpisów.</td></tr>}
          </tbody>
        </table>
      </div>
      {can("users") && enabled && <Users />}
    </div>
  );
}

const OBJ: Record<string, string> = { reco: "rekomendacja", unit: "jednostka", feedback: "uwaga", subscription: "subskrypcja",
  user: "konto", delta: "Delta", incident: "incydent", infra: "obiekt", admin_unit: "obszar" };

const KEY: Record<string, string> = { status: "status", comment: "komentarz", label: "ocena", note: "uwaga", name: "nazwa",
  channel: "kanał", topic: "temat", role: "rola", area_id: "obszar", active: "aktywne", password: "hasło", equipment: "sprzęt",
  result: "wynik" };

function details(p: any): string {
  if (!p || typeof p !== "object") return "";
  return Object.entries(p).filter(([, v]) => v != null && v !== "").map(([k, v]) =>
    `${KEY[k] || k}: ${typeof v === "object" ? JSON.stringify(v) : v === true ? "tak" : v === false ? "nie" : v}`).join(" · ");
}

function Users() {
  const [list, setList] = useState<any[]>([]);
  const [f, setF] = useState({ login: "", name: "", unit: "", role: "dyzurny", area_id: "pl", password: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => get("/api/auth/users").then(setList).catch(() => setList([]));
  useEffect(() => { load(); }, []);
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    post("/api/auth/users", f).then(() => { setMsg(`Konto ${f.login} założone`); setF({ ...f, login: "", name: "", password: "" }); load(); })
      .catch((x) => setMsg(String(x.message || x)));
  };
  const toggle = (u: any) => patch(`/api/auth/users/${u.login}`, { active: !u.active }).then(load).catch((x) => setMsg(String(x.message || x)));
  return (
    <div className="card">
      <h2>Konta</h2>
      <table className="table small"><thead><tr><th>login</th><th>osoba</th><th>rola</th><th>obszar</th><th>stan</th><th /></tr></thead>
        <tbody>{list.map((u) => (
          <tr key={u.login}><td className="mono">{u.login}</td><td>{u.name}<br /><span className="muted">{u.unit || "—"}</span></td>
            <td>{u.role_label}</td><td>{u.area_id}</td><td>{u.active ? "aktywne" : "wyłączone"}</td>
            <td><button className="btn" onClick={() => toggle(u)}>{u.active ? "wyłącz" : "włącz"}</button></td></tr>))}
        </tbody></table>
      <h4>Nowe konto</h4>
      <form className="form-grid" onSubmit={add}>
        <input placeholder="login" value={f.login} onChange={(e) => setF({ ...f, login: e.target.value })} maxLength={40} required />
        <input placeholder="imię i nazwisko / stopień" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} maxLength={120} required />
        <input placeholder="jednostka (np. SK KW PSP Opole)" value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value })} maxLength={120} />
        <select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>
          <option value="dyzurny">dyżurny SK</option><option value="prewencja">prewencja</option><option value="analityk">analityk</option>
          <option value="obserwator">obserwator</option><option value="admin">administrator</option></select>
        <input placeholder="obszar (pl, woj:…, kppsp:…)" value={f.area_id} onChange={(e) => setF({ ...f, area_id: e.target.value })} maxLength={40} />
        <input type="password" placeholder="hasło początkowe (≥ 10 znaków)" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} minLength={10} required autoComplete="new-password" />
        <button className="btn primary">Załóż konto</button>
      </form>
      {msg && <p className="small">{msg}</p>}
    </div>
  );
}
