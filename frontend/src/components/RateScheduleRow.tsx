import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { type Draft, filled, fromRow, normalise, sameDraft, validate } from "../lib/schedule";
import type { RateScheduleRow as Row } from "../types";
import { TimeInput } from "./TimeInput";

const RUN: Record<string, string> = { done: "taken", queued: "queued", failed: "failed", missed: "missed", skipped_busy: "skipped, already running" };

/** When each rate curve is snapped, above the names: at a shared time the curve goes first. `tick` re-reads it. */
export function RateScheduleRows({ tick, onSaved }: { tick: unknown; onSaved: () => void }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [error, setError] = useState("");
  const adopt = useCallback((fresh: Row[], saved?: number) => {
    setRows((old) => {
      const was = new Map(old.map((r) => [r.curve_id, r]));
      setDrafts((prev) => Object.fromEntries(fresh.map((r) => {
        const o = was.get(r.curve_id), d = prev[r.curve_id];      // keep times typed but not saved yet
        return [r.curve_id, o && d && r.curve_id !== saved && !sameDraft(d, fromRow(o)) ? d : fromRow(r)];
      })));
      return fresh;
    });
  }, []);
  useEffect(() => { api.rateSchedule().then((r) => adopt(r), (e: Error) => setError(e.message)); }, [tick, adopt]);

  async function save(r: Row, d: Draft) {
    setError("");
    try {
      const n = normalise(d);
      adopt(await api.saveRateSchedule(r.curve_id, { times: filled(n), days: n.days, enabled: n.enabled }), r.curve_id);
      onSaved();
    } catch (e) { setError((e as Error).message); }
  }

  if (!rows.length && !error) return null;
  return (
    <div className="rate-sched">
      {rows.map((r) => {
        const d = drafts[r.curve_id] ?? fromRow(r), { errors, warnings } = validate(d), dirty = !sameDraft(d, fromRow(r));
        const set = (next: Draft) => setDrafts((all) => ({ ...all, [r.curve_id]: next }));
        const zone = r.timezone.split("/").pop()!.replace(/_/g, " ");
        return (
          <div key={r.curve_id} className="rate-sched-row">
            <a href="#rates" className="rate-sched-name">{r.name}</a>
            <button type="button" role="switch" aria-checked={d.enabled} aria-label={`${r.name} schedule on`}
              className={`switch${d.enabled ? " on" : ""}`} onClick={() => set({ ...d, enabled: !d.enabled })} />
            <div className="times-cell">
              {d.times.map((t, i) => (
                <TimeInput key={i} value={t} changed={t !== (r.times[i] ?? "")} title={`${zone} time`} label={`${r.name} time ${i + 1} (${zone})`}
                  onChange={(v) => set({ ...d, times: d.times.map((x, j) => (j === i ? v : x)) })} />
              ))}
            </div>
            <span className="muted">{zone} · {r.days.length === 5 && !r.days.includes("Sat") && !r.days.includes("Sun") ? "Mon-Fri" : r.days.join(" ")}</span>
            {errors.length > 0 || warnings.length > 0 ? <span className="warn-text">{[...errors, ...warnings].join(". ")}</span>
              : r.last_run && <span className={r.last_run.status === "failed" || r.last_run.status === "missed" ? "warn-text" : "muted"}
                title={r.last_run.reason ?? undefined}>last: {r.last_run.local_label} {RUN[r.last_run.status]}</span>}
            {dirty && <button type="button" className="btn btn-xs" disabled={errors.length > 0} onClick={() => save(r, d)}>Save times</button>}
          </div>
        );
      })}
      {error && <div className="error-text">{error}</div>}
    </div>
  );
}
