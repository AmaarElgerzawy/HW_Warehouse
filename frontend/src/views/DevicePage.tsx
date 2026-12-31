import { useRef, useState } from "react";
import { useApp, useData, useFormat } from "../core";
import { LabelsModal } from "../print";
import { Badge, Confirm, Field, FormModal, Kpi, Loading, Table, Text, useLabel, type Device } from "../ui";

const KINDS = ["fault", "install", "other"] as const;

/** Shrink a phone photo before upload. Also strips its location data. */
async function shrink(file: File): Promise<string> {
  const image = await createImageBitmap(file);
  const scale = Math.min(1, 1600 / Math.max(image.width, image.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(image.width * scale);
  canvas.height = Math.round(image.height * scale);
  canvas.getContext("2d")!.drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.82).split(",")[1];
}

export function DevicePage({ id }: { id: number }) {
  const { t, can, run, toast } = useApp();
  const { time } = useFormat();
  const label = useLabel();
  const { data, error } = useData<{ device: Device; history: any[]; photos: any[]; summary: Record<string, number> }>(`/devices/${id}`);
  const file = useRef<HTMLInputElement>(null);
  const [dialog, setDialog] = useState<"labels" | "photo" | null>(null);
  const [delPhoto, setDelPhoto] = useState<number | null>(null);
  if (!data) return <Loading error={error} />;
  const d = data.device;
  const facts: [string, React.ReactNode][] = [
    [t("serial"), <span className="mono">{d.serial}</span>], [t("model"), d.model_name], [t("item_name"), d.item_name || "-"], [t("warehouse"), d.warehouse], [t("location"), d.location || "-"],
    [t("site_name"), d.site_name || "-"], [t("assigned_to"), d.assigned_name || "-"], [t("ios_version"), d.ios_version || "-"], [t("fault_description"), d.fault_description || "-"], [t("notes"), d.notes || "-"],
  ];
  const state = (s: string) => { const st = label("st", s); return st !== s ? st : label("stg", s); };
  return <>
    <div className="card">
      <div className="card-header">
        <div className="row wrap"><button className="btn btn-outline btn-sm" onClick={() => history.back()}>{t("back")}</button><strong className="mono" style={{ fontSize: 18 }}>{d.barcode}</strong><Badge kind="st" value={d.status} /><Badge kind="stg" value={d.workflow_stage} /></div>
        <button className="btn btn-primary btn-sm" onClick={() => setDialog("labels")}>🏷️ {t("print_labels")}</button>
      </div>
      <div className="facts">{facts.map(([k, v]) => <div key={k}><small>{k}</small>{v}</div>)}</div>
    </div>
    <div className="kpi-grid"><Kpi label={t("installs")} value={data.summary.installs} tone="info" /><Kpi label={t("faults")} value={data.summary.faults} tone="danger" /><Kpi label={t("repairs")} value={data.summary.repairs} tone="success" /></div>
    <div className="card">
      <div className="card-header"><span className="card-title">🖼️ {t("photos")}</span><button className="btn btn-primary btn-sm" onClick={() => setDialog("photo")}>+ {t("add_photo")}</button></div>
      {data.photos.length ? <div className="photo-grid">{data.photos.map((p) => <figure key={p.id}>
        <a href={`/api/photos/${p.id}`} target="_blank" rel="noreferrer"><img src={`/api/photos/${p.id}`} alt={p.caption || t(`photo_${p.kind}` as "photo_fault")} loading="lazy" /></a>
        <figcaption className="card-sub"><span className="badge b-gray">{t(`photo_${p.kind}` as "photo_fault")}</span> {p.caption}<br />{p.uploaded_by} — {time(p.created_at)}
          {can("inventory") && <button className="btn btn-outline btn-sm" aria-label={t("delete")} onClick={() => setDelPhoto(p.id)}>🗑</button>}</figcaption></figure>)}</div> : <p className="empty">{t("no_photos")}</p>}
    </div>
    <div className="card">
      <div className="card-header"><span className="card-title">🧾 {t("history")}</span></div>
      <Table head={[t("time"), t("tx_code"), t("tx_type"), t("from_to"), t("nav_requests"), t("warehouse"), t("user"), t("notes")]}>
        {data.history.map((h) => <tr key={h.id}><td>{time(h.created_at)}</td><td className="mono">{h.tx_code}</td><td><span className={`badge ${h.is_fault ? "b-red" : "b-blue"}`}>{h.tx_type}</span></td>
          <td>{state(h.from_state)} → {state(h.to_state)}</td><td className="mono">{h.req_code ?? "-"}</td><td>{h.warehouse_name}</td><td>{h.username}</td><td className="card-sub">{h.notes}</td></tr>)}
      </Table>
    </div>
    {dialog === "labels" && <LabelsModal devices={[d]} onClose={() => setDialog(null)} />}
    {delPhoto && <Confirm title={t("delete")} text={t("confirm_delete")} onClose={() => setDelPhoto(null)} onYes={() => run("DELETE", `/photos/${delPhoto}`)} />}
    {dialog === "photo" && <FormModal title={t("add_photo")} onClose={() => setDialog(null)} onSubmit={async (f) => {
      const picked = file.current?.files?.[0];
      if (!picked) return false;
      let encoded: string;
      try { encoded = await shrink(picked); } catch { toast(t("err_bad_photo"), "error"); return false; }
      return !!(await run("POST", `/devices/${id}/photos`, { kind: f.kind, caption: f.caption, data: encoded }));
    }}>
      <Field label={`${t("photos")} *`}><input ref={file} className="input" type="file" accept="image/*" required /></Field>
      <Field label={t("tx_type")}><select className="select" name="kind" defaultValue={d.workflow_stage === "INSTALLED" ? "install" : "fault"}>{KINDS.map((k) => <option key={k} value={k}>{t(`photo_${k}`)}</option>)}</select></Field>
      <Text label={t("caption")} name="caption" />
    </FormModal>}
  </>;
}
