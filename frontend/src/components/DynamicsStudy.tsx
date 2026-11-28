import { type ReactNode, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { fmtTs } from "../lib/format";
import { type TimeWindow, WINDOW_PRESETS, type WindowPreset, windowBounds } from "../lib/paramHistory";
import type { DynamicsMark, DynamicsRow, NameOut } from "../types";
import { Seg } from "./Seg";

interface Props {
  names: NameOut[];
  viewSwitch: ReactNode;
  active: boolean;                 // on screen: re-read the marks each time it comes into view
}

const COEFS: { key: "lam_a" | "del_a" | "lam_s" | "nu_c" | "nu_p"; label: string; eq: string; d: number }[] = [
  { key: "lam_a", label: "λa", eq: "Δa ∋ λa·s·u", d: 3 },
  { key: "del_a", label: "δa", eq: "Δa ∋ δa·u²", d: 4 },
  { key: "lam_s", label: "λs", eq: "Δs = λs·(κp+κc)·u", d: 3 },
  { key: "nu_c", label: "νc", eq: "Δκc = νc·u", d: 4 },
  { key: "nu_p", label: "νp", eq: "Δκp = νp·u", d: 4 },
];
const PRESETS = WINDOW_PRESETS.filter((p) => p.value !== "1D");      // a day is too few moves for a regression
const day = (ts: string | null | undefined) => (ts ? ts.slice(0, 10) : "");
const daysBefore = (d: string, n: number) => new Date(Date.parse(d) - n * 864e5).toISOString().slice(0, 10);
const byGroup = <T extends DynamicsRow>(rows: T[]) =>               // alphabetical, the pooled fallback last
  [...rows].sort((a, b) => Number(a.group_name === "ALL") - Number(b.group_name === "ALL") || a.group_name.localeCompare(b.group_name));

/** The smile-dynamics coefficients: every group's current mark, a trial regression over any window, and saving it. */
export function DynamicsStudy({ names, viewSwitch, active }: Props) {
  const [marks, setMarks] = useState<DynamicsMark[] | null>(null);
  const [win, setWin] = useState<TimeWindow>({ preset: "all", from: "", to: "" });
  const [pMax, setPMax] = useState("0.01");
  const [trial, setTrial] = useState<{ rows: DynamicsRow[]; label: string } | null>(null);
  const [keep, setKeep] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<"" | "run" | "save">("");
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);

  useEffect(() => {
    if (active) api.dynamics().then(setMarks, (e: Error) => { setMarks([]); setMsg({ text: e.message, error: true }); });
  }, [active]);

  // Presets count back from the newest snapshot of any name, as the other Lab windows do per name.
  const latest = useMemo(() => names.map((n) => n.last_snapshot_ts ?? "").reduce((a, b) => (b > a ? b : a), ""), [names]);
  const { start, end } = windowBounds(win, latest || null);
  const setPreset = (preset: WindowPreset) => setWin((w) => (preset !== "custom" || w.from ? { ...w, preset }
    : { preset, from: daysBefore(day(latest) || new Date().toISOString().slice(0, 10), 14), to: day(latest) }));
  const p = Number(pMax);
  const pOk = Number.isFinite(p) && p > 0 && p < 1;

  const run = () => {
    setBusy("run"); setMsg(null);
    const label = `${start ? day(start) : "first snapshot"} → ${end ? day(end) : "latest"} · p ≤ ${p}`;
    api.estimateDynamics({ start, end, p_max: p }).then(
      (rows) => {
        setTrial({ rows: byGroup(rows), label });
        setKeep(new Set(rows.map((r) => r.group_name)));
        if (!rows.length) setMsg({ text: "No group had enough moves in this window (300 changes over 15 half-hour buckets). Widen it." });
      },
      (e: Error) => setMsg({ text: e.message, error: true }),
    ).finally(() => setBusy(""));
  };

  const save = () => {
    if (!trial) return;
    const rows = trial.rows.filter((r) => keep.has(r.group_name));
    const left = (marks ?? []).filter((m) => !keep.has(m.group_name)).map((m) => m.group_name);
    if (!window.confirm(`Save ${rows.map((r) => r.group_name).join(", ")} from ${trial.label} as the current mark?`
      + (left.length ? `\n\n${left.join(", ")} keep their current marks.` : "")
      + "\n\nPlots and the Lab use the new numbers at once; older marks stay in the table but the console has no undo.")) return;
    setBusy("save"); setMsg(null);
    api.saveDynamics(rows).then(
      (m) => { setMarks(m); setMsg({ text: `Saved ${rows.length} group${rows.length === 1 ? "" : "s"} as the current mark.` }); },
      (e: Error) => setMsg({ text: e.message, error: true }),
    ).finally(() => setBusy(""));
  };

  const markOf = useMemo(() => new Map((marks ?? []).map((m) => [m.group_name, m])), [marks]);
  const toggle = (g: string) => setKeep((k) => { const n = new Set(k); if (n.has(g)) n.delete(g); else n.add(g); return n; });

  return (
    <>
      <div className="toolbar">
        {viewSwitch}
        <div className="field"><span className="field-label">Regression window{latest ? " (back from last snapshot)" : ""}</span>
          <div className="window-dates">
            <Seg label="Regression window" value={win.preset} onChange={setPreset} options={PRESETS} />
            {win.preset === "custom" && (
              <>
                <input type="date" aria-label="From" value={win.from} max={win.to || undefined} onChange={(e) => setWin({ ...win, from: e.target.value })} />
                <span className="muted">to</span>
                <input type="date" aria-label="To" value={win.to} min={win.from || undefined} onChange={(e) => setWin({ ...win, to: e.target.value })} />
              </>
            )}
          </div>
        </div>
        <label className="field" title="Terms are dropped one at a time, largest p first, until every remaining one has p at most this.">
          <span className="field-label">Prune p &gt;</span>
          <input className="num-input" value={pMax} onChange={(e) => setPMax(e.target.value)} aria-label="Prune p-value" />
        </label>
        <div className="field"><span className="field-label">&nbsp;</span>
          <button className="btn" onClick={run} disabled={!!busy || !pOk}>{busy === "run" ? "Running…" : "Run regression"}</button>
        </div>
        <span className="muted toolbar-hint">Fits at today's sigmoid width only. All history takes about 20 s. A trial stores nothing until you save it.</span>
      </div>

      {msg && <div className={`note${msg.error ? " error" : ""}`}>{msg.text}</div>}

      {trial && trial.rows.length > 0 && (
        <div className="panel dyn-panel">
          <div className="panel-head dyn-head">
            <span className="no-caps">Trial · {trial.label}</span>
            <button className="btn btn-xs" onClick={save} disabled={!!busy || keep.size === 0}>
              {busy === "save" ? "Saving…" : `Save ${keep.size === trial.rows.length ? "all" : "ticked"} as current mark`}
            </button>
          </div>
          <CoefTable rows={trial.rows} compare={markOf} keep={keep} onToggle={toggle} />
          <div className="note dyn-note">Grey under each value: the current mark. Untick a group to keep its current mark.
            {(marks ?? []).some((m) => !trial.rows.some((r) => r.group_name === m.group_name))
              && " Groups missing here had too few moves in this window and keep theirs."}</div>
        </div>
      )}

      <div className="panel dyn-panel">
        <div className="panel-head dyn-head">
          <span className="no-caps">Current marks</span>
          <span className="muted no-caps">each group's newest saved row · names without their own group's row use ALL</span>
        </div>
        {marks === null ? <div className="note dyn-note">Loading…</div>
          : marks.length ? <CoefTable rows={byGroup(marks)} />
            : <div className="note dyn-note">None stored yet: run a regression and save it.</div>}
        <div className="note dyn-note">
          u = −Δln F / (a√T), the forward move in z units. Δa = λa·s·u + δa·u² · Δs = λs·(κp + κc)·u · Δκc = νc·u · Δκp = νp·u.
          Coefficients are ± their clustered standard error; "pruned" = dropped at the p cut, so 0.
        </div>
      </div>
    </>
  );
}

