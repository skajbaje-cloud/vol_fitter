import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { CurveSettings } from "../components/CurveSettings";
import { DiscountSpreadPanel } from "../components/DiscountSpreadPanel";
import { RateCurveChart } from "../components/RateCurveChart";
import { RateCurveTable } from "../components/RateCurveTable";
import { SOFR, fmtDay, snapLabel, snapTime, zoneName } from "../lib/rates";
import type { JobOut, RateCurve, RateCurveIn, RateSnap, RateSnapDetail } from "../types";

const live = (j: JobOut | null) => !!j && (j.status === "queued" || j.status === "running");
const plural = (n: number, s: string) => `${n} ${s}${n === 1 ? "" : "s"}`;
const isoDaysAgo = (n: number) => new Date(Date.now() - n * 864e5).toISOString().slice(0, 10);

function outcome(j: JobOut): { text: string; bad: boolean } {
  const r = j.rates;
  if (j.status === "failed" || !r) return { text: j.error ?? "The job failed.", bad: true };
  if (r.mode === "snap") return r.status === "ok" ? { text: "Snapped and stored.", bad: false } : { text: `Stored but won't be used: ${r.reason}.`, bad: true };
  const left = r.reason ? ` Left out: ${r.reason}.` : "";
  return { text: `${plural(r.n_stored, "day")} added, ${r.n_already} already there.${left}`, bad: r.status !== "ok" };
}

