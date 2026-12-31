/** Printing: only what is inside <PrintSheet> reaches the paper (or the PDF). */
import JsBarcode from "jsbarcode";
import QRCode from "qrcode";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useApp } from "./core";
import { Choice, Modal, type Device } from "./ui";

export function PrintSheet({ children }: { children: ReactNode }) {
  return createPortal(<div className="print-sheet">{children}</div>, document.body);
}

const SIZES = { "50x30": [50, 30], "60x40": [60, 40], "40x25": [40, 25] } as const;
type Size = keyof typeof SIZES;
type Type = "barcode" | "qr";

function Label({ device, type, size }: { device: Device; type: Type; size: Size }) {
  const svg = useRef<SVGSVGElement>(null);
  const [qr, setQr] = useState("");
  const [w, h] = SIZES[size];
  useEffect(() => {
    if (type === "qr") {
      QRCode.toDataURL(device.barcode, { margin: 2, width: 320 }).then(setQr, () => setQr(""));
    } else if (svg.current) {
      // Side margins of ten bar widths: scanners need that much white to find the code.
      JsBarcode(svg.current, device.barcode, { format: "CODE128", displayValue: false, margin: 0, marginLeft: 20, marginRight: 20, height: 60, valid: () => {} });
      // Swap the fixed pixel size for a viewBox so the code scales with the label. Read from the attributes:
      // the print copy is hidden on screen, where getBBox() measures zero.
      const [width, height] = ["width", "height"].map((a) => parseFloat(svg.current!.getAttribute(a)!));
      svg.current.setAttribute("viewBox", `0 0 ${width} ${height}`);
      svg.current.removeAttribute("width");
      svg.current.removeAttribute("height");
      svg.current.setAttribute("preserveAspectRatio", "none");
    }
  }, [device.barcode, type]);
  return (
    <div className={`label ${type}`} style={{ width: `${w}mm`, height: `${h}mm` }}>
      {type === "qr" ? <img src={qr} alt="" /> : <svg ref={svg} />}
      <div className="label-text"><strong>{device.barcode}</strong><span>{device.model_name}</span><span>SN: {device.serial}</span></div>
    </div>
  );
}

export function LabelsModal({ devices, onClose }: { devices: Device[]; onClose: () => void }) {
  const { t } = useApp();
  const [type, setType] = useState<Type>("barcode");
  const [size, setSize] = useState<Size>("50x30");
  const labels = devices.map((d) => <Label key={d.id} device={d} type={type} size={size} />);
  return (
    <Modal title={`${t("print_labels")} (${devices.length})`} onClose={onClose} footer={
      <button className="btn btn-primary" onClick={() => window.print()}>🖨️ {t("print")}</button>}>
      <div className="row wrap"><span>{t("label_type")}</span><Choice options={[["barcode", "Barcode"], ["qr", "QR"]]} value={type} onChange={setType} /></div>
      <div className="row wrap"><span>{t("label_size")}</span>
        <Choice options={(Object.keys(SIZES) as Size[]).map((s) => [s, `${s} mm`])} value={size} onChange={setSize} /></div>
      <div className="label-preview">{labels.slice(0, 4)}</div>
      <style>{`@media print { @page { size: ${SIZES[size][0]}mm ${SIZES[size][1]}mm; margin: 0; } }`}</style>
      <PrintSheet>{labels}</PrintSheet>
    </Modal>
  );
}
