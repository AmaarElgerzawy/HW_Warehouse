import { useApp, useData } from "../core";
import { Kpi, Loading, useLabel } from "../ui";

const COLORS: Record<string, string> = {
  "Tested / Working": "#10b981", "Under Test": "#3b82f6", "In Operation": "#6366f1",
  "Faulty / Problem": "#f59e0b", "Under Repair": "#f97316", "Damaged / Scrap": "#ef4444",
};

export function Dashboard() {
  const { t } = useApp();
  const { data, error } = useData("/dashboard");
  if (!data) return <Loading error={error} />;
  const k = data.kpis;
  return <>
    {data.alerts.length > 0 && <div className="alert-banner">
      <h4>⚠️ {t("low_stock_banner")} ({data.alerts.length})</h4><p>{t("low_stock_desc")}</p>
      <div className="alert-pills">{data.alerts.map((a: any) => (
        <span key={a.kind + a.id} className={`alert-pill ${a.severity === "critical" ? "critical" : ""}`}>{a.name}: {a.current} / min {a.min_stock}</span>))}</div>
    </div>}
    <div className="kpi-grid">
      <Kpi label={t("kpi_total_devices")} value={k.total_devices} tone="primary" />
      <Kpi label={t("kpi_models")} value={k.total_models} />
      <Kpi label={t("kpi_available")} value={k.available_store} tone="success" />
      <Kpi label={t("kpi_in_operation")} value={k.in_operation} tone="info" />
      <Kpi label={t("kpi_faulty")} value={k.faulty_repair} tone="warning" />
      <Kpi label={t("kpi_alerts")} value={k.alerts_count} tone="danger" />
      {k.active_requests !== undefined && <Kpi label={t("kpi_requests")} value={k.active_requests} tone="primary" />}
    </div>
    <div className="grid-2">
      <div className="card"><div className="card-header"><span className="card-title">{t("chart_by_status")}</span></div><Donut data={data.by_status} /></div>
      <div className="card"><div className="card-header"><span className="card-title">{t("chart_by_model")}</span></div><Bars data={data.by_model} /></div>
    </div>
  </>;
}

function Donut({ data }: { data: { status: string; cnt: number }[] }) {
  const { t } = useApp();
  const label = useLabel();
  const total = data.reduce((s, d) => s + d.cnt, 0);
  if (!total) return <div className="empty-chart">{t("no_data")}</div>;
  const circle = 2 * Math.PI * 64;
  let offset = 0;
  return (
    <div className="donut-wrap">
      <svg viewBox="0 0 180 180" className="donut-svg" role="img" aria-label={t("chart_by_status")}>
        {data.map((d) => {
          const dash = (d.cnt / total) * circle;
          const arc = <circle key={d.status} cx="90" cy="90" r="64" fill="none" stroke={COLORS[d.status]} strokeWidth="22"
            strokeDasharray={`${dash} ${circle}`} strokeDashoffset={-offset} transform="rotate(-90 90 90)" />;
          offset += dash;
          return arc;
        })}
        <text x="90" y="86" textAnchor="middle" className="donut-total">{total}</text>
        <text x="90" y="106" textAnchor="middle" className="donut-sub">{t("kpi_total_devices")}</text>
      </svg>
      <div className="donut-legend">{data.map((d) => (
        <div key={d.status} className="legend-item"><span className="legend-dot" style={{ background: COLORS[d.status] }} />
          <span className="legend-label">{label("st", d.status)}</span><strong>{d.cnt}</strong><span className="legend-pct">{Math.round((d.cnt / total) * 100)}%</span></div>))}</div>
    </div>
  );
}

function Bars({ data }: { data: { name: string; total: number; available: number }[] }) {
  const { t } = useApp();
  if (!data.length) return <div className="empty-chart">{t("no_data")}</div>;
  const max = Math.max(1, ...data.map((d) => d.total));
  return <div className="bars-list">{data.map((d) => (
    <div key={d.name}>
      <div className="bar-meta"><span className="bar-name">{d.name}</span><span><span className="text-success">{d.available} {t("avail_short")}</span> / <strong>{d.total}</strong></span></div>
      <div className="bar-track"><div className="bar-fill-total" style={{ width: `${(d.total / max) * 100}%` }} /><div className="bar-fill-avail" style={{ width: `${(d.available / max) * 100}%` }} /></div>
    </div>))}</div>;
}
