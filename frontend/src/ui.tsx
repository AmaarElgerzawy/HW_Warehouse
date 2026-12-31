/** Shared building blocks. */
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { query, useApp, useData, useDebounced } from "./core";
import type { Key } from "./i18n";

export const STATUSES = ["Under Test", "Tested / Working", "In Operation", "Faulty / Problem", "Under Repair", "Damaged / Scrap"];
export const STAGES = ["IN_STORE", "RESERVED", "DISPATCHED", "ACKNOWLEDGED", "INSTALLED", "PULLED", "RETURNED", "IN_REPAIR", "MISSING"];

export interface Device {
  id: number; barcode: string; serial: string; model_id: number; model_name: string; item_name: string; status: string;
  workflow_stage: string; warehouse_id: number; warehouse: string; location_id: number | null; location: string;
  site_name: string; assigned_to: number | null; assigned_name: string; ios_version: string; fault_description: string;
  notes: string; last_code: string; updated_at: string;
}
export interface Warehouse {
  id: number; name: string; active: boolean; devices: number; items: number; locations: { id: number; name: string }[];
}

const COLORS: Record<string, string> = {
  "Tested / Working": "green", "Under Test": "blue", "In Operation": "indigo", "Faulty / Problem": "amber",
  "Under Repair": "orange", "Damaged / Scrap": "red",
  IN_STORE: "green", RESERVED: "amber", DISPATCHED: "blue", ACKNOWLEDGED: "indigo", INSTALLED: "indigo", PULLED: "amber",
  RETURNED: "orange", IN_REPAIR: "red", MISSING: "red",
  urgent: "red", high: "orange", normal: "blue", low: "gray",
  pending: "amber", approved: "blue", fulfilled: "green", rejected: "red", cancelled: "gray",
  active: "green", disabled: "red", open: "amber", closed: "green",
};
type Kind = "st" | "stg" | "pri" | "req" | "usr" | "stk";

export function useLabel() {
  const { t, has } = useApp();
  return (kind: Kind, value: string) => {
    const key = `${kind}_${value.toLowerCase().replace(/[^a-z]+/g, "_")}`;
    return has(key) ? t(key) : value;
  };
}
export function Badge({ kind, value }: { kind: Kind; value: string }) {
  const label = useLabel();
  return <span className={`badge b-${COLORS[value] ?? "gray"}`}>{label(kind, value)}</span>;
}

