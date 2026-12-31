import { useState } from "react";
import { useApp, useData } from "../core";
import { Choice, type Device } from "../ui";
import { Requests } from "./Requests";
import { DeviceActions } from "./Workflow";

const GROUPS: Record<string, string[]> = { all: [], stock: ["PULLED", "ACKNOWLEDGED"], dispatched: ["DISPATCHED"], installed: ["INSTALLED"], returned: ["RETURNED"] };

export function Installer() {
  const { t, can } = useApp();
  const [group, setGroup] = useState("all");
  const all: Device[] = useData("/installer/devices").data?.devices ?? [];
  const inGroup = (g: string) => (g === "all" ? all : all.filter((d) => GROUPS[g].includes(d.workflow_stage)));
  const names: [string, string][] = [["all", t("filter_all")], ["stock", t("inst_stock_with_me")], ["dispatched", t("inst_dispatched")], ["installed", t("inst_installed")], ["returned", t("inst_returning")]];
  return <>
    {!can("requests") && <Requests />}
    <div className="card">
      <div className="card-header"><span className="card-title">🚚 {t("my_devices")} ({all.length})</span><Choice value={group} onChange={setGroup} options={names.map(([k, n]) => [k, `${n} (${inGroup(k).length})`])} /></div>
      <DeviceActions devices={inGroup(group)} actions={["ACK", "INS", "PUL", "RET"]} empty={t("no_assigned_devices")} />
    </div>
  </>;
}
