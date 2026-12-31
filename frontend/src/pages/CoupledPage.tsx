import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { CoupledInputsView } from "../components/CoupledInputsView";
import { CoupledRuns } from "../components/CoupledRuns";
import { CoupledTable, isLive } from "../components/CoupledTable";
import { ScriptEditor } from "../components/ScriptEditor";
import type { CoupledName, CoupledRunMode, JobOut } from "../types";

const POLL_MS = 2000;

/** Coupled ETFs: get the last closes, pick each fund's parent fit, run the ones that are ready. Below the table, the
 *  open fund's calls, parent expiries, script and past runs. Funds are coupled to a parent in Underlyings. */
export function CoupledPage() {
  const [funds, setFunds] = useState<CoupledName[] | null>(null);
  const [picked, setPicked] = useState<Record<string, string>>({});       // fund -> the parent fit chosen (else its newest)
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState("");
  const [jobs, setJobs] = useState<JobOut[]>([]);
  const [dirty, setDirty] = useState(false);
  const [saves, setSaves] = useState(0);
  const [error, setError] = useState("");
  const fail = useCallback((e: unknown) => setError((e as Error).message), []);

  const loadJobs = useCallback(() => api.jobs().then((all) => setJobs(all.filter((j) => j.kind === "closes" || j.kind === "fit")), fail), [fail]);
  useEffect(() => { loadJobs(); }, [loadJobs]);

  const names = new Set(funds?.map((f) => f.name));
  const mine = jobs.filter((j) => j.kind === "closes" || names.has(j.name));
  const running = mine.filter(isLive).map((j) => j.id).join();
  useEffect(() => {
    if (!running) return;
    const t = setInterval(loadJobs, POLL_MS);
    return () => clearInterval(t);
  }, [running, loadJobs]);

  // Read the funds at first, and again when a job starts or ends, a parent fit is picked or a script is saved.
  useEffect(() => {
    let on = true;
    (async () => {
      const all = await api.coupledNames();
      const got = await Promise.all(all.map((f) => (picked[f.name] && picked[f.name] !== f.parent_ts ? api.coupledInputs(f.name, picked[f.name]) : f)));
      if (!on) return;
      setFunds(got);
      setOpen((o) => (all.some((f) => f.name === o) ? o : all[0]?.name ?? ""));
    })().catch(fail);
    return () => { on = false; };
  }, [picked, running, saves, fail]);

  const newest = (test: (j: JobOut) => boolean) => mine.filter(test).sort((a, b) => b.id - a.id)[0] as JobOut | undefined;
  const jobOf = (name: string) => newest((j) => j.kind === "fit" && j.name === name);
  const closes = newest((j) => j.kind === "closes");
  const queue = (start: Promise<unknown>) => { setError(""); return start.then(loadJobs, fail); };
  const run = (which: CoupledName[], mode: CoupledRunMode) =>
    queue(Promise.all(which.map((f) => api.runCoupled(f.name, mode, f.parent_ts))));

  const cur = funds?.find((f) => f.name === open);
  const chosen = funds?.filter((f) => ticked.has(f.name) && f.holds.length === 0 && !isLive(jobOf(f.name))) ?? [];
  const tick = (which: string[], on: boolean) => setTicked((was) => {
    const now = new Set(was);
    which.forEach((n) => (on ? now.add(n) : now.delete(n)));
    return now;
  });
  const show = (name: string) => {
    if (name !== open && (!dirty || window.confirm(`Drop the unsaved changes to ${open}'s script?`))) setOpen(name);
  };
  return (
    <div className="side-stack">
      <div className="panel">
        <div className="names-bar">
          <button type="button" className="btn-secondary" disabled={!funds?.length || isLive(closes)} onClick={() => queue(api.getCloses())}
            title="The last closing prices of every fund and its parent, from LSEG">{isLive(closes) ? "Getting closes…" : "Get closes"}</button>
          <button type="button" className="btn" disabled={chosen.length === 0 || dirty} onClick={() => run(chosen, "latest").then(() => setTicked(new Set()))}
            title={dirty ? "Save or revert the script first" : "Run the ticked funds, one after the other, and store their surfaces"}>
            Run{chosen.length > 0 ? ` ${chosen.length}` : ""}</button>
          <span className="spacer" />
          {dirty && <span className="warn-text">Save or revert the script before running.</span>}
          {closes?.status === "done" && !!closes.closes_missing?.length && <span className="warn-text">LSEG gave no last close for {closes.closes_missing.join(", ")}.</span>}
        </div>
        {(error || closes?.status === "failed") && <div className="curve-msg error-text coupled-msg">{error || `Getting closes failed: ${closes?.error}`}</div>}
        {!funds ? <div className="muted empty">Loading…</div>
          : funds.length === 0 ? <div className="muted empty">No coupled names yet. In Underlyings, open a name (▾) and set “Coupled to”.</div>
          : <CoupledTable funds={funds} ticked={ticked} open={open} jobOf={jobOf} onTick={tick} onOpen={show}
              onParentFit={(name, ts) => setPicked((p) => ({ ...p, [name]: ts }))} />}
      </div>

      {cur && (
        <>
          <div className="names-bar coupled-open">
            <h1>{cur.name}</h1>
            <span className="spacer" />
            <button type="button" className="btn-secondary" disabled={cur.holds.length > 0 || dirty || isLive(jobOf(cur.name))} onClick={() => run([cur], "preview")}
              title="Run it without storing the surface: only the run below changes">Preview</button>
          </div>
          <CoupledInputsView f={cur} />
          <ScriptEditor key={cur.name} name={cur.name} onSaved={() => setSaves((n) => n + 1)} onDirty={setDirty} />
          <CoupledRuns key={`${cur.name} runs`} f={cur} />
        </>
      )}
    </div>
  );
}
