import { useState } from "react";
import { query, useApp, useData } from "../core";
import type { Key } from "../i18n";
import { PrintSheet } from "../print";
import { Dates, Table, Tabs, useLabel } from "../ui";

type Name = "consumption" | "faults" | "custody";

export function Reports() {
  const { t, lang } = useApp();
  const label = useLabel();
  const [name, setName] = useState<Name>("consumption");
  const [dates, setDates] = useState<Record<string, string>>({ start: "", end: "" });
  const params = name === "custody" ? {} : dates;
  const { data } = useData(`/reports/${name}${query(params)}`);
  const columns: string[] = data?.columns ?? [];
  const show = (c: string, v: any) => (c === "kind" ? t(v === "device" ? "device_kind" : "item_kind") : c === "stage" ? label("stg", v ?? "") : v || (v === 0 ? 0 : "-"));
  const table = <Table head={columns.map((c) => t(`col_${c}` as Key))}>{(data?.rows ?? []).map((r: any, i: number) => <tr key={i}>{columns.map((c) => <td key={c}>{show(c, r[c])}</td>)}</tr>)}</Table>;
  const title = t(`rep_${name}`);
  return (
    <div className="card">
      <Tabs<Name> value={name} onChange={setName} tabs={[["consumption", t("rep_consumption")], ["faults", t("rep_faults")], ["custody", t("rep_custody")]]} />
      <div className="toolbar">{name !== "custody" && <Dates filters={dates} set={(k, v) => setDates((d) => ({ ...d, [k]: v }))} />}<span className="grow" />
        <a className="btn btn-success btn-sm" download href={`/api/reports/${name}/export.xlsx${query({ ...params, lang })}`}>⬇ {t("export_excel")}</a><button className="btn btn-outline btn-sm" onClick={() => window.print()}>🖨️ {t("print")}</button></div>
      {table}
      <PrintSheet><h2>{title}</h2><p>{[params.start, params.end].filter(Boolean).join(" → ")}</p>{table}</PrintSheet>
    </div>
  );
}
