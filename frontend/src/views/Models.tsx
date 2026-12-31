import { useState } from "react";
import { useApp, useData } from "../core";
import { Check, Choice, Confirm, FormModal, Table, Tabs, Text } from "../ui";

type Cat = "inventory" | "other";

export function Models() {
  const { t, run } = useApp();
  const [cat, setCat] = useState<Cat>("inventory");
  const [filter, setFilter] = useState<"all" | "monitored" | "low">("all");
  const [edit, setEdit] = useState<any>(null);
  const [del, setDel] = useState<any>(null);
  const { data } = useData(`/models?category_type=${cat}&filter=${filter}`);
  // While switching tabs the previous list is still loaded, so keep only rows of this tab.
  const rows = (data?.models ?? []).filter((m: any) => m.category_type === cat);
  const inv = cat === "inventory";
  return (
    <div className="card">
      <Tabs<Cat> value={cat} onChange={setCat} tabs={[["inventory", `🖧 ${t("models_inventory_tab")}`], ["other", `📦 ${t("models_other_tab")}`]]} />
      <div className="toolbar">
        <Choice value={filter} onChange={setFilter} options={[["all", t("filter_all")], ["monitored", t("filter_monitored")], ["low", t("filter_low")]]} />
        <span className="grow" /><button className="btn btn-primary btn-sm" onClick={() => setEdit({})}>+ {t("add_model")}</button>
      </div>
      <Table head={[t("model_name"), t("brand"), t("item_type"), t("current_stock"), ...(inv ? [t("kpi_total_devices"), t("kpi_in_operation")] : []), t("alert_status"), t("min_stock"), t("actions")]}>
        {rows.map((m: any) => <tr key={m.id}>
          <td><strong>{m.name}</strong><div className="card-sub">{m.description}</div></td><td>{m.brand}</td>
          <td>{m.item_type && <span className="badge b-gray">{m.item_type}</span>}</td>
          <td><strong className={m.is_low ? "text-danger" : "text-success"}>{m.current_stock}</strong></td>
          {inv && <><td>{m.total_count}</td><td>{m.in_operation}</td></>}
          <td>{!m.alert_enabled ? <span className="badge b-gray">{t("not_monitored")}</span> : m.is_low ? <span className="badge b-red">⚠️ {t("low_stock")}</span> : <span className="badge b-green">{t("monitored")}</span>}</td>
          <td className="mono">{m.alert_enabled ? m.min_stock : "-"}</td>
          <td><div className="row"><button className="btn btn-outline btn-sm" onClick={() => setEdit(m)}>{t("edit")}</button><button className="btn btn-danger btn-sm" onClick={() => setDel(m)}>{t("delete")}</button></div></td>
        </tr>)}
      </Table>
      {del && <Confirm title={`${t("delete")} — ${del.name}`} text={t("confirm_delete")} onClose={() => setDel(null)} onYes={() => run("DELETE", `/models/${del.id}`)} />}
      {edit && <FormModal title={edit.id ? t("edit_model") : t("add_model")} onClose={() => setEdit(null)} onSubmit={async (d) => {
        const body = { name: d.name, brand: d.brand, item_type: d.item_type, description: d.description, alert_enabled: d.alert_enabled === "on", min_stock: Number(d.min_stock) };
        return !!(await (edit.id ? run("PUT", `/models/${edit.id}`, body) : run("POST", "/models", { ...body, category_type: cat })));
      }}>
        <Text label={t("model_name")} name="name" required defaultValue={edit.name} />
        <div className="form-row"><Text label={t("brand")} name="brand" defaultValue={edit.brand} />
          <Text label={t("item_type")} name="item_type" defaultValue={edit.item_type} placeholder={inv ? "Router / Switch" : "Adapter / Cable / SFP"} /></div>
        <Text label={t("description")} name="description" defaultValue={edit.description} />
        <Check label={t("enable_alert")} name="alert_enabled" defaultChecked={edit.alert_enabled} />
        <Text label={t("min_stock")} name="min_stock" type="number" min={0} required defaultValue={edit.min_stock ?? 2} />
      </FormModal>}
    </div>
  );
}
