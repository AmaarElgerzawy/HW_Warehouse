import { useState } from "react";
import { query, useApp, useData } from "../core";
import { LabelsModal } from "../print";
import { CodeInput } from "../scanner";
import { Badge, Confirm, Field, FormModal, id, PlaceFields, Search, STAGES, statusOptions, Table, Text, useLabel, usePaged, useWarehouses, type Device } from "../ui";

export function Inventory() {
  const { t, run } = useApp();
  const label = useLabel();
  const warehouses = useWarehouses();
  const models = useData("/models?category_type=inventory").data?.models ?? [];
  const list = usePaged<Device>("/devices", { search: "", model_id: "", status: "", warehouse_id: "", stage: "" });
  const [picked, setPicked] = useState<Map<number, Device>>(new Map());
  const [edit, setEdit] = useState<Partial<Device> | null>(null);
  const [del, setDel] = useState<Device | null>(null);
  const [dialog, setDialog] = useState<"bulk" | "labels" | null>(null);
  const toggle = (devices: Device[], on: boolean) => setPicked((old) => {
    const next = new Map(old);
    devices.forEach((d) => (on ? next.set(d.id, d) : next.delete(d.id)));
    return next;
  });
  const select = (key: string, all: string, options: React.ReactNode) => (
    <select className="select" aria-label={all} value={list.filters[key]} onChange={(e) => list.set(key, e.target.value)}><option value="">{all}</option>{options}</select>);
  return (
    <div className="card">
      <div className="toolbar">
        <Search value={list.filters.search} onChange={(v) => list.set("search", v)} placeholder={t("search_inventory")} />
        {select("model_id", t("all_models"), models.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>))}
        {select("status", t("all_statuses"), statusOptions(label))}
        {select("stage", t("stage"), STAGES.map((s) => <option key={s} value={s}>{label("stg", s)}</option>))}
        {select("warehouse_id", t("all_warehouses"), warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>))}
        <a className="btn btn-outline btn-sm" href={"/api/devices/export.csv" + query(list.filters)} download>⬇ {t("export_csv")}</a>
        <button className="btn btn-primary btn-sm" onClick={() => setEdit({})}>+ {t("add_device")}</button>
      </div>
      {picked.size > 0 && <div className="bulk-bar"><strong>{t("bulk_actions")}: {picked.size} {t("selected_count")}</strong>
        <div className="row wrap">
          <button className="btn btn-primary btn-sm" onClick={() => setDialog("labels")}>🏷️ {t("print_labels")}</button>
          <button className="btn btn-outline btn-sm" onClick={() => setDialog("bulk")}>{t("bulk_update_btn")}</button>
          <button className="btn btn-outline btn-sm" aria-label="✕" onClick={() => setPicked(new Map())}>✕</button>
        </div></div>}
      <Table head={[<input type="checkbox" aria-label={t("filter_all")} checked={list.rows.length > 0 && list.rows.every((d) => picked.has(d.id))} onChange={(e) => toggle(list.rows, e.target.checked)} />,
        t("barcode"), t("serial"), t("model"), t("item_name"), t("status"), t("stage"), t("warehouse"), t("location"), t("notes"), t("actions")]}>
        {list.rows.map((d) => <tr key={d.id}>
          <td><input type="checkbox" aria-label={d.barcode} checked={picked.has(d.id)} onChange={(e) => toggle([d], e.target.checked)} /></td>
          <td className="mono"><a className="link" href={`#device/${d.id}`}><strong>{d.barcode}</strong></a></td><td className="mono">{d.serial}</td><td>{d.model_name}</td><td>{d.item_name}</td>
          <td><Badge kind="st" value={d.status} /></td><td><Badge kind="stg" value={d.workflow_stage} /></td>
          <td>{d.warehouse}{d.assigned_name && <div className="card-sub">👷 {d.assigned_name}</div>}</td><td>{d.site_name || d.location}</td><td className="card-sub">{d.notes}</td>
          <td><div className="row"><button className="btn btn-outline btn-sm" onClick={() => setEdit(d)}>{t("edit")}</button><button className="btn btn-danger btn-sm" onClick={() => setDel(d)}>{t("delete")}</button></div></td>
        </tr>)}
      </Table>
      {list.pager}
      {edit && <DeviceForm device={edit} models={models} onClose={() => setEdit(null)} />}
      {del && <Confirm title={`${t("delete")} — ${del.barcode}`} text={t("confirm_delete")} onClose={() => setDel(null)}
        onYes={async () => { const r = await run("DELETE", `/devices/${del.id}`); if (r) toggle([del], false); return r; }} />}
      {dialog === "labels" && <LabelsModal devices={[...picked.values()]} onClose={() => setDialog(null)} />}
      {dialog === "bulk" && <FormModal title={`${t("bulk_update_btn")} (${picked.size})`} onClose={() => setDialog(null)} onSubmit={async (d) => {
        const r = await run("POST", "/devices/bulk", { device_ids: [...picked.keys()], status: d.status || null, warehouse_id: id(d.warehouse_id), location_id: id(d.location_id), notes: d.notes });
        if (r) setPicked(new Map());
        return !!r;
      }}>
        <Field label={t("status")}><select className="select" name="status"><option value="">—</option>{statusOptions(label)}</select></Field>
        <PlaceFields optional /><Text label={t("notes")} name="notes" />
      </FormModal>}
    </div>
  );
}

function DeviceForm({ device, models, onClose }: { device: Partial<Device>; models: any[]; onClose: () => void }) {
  const { t, run } = useApp();
  const label = useLabel();
  const [barcode, setBarcode] = useState(device.barcode ?? "");
  const [serial, setSerial] = useState(device.serial ?? "");
  return (
    <FormModal title={device.id ? t("edit_device") : t("add_device")} onClose={onClose} onSubmit={async (d) => {
      const body = { barcode, serial, model_id: id(d.model_id), item_name: d.item_name, status: d.status, warehouse_id: id(d.warehouse_id), location_id: id(d.location_id), ios_version: d.ios_version, fault_description: d.fault_description, notes: d.notes };
      return !!(await run(device.id ? "PUT" : "POST", device.id ? `/devices/${device.id}` : "/devices", body));
    }}>
      <div className="form-row"><CodeInput label={t("barcode")} value={barcode} onChange={setBarcode} required /><CodeInput label={t("serial")} value={serial} onChange={setSerial} required /></div>
      <Field label={`${t("model")} *`}><select className="select" name="model_id" required defaultValue={device.model_id ?? ""}><option value="" disabled>{t("choose")}</option>{models.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></Field>
      <div className="form-row"><Text label={t("item_name")} name="item_name" defaultValue={device.item_name} />
        <Field label={t("status")}><select className="select" name="status" defaultValue={device.status ?? "Tested / Working"}>{statusOptions(label)}</select></Field></div>
      <PlaceFields warehouseId={device.warehouse_id} locationId={device.location_id} />
      <Text label={t("ios_version")} name="ios_version" defaultValue={device.ios_version} />
      <Text label={t("fault_description")} name="fault_description" defaultValue={device.fault_description} />
      <Field label={t("notes")}><textarea className="textarea" name="notes" defaultValue={device.notes} /></Field>
    </FormModal>
  );
}
