/** App-wide plumbing: API calls, language, session, toasts and live refresh. */
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ar, en, type Key } from "./i18n";

export type Lang = "ar" | "en";
export interface User {
  id: number; username: string; full_name: string; role: string; permissions: string[]; must_change_password: boolean; source: "local" | "ad";
}
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: unknown[]) { super(message); }
}

export async function call<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch("/api" + path, {
      method,
      headers: { "X-Requested-With": "hw", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "offline", "Network error", []);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data.code ?? "http_error", data.error ?? `HTTP ${res.status}`, data.details ?? []);
  return data;
}

export function query(params: Record<string, unknown>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== "" && v !== null && v !== undefined) q.set(k, String(v));
  const s = q.toString();
  return s ? "?" + s : "";
}

export interface App {
  lang: Lang; setLang: (l: Lang) => void; t: (k: Key) => string; has: (k: string) => k is Key;
  user: User | null; setUser: (u: User | null) => void; can: (perm: string) => boolean;
  toast: (msg: string, kind?: "success" | "error") => void;
  /** Run a change with the screen locked. Shows the outcome and returns null if it failed. */
  run: <T = any>(method: string, path: string, body?: unknown, done?: (r: T) => string | null) => Promise<T | null>;
  explain: (e: unknown) => string;
  tick: number; refresh: () => void; live: boolean; setLive: (v: boolean) => void;
}
export const AppContext = createContext<App>(null!);
export const useApp = () => useContext(AppContext);

export function useAppState(): App & { busy: boolean; toasts: { id: number; msg: string; kind: string }[] } {
  const [lang, setLangState] = useState<Lang>(() => (localStorage.getItem("hw_lang") === "en" ? "en" : "ar"));
  const [user, setUser] = useState<User | null>(null);
  const [toasts, setToasts] = useState<{ id: number; msg: string; kind: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const [live, setLive] = useState(false);
  const lock = useRef(false);
  const nextId = useRef(0);

  const dict = lang === "ar" ? ar : en;
  const has = (k: string): k is Key => k in dict;
  const t = (k: Key) => dict[k];
  const setLang = (l: Lang) => { localStorage.setItem("hw_lang", l); setLangState(l); };
  const refresh = useCallback(() => setTick((n) => n + 1), []);

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
    document.title = dict.app_title;
  }, [lang, dict]);

  const toast = (msg: string, kind = "success") => {
    const id = nextId.current++;
    setToasts((l) => [...l, { id, msg, kind }]);
    setTimeout(() => setToasts((l) => l.filter((x) => x.id !== id)), kind === "error" ? 7000 : 3400);
  };

  const explain = (e: unknown): string => {
    if (!(e instanceof ApiError)) return String(e);
    const key = "err_" + e.code;
    const text = has(key) ? t(key) : e.message;
    const extra = e.details.map((d) => {
      if (d && typeof d === "object" && "requested" in d) {
        const s = d as unknown as { name: string; requested: number; available: number };
        return `${s.name}: ${t("requested")} ${s.requested}, ${t("available")} ${s.available}`;
      }
      return e.code === "duplicate" ? "" : String(d);
    }).filter(Boolean).join(" — ");
    return extra ? `${text}: ${extra}` : text;
  };

  const run: App["run"] = async (method, path, body, done) => {
    if (lock.current) return null;
    lock.current = true;
    setBusy(true);
    try {
      const r = await call(method, path, body);
      const message = done ? done(r) : r.code ? `${t("action_success")} (${r.code})` : t("action_success");
      if (message) toast(message);
      refresh();
      return r;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401 && user) setUser(null);
      toast(explain(e), "error");
      return null;
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };

  const can = (perm: string) => !!user && (user.role === "admin" || user.permissions.includes(perm));
  return { lang, setLang, t, has, user, setUser, can, toast, run, explain, tick, refresh, live, setLive, busy, toasts };
}

/** Load a path and reload it whenever anyone changes data. Old data stays on screen while reloading. */
export function useData<T = any>(path: string | null): { data: T | null; error: string } {
  const { tick, setUser, explain } = useApp();
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string }>({ path: null, data: null, error: "" });
  useEffect(() => {
    if (!path) return;
    let current = true;
    call<T>("GET", path)
      .then((data) => current && setState({ path, data, error: "" }))
      .catch((e) => {
        if (!current) return;
        if (e instanceof ApiError && e.status === 401) setUser(null);
        else setState((s) => ({ ...s, error: explain(e) }));
      });
    return () => { current = false; };
  }, [path, tick]);
  return path ? state : { data: null, error: "" };
}

export function useLiveUpdates(): void {
  const { user, refresh, setLive } = useApp();
  useEffect(() => {
    if (!user || user.must_change_password) return;
    let source: EventSource;
    let timer = 0;
    let retry = 0;
    const open = () => {
      source = new EventSource("/api/events");
      source.onopen = () => { setLive(true); refresh(); };
      source.onmessage = () => { clearTimeout(timer); timer = window.setTimeout(refresh, 250); };
      source.onerror = () => {
        setLive(false);
        // The browser retries dropped streams itself, but gives up for good on an error status.
        if (source.readyState === EventSource.CLOSED) retry = window.setTimeout(open, 5000);
      };
    };
    open();
    return () => { source.close(); clearTimeout(timer); clearTimeout(retry); setLive(false); };
  }, [user?.id, user?.must_change_password]);
}

export function useDebounced<T>(value: T, ms = 260): T {
  const [v, setV] = useState(value);
  useEffect(() => { const id = setTimeout(() => setV(value), ms); return () => clearTimeout(id); }, [value, ms]);
  return v;
}

export function useFormat() {
  const { lang } = useApp();
  const locale = lang === "ar" ? "ar-EG-u-nu-latn" : "en-GB";
  return {
    time: (iso: string | null) => (iso ? new Date(iso).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" }) : "-"),
  };
}
