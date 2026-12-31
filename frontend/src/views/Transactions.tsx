import { useApp, useFormat } from "../core";
import { Dates, Search, Table, usePaged } from "../ui";

const TYPES = ["REQ", "REL", "DISP", "ACK", "INS", "PUL", "RET", "RCV", "RPR", "RST", "TRF", "STK", "ADD", "ADJ", "IMP", "DEL"];

export function Transactions() {
  const { t } = useApp();
  const { time } = useFormat();
  const list = usePaged<any>("/transactions", { search: "", tx_type: "", start: "", end: "" });
  return (
    <div className="card">
      <div className="toolbar"><Search value={list.filters.search} onChange={(v) => list.set("search", v)} placeholder={t("tx_search")} />
        <select className="select" aria-label={t("tx_type")} value={list.filters.tx_type} onChange={(e) => list.set("tx_type", e.target.value)}><option value="">{t("all_types")}</option>{TYPES.map((x) => <option key={x}>{x}</option>)}</select>
        <Dates filters={list.filters} set={list.set} /></div>
      <Table head={[t("tx_code"), t("tx_type"), t("serial"), t("model"), t("item_name"), t("warehouse"), t("from_to"), t("notes"), t("user"), t("time")]}>
        {list.rows.map((x) => <tr key={x.id}><td className="mono"><strong>{x.tx_code}</strong></td><td><span className="badge b-blue">{x.tx_type}</span></td><td className="mono">{x.serial || x.barcode || "-"}</td><td>{x.model_name}</td>
          <td>{x.item_name} {x.quantity > 1 && <strong>(x{x.quantity})</strong>}</td><td>{x.warehouse_name}</td><td className="mono">{x.from_state} → {x.to_state}</td><td className="card-sub">{x.notes}</td><td>{x.username}</td><td>{time(x.created_at)}</td></tr>)}
      </Table>{list.pager}
    </div>
  );
}
