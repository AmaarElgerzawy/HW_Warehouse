import { useState } from "react";
import { useApp, useData, useFormat } from "../core";
import type { Key } from "../i18n";
import { Badge, Check, Confirm, Dates, Field, FormModal, Modal, Search, Table, Tabs, Text, usePaged } from "../ui";

type Tab = "logs" | "users" | "import" | "clear";
const ROLES: [string, Key][] = [["admin", "role_admin"], ["store_repair", "role_store"], ["installer", "role_installer"]];

export function Admin() {
  const { t } = useApp();
  const [tab, setTab] = useState<Tab>("users");
  return <div className="card">
    <Tabs<Tab> value={tab} onChange={setTab} tabs={[["users", `👥 ${t("users_title")}`], ["logs", `🛡️ ${t("audit_title")}`], ["import", `📥 ${t("import_tab")}`], ["clear", `🧹 ${t("clear_tab")}`]]} />
    {tab === "logs" ? <Logs /> : tab === "users" ? <Users /> : tab === "import" ? <Import /> : <Clear />}
  </div>;
}

function Logs() {
  const { t } = useApp();
  const { time } = useFormat();
  const list = usePaged<any>("/audit-log", { search: "", start: "", end: "" });
  return <>
    <div className="toolbar"><Search value={list.filters.search} onChange={(v) => list.set("search", v)} placeholder={t("audit_search")} /><Dates filters={list.filters} set={list.set} /></div>
    <Table head={[t("action_col"), t("target_col"), t("details"), t("user"), t("ip"), t("time")]}>{list.rows.map((l) => <tr key={l.id}><td><span className="badge b-indigo">{l.action}</span></td><td className="mono">{l.target}</td><td>{l.details}</td><td><strong>{l.username}</strong></td><td className="mono">{l.ip_address}</td><td>{time(l.created_at)}</td></tr>)}</Table>
    {list.pager}</>;
}

function Users() {
  const { t, run, user: me } = useApp();
  const { data } = useData("/users");
  const [edit, setEdit] = useState<any>(null);
  const [ask, setAsk] = useState<{ user: any; kind: "reset" | "delete" | "disable" } | null>(null);
  const [password, setPassword] = useState<{ name: string; value: string } | null>(null);
  const yes = async () => {
    const { user, kind } = ask!;
    if (kind === "delete") return run("DELETE", `/users/${user.id}`);
    if (kind === "disable") return run("PUT", `/users/${user.id}/status`, { status: "disabled" });
    const r = await run<{ password: string }>("POST", `/users/${user.id}/reset-password`);
    if (r) setPassword({ name: user.username, value: r.password });
    return r;
  };
  return <>
    <div className="toolbar"><span className="grow" /><button className="btn btn-primary btn-sm" disabled={!data} onClick={() => { const role = data.ad ? "admin" : "store_repair"; setEdit({ role, permissions: data.role_defaults[role] }); }}>+ {t(data?.ad ? "add_local_admin" : "add_user")}</button></div>
    <Table head={[t("username"), t("full_name"), t("role"), t("permissions"), t("status"), t("actions")]}>{(data?.users ?? []).map((u: any) => <tr key={u.id}><td className="mono"><strong>{u.username}</strong>{u.source === "ad" && <> <span className="badge b-indigo">AD</span></>}</td><td>{u.full_name}</td><td><span className="badge b-blue">{t(ROLES.find(([r]) => r === u.role)![1])}</span></td>
      <td><div className="row wrap">{u.permissions.map((p: string) => <span key={p} className="badge b-gray">{t(`perm_${p}` as Key)}</span>)}</div></td><td><Badge kind="usr" value={u.status} /></td>
      <td><div className="row wrap"><button className="btn btn-outline btn-sm" onClick={() => setEdit(u)}>{t("edit_user_perms")}</button>
        {u.status !== "active" && <button className="btn btn-success btn-sm" onClick={() => run("PUT", `/users/${u.id}/status`, { status: "active" })}>{u.status === "pending" ? t("approve_user") : t("reactivate")}</button>}
        {u.id !== me!.id && <>{u.status === "active" && <button className="btn btn-warning btn-sm" onClick={() => setAsk({ user: u, kind: "disable" })}>{t("disable_user")}</button>}
          {u.source === "local" && <button className="btn btn-outline btn-sm" onClick={() => setAsk({ user: u, kind: "reset" })}>{t("reset_pw")}</button>}<button className="btn btn-danger btn-sm" onClick={() => setAsk({ user: u, kind: "delete" })}>{t("delete")}</button></>}</div></td></tr>)}</Table>
    {edit && <UserForm user={edit} ad={data.ad} all={data.all_permissions} defaults={data.role_defaults} onClose={() => setEdit(null)} />}
    {ask && <Confirm title={`${t(ask.kind === "reset" ? "reset_pw" : ask.kind === "delete" ? "delete" : "disable_user")} — ${ask.user.username}`} text={ask.kind === "reset" ? t("reset_pw_msg") : ask.kind === "delete" ? t("confirm_delete") : ask.user.full_name} onClose={() => setAsk(null)} onYes={yes} />}
    {password && <Modal title={`${t("temp_password_title")} — ${password.name}`} onClose={() => setPassword(null)}><div className="temp-password mono">{password.value}</div><p>{t("temp_password_note")}</p></Modal>}
  </>;
}

