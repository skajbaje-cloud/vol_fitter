import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { fmtTs } from "../lib/format";
import type { ReportOut } from "../types";

/** The multi-expiry coupling report (a self-contained HTML page under out/coupling/<run>/), shown in a frame. */
export function CouplingPage() {
  const [reports, setReports] = useState<ReportOut[] | null>(null);
  const [run, setRun] = useState("");
  const [error, setError] = useState("");
  const [frameKey, setFrameKey] = useState(0);

  const load = useCallback(() => {
    setError("");
    api.couplingReports().then((r) => {
      setReports(r);
      setRun((cur) => (r.some((x) => x.run === cur) ? cur : r[0]?.run ?? ""));
      setFrameKey((k) => k + 1);
    }, (e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const current = reports?.find((r) => r.run === run);
  return (
    <div className="panel report-panel">
      <div className="names-bar">
        {reports && reports.length > 1 ? (
          <select aria-label="Coupling run" value={run} onChange={(e) => setRun(e.target.value)}>
            {reports.map((r) => <option key={r.run} value={r.run}>{r.run}</option>)}
          </select>
        ) : <span className="mono">{run}</span>}
        <span className="muted">{current ? `report written ${fmtTs(current.modified).slice(0, 16)}` : reports ? "" : "Loading…"}</span>
        <span className="spacer" />
        {error && <span className="error-text">{error}</span>}
        {run && <a className="btn-secondary" href={api.couplingReportUrl(run)} target="_blank" rel="noreferrer">Open in new window</a>}
        <button type="button" className="btn-secondary" onClick={load}>Refresh</button>
      </div>
      {reports?.length === 0 && (
        <div className="muted empty">No coupling report yet. Reports are read from out/coupling/&lt;run&gt;/coupling_report.html.</div>
      )}
      {run && <iframe key={`${run}-${frameKey}`} className="report-frame" title={`Coupling report ${run}`} src={api.couplingReportUrl(run)} />}
    </div>
  );
}
