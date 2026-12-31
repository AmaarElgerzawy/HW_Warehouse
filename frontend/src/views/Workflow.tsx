import { useState } from "react";
import { call, useApp, useData } from "../core";
import { Scanner } from "../scanner";
import { Badge, Check, Choice, Field, FormModal, id, PlaceFields, Search, STAGES, Table, Text, useLabel, usePaged, type Device } from "../ui";

export type Action = "DISP" | "ACK" | "INS" | "PUL" | "RET" | "RCV";
const FROM: Record<Action, string[]> = {
  DISP: ["IN_STORE"], ACK: ["DISPATCHED"], INS: ["ACKNOWLEDGED", "PULLED"], PUL: ["INSTALLED"],
  RET: ["DISPATCHED", "ACKNOWLEDGED", "PULLED"], RCV: ["RETURNED", "DISPATCHED", "MISSING"],
};
const TONE: Record<Action, string> = { DISP: "primary", ACK: "outline", INS: "success", PUL: "warning", RET: "outline", RCV: "success" };

export function Workflow() {
  const { t } = useApp();
  const label = useLabel();
  const list = usePaged<Device>("/devices", { search: "", stage: "" });
  return (
    <div className="card">
      <div className="cycle-strip">🔁 {t("store_dispatch_sub")}</div>
      <div className="toolbar"><Search value={list.filters.search} onChange={(v) => list.set("search", v)} placeholder={t("search_inventory")} />
        <Choice value={list.filters.stage} onChange={(v) => list.set("stage", v)} options={[["", t("filter_all")], ...STAGES.map((s): [string, string] => [s, label("stg", s)])]} /></div>
      <DeviceActions devices={list.rows} actions={["DISP", "RCV"]} />{list.pager}
    </div>
  );
}

/** Device table with checkboxes and the workflow buttons. Also used by the installer screen. */
export function DeviceActions({ devices, actions, empty }: { devices: Device[]; actions: Action[]; empty?: string }) {
  const { t, toast, explain } = useApp();
  const [picked, setPicked] = useState<Map<number, Device>>(new Map());
  const [action, setAction] = useState<Action | null>(null);
  const [scan, setScan] = useState(false);
  const [last, setLast] = useState("");
  const toggle = (list: Device[], on: boolean) => setPicked((old) => { const n = new Map(old); list.forEach((d) => (on ? n.set(d.id, d) : n.delete(d.id))); return n; });
  // Refreshed rows win over the copies taken when they were ticked, so buttons follow the current stage.
  const chosen = [...picked.values()].map((d) => devices.find((x) => x.id === d.id) ?? d);
  const allowed = (a: Action) => chosen.every((d) => FROM[a].includes(d.workflow_stage));
  const names: Record<Action, string> = { DISP: t("act_disp"), ACK: t("act_ack"), INS: t("act_ins"), PUL: t("act_pul"), RET: t("act_ret"), RCV: t("act_rcv") };
  const add = async (code: string) => {
    try { const { device } = await call("GET", "/devices/lookup?code=" + encodeURIComponent(code)); toggle([device], true); setLast(`✅ ${device.barcode} — ${device.model_name}`); }
    catch (e) { setLast(`❌ ${code}`); toast(`${code} — ${explain(e)}`, "error"); }
  };
  return <>
    <div className="bulk-bar"><strong>{picked.size} {t("selected_count")}</strong>
      <div className="row wrap"><button className="btn btn-outline btn-sm" onClick={() => { setLast(""); setScan(true); }}>📷 {t("scan")}</button>
        {picked.size > 0 && <>{actions.map((a) => <button key={a} className={`btn btn-${TONE[a]} btn-sm`} disabled={!allowed(a)} onClick={() => setAction(a)}>{names[a]}</button>)}
          <button className="btn btn-outline btn-sm" aria-label="✕" onClick={() => setPicked(new Map())}>✕</button></>}</div></div>
    <Table empty={empty} head={[<input type="checkbox" aria-label={t("filter_all")} checked={devices.length > 0 && devices.every((d) => picked.has(d.id))} onChange={(e) => toggle(devices, e.target.checked)} />,
      t("barcode"), t("serial"), t("model"), t("stage"), t("status"), t("assigned_to"), t("warehouse"), t("site_name"), t("last_code")]}>
      {devices.map((d) => <tr key={d.id}><td><input type="checkbox" aria-label={d.barcode} checked={picked.has(d.id)} onChange={(e) => toggle([d], e.target.checked)} /></td>
        <td className="mono"><a className="link" href={`#device/${d.id}`}><strong>{d.barcode}</strong></a></td><td className="mono">{d.serial}</td><td>{d.model_name}</td><td><Badge kind="stg" value={d.workflow_stage} /></td><td><Badge kind="st" value={d.status} /></td>
        <td>{d.assigned_name || "-"}</td><td>{d.warehouse}</td><td>{d.site_name || "-"}</td><td className="mono">{d.last_code || "-"}</td></tr>)}
    </Table>
    {scan && <Scanner last={last} onCode={add} onClose={() => setScan(false)} />}
    {action && <ActionForm title={`${names[action]} (${picked.size})`} action={action} ids={[...picked.keys()]} onClose={() => setAction(null)} onDone={() => setPicked(new Map())} />}
  </>;
}

function ActionForm({ title, action, ids, onClose, onDone }: { title: string; action: Action; ids: number[]; onClose: () => void; onDone: () => void }) {
  const { t, run } = useApp();
  const installers = useData(action === "DISP" ? "/installers" : null).data?.installers ?? [];
  const [faulty, setFaulty] = useState(false);
  return (
    <FormModal title={title} submit={t("confirm")} onClose={onClose} onSubmit={async (d) => {
      const r = await run("POST", "/workflow/action", { action, device_ids: ids, assigned_to: id(d.assigned_to), site: d.site ?? "", warehouse_id: id(d.warehouse_id), location_id: id(d.location_id), mark_faulty: faulty, fault_description: d.fault_description ?? "", notes: d.notes });
      if (r) onDone();
      return !!r;
    }}>
      {action === "DISP" && <Field label={`${t("select_installer")} *`}><select className="select" name="assigned_to" required defaultValue=""><option value="" disabled>{t("choose")}</option>{installers.map((u: any) => <option key={u.id} value={u.id}>{u.full_name} ({u.username})</option>)}</select></Field>}
      {action === "PUL" && <div className="cycle-strip">ℹ️ {t("hint_pul")}</div>}{action === "RET" && <div className="cycle-strip">ℹ️ {t("hint_ret")}</div>}
      {action === "INS" && <Text label={t("site_name")} name="site" required />}
      {action === "RCV" && <PlaceFields optional />}
      {["PUL", "RET", "RCV"].includes(action) && <><Check label={t("mark_faulty")} checked={faulty} onChange={(e) => setFaulty(e.target.checked)} />{faulty && <Text label={t("fault_description")} name="fault_description" required />}</>}
      <Text label={t("notes")} name="notes" />
    </FormModal>
  );
}
