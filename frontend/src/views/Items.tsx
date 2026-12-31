import { useState } from "react";
import { query, useApp, useData, useDebounced } from "../core";
import { Check, Confirm, Field, FormModal, id, Kpi, PlaceFields, Search, Table, Text, useWarehouses } from "../ui";

type Dialog = { kind: "edit" | "restock" | "issue" | "transfer" | "delete"; item: any } | null;

export function Items() {
  const { t, run } = useApp();
  const warehouses = useWarehouses();
  const [search, setSearch] = useState("");
  const [wh, setWh] = useState("");
  const [dialog, setDialog] = useState<Dialog>(null);
  const { data } = useData("/items" + query({ search: useDebounced(search), warehouse_id: wh }));
  const items: any[] = data?.items ?? [];
  const close = () => setDialog(null);
  const item = dialog?.item;
  return <>
    <div className="kpi-grid">
      <Kpi label={t("stat_items")} value={items.length} tone="primary" /><Kpi label={t("stat_total_qty")} value={items.reduce((s, i) => s + i.quantity, 0)} tone="success" />
      <Kpi label={t("stat_monitored")} value={items.filter((i) => i.alert_enabled).length} tone="info" /><Kpi label={t("stat_alerts")} value={items.filter((i) => i.is_low).length} tone="danger" />
    </div>
    <div className="card">
      <div className="toolbar"><Search value={search} onChange={setSearch} placeholder={`${t("item_name")} / SKU...`} />
        <select className="select" aria-label={t("warehouse")} value={wh} onChange={(e) => setWh(e.target.value)}><option value="">{t("all_warehouses")}</option>{warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select>
        <button className="btn btn-primary btn-sm" onClick={() => setDialog({ kind: "edit", item: {} })}>+ {t("add_other_item")}</button></div>
      <Table head={[t("item_name"), t("model"), t("sku"), t("quantity"), t("warehouse"), t("alert_status"), t("actions")]}>
        {items.map((i) => <tr key={i.id}>
          <td><strong>{i.name}</strong><div className="card-sub">{i.notes}</div></td><td>{i.model_name}</td><td className="mono">{i.sku ?? "-"}</td>
          <td><strong className={i.is_low ? "text-danger" : "text-success"}>{i.quantity}</strong> <span className="text-muted">{i.unit}</span></td>
          <td>{i.stock.map((s: any) => <div key={s.warehouse_id}>{s.warehouse}{s.location && ` (${s.location})`}: <strong>{s.quantity}</strong></div>)}</td>
          <td>{!i.alert_enabled ? <span className="badge b-gray">{t("not_monitored")}</span> : i.is_low ? <span className="badge b-red">⚠️ ≤ {i.min_stock}</span> : <span className="badge b-green">{t("ok_stock")} (min {i.min_stock})</span>}</td>
          <td><div className="row wrap">
            <button className="btn btn-success btn-sm" onClick={() => setDialog({ kind: "restock", item: i })}>{t("restock")}</button>
            <button className="btn btn-primary btn-sm" onClick={() => setDialog({ kind: "issue", item: i })}>{t("issue_to_install")}</button>
            <button className="btn btn-outline btn-sm" onClick={() => setDialog({ kind: "transfer", item: i })}>⇄ {t("transfer")}</button>
            <button className="btn btn-outline btn-sm" onClick={() => setDialog({ kind: "edit", item: i })}>{t("edit")}</button>
            <button className="btn btn-danger btn-sm" onClick={() => setDialog({ kind: "delete", item: i })}>{t("delete")}</button></div></td>
        </tr>)}
      </Table>
    </div>
    {dialog?.kind === "edit" && <ItemForm item={item} onClose={close} />}
    {dialog?.kind === "delete" && <Confirm title={`${t("delete")} — ${item.name}`} text={t("confirm_delete")} onClose={close} onYes={() => run("DELETE", `/items/${item.id}`)} />}
    {dialog?.kind === "restock" && <FormModal title={`${t("restock")} — ${item.name}`} tone="success" submit={t("confirm")} onClose={close}
      onSubmit={async (d) => !!(await run("POST", `/items/${item.id}/restock`, { warehouse_id: id(d.warehouse_id), location_id: id(d.location_id), quantity: Number(d.quantity), notes: d.notes }))}>
      <PlaceFields /><Text label={`${t("quantity")} (${item.unit})`} name="quantity" type="number" min={1} required defaultValue={1} /><Text label={t("notes")} name="notes" />
    </FormModal>}
    {(dialog?.kind === "issue" || dialog?.kind === "transfer") && <FormModal title={`${dialog.kind === "issue" ? t("issue_to_install") : t("transfer")} — ${item.name}`} submit={t("confirm")} onClose={close}
      onSubmit={async (d) => {
        const base = { quantity: Number(d.quantity), notes: d.notes };
        return !!(await run("POST", `/items/${item.id}/${dialog.kind}`, dialog.kind === "issue" ? { ...base, warehouse_id: id(d.from) } : { ...base, from_warehouse_id: id(d.from), to_warehouse_id: id(d.to) }));
      }}>
      <Field label={t("from_warehouse")}><select className="select" name="from" required>{item.stock.filter((s: any) => s.quantity > 0).map((s: any) => <option key={s.warehouse_id} value={s.warehouse_id}>{s.warehouse} — {s.quantity}</option>)}</select></Field>
      {dialog.kind === "transfer" && <Field label={t("to_warehouse")}><select className="select" name="to" required defaultValue=""><option value="" disabled>{t("choose")}</option>{warehouses.filter((w) => w.active).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Field>}
      <Text label={`${t("quantity")} (${item.unit})`} name="quantity" type="number" min={1} required defaultValue={1} /><Text label={t("notes")} name="notes" />
    </FormModal>}
  </>;
}

function ItemForm({ item, onClose }: { item: any; onClose: () => void }) {
  const { t, run } = useApp();
  const models = useData(item.id ? null : "/models?category_type=other").data?.models ?? [];
  return (
    <FormModal title={item.id ? t("edit_other_item") : t("add_other_item")} onClose={onClose} onSubmit={async (d) => {
      const body = { name: d.name, sku: d.sku, unit: d.unit, alert_enabled: d.alert_enabled === "on", min_stock: Number(d.min_stock), notes: d.notes };
      return !!(await (item.id ? run("PUT", `/items/${item.id}`, body)
        : run("POST", "/items", { ...body, model_id: id(d.model_id), quantity: Number(d.quantity), warehouse_id: id(d.warehouse_id), location_id: id(d.location_id) })));
    }}>
      {!item.id && <Field label={`${t("model")} *`}><select className="select" name="model_id" required defaultValue=""><option value="" disabled>{t("choose")}</option>{models.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></Field>}
      <div className="form-row"><Text label={t("item_name")} name="name" required defaultValue={item.name} /><Text label={t("sku")} name="sku" defaultValue={item.sku ?? ""} /></div>
      <div className="form-row">{!item.id && <Text label={t("quantity")} name="quantity" type="number" min={0} required defaultValue={0} />}<Text label={t("unit")} name="unit" required defaultValue={item.unit ?? "PCS"} /></div>
      {!item.id && <PlaceFields />}
      <Check label={t("enable_alert")} name="alert_enabled" defaultChecked={item.alert_enabled} />
      <Text label={t("min_stock")} name="min_stock" type="number" min={0} required defaultValue={item.min_stock ?? 5} />
      <Text label={t("notes")} name="notes" defaultValue={item.notes} />
    </FormModal>
  );
}
