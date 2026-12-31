import { useState } from "react";
import { query, useApp, useData, useDebounced } from "../core";
import { Badge, FormModal, id, PlaceFields, Search, Table, Text, type Device } from "../ui";

type Act = "start_repair" | "return_working" | "mark_scrap";

export function Repair() {
  const { t, run } = useApp();
  const [search, setSearch] = useState("");
  const [act, setAct] = useState<{ device: Device; action: Act } | null>(null);
  const devices: Device[] = useData("/repair" + query({ search: useDebounced(search) })).data?.devices ?? [];
  const button = (device: Device, action: Act, tone: string) => <button className={`btn btn-${tone} btn-sm`} onClick={() => setAct({ device, action })}>{t(action)}</button>;
  return (
    <div className="card">
      <div className="card-header"><span className="card-title">🛠️ {t("repair_title")}</span><span className="badge b-orange">{t("repair_count")}: {devices.length}</span></div>
      <div className="toolbar"><Search value={search} onChange={setSearch} placeholder={t("repair_search")} /></div>
      <Table head={[t("barcode"), t("serial"), t("model"), t("status"), t("stage"), t("fault_description"), t("warehouse"), t("actions")]}>
        {devices.map((d) => <tr key={d.id}><td className="mono"><a className="link" href={`#device/${d.id}`}><strong>{d.barcode}</strong></a></td><td className="mono">{d.serial}</td><td>{d.model_name}</td><td><Badge kind="st" value={d.status} /></td><td><Badge kind="stg" value={d.workflow_stage} /></td>
          <td>{d.fault_description || d.notes || "-"}</td><td>{d.warehouse}</td>
          <td>{d.workflow_stage === "IN_REPAIR" && d.status !== "Damaged / Scrap" && <div className="row wrap">{d.status === "Faulty / Problem" && button(d, "start_repair", "warning")}{button(d, "return_working", "success")}{button(d, "mark_scrap", "danger")}</div>}</td></tr>)}
      </Table>
      {act && <FormModal title={`${t(act.action)} — ${act.device.barcode}`} submit={t("confirm")} tone={act.action === "mark_scrap" ? "danger" : "primary"} onClose={() => setAct(null)}
        onSubmit={async (d) => !!(await run("POST", "/repair/action", { device_id: act.device.id, action: act.action, warehouse_id: id(d.warehouse_id), fault_description: d.fault_description ?? "", notes: d.notes }))}>
        {act.action === "return_working" ? <PlaceFields optional noLocation /> : <Text label={t("fault_description")} name="fault_description" defaultValue={act.device.fault_description} />}
        <Text label={t("notes")} name="notes" />
      </FormModal>}
    </div>
  );
}
