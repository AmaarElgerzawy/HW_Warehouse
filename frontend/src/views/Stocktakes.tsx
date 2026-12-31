import { useState } from "react";
import { call, useApp, useData, useFormat } from "../core";
import { Scanner } from "../scanner";
import { Badge, Confirm, FormModal, id, Kpi, Loading, PlaceFields, Table } from "../ui";

export function Stocktakes() {
  const { t, run } = useApp();
  const { time } = useFormat();
  const [open, setOpen] = useState<number | null>(null);
  const [starting, setStarting] = useState(false);
  const list = useData("/stocktakes").data?.stocktakes ?? [];
  if (open) return <Count id={open} onBack={() => setOpen(null)} />;
  return (
    <div className="card">
      <div className="card-header"><span className="card-title">📋 {t("nav_stocktake")}</span><button className="btn btn-primary btn-sm" onClick={() => setStarting(true)}>+ {t("start_stocktake")}</button></div>
      <Table head={[t("tx_code"), t("warehouse"), t("status"), t("started_by"), t("time"), t("actions")]}>
        {list.map((s: any) => <tr key={s.id}><td className="mono"><strong>{s.code}</strong></td><td>{s.warehouse}</td><td><Badge kind="stk" value={s.status} /></td><td>{s.created_by}</td><td>{time(s.created_at)}</td>
          <td>{s.status !== "cancelled" && <button className="btn btn-outline btn-sm" onClick={() => setOpen(s.id)}>{t("details")}</button>}</td></tr>)}
      </Table>
      {starting && <FormModal title={t("start_stocktake")} submit={t("confirm")} onClose={() => setStarting(false)} onSubmit={async (d) => { const r = await run("POST", "/stocktakes", { warehouse_id: id(d.warehouse_id) }); if (r) setOpen(r.id); return !!r; }}><PlaceFields noLocation /></FormModal>}
    </div>
  );
}

function Count({ id: sid, onBack }: { id: number; onBack: () => void }) {
  const { t, run, toast, explain, refresh } = useApp();
  const { data, error } = useData(`/stocktakes/${sid}`);
  const [code, setCode] = useState("");
  const [camera, setCamera] = useState(false);
  const [last, setLast] = useState("");
  const [ask, setAsk] = useState<"apply" | "close" | "cancel" | null>(null);
  if (!data) return <Loading error={error} />;
  const { stocktake: st, result: r } = data;
  const open = st.status === "open";
  const names: Record<string, string> = { matched: `✅ ${t("matched")}`, unexpected: `⚠️ ${t("unexpected")}`, unknown: `❌ ${t("unknown_codes")}` };
  const scan = async (value: string) => {
    if (!value.trim()) return;
    try { const x = await call("POST", `/stocktakes/${sid}/scan`, { code: value }); setLast(`${names[x.result]}: ${x.code} ${x.model}${x.repeated ? ` (${t("repeated")})` : ""}`); refresh(); }
    catch (e) { toast(explain(e), "error"); }
  };
  const save = async (item: any, value: string) => {
    if (value === "" || Number(value) === item.counted) return;
    try { await call("PUT", `/stocktakes/${sid}/count`, { item_id: item.id, counted: Number(value) }); refresh(); } catch (e) { toast(explain(e), "error"); }
  };
  const devices = (title: string, rows: any[]) => <div className="card"><div className="card-header"><span className="card-title">{title} ({rows.length})</span></div>
    <Table head={[t("barcode"), t("serial"), t("model"), t("stage"), t("warehouse")]}>{rows.map((d) => <tr key={d.id}><td className="mono">{d.barcode}</td><td className="mono">{d.serial}</td><td>{d.model_name}</td><td><Badge kind="stg" value={d.workflow_stage} /></td><td>{d.warehouse}</td></tr>)}</Table></div>;
  return <>
    <div className="card">
      <div className="card-header"><div className="row wrap"><button className="btn btn-outline btn-sm" onClick={onBack}>{t("back")}</button><strong className="mono">{st.code}</strong><span>{st.warehouse}</span><Badge kind="stk" value={st.status} />
        {st.status === "closed" && <span className="badge b-gray">{r.applied ? t("applied") : t("not_applied")}</span>}</div>
        {open && <div className="row wrap"><button className="btn btn-success btn-sm" onClick={() => setAsk("apply")}>{t("close_apply")}</button><button className="btn btn-outline btn-sm" onClick={() => setAsk("close")}>{t("close_only")}</button><button className="btn btn-danger btn-sm" onClick={() => setAsk("cancel")}>{t("cancel_stocktake")}</button></div>}</div>
      {open && <form className="row" onSubmit={(e) => { e.preventDefault(); scan(code); setCode(""); }}><input className="input mono grow" autoFocus aria-label={t("scan_or_type")} placeholder={t("scan_or_type")} value={code} onChange={(e) => setCode(e.target.value)} />
        <button type="button" className="btn btn-primary" onClick={() => setCamera(true)}>📷 {t("scan")}</button></form>}
      {last && <p role="status" style={{ marginTop: 10, fontWeight: 700 }}>{last}</p>}
    </div>
    {r && <>
      <div className="kpi-grid"><Kpi label={t("expected")} value={r.expected_devices} tone="primary" /><Kpi label={t("matched")} value={r.matched} tone="success" /><Kpi label={t("missing")} value={r.missing.length} tone="danger" /><Kpi label={t("unexpected")} value={r.unexpected.length} tone="warning" /></div>
      <div className="card"><div className="card-header"><span className="card-title">📦 {t("nav_other")}</span></div>
        <Table head={[t("item_name"), t("sku"), t("expected"), t("counted"), t("difference")]}>{r.items.map((i: any) => <tr key={i.id}><td><strong>{i.name}</strong></td><td className="mono">{i.sku || "-"}</td>
          <td>{i.expected} {i.unit}{i.held > 0 && <div className="card-sub">{i.held} {t("held_note")}</div>}</td>
          <td>{open ? <input className="input" style={{ width: 100 }} type="number" min={0} aria-label={`${t("counted")} ${i.name}`} key={i.counted} defaultValue={i.counted ?? ""} onBlur={(e) => save(i, e.target.value)} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()} /> : i.counted ?? "-"}</td>
          <td>{i.difference === null ? "-" : <strong className={i.difference ? "text-danger" : "text-success"}>{i.difference > 0 ? "+" : ""}{i.difference}</strong>}</td></tr>)}</Table></div>
      {devices(t("missing"), r.missing)}{devices(t("unexpected"), r.unexpected)}
      {r.unknown.length > 0 && <div className="card"><div className="card-title">{t("unknown_codes")}</div><p className="mono">{r.unknown.join(" , ")}</p></div>}
    </>}
    {camera && <Scanner last={last} onCode={scan} onClose={() => setCamera(false)} />}
    {ask && <Confirm title={t(ask === "apply" ? "close_apply" : ask === "close" ? "close_only" : "cancel_stocktake")} text={t(ask === "apply" ? "close_apply_msg" : ask === "close" ? "close_only_msg" : "cancel_stocktake_msg")} tone={ask === "cancel" ? "danger" : "primary"} onClose={() => setAsk(null)}
      onYes={async () => { const x = await (ask === "cancel" ? run("POST", `/stocktakes/${sid}/cancel`) : run("POST", `/stocktakes/${sid}/close`, { apply: ask === "apply" })); if (x && ask === "cancel") onBack(); return x; }} />}
  </>;
}
