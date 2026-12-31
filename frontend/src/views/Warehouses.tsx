import { useState } from "react";
import { useApp } from "../core";
import { Check, Confirm, FormModal, Table, Text, useWarehouses, type Warehouse } from "../ui";

export function Warehouses() {
  const { t, run } = useApp();
  const list = useWarehouses();
  const [edit, setEdit] = useState<Partial<Warehouse> | null>(null);
  const [del, setDel] = useState<{ path: string; name: string } | null>(null);
  const [addTo, setAddTo] = useState<Warehouse | null>(null);
  return (
    <div className="card">
      <div className="card-header"><span className="card-title">🏬 {t("nav_warehouses")}</span><button className="btn btn-primary btn-sm" onClick={() => setEdit({ active: true })}>+ {t("add_warehouse")}</button></div>
      <Table head={[t("warehouse_name"), t("status"), t("kpi_total_devices"), t("stat_total_qty"), t("locations"), t("actions")]}>
        {list.map((w) => <tr key={w.id}><td><strong>{w.name}</strong></td><td><span className={`badge ${w.active ? "b-green" : "b-gray"}`}>{w.active ? t("usr_active") : t("usr_disabled")}</span></td><td>{w.devices}</td><td>{w.items}</td>
          <td><div className="row wrap">{w.locations.map((l) => <span key={l.id} className="badge b-gray">{l.name}&nbsp;<button className="btn btn-sm" style={{ padding: "0 3px", background: "none" }} aria-label={`${t("delete")} ${l.name}`} onClick={() => setDel({ path: `/locations/${l.id}`, name: l.name })}>✕</button></span>)}
            <button className="btn btn-outline btn-sm" onClick={() => setAddTo(w)}>+ {t("add_location")}</button></div></td>
          <td><div className="row"><button className="btn btn-outline btn-sm" onClick={() => setEdit(w)}>{t("edit")}</button><button className="btn btn-danger btn-sm" onClick={() => setDel({ path: `/warehouses/${w.id}`, name: w.name })}>{t("delete")}</button></div></td></tr>)}
      </Table>
      {edit && <FormModal title={edit.id ? t("edit_warehouse") : t("add_warehouse")} onClose={() => setEdit(null)} onSubmit={async (d) => !!(await run(edit.id ? "PUT" : "POST", edit.id ? `/warehouses/${edit.id}` : "/warehouses", { name: d.name, active: d.active === "on" }))}>
        <Text label={t("warehouse_name")} name="name" required defaultValue={edit.name} /><Check label={t("active")} name="active" defaultChecked={edit.active} /></FormModal>}
      {addTo && <FormModal title={`${t("add_location")} — ${addTo.name}`} onClose={() => setAddTo(null)} onSubmit={async (d) => !!(await run("POST", `/warehouses/${addTo.id}/locations`, d))}><Text label={t("location")} name="name" required placeholder="Rack A / Shelf 1" /></FormModal>}
      {del && <Confirm title={`${t("delete")} — ${del.name}`} text={t("confirm_delete")} onClose={() => setDel(null)} onYes={() => run("DELETE", del.path)} />}
    </div>
  );
}