function UserForm({ user, ad, all, defaults, onClose }: { user: any; ad: boolean; all: string[]; defaults: Record<string, string[]>; onClose: () => void }) {
  const { t, run } = useApp();
  const [role, setRole] = useState<string>(user.role);
  const [perms, setPerms] = useState(new Set<string>(user.permissions));
  const flip = (p: string) => setPerms((s) => { const n = new Set(s); n.has(p) ? n.delete(p) : n.add(p); return n; });
  return <FormModal title={user.id ? `${t("edit_user_perms")} — ${user.username}` : t(ad ? "add_local_admin" : "add_user")} onClose={onClose} onSubmit={async (d) => {
    const body = { full_name: d.full_name, role, permissions: [...perms] };
    return !!(await (user.id ? run("PUT", `/users/${user.id}`, body) : run("POST", "/users", { ...body, username: d.username, password: d.password })));
  }}>
    {!user.id && <div className="form-row"><Text label={t("username")} name="username" required minLength={3} autoComplete="off" /><Text label={t("password")} name="password" type="password" required minLength={8} autoComplete="new-password" /></div>}
    <div className="form-row"><Text label={t("full_name")} name="full_name" required defaultValue={user.full_name} />
      <Field label={t("role")}><select className="select" value={role} onChange={(e) => { setRole(e.target.value); setPerms(new Set(defaults[e.target.value])); }}>{ROLES.filter(([r]) => user.id || !ad || r === "admin").map(([r, k]) => <option key={r} value={r}>{t(k)}</option>)}</select></Field></div>
    {role !== "admin" && <><span className="form-label">{t("permissions")}</span><div className="form-row">{all.filter((p) => p !== "audit").map((p) => <Check key={p} label={t(`perm_${p}` as Key)} checked={perms.has(p)} onChange={() => flip(p)} />)}</div></>}
  </FormModal>;
}

const TARGETS: [string, Key][] = [["devices", "import_target_devices"], ["inventory_models", "import_target_inv_models"], ["items", "import_target_other_items"], ["other_models", "import_target_other_models"]];
function Import() {
  const { t, run, toast } = useApp();
  const [target, setTarget] = useState("devices");
  const [text, setText] = useState("");
  const [auto, setAuto] = useState(true);
  const [result, setResult] = useState<any>(null);
  return <div className="stack" style={{ maxWidth: 780 }}>
    <div className="row wrap"><select className="select" aria-label={t("import_target")} value={target} onChange={(e) => { setTarget(e.target.value); setResult(null); }}>{TARGETS.map(([k, l]) => <option key={k} value={k}>{t(l)}</option>)}</select>
      <a className="btn btn-outline" download href={`/api/import/template.csv?target=${target}`}>⬇ {t("download_template")}</a></div>
    <Field label={t("upload_csv")}><input className="input" type="file" accept=".csv,text/csv" onChange={async (e) => { const f = e.target.files?.[0]; if (f) setText(await f.text()); }} /></Field>
    <Field label={t("paste_csv")}><textarea className="textarea mono" rows={6} dir="ltr" value={text} onChange={(e) => setText(e.target.value)} /></Field>
    <Check label={t("auto_create_models")} checked={auto} onChange={(e) => setAuto(e.target.checked)} />
    <div><button className="btn btn-primary" onClick={async () => { if (!text.trim()) return toast(t("upload_csv"), "error"); const r = await run("POST", "/import", { target, csv_text: text, auto_create: auto }); if (r) setResult(r); }}>📥 {t("start_import")}</button></div>
    {result && <div className="alert-banner" style={{ background: "#f0fdf4", borderColor: "#bbf7d0" }}><h4 style={{ color: "#166534" }}>{t("import_result")}: ✅ {result.inserted} | ⚠️ {result.skipped}</h4><ul style={{ paddingInlineStart: 18 }}>{result.errors.map((e: string) => <li key={e}>{e}</li>)}</ul></div>}
  </div>;
}

const LISTS: [string, Key, Key][] = [["devices", "import_target_devices", "clear_devices_desc"], ["items", "import_target_other_items", "clear_other_items_desc"], ["inventory_models", "import_target_inv_models", "clear_inv_models_desc"], ["other_models", "import_target_other_models", "clear_other_models_desc"], ["requests", "requests_section", "clear_requests_desc"], ["transactions", "nav_transactions", "clear_transactions_desc"], ["audit_log", "audit_title", "clear_audit_desc"]];
function Clear() {
  const { t, run } = useApp();
  const [target, setTarget] = useState<(typeof LISTS)[number] | null>(null);
  return <>
    <div className="alert-banner"><h4>⚠️ {t("clear_title")}</h4><p>{t("clear_desc")}</p></div>
    <Table head={[t("import_target"), t("description"), t("actions")]}>{LISTS.map((l) => <tr key={l[0]}><td><strong>{t(l[1])}</strong></td><td className="card-sub">{t(l[2])}</td><td><button className="btn btn-danger btn-sm" onClick={() => setTarget(l)}>🧹 {t("clear_btn")}</button></td></tr>)}</Table>
    {target && <Confirm title={`${t("clear_btn")} — ${t(target[1])}`} text={t("clear_confirm_msg")} onClose={() => setTarget(null)} onYes={() => run("POST", "/admin/clear", { target: target[0] }, (r: any) => `${t("clear_done")} (${r.deleted})`)} />}
  </>;
}
