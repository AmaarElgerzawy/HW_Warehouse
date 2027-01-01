import { useEffect, useState, type ComponentType } from "react";
import { AppContext, call, useApp, useAppState, useData, useFormat, useLiveUpdates, type User } from "./core";
import type { Key } from "./i18n";
import { Scanner } from "./scanner";
import { fill, FormModal, Modal, Text } from "./ui";
import { Admin } from "./views/Admin";
import { Dashboard } from "./views/Dashboard";
import { DevicePage } from "./views/DevicePage";
import { Installer } from "./views/Installer";
import { Inventory } from "./views/Inventory";
import { Items } from "./views/Items";
import { Models } from "./views/Models";
import { Repair } from "./views/Repair";
import { Reports } from "./views/Reports";
import { Requests } from "./views/Requests";
import { Stocktakes } from "./views/Stocktakes";
import { Transactions } from "./views/Transactions";
import { Warehouses } from "./views/Warehouses";
import { Workflow } from "./views/Workflow";

const NAV: { perm: string; icon: string; label: Key; view: ComponentType }[] = [
  { perm: "dashboard", icon: "📊", label: "nav_dashboard", view: Dashboard },
  { perm: "requests", icon: "📝", label: "nav_requests", view: Requests },
  { perm: "models", icon: "🧩", label: "nav_models", view: Models },
  { perm: "inventory", icon: "🖧", label: "nav_inventory", view: Inventory },
  { perm: "other", icon: "📦", label: "nav_other", view: Items },
  { perm: "workflow", icon: "🔁", label: "store_dispatch_title", view: Workflow },
  { perm: "repair", icon: "🛠️", label: "nav_repair", view: Repair },
  { perm: "stocktake", icon: "📋", label: "nav_stocktake", view: Stocktakes },
  { perm: "warehouses", icon: "🏬", label: "nav_warehouses", view: Warehouses },
  { perm: "transactions", icon: "🧾", label: "nav_transactions", view: Transactions },
  { perm: "reports", icon: "📈", label: "nav_reports", view: Reports },
  { perm: "installer", icon: "👷", label: "installer_portal", view: Installer },
  { perm: "audit", icon: "🛡️", label: "nav_audit", view: Admin },
];

/** The address after "#", so Back works and a device page can be linked: "#inventory" or "#device/12". */
function useHash(): string {
  const [hash, setHash] = useState(location.hash.slice(1));
  useEffect(() => {
    const on = () => setHash(location.hash.slice(1));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

export function App() {
  const app = useAppState();
  const [ready, setReady] = useState(false);
  useEffect(() => {
    call<{ user: User }>("GET", "/auth/me").then((r) => app.setUser(r.user), () => {}).finally(() => setReady(true));
  }, []);
  return (
    <AppContext.Provider value={app}>
      <div className={app.busy ? "busy" : ""}>
        {app.busy && <div id="global-loader" className="active" role="status">
          <div className="loader-track"><div className="loader-bar" /></div>
          <div className="loader-pill"><div className="spinner" /><span>{app.t("processing")}</span></div>
        </div>}
        {ready && (!app.user ? <Auth /> : app.user.must_change_password ? <ForcedPassword /> : <Shell key={app.user.id} />)}
      </div>
      <div id="toast-container" role="status">{app.toasts.map((x) => <div key={x.id} className={`toast ${x.kind}`}>{x.msg}</div>)}</div>
    </AppContext.Provider>
  );
}

function LangButton() {
  const { lang, setLang } = useApp();
  return <button type="button" className="btn btn-outline btn-sm" onClick={() => setLang(lang === "ar" ? "en" : "ar")}>{lang === "ar" ? "EN" : "عربي"}</button>;
}

function Auth() {
  const { t, run, setUser } = useApp();
  const [register, setRegister] = useState(false);
  const [ad, setAd] = useState(false);
  useEffect(() => { call<{ ad: boolean }>("GET", "/auth/config").then((r) => setAd(r.ad), () => {}); }, []);
  const send = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.currentTarget));
    if (register) {
      if (await run("POST", "/auth/register", body, () => t("registered"))) setRegister(false);
    } else {
      const r = await run<{ user: User }>("POST", "/auth/login", body, () => null);
      if (r) setUser(r.user);
    }
  };
  return (
    <div className="auth-screen"><div className="auth-card">
      <div className="auth-lang-row"><LangButton /></div>
      <div className="auth-brand"><img src="/icon.svg" alt="" /><div><h1>{t("app_title")}</h1><p>{t("app_subtitle")}</p></div></div>
      {ad && <p className="text-muted" style={{ marginBottom: 14 }}>{t("ad_login_hint")}</p>}
      <form className="stack" onSubmit={send}>
        <Text label={t("username")} name="username" required minLength={register ? 3 : 1} autoComplete="username" />
        {register && <>
          <Text label={t("full_name")} name="full_name" required />
          <label className="form-group"><span className="form-label">{t("role")}</span>
            <select className="select" name="role"><option value="installer">{t("role_installer")}</option><option value="store_repair">{t("role_store")}</option></select></label>
        </>}
        <Text label={t("password")} name="password" type="password" required minLength={register ? 8 : 1} autoComplete={register ? "new-password" : "current-password"} />
        <button className="btn btn-primary">{register ? t("submit_request_account") : t("login")}</button>
      </form>
      {!ad && <div style={{ textAlign: "center", marginTop: 12 }}>
        <button className="btn btn-outline btn-sm" onClick={() => setRegister(!register)}>{register ? t("have_account") : t("no_account")}</button>
      </div>}
    </div></div>
  );
}