function CoefTable({ rows, compare, keep, onToggle }: {
  rows: (DynamicsRow & { created_ts?: string })[];
  compare?: Map<string, DynamicsMark>;
  keep?: Set<string>;
  onToggle?: (group: string) => void;
}) {
  const saved = rows.some((r) => r.created_ts);
  return (
    <div className="table-scroll">
      <table className="stats-table dyn-table">
        <thead>
          <tr>
            {onToggle && <th className="sel" />}
            <th className="grp">group</th>
            {COEFS.map((c) => <th key={c.key} title={c.eq}>{c.label}</th>)}
            <th>changes</th><th>names</th><th>window</th><th>w</th><th>p cut</th>
            {saved && <th>saved</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const was = compare?.get(r.group_name);
            return (
              <tr key={r.group_name} className={keep && !keep.has(r.group_name) ? "off" : undefined}>
                {onToggle && <td className="sel"><input type="checkbox" checked={keep!.has(r.group_name)} onChange={() => onToggle(r.group_name)}
                  aria-label={`Save ${r.group_name}`} /></td>}
                <td className="grp">{r.group_name}</td>
                {COEFS.map((c) => {
                  const se = r[`${c.key}_se` as const];
                  return (
                    <td key={c.key} className="mono">
                      {se == null ? <span className="muted">pruned</span> : <>{r[c.key].toFixed(c.d)} <span className="muted">±{se.toFixed(c.d)}</span></>}
                      {compare && <div className="dyn-was">{was ? (was[`${c.key}_se` as const] == null ? "pruned" : was[c.key].toFixed(c.d)) : "no mark"}</div>}
                    </td>
                  );
                })}
                <td className="mono">{r.n_changes ?? "—"}</td>
                <td className="mono">{r.n_names ?? "—"}</td>
                <td className="mono">{day(r.window_start)} → {day(r.window_end)}</td>
                <td className="mono">{r.smile_w ?? 0}</td>
                <td className="mono">{r.p_max ?? "—"}</td>
                {saved && <td className="mono muted">{fmtTs(r.created_ts).slice(0, 16)}</td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
