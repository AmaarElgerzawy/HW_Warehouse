import { useState } from "react";
import { useApp, useData } from "../core";
import { CodeInput } from "../scanner";
import { Badge, Choice, Confirm, Dates, Field, FormModal, Search, Table, Text, useLabel, usePaged } from "../ui";

interface Line { id: number; kind: "device" | "item"; name: string; unit: string; quantity: number; devices: { id: number | null; barcode: string; serial: string }[]; allocs: { warehouse: string; quantity: number }[] }
interface Req { id: number; req_code: string; requested_by: number; requester_name: string; install_date: string; site_name: string; priority: string; status: string; notes: string; decision_note: string; lines: Line[] }
type Decision = "approved" | "rejected" | "cancelled" | "fulfilled";

export function Requests() {
  const { t, can, run, user } = useApp();
  const manage = can("requests");
  const list = usePaged<Req>("/requests", { status: "open", search: "", start: "", end: "" });
  const [creating, setCreating] = useState(false);
  const [decision, setDecision] = useState<{ req: Req; status: Decision } | null>(null);
  const [swap, setSwap] = useState<{ req: Req; device: { id: number; barcode: string } } | null>(null);
  const titles = { approved: t("approve"), rejected: t("reject"), cancelled: t("cancel"), fulfilled: t("dispatch_request") };
  const button = (req: Req, status: Decision, tone: string) => <button className={`btn btn-${tone} btn-sm`} onClick={() => setDecision({ req, status })}>{titles[status]}</button>;
  return (
    <div className="card">
      <div className="card-header"><span className="card-title">📝 {manage ? t("requests_section") : t("my_requests")}</span><button className="btn btn-primary btn-sm" onClick={() => setCreating(true)}>+ {t("new_request")}</button></div>
      <div className="toolbar">
        <Choice value={list.filters.status} onChange={(v) => list.set("status", v)} options={[["open", t("open_only")], ["fulfilled", t("req_fulfilled")], ["rejected", t("req_rejected")], ["cancelled", t("req_cancelled")], ["", t("filter_all")]]} />
        <Search value={list.filters.search} onChange={(v) => list.set("search", v)} placeholder={t("search")} /><Dates filters={list.filters} set={list.set} />
      </div>
      <Table head={[t("tx_code"), t("request_items"), t("install_date"), t("site_name"), t("priority"), t("status"), t("requested_by"), t("actions")]} empty={list.filters.status === "open" ? t("no_requests_yet") : undefined}>
        {list.rows.map((r) => {
          const open = r.status === "pending" || r.status === "approved";
          return <tr key={r.id}>
            <td className="mono"><strong>{r.req_code}</strong></td>
            <td><div className="line-list">{r.lines.map((l) => <div key={l.id}><strong>{l.quantity}</strong> × {l.name}
              {l.devices.map((d) => <div key={d.serial} className="card-sub row">{d.id && can("inventory") ? <a className="link mono" href={`#device/${d.id}`}>{d.barcode}</a> : <span className="mono">{d.barcode}</span>}<span className="mono">{d.serial}</span>
                {manage && open && d.id && <button className="btn btn-outline btn-sm" onClick={() => setSwap({ req: r, device: { id: d.id!, barcode: d.barcode } })}>{t("swap")}</button>}</div>)}
              {l.allocs.length > 0 && <div className="card-sub">{l.allocs.map((a) => `${a.warehouse}: ${a.quantity}`).join(" + ")}</div>}</div>)}</div></td>
            <td className="mono">{r.install_date}</td><td>{r.site_name}{r.notes && <div className="card-sub">{r.notes}</div>}</td><td><Badge kind="pri" value={r.priority} /></td>
            <td><Badge kind="req" value={r.status} />{r.decision_note && <div className="card-sub">{r.decision_note}</div>}</td><td>{r.requester_name}</td>
            <td><div className="row wrap">
              {manage && r.status === "pending" && button(r, "approved", "primary")}
              {manage && open && button(r, "fulfilled", "success")}
              {manage && open && button(r, "rejected", "danger")}
              {open && r.requested_by === user!.id && button(r, "cancelled", "outline")}</div></td>
          </tr>;
        })}
      </Table>
      {list.pager}
      {creating && <NewRequest onClose={() => setCreating(false)} />}
      {decision && (decision.status === "approved"
        ? <Confirm title={`${titles.approved} — ${decision.req.req_code}`} text={decision.req.lines.map((l) => `${l.quantity} × ${l.name}`).join(" + ")} tone="primary" onClose={() => setDecision(null)} onYes={() => run("PUT", `/requests/${decision.req.id}`, { status: "approved" })} />
        : <FormModal title={`${titles[decision.status]} — ${decision.req.req_code}`} tone={decision.status === "fulfilled" ? "success" : "danger"} submit={t("confirm")} onClose={() => setDecision(null)}
            onSubmit={async (d) => !!(await run("PUT", `/requests/${decision.req.id}`, { status: decision.status, note: d.note }))}><Text label={t("reason")} name="note" /></FormModal>)}
      {swap && <SwapForm {...swap} onClose={() => setSwap(null)} />}
    </div>
  );
}

