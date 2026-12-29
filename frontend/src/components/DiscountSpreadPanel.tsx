import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { fmtDay, markText, zoneName } from "../lib/rates";
import type { BoxOut, RateCurve, SpreadMark, SpreadPoint } from "../types";
import { BoxSpreadChart } from "./BoxSpreadChart";

const HOUSE = "OCC", DAYS_BACK = 7;              // 7 calendar days hold the last 5 trading days
interface Row { years: string; bp: string }
const toRows = (m: SpreadMark | undefined): Row[] => (m ? m.points.map((p) => ({ years: String(p.tenor_years), bp: String(+(1e4 * p.spread).toFixed(2)) })) : [{ years: "1", bp: "" }]);

/** Rows as a mark, or what is wrong with them. One row is flat, so its maturity doesn't matter. */
function parse(rows: Row[]): { points: SpreadPoint[]; problem: string } {
  const points = rows.map((r) => ({ tenor_years: rows.length === 1 ? 1 : Number(r.years), spread: Number(r.bp) / 1e4 }));
  const bad = rows.some((r) => !r.bp.trim() || !Number.isFinite(Number(r.bp))) ? "Enter a spread in bp."
    : points.some((p) => !(p.tenor_years > 0)) ? "Maturities are in years, above 0."
    : new Set(points.map((p) => p.tenor_years)).size !== points.length ? "The same maturity appears twice."
    : points.some((p) => Math.abs(p.spread) > 0.05) ? "Spreads are in bp, up to 500." : "";
  return { points: bad ? [] : points.sort((a, b) => a.tenor_years - b.tenor_years), problem: bad };
}

