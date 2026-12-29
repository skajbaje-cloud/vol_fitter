import { type KeyboardEvent, useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { CoupledSurfaceView } from "../components/CoupledSurfaceView";
import { fmtTs } from "../lib/format";
import type { CoupledName, CoupledRunMode, CoupledSurface, JobOut, ReportOut } from "../types";

const live = (j: JobOut | null) => !!j && (j.status === "queued" || j.status === "running");
const runLabel = (r: ReportOut) => `${r.run.endsWith("_preview") ? "preview" : "fit"} · ${r.run.replace("_preview", "")}`;

/** Tab in a textarea indents by four spaces instead of leaving the field. */
function indent(e: KeyboardEvent<HTMLTextAreaElement>, set: (v: string) => void) {
  if (e.key !== "Tab") return;
  e.preventDefault();
  const t = e.currentTarget, a = t.selectionStart, b = t.selectionEnd;
  set(t.value.slice(0, a) + "    " + t.value.slice(b));
  requestAnimationFrame(() => { t.selectionStart = t.selectionEnd = a + 4; });
}

/** Coupled names: edit the strategy script (Python), run it on the parent's latest fit, and see the surface it gives.
 *  A preview writes files only; Fit also stores the surface as the name's fit. Names are coupled in Underlyings. */
export function CoupledPage() {
  const [names, setNames] = useState<CoupledName[] | null>(null);
  const [name, setName] = useState("");
  const [saved, setSaved] = useState("");
  const [source, setSource] = useState("");
  const [editable, setEditable] = useState(true);
  const [path, setPath] = useState("");
  const [runs, setRuns] = useState<ReportOut[]>([]);
  const [run, setRun] = useState("");
  const [surf, setSurf] = useState<CoupledSurface | null>(null);
  const [job, setJob] = useState<JobOut | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const fail = useCallback((e: unknown) => setError((e as Error).message), []);

  useEffect(() => {
    api.coupledNames().then((n) => { setNames(n); setName((c) => (n.some((x) => x.name === c) ? c : n[0]?.name ?? "")); }, fail);
  }, [fail]);

  const loadRuns = useCallback((pick?: string) => {
    if (!name) return;
    api.coupledRuns(name).then((r) => { setRuns(r); setRun((c) => pick ?? (r.some((x) => x.run === c) ? c : r[0]?.run ?? "")); }, fail);
  }, [name, fail]);

  useEffect(() => {
    if (!name) return;
    setError(""); setNote(""); setSurf(null); setRun("");
    api.coupledScript(name).then((s) => {
      setSource(s.source); setSaved(s.exists ? s.source : ""); setEditable(s.editable); setPath(s.path);
    }, fail);
    loadRuns();
  }, [name, fail, loadRuns]);

  useEffect(() => {
    if (!name || !run) return;
    setSurf(null);
    api.coupledSurface(name, run).then(setSurf, fail);
  }, [name, run, fail]);

  // Poll the queued run; when it finishes, show its surface.
  useEffect(() => {
    if (!job || !live(job)) return;
    const t = setInterval(() => api.job(job.id).then((j) => {
      setJob(j);
      if (j.status === "failed") setError(j.error ?? "The run failed.");
      if (j.status === "done") { setNote(`Finished in ${Math.round(j.duration_sec ?? 0)}s.`); loadRuns(undefined); }
    }, fail), 2000);
    return () => clearInterval(t);
  }, [job, fail, loadRuns]);
  useEffect(() => { if (job?.status === "done" && runs[0]) setRun(runs[0].run); }, [job?.status, runs]);

  const dirty = source !== saved;
  async function save(): Promise<boolean> {
    setError(""); setNote("");
    try { const s = await api.saveCoupledScript(name, source); setSaved(s.source); setNote("Saved."); return true; } catch (e) { fail(e); return false; }
  }
  async function start(mode: CoupledRunMode) {
    if (dirty && !(await save())) return;
    setError("");
    try {
      setJob(await api.runCoupled(name, mode));
      setNote(mode === "preview" ? "Preview queued: files only, the stored fit is unchanged." : "Fit queued: stored as the name's surface when done.");
    } catch (e) { fail(e); }
  }

  const cur = names?.find((n) => n.name === name);
  const busy = live(job);
  return (
    <div className="side-stack">
      <div className="panel">
        <div className="names-bar">
          {names && names.length > 0 ? (
            <select aria-label="Coupled name" value={name} onChange={(e) => setName(e.target.value)}>
              {names.map((n) => <option key={n.name} value={n.name}>{n.name}</option>)}
            </select>
          ) : <span className="muted">{names ? "" : "Loading…"}</span>}
          {cur && <span className="muted">coupled to <span className="mono">{cur.parent_name}</span> · strategies/{cur.script}</span>}
          <span className="spacer" />
          {busy && <span className="muted">{job!.status === "queued" ? "Waiting for the fit queue…" : "Running the strategy (a few minutes)…"}</span>}
          <button type="button" className="btn-secondary" disabled={!name || busy || !editable && dirty} onClick={() => start("preview")}
            title="Run the script on the parent's latest fit; writes files only">Preview</button>
          <button type="button" className="btn" disabled={!name || busy || !editable && dirty} onClick={() => start("latest")}
            title="Run it and store the surface as this name's fit">Fit</button>
        </div>
        {names?.length === 0 && <div className="muted empty">No coupled names yet. In Underlyings, open a name (▾) and set “Coupled to”.</div>}
        {(error || note) && <div className={error ? "error-text" : "muted"}>{error || note}</div>}
      </div>

      {name && (
        <div className="panel">
          <div className="names-bar">
            <span className="panel-head">Strategy script</span>
            <span className="muted mono" title={path}>{saved ? "" : "not saved yet: a template"}{dirty && saved ? "unsaved changes" : ""}</span>
            <span className="spacer" />
            {!editable && <span className="warn-text">Read-only here: scripts can be saved only on the machine running the console.</span>}
            <button type="button" className="btn-secondary" disabled={!dirty || !saved} onClick={() => setSource(saved)}>Revert</button>
            <button type="button" className="btn-secondary" disabled={!dirty || !editable} onClick={save}>Save</button>
          </div>
          <textarea className="script-editor mono" spellCheck={false} value={source} readOnly={!editable} aria-label="Strategy script"
            rows={Math.min(40, Math.max(16, source.split("\n").length + 1))}
            onChange={(e) => setSource(e.target.value)} onKeyDown={(e) => indent(e, setSource)} />
        </div>
      )}

      {name && (
        <div className="panel">
          <div className="names-bar">
            <span className="panel-head">Runs</span>
            {runs.length > 0 ? (
              <select aria-label="Run" value={run} onChange={(e) => setRun(e.target.value)}>
                {runs.map((r) => <option key={r.run} value={r.run}>{runLabel(r)}</option>)}
              </select>
            ) : <span className="muted">none yet: Preview runs the script without storing anything.</span>}
            {surf && <span className="muted">{surf.written ? "stored as the fit" : "preview"}
              {surf.on_snapshot_ts ? ` at ${surf.name} @ ${fmtTs(surf.on_snapshot_ts).slice(0, 16)} on its div repo forward, from` : " ·"}
              {" "}{surf.parent} @ {fmtTs(surf.snapshot_ts).slice(0, 16)} · {surf.n_paths.toLocaleString()} paths · {surf.n_nodes} dates</span>}
          </div>
          {surf && surf.assumptions.length > 0 && <ul className="note gpiq-assumptions">{surf.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>}
        </div>
      )}

      {surf && <CoupledSurfaceView key={`${name}/${run}`} s={surf} />}
    </div>
  );
}