export function Modal({ title, onClose, children, footer, wide }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return createPortal(
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal-card ${wide ? "wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-header">
          <h3>{title}</h3>
          <button type="button" className="btn btn-outline btn-sm" aria-label="✕" onClick={onClose}>✕</button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

/** A form inside a dialog. `onSubmit` returns true when the dialog may close. */
export function FormModal({ title, onClose, onSubmit, children, submit, tone = "primary", wide }: {
  title: string; onClose: () => void; onSubmit: (data: Record<string, string>) => Promise<boolean>; children?: ReactNode;
  submit?: string; tone?: "primary" | "danger" | "success"; wide?: boolean;
}) {
  const { t } = useApp();
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const data = Object.fromEntries([...new FormData(e.currentTarget)].map(([k, v]) => [k, String(v)]));
    if (await onSubmit(data)) onClose();
  };
  return (
    <Modal title={title} onClose={onClose} wide={wide} footer={<>
      <button type="button" className="btn btn-outline" onClick={onClose}>{t("close")}</button>
      <button className={`btn btn-${tone}`} form="modal-form">{submit ?? t("save")}</button>
    </>}>
      <form id="modal-form" className="stack" onSubmit={send}>{children}</form>
    </Modal>
  );
}

export function Confirm({ title, text, onYes, onClose, tone = "danger" }: {
  title: string; text: string; onYes: () => Promise<unknown>; onClose: () => void; tone?: "danger" | "primary";
}) {
  const { t } = useApp();
  return (
    <FormModal title={title} onClose={onClose} tone={tone} submit={t("confirm")} onSubmit={async () => (await onYes()) !== null}>
      <p style={{ lineHeight: 1.7 }}>{text}</p>
    </FormModal>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label className="form-group"><span className="form-label">{label}</span>{children}</label>;
}
export function Text({ label, ...props }: { label: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return <Field label={props.required ? `${label} *` : label}><input className="input" {...props} /></Field>;
}
export function Check({ label, ...props }: { label: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return <label className="checkbox-row"><input type="checkbox" {...props} /><span>{label}</span></label>;
}

export function useWarehouses(): Warehouse[] {
  return useData<{ warehouses: Warehouse[] }>("/warehouses").data?.warehouses ?? [];
}

/** Warehouse picker with its locations. Submits `warehouse_id` and `location_id`. */
export function PlaceFields({ warehouseId, locationId, optional, noLocation }: {
  warehouseId?: number; locationId?: number | null; optional?: boolean; noLocation?: boolean;
}) {
  const { t } = useApp();
  const all = useWarehouses();
  const [picked, setPicked] = useState<number | "">(warehouseId ?? "");
  const usable = all.filter((w) => w.active || w.id === warehouseId);
  const current = picked || (optional ? "" : usable[0]?.id ?? "");
  const locations = all.find((w) => w.id === current)?.locations ?? [];
  if (!usable.length) return <p className="text-danger">{t("no_warehouses")}</p>;
  return (
    <div className="form-row">
      <Field label={t("warehouse")}>
        <select className="select" name="warehouse_id" value={current} onChange={(e) => setPicked(Number(e.target.value) || "")}>
          {optional && <option value="">{t("keep_warehouse")}</option>}
          {usable.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
        </select>
      </Field>
      {!noLocation && <Field label={t("location")}>
        <select className="select" name="location_id" key={`${current}-${locations.length}`} defaultValue={current === warehouseId ? locationId ?? "" : ""}>
          <option value="">—</option>
          {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
        </select>
      </Field>}
    </div>
  );
}
export const id = (v: string | undefined) => (v ? Number(v) : null);

export function Table({ head, children, empty }: { head: ReactNode[]; children: ReactNode[]; empty?: string }) {
  const { t } = useApp();
  return (
    <div className="table-wrap">
      <table>
        <thead><tr>{head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
        <tbody>{children.length ? children : <tr><td colSpan={head.length} className="empty">{empty ?? t("no_data")}</td></tr>}</tbody>
      </table>
    </div>
  );
}

export function Pager({ page, size, total, onPage }: { page: number; size: number; total: number; onPage: (p: number) => void }) {
  const { t } = useApp();
  const pages = Math.max(1, Math.ceil(total / size));
  return (
    <div className="pager">
      <span className="text-muted">{total} {t("records")}</span>
      <button className="btn btn-outline btn-sm" disabled={page <= 1} aria-label="‹" onClick={() => onPage(page - 1)}>‹</button>
      <span>{t("page")} {page} {t("of")} {pages}</span>
      <button className="btn btn-outline btn-sm" disabled={page >= pages} aria-label="›" onClick={() => onPage(page + 1)}>›</button>
    </div>
  );
}

/** Filters plus the matching page of rows. Changing a filter goes back to page one. */
export function usePaged<T>(path: string, initial: Record<string, string>) {
  const [filters, setFilters] = useState(initial);
  const [page, setPage] = useState(1);
  const settled = useDebounced(filters);
  const { data, error } = useData<{ rows: T[]; total: number; size: number }>(path + query({ ...settled, page }));
  const set = (key: string, value: string) => { setFilters((f) => ({ ...f, [key]: value })); setPage(1); };
  // Deleting the last row of the last page would otherwise leave an empty page.
  useEffect(() => { if (data && !data.rows.length && page > 1) setPage(Math.max(1, Math.ceil(data.total / data.size))); }, [data, page]);
  const pager = data && <Pager page={page} size={data.size} total={data.total} onPage={setPage} />;
  return { filters, settled, set, rows: data?.rows ?? [], total: data?.total ?? 0, loaded: !!data, error, pager };
}

export function Search({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return <input className="input search-input" type="search" value={value} placeholder={placeholder} aria-label={placeholder} onChange={(e) => onChange(e.target.value)} />;
}
export function Dates({ filters, set }: { filters: Record<string, string>; set: (k: string, v: string) => void }) {
  const { t } = useApp();
  return <>{(["start", "end"] as const).map((k) => (
    <label key={k} className="row date-filter">{t(k === "start" ? "from_date" : "to_date")}
      <input className="input" type="date" value={filters[k]} onChange={(e) => set(k, e.target.value)} />
    </label>))}</>;
}

export function Kpi({ label, value, tone = "" }: { label: string; value: number; tone?: string }) {
  return <div className={`kpi-card ${tone}`}><span className="kpi-label">{label}</span><span className="kpi-value">{value}</span></div>;
}
export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: [T, string][]; value: T; onChange: (v: T) => void }) {
  return <div className="tabs" role="tablist">{tabs.map(([k, label]) => (
    <button key={k} role="tab" aria-selected={value === k} className={`tab-btn ${value === k ? "active" : ""}`} onClick={() => onChange(k)}>{label}</button>))}</div>;
}
export function Choice<T extends string>({ options, value, onChange }: { options: [T, string][]; value: T; onChange: (v: T) => void }) {
  return <div className="row wrap">{options.map(([k, label]) => (
    <button key={k} className={`btn btn-sm ${value === k ? "btn-primary" : "btn-outline"}`} aria-pressed={value === k} onClick={() => onChange(k)}>{label}</button>))}</div>;
}
export function Loading({ error }: { error: string }) {
  const { t } = useApp();
  return <div className="card empty">{error || t("loading")}</div>;
}
export const statusOptions = (label: ReturnType<typeof useLabel>) => STATUSES.map((s) => <option key={s} value={s}>{label("st", s)}</option>);
export const fill = (text: string, params: Record<string, unknown>) => text.replace(/\{(\w+)\}/g, (_, k) => String(params[k] ?? "")).trim();
export type { Key };