/** Mark the discounting spread over a currency's curve, looking at what index box spreads imply. */
export function DiscountSpreadPanel({ curve }: { curve: RateCurve }) {
  const [names, setNames] = useState<string[]>([]);
  const [name, setName] = useState("");
  const [boxes, setBoxes] = useState<BoxOut[]>([]);
  const [shown, setShown] = useState("");
  const [marks, setMarks] = useState<SpreadMark[] | null>(null);
  const [rows, setRows] = useState<Row[]>([{ years: "1", bp: "" }]);
  const [from, setFrom] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const fail = useCallback((e: unknown) => setError((e as Error).message), []);

  const adopt = useCallback((m: SpreadMark[]) => { setMarks(m); setRows(toRows(m.find((x) => x.in_force))); }, []);
  useEffect(() => { api.spreadMarks(curve.currency, HOUSE).then(adopt, fail); }, [curve.currency, adopt, fail]);
  useEffect(() => { api.boxNames().then((n) => { setNames(n); setName((p) => p || n[0] || ""); }, fail); }, [fail]);
  useEffect(() => {
    if (!name) return;
    let live = true;
    setBoxes([]); setShown(""); setError("");
    api.snapshots(name).then((all) => {
      const cut = all.length ? new Date(Date.parse(all[0]) - DAYS_BACK * 864e5) : new Date();
      return Promise.allSettled(all.filter((t) => new Date(t) > cut).map((t) => api.box(name, t)));
    }).then((got) => {
      if (!live) return;
      const ok = got.flatMap((r) => (r.status === "fulfilled" && r.value.points.length ? [r.value] : []));
      const why = got.find((r) => r.status === "rejected") as PromiseRejectedResult | undefined;
      setBoxes(ok); setShown(ok[0]?.snapshot_ts ?? "");
      if (!ok.length && why) fail(why.reason);
    }, fail);
    return () => { live = false; };
  }, [name, curve.in_force?.snap_id, fail]);

  // The first mark covers the snaps on screen; later ones start today.
  const oldest = boxes[boxes.length - 1]?.market_ts.slice(0, 10);
  useEffect(() => {
    const today = new Date().toLocaleDateString("en-CA", { timeZone: curve.timezone });
    setFrom(marks && !marks.length && oldest ? oldest : today);
  }, [marks, oldest, curve.timezone]);

  const now = boxes.find((b) => b.snapshot_ts === shown), earlier = useMemo(() => boxes.filter((b) => b.snapshot_ts < shown), [boxes, shown]);
  const { points, problem } = useMemo(() => parse(rows), [rows]);
  const inForce = marks?.find((m) => m.in_force), hint = now?.suggested == null ? null : Math.round(1e4 * now.suggested);
  const range = boxes.flatMap((b) => (b.suggested == null ? [] : [1e4 * b.suggested]));
  const edit = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  async function save() {
    setSaving(true); setError("");
    try { adopt(await api.saveSpreadMark(curve.currency, { clearing_house: HOUSE, applies_from: from, points })); } catch (e) { fail(e); } finally { setSaving(false); }
  }

  return (
    <div className="panel">
      <div className="names-bar">
        <strong>Discounting spread</strong><span className="muted">{curve.currency} · {HOUSE}</span>
        <span className={inForce ? "muted" : "warn-text"}>{marks == null ? "" : inForce ? `In use: ${markText(inForce)}, from ${fmtDay(inForce.applies_from)}`
          : "Not marked yet, so option prices can't be discounted"}</span>
        <span className="spacer" />
        {names.length > 1 && <select aria-label="Box spreads from" value={name} onChange={(e) => setName(e.target.value)}>{names.map((n) => <option key={n}>{n}</option>)}</select>}
        {now && <select aria-label="Option snap" value={shown} onChange={(e) => setShown(e.target.value)}>
          {boxes.map((b) => <option key={b.snapshot_ts} value={b.snapshot_ts}>{b.name} {fmtDay(b.market_ts)} {b.market_ts.slice(11, 16)}</option>)}</select>}
      </div>
      {error && <div className="curve-msg warn-text">{error}</div>}
      {now ? <div className="chart-box"><BoxSpreadChart now={now} earlier={earlier} mark={points} /></div>
        : !error && <div className="muted empty">{names.length ? "Reading the option snaps…" : "No index with a currency yet. Box spreads need European options, such as .NDX."}</div>}
      {now && <div className="curve-msg muted">
        {hint != null && <>Expiries of 9 months and longer sit around <strong>{hint} bp</strong>{range.length > 1 && ` (${Math.round(Math.min(...range))} to ${Math.round(Math.max(...range))} over ${range.length} snaps)`}. </>}
        Under 6 months a tick of price moves the rate by tens of bp, so the front is your judgement.</div>}
      <div className="spread-edit">
        {rows.map((r, i) => (
          <div key={i} className="spread-row">
            {rows.length === 1 ? <span className="muted">All maturities</span>
              : <label><input inputMode="decimal" value={r.years} aria-label={`Maturity ${i + 1} in years`} onChange={(e) => edit(i, { years: e.target.value })} /> years</label>}
            <label><input inputMode="decimal" value={r.bp} aria-label={`Spread ${i + 1} in bp`} onChange={(e) => edit(i, { bp: e.target.value })} /> bp</label>
            {rows.length > 1 && <button type="button" className="icon-btn" aria-label={`Remove maturity ${i + 1}`} onClick={() => setRows(rows.filter((_, j) => j !== i))}>×</button>}
          </div>
        ))}
        <button type="button" className="btn-secondary btn-xs" onClick={() => setRows([...rows, { years: "", bp: rows[rows.length - 1]?.bp ?? "" }])}>Add a maturity</button>
        {hint != null && <button type="button" className="btn-secondary btn-xs" onClick={() => setRows([{ years: "1", bp: String(hint) }])}>Use {hint} bp</button>}
        <span className="spacer" />
        {problem && rows.some((r) => r.bp) && <span className="warn-text">{problem}</span>}
        <label className="field"><span className="field-label">Applies from, {zoneName(curve.timezone)}</span><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <button type="button" className="btn" disabled={saving || !!problem || !from} onClick={save}>{saving ? "Saving…" : "Save mark"}</button>
      </div>
      {marks && marks.length > 1 && <details className="spread-past"><summary>{marks.length} marks saved</summary>
        <ul>{marks.map((m) => <li key={m.mark_id}>From {fmtDay(m.applies_from)}: {markText(m)}<span className="muted"> · entered {fmtDay(m.entered_ts)} {m.entered_ts.slice(11, 16)}{m.in_force ? " · in use" : ""}</span></li>)}</ul></details>}
    </div>
  );
}
