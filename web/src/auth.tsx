import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { STATIC, get, post } from "./api";
import { ModeSelect } from "./ui";
import { ProfileSelect } from "./Teraz";
import { setTheme, useTheme } from "./theme";
import { Chevron, Moon, Sun } from "./icons";

/** Konto użytkownika. Instancja z kontami (POZOGA_AUTH=1): bez sesji — ekran logowania; zapisy podpisuje konto.
 *  Instancja bez kont (tryb deweloperski) i wersja demonstracyjna: bez logowania (demo — tylko odczyt). */
export type User = { id: number; login: string; name: string; unit?: string | null; role: string; role_label: string;
  area_id: string; perms: string[] };
type AuthCtx = { enabled: boolean; user: User | null; can: (perm: string) => boolean; inArea: (aid?: string | null, parents?: { id: string }[]) => boolean;
  logout: () => void; signature: string | null };

const Ctx = createContext<AuthCtx>({ enabled: false, user: null, can: () => !STATIC, inArea: () => true, logout: () => {}, signature: null });
export const useAuth = () => useContext(Ctx);
const MY_AREA = "pozoga.area";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ enabled: boolean; user: User | null } | null>(STATIC ? { enabled: false, user: null } : null);
  const load = useCallback(() => {
    get("/api/auth/me").then((r) => {
      const u: User | null = r.user;
      // obszar konta jako „mój obszar”, jeśli użytkownik nie wybrał innego
      if (u && !localStorage.getItem(MY_AREA)) localStorage.setItem(MY_AREA, u.area_id);
      setState({ enabled: !!r.auth, user: u });
    }).catch(() => setState({ enabled: false, user: null }));
  }, []);
  useEffect(() => {
    if (STATIC) return;
    load();
    const on401 = () => setState((s) => (s?.enabled ? { enabled: true, user: null } : s));
    window.addEventListener("pozoga:unauth", on401);
    return () => window.removeEventListener("pozoga:unauth", on401);
  }, [load]);

  if (!state) return <div className="login-wrap"><p className="muted">Ładowanie…</p></div>;
  if (state.enabled && !state.user) return <Login onDone={load} />;
  const user = state.user;
  const value: AuthCtx = {
    enabled: state.enabled, user,
    can: (perm) => !STATIC && (!state.enabled || !!user?.perms.includes(perm)),
    inArea: (aid, parents) => !state.enabled || !user || user.area_id === "pl" || aid === user.area_id
      || !!parents?.some((p) => p.id === user.area_id),
    logout: () => { post("/api/auth/logout", {}).finally(() => { setState({ enabled: true, user: null }); }); },
    signature: user ? [user.name, user.unit].filter(Boolean).join(", ") : null,
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

function Login({ onDone }: { onDone: () => void }) {
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    post("/api/auth/login", { login, password }).then(() => onDone())
      .catch((x) => setErr(String(x.message || x))).finally(() => setBusy(false));
  };
  return (
    <div className="login-wrap">
      <form className="login card" onSubmit={submit}>
        <div className="brand">
          <svg viewBox="0 0 32 32" width="26" height="26"><path d="M16 2c2 6 9 9 9 17a9 9 0 0 1-18 0c0-5 3-7 4-11 1 3 3 4 3 4s-1-6 2-10z" fill="#f28c3e" /></svg>
          <span>POŻOGA</span>
        </div>
        <p className="muted small">Wspólny obraz sytuacji. Zaloguj się kontem nadanym przez administratora.</p>
        <label>Login<input autoFocus autoComplete="username" value={login} onChange={(e) => setLogin(e.target.value)} maxLength={80} /></label>
        <label>Hasło<input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} maxLength={200} /></label>
        {err && <p className="small login-err" role="alert">{err}</p>}
        <button className="btn primary" disabled={busy || !login || !password}>{busy ? "Logowanie…" : "Zaloguj"}</button>
        <p className="muted small">Konta i role zakłada administrator (python -m pozoga.auth add-user). Każda decyzja i zmiana trafia do dziennika zmian.</p>
      </form>
    </div>
  );
}

/** Menu konta w nagłówku: kto jest zalogowany, tryb pracy (stan rzeczywisty / ćwiczenie / odtworzenie), motyw
 *  (dzień / noc), dziennik zmian, wylogowanie. W demo — gość tylko do odczytu. */
export function UserChip({ onJournal }: { onJournal: () => void }) {
  const { enabled, user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const theme = useTheme();
  const ref = React.useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", h); document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, [open]);
  const name = STATIC ? "Gość" : user ? user.name : "Bez kont";
  const role = STATIC ? "demo, tylko odczyt" : user ? user.role_label : "tryb deweloperski";
  const initials = name.split(/\s+/).filter((w) => /^\p{Lu}/u.test(w)).slice(-2).map((w) => w[0]).join("") || name[0];
  return (
    <div className="user-menu" ref={ref}>
      <button className="user-chip" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-haspopup="menu" title={`${name}: ${role}`}>
        <span className="avatar" aria-hidden>{initials}</span><span className="user-name">{name}</span><Chevron />
      </button>
      {open && (
        <div className="user-pop" role="menu">
          <div className="user-who">
            <b>{name}</b>
            <span className="muted small">{STATIC ? "Wersja demonstracyjna: bez logowania, tylko odczyt." : user ? `${user.role_label}${user.unit ? `, ${user.unit}` : ""}` : "Instancja bez kont."}</span>
            {user && !STATIC && <span className="muted small">Obszar konta: {user.area_id === "pl" ? "cały kraj" : user.area_id}</span>}
          </div>
          <ModeSelect />
          <ProfileSelect />
          <div className="menu-row">
            <span className="menu-label">Motyw</span>
            <div className="seg" role="group" aria-label="Motyw">
              <button className={theme === "light" ? "on" : ""} onClick={() => setTheme("light")}><Sun /> dzień</button>
              <button className={theme === "dark" ? "on" : ""} onClick={() => setTheme("dark")}><Moon /> noc</button>
            </div>
          </div>
          <button className="menu-item" onClick={() => { setOpen(false); onJournal(); }}>Dziennik zmian{user?.perms.includes("users") ? " i konta" : ""}</button>
          {enabled && user && !STATIC && <button className="menu-item" onClick={logout}>Wyloguj</button>}
        </div>
      )}
    </div>
  );
}