function SwapForm({ req, device, onClose }: { req: Req; device: { id: number; barcode: string }; onClose: () => void }) {
  const { t, run } = useApp();
  const [code, setCode] = useState("");
  return <FormModal title={`${t("swap_device")} — ${device.barcode}`} submit={t("swap")} onClose={onClose}
    onSubmit={async () => !!(await run("POST", `/requests/${req.id}/swap`, { old_device_id: device.id, new_code: code }))}><CodeInput label={t("new_barcode")} value={code} onChange={setCode} required /></FormModal>;
}

interface Option { id: number; name: string; unit: string; available: number }
function NewRequest({ onClose }: { onClose: () => void }) {
  const { t, run } = useApp();
  const label = useLabel();
  const { data } = useData<{ devices: Option[]; items: Option[] }>("/requests/options");
  const [lines, setLines] = useState([{ key: 0, kind: "device" as "device" | "item", id: "", quantity: "1" }]);
  const change = (key: number, patch: object) => setLines((l) => l.map((x) => (x.key === key ? { ...x, ...patch } : x)));
  const tomorrow = new Date(Date.now() + 86400000);
  const day = `${tomorrow.getFullYear()}-${String(tomorrow.getMonth() + 1).padStart(2, "0")}-${String(tomorrow.getDate()).padStart(2, "0")}`;
  return (
    <FormModal wide title={t("new_request")} submit={t("confirm")} onClose={onClose} onSubmit={async (d) => !!(await run("POST", "/requests", {
      lines: lines.map((l) => ({ kind: l.kind, id: Number(l.id), quantity: Number(l.quantity) })), install_date: d.install_date, site_name: d.site_name, priority: d.priority, notes: d.notes }))}>
      <div className="cycle-strip" style={{ marginBottom: 0 }}>ℹ️ {t("request_note")}</div>
      <span className="form-label">{t("request_items")}</span>
      {lines.map((l) => {
        const options = (l.kind === "device" ? data?.devices : data?.items) ?? [];
        const max = options.find((o) => o.id === Number(l.id))?.available;
        return <div key={l.key} className="req-line">
          <select className="select" aria-label={t("item_type")} value={l.kind} onChange={(e) => change(l.key, { kind: e.target.value, id: "" })}><option value="device">{t("device_kind")}</option><option value="item">{t("item_kind")}</option></select>
          <select className="select" aria-label={t("item_name")} required value={l.id} onChange={(e) => change(l.key, { id: e.target.value })}><option value="" disabled>{t("choose")}</option>
            {options.map((o) => <option key={o.id} value={o.id} disabled={!o.available}>{o.name} — {t("available")} {o.available} {o.unit}</option>)}</select>
          <input className="input" aria-label={t("quantity")} type="number" min={1} max={max} required value={l.quantity} onChange={(e) => change(l.key, { quantity: e.target.value })} />
          <button type="button" className="btn btn-outline btn-sm" aria-label={t("delete")} disabled={lines.length === 1} onClick={() => setLines(lines.filter((x) => x !== l))}>✕</button>
        </div>;
      })}
      <div><button type="button" className="btn btn-outline btn-sm" onClick={() => setLines([...lines, { key: Math.max(...lines.map((l) => l.key)) + 1, kind: "item", id: "", quantity: "1" }])}>+ {t("add_line")}</button></div>
      <div className="form-row"><Text label={t("install_date")} name="install_date" type="date" required defaultValue={day} />
        <Field label={t("priority")}><select className="select" name="priority" defaultValue="normal">{["low", "normal", "high", "urgent"].map((p) => <option key={p} value={p}>{label("pri", p)}</option>)}</select></Field></div>
      <Text label={t("site_name")} name="site_name" /><Text label={t("notes")} name="notes" />
    </FormModal>
  );
}