function PasswordFields() {
  const { t } = useApp();
  return <>
    <Text label={t("current_password")} name="current_password" type="password" required autoComplete="current-password" />
    <Text label={t("new_password")} name="new_password" type="password" required minLength={8} autoComplete="new-password" />
  </>;
}

function ForcedPassword() {
  const { t, run, user, setUser } = useApp();
  return (
    <div className="auth-screen"><div className="auth-card">
      <div className="auth-lang-row"><LangButton /></div>
      <h1 style={{ fontSize: 20, marginBottom: 6 }}>{t("change_password")}</h1>
      <p className="text-muted" style={{ marginBottom: 14 }}>{t("must_change")}</p>
      <form className="stack" onSubmit={async (e) => {
        e.preventDefault();
        if (await run("POST", "/auth/change-password", Object.fromEntries(new FormData(e.currentTarget)))) setUser({ ...user!, must_change_password: false });
      }}><PasswordFields /><button className="btn btn-primary">{t("save")}</button></form>
    </div></div>
  );
}

function Shell() {
  const { t, user, can, live, run, setUser, toast, explain } = useApp();
  useLiveUpdates();
  const hash = useHash();
  const [menu, setMenu] = useState(false);
  const [dialog, setDialog] = useState<"password" | "scan" | null>(null);
  const items = NAV.filter((n) => (n.perm === "installer" ? user!.permissions.includes("installer") : can(n.perm)));
  const deviceId = /^device\/(\d+)$/.exec(hash)?.[1];
  const current = items.find((n) => n.perm === hash) ?? items[0];
  const roles: Record<string, Key> = { admin: "role_admin", store_repair: "role_store", installer: "role_installer" };
  const View = current?.view;

  const find = async (code: string) => {
    setDialog(null);
    try {
      const r = await call("GET", "/devices/lookup?code=" + encodeURIComponent(code));
      location.hash = `device/${r.device.id}`;
    } catch (e) { toast(`${code} — ${explain(e)}`, "error"); }
  };

  return (
    <div className="app-shell">
      <div className={`sidebar-backdrop ${menu ? "open" : ""}`} onClick={() => setMenu(false)} />
      <aside className={`sidebar ${menu ? "open" : ""}`}>
        <div className="sidebar-header"><img src="/icon.svg" alt="" /><div><div className="title">{t("app_title")}</div><div className="sub">{t("app_subtitle")}</div></div></div>
        <nav className="nav-list">{items.map((n) => (
          <a key={n.perm} href={`#${n.perm}`} aria-current={!deviceId && n === current ? "page" : undefined}
            className={`nav-item ${!deviceId && n === current ? "active" : ""}`} onClick={() => setMenu(false)}>
            <span className="nav-icon" aria-hidden>{n.icon}</span><span>{t(n.label)}</span></a>))}</nav>
        <div className="sidebar-footer">
          <div className="user-chip"><strong>{user!.full_name}</strong><span>{t(roles[user!.role])}</span></div>
          <div className="stack" style={{ gap: 6 }}>
            {user!.source === "local" && <button className="btn btn-ghost btn-sm" onClick={() => setDialog("password")}>🔑 {t("change_password")}</button>}
            <button className="btn btn-ghost btn-sm" onClick={async () => { if (await run("POST", "/auth/logout", undefined, () => null)) { location.hash = ""; setUser(null); } }}>⎋ {t("logout")}</button>
          </div>
        </div>
      </aside>
      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button className="btn btn-outline btn-sm menu-btn" aria-label="☰" onClick={() => setMenu(!menu)}>☰</button>
            <h1 className="page-title">{deviceId ? t("device_page") : current && t(current.label)}</h1>
          </div>
          <div className="topbar-right">
            <div className={`live-dot ${live ? "" : "offline"}`}><span className="dot" /><span className="lbl">{live ? t("live_connected") : t("live_reconnecting")}</span></div>
            <button className="btn btn-outline btn-sm" title={t("scan_find")} aria-label={t("scan_find")} onClick={() => setDialog("scan")}>📷</button>
            <Bell />
            <LangButton />
          </div>
        </header>
        <main className="content">{deviceId ? <DevicePage key={deviceId} id={Number(deviceId)} /> : View ? <View key={current.perm} /> : <div className="card empty">{t("err_forbidden")}</div>}</main>
      </div>
      {dialog === "scan" && <Scanner onClose={() => setDialog(null)} onCode={find} />}
      {dialog === "password" && <FormModal title={t("change_password")} onClose={() => setDialog(null)}
        onSubmit={async (d) => !!(await run("POST", "/auth/change-password", d))}><PasswordFields /></FormModal>}
    </div>
  );
}

function Bell() {
  const { t, has, refresh } = useApp();
  const { time } = useFormat();
  const { data } = useData("/notifications");
  const [open, setOpen] = useState(false);
  const show = async () => {
    setOpen(true);
    if (data?.unread) { await call("POST", "/notifications/read").catch(() => {}); refresh(); }
  };
  const text = (n: { kind: string; params: Record<string, unknown> }) => { const k = `ntf_${n.kind}`; return has(k) ? fill(t(k), n.params) : n.kind; };
  return <>
    <button className="btn btn-outline btn-sm bell" aria-label={`${t("notifications")} (${data?.unread ?? 0})`} onClick={show}>🔔{!!data?.unread && <span className="bell-count">{data.unread}</span>}</button>
    {open && <Modal title={t("notifications")} onClose={() => setOpen(false)}>
      {data?.notifications.length ? data.notifications.map((n: any) => (
        <div key={n.id} className="notice"><span>{text(n)}</span><small className="text-muted">{time(n.created_at)}</small></div>)) : <p className="empty">{t("no_notifications")}</p>}
    </Modal>}
  </>;
}