/** Rates: the zero curve of each currency, snapped from LSEG now or filled in from its daily history. */
export function RatesPage() {
  const [curves, setCurves] = useState<RateCurve[] | null>(null);
  const [curveId, setCurveId] = useState<number | null>(null);
  const [snaps, setSnaps] = useState<RateSnap[]>([]);
  const [shown, setShown] = useState<number | null>(null);
  const [against, setAgainst] = useState<number | null | "auto">("auto");       // "auto": the usable snap before the shown one
  const [details, setDetails] = useState<Record<number, RateSnapDetail>>({});
  const [job, setJob] = useState<JobOut | null>(null);
  const [from, setFrom] = useState(isoDaysAgo(60));
  const [adding, setAdding] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const fail = useCallback((e: unknown) => setError((e as Error).message), []);

  const loadCurves = useCallback((pick?: number) => api.rateCurves().then((cs) => {
    setCurves(cs);
    setCurveId((prev) => pick ?? (cs.some((c) => c.curve_id === prev) ? prev : cs[0]?.curve_id ?? null));
  }, fail), [fail]);
  useEffect(() => { loadCurves(); }, [loadCurves]);

  const loadSnaps = useCallback((id: number) => api.rateSnaps(id).then((s) => {
    setSnaps(s); setShown((s.find((x) => x.status === "ok") ?? s[0])?.snap_id ?? null); setAgainst("auto");
  }, fail), [fail]);
  useEffect(() => { setSnaps([]); setShown(null); setNote(null); setError(""); if (curveId != null) loadSnaps(curveId); }, [curveId, loadSnaps]);

  const i = snaps.findIndex((s) => s.snap_id === shown);
  const beforeId = against === "auto" ? (i < 0 ? null : snaps.slice(i + 1).find((s) => s.status === "ok")?.snap_id ?? null) : against;
  useEffect(() => {      // a stored snap never changes, so each is read once
    for (const id of [shown, beforeId]) if (id != null && !details[id]) api.rateSnap(id).then((d) => setDetails((m) => ({ ...m, [id]: d })), fail);
  }, [shown, beforeId, details, fail]);

  useEffect(() => {
    if (!job || !live(job)) return;
    const t = setInterval(() => api.job(job.id).then((j) => {
      if (live(j)) { setJob(j); return; }
      Promise.all([loadCurves(), curveId == null ? null : loadSnaps(curveId)]).then(() => { setJob(j); setNote(outcome(j)); });
    }, fail), 1000);
    return () => clearInterval(t);
  }, [job, curveId, fail, loadCurves, loadSnaps]);

  const run = (start: () => Promise<JobOut>) => { setError(""); setNote(null); start().then(setJob, fail); };
  async function save(c: RateCurveIn, id: number | null) {
    const out = id == null ? await api.addRateCurve(c) : await api.saveRateCurve(id, c);
    setAdding(false); await loadCurves(out.curve_id);
  }

  if (!curves) return error ? <div className="note error">{error}</div> : <div className="muted empty">Loading…</div>;
  const curve = curves.find((c) => c.curve_id === curveId) ?? null;
  if (!curve) return (
    <div className="side-stack">
      <div className="note">No rate curve yet. These settings read LSEG's SOFR zero curve; add it to start snapping.</div>
      <CurveSettings curve={null} start={SOFR} onSave={(c) => save(c, null)} />
    </div>
  );

  const zone = zoneName(curve.timezone), busy = live(job);
  const now = shown == null ? undefined : details[shown], before = beforeId == null ? undefined : details[beforeId];
  const f = curve.in_force;
  return (
    <div className="side-stack">
      <div className="panel">
        <div className="names-bar">
          <select aria-label="Curve" value={curve.curve_id} disabled={busy} onChange={(e) => setCurveId(Number(e.target.value))}>
            {curves.map((c) => <option key={c.curve_id} value={c.curve_id}>{c.name}</option>)}
          </select>
          <button type="button" className="btn" disabled={busy} onClick={() => run(() => api.snapRateCurve(curve.curve_id))}>Snap now</button>
          <span className="muted">{busy ? (job!.status === "queued" ? "Waiting for LSEG's queue…" : "Reading from LSEG…")
            : f ? `In use: ${f.source === "daily" ? `${fmtDay(f.market_ts)} close` : `${snapTime(f)} ${zone}`} · ${f.n_points} points` : "Nothing usable stored yet"}</span>
          {!busy && (curve.sessions_old ?? 0) > 1 && <span className="warn-text">{curve.sessions_old} trading days old</span>}
          <span className="spacer" />
          <button type="button" className="btn-secondary" aria-expanded={showSettings} onClick={() => { setShowSettings(!showSettings); setAdding(false); }}>Settings</button>
        </div>
        {(error || note) && <div className={`curve-msg ${error || note?.bad ? "warn-text" : "muted"}`}>{error || note?.text}</div>}
        <div className="curve-pick">
          {snaps.length > 0 && <>
            <label className="field"><span className="field-label">Curve taken, {zone} time</span>
              <select value={shown ?? ""} onChange={(e) => { setShown(Number(e.target.value)); setAgainst("auto"); }}>
                {snaps.map((s) => <option key={s.snap_id} value={s.snap_id}>{snapLabel(s)}</option>)}
              </select></label>
            <label className="field"><span className="field-label">Compare with</span>
              <select value={beforeId ?? ""} onChange={(e) => setAgainst(e.target.value ? Number(e.target.value) : null)}>
                <option value="">nothing</option>
                {snaps.filter((s) => s.snap_id !== shown && s.status === "ok").map((s) => <option key={s.snap_id} value={s.snap_id}>{snapLabel(s)}</option>)}
              </select></label>
          </>}
          <span className="spacer" />
          <label className="field"><span className="field-label">Fill in daily closes from</span>
            <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <button type="button" className="btn-secondary" disabled={busy || !from}
            onClick={() => run(() => api.backfillRateCurve(curve.curve_id, from, isoDaysAgo(0)))}
            title="Adds LSEG's daily curves that aren't stored yet">Fill in</button>
        </div>
        {now && now.status !== "ok" && <div className="curve-msg warn-text">This curve isn't used: {now.reason}.</div>}
        {now && now.points.length > 0 && <div className="chart-box">
          <RateCurveChart now={{ label: snapLabel(now), points: now.points }} before={before ? { label: snapLabel(before), points: before.points } : null} />
        </div>}
        {snaps.length === 0 && <div className="muted empty">Nothing stored yet. Snap the curve now, or fill in past days.</div>}
      </div>

      {(showSettings || adding) && (
        <>
          <CurveSettings curve={adding ? null : curve} start={{ ...SOFR, currency: "", label: "", ric_pattern: "", tenors: [] }}
            onSave={(c) => save(c, adding ? null : curve.curve_id)} onCancel={adding ? () => setAdding(false) : undefined} />
          {!adding && <button type="button" className="add-series" onClick={() => setAdding(true)}>Add another curve</button>}
        </>
      )}
      <DiscountSpreadPanel key={curve.currency} curve={curve} />
      {now && now.points.length > 0 && <div className="panel"><RateCurveTable points={now.points} before={before?.points} beforeLabel={before ? snapLabel(before) : null} /></div>}
    </div>
  );
}
