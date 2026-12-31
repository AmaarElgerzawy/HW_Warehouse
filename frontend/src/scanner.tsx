/** Camera barcode and QR reader. */
import { useEffect, useRef, useState } from "react";
import { useApp } from "./core";
import { Modal } from "./ui";

export function Scanner({ onCode, onClose, last }: { onCode: (code: string) => void; onClose: () => void; last?: string }) {
  const { t } = useApp();
  const video = useRef<HTMLVideoElement>(null);
  const [failed, setFailed] = useState(false);
  const handler = useRef(onCode);
  handler.current = onCode;

  useEffect(() => {
    let stopped = false;
    let stop = () => {};
    let previous = { code: "", at: 0 };
    // Loaded on demand: most screens never open the camera.
    import("@zxing/browser")
      .then(async ({ BrowserMultiFormatReader }) => {
        if (stopped || !video.current) return;
        const controls = await new BrowserMultiFormatReader().decodeFromConstraints(
          { video: { facingMode: { ideal: "environment" } } }, video.current, (result) => {
            const code = result?.getText().trim();
            // The camera sees the same label many times a second.
            if (!code || stopped || (code === previous.code && Date.now() - previous.at < 2500)) return;
            previous = { code, at: Date.now() };
            navigator.vibrate?.(80);
            handler.current(code);
          });
        stop = () => controls.stop();
        if (stopped) stop();
      })
      .catch(() => !stopped && setFailed(true));
    return () => { stopped = true; stop(); };
  }, []);

  return (
    <Modal title={`📷 ${t("scan")}`} onClose={onClose}>
      {failed ? <p className="text-danger">{t("camera_error")}</p> : <>
        <video ref={video} className="scanner" muted playsInline />
        <p className="text-muted" style={{ textAlign: "center" }}>{t("scan_hint")}</p>
        {last && <p role="status" style={{ textAlign: "center", fontWeight: 700 }}>{last}</p>}
      </>}
    </Modal>
  );
}

/** Text box with a camera button beside it. */
export function CodeInput({ label, value, onChange, required }: {
  label: string; value: string; onChange: (v: string) => void; required?: boolean;
}) {
  const { t } = useApp();
  const [scan, setScan] = useState(false);
  return (
    <div className="form-group">
      <span className="form-label">{label}{required && " *"}</span>
      <div className="row">
        <input className="input mono grow" aria-label={label} value={value} required={required} onChange={(e) => onChange(e.target.value)} />
        <button type="button" className="btn btn-outline" title={t("scan")} aria-label={t("scan")} onClick={() => setScan(true)}>📷</button>
      </div>
      {scan && <Scanner onClose={() => setScan(false)} onCode={(c) => { onChange(c); setScan(false); }} />}
    </div>
  );
}
