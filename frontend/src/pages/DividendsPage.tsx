import { useEffect, useState } from "react";
import { CarryCheck } from "../components/CarryCheck";
import { ContributePanel } from "../components/ContributePanel";
import { DividendTable } from "../components/DividendTable";
import { CURVE_NAMES, announcedSince, nextDate, type Curve } from "../lib/carry";
import { fmtTs } from "../lib/format";
import { utcDate } from "../lib/tz";
import { useDividends } from "../lib/useDividends";
import type { NameOut, StartedFrom } from "../types";

const CURVES: Curve[] = ["mark", "lseg", "forwards", "rlhf"];
const STARTED: Record<StartedFrom, string> = { mark: "the last contribution", lseg: "LSEG's list", forwards: "the fit to forwards", rlhf: "the RLHF curve", manual: "nothing" };
const clock = (d: Date) => d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

/** Dividends: get LSEG's list or type your own, contribute it, and check the latest contribution against the latest snap. */
export function DividendsPage({ names }: { names: NameOut[] }) {
  const [name, setName] = useState(names[0]?.name ?? "");
  const [expiry, setExpiry] = useState("");
  const rec = names.find((n) => n.name === name), latest = rec?.last_snapshot_ts ?? null;
  useEffect(() => { if (names.length && !rec) setName(names[0].name); }, [names, rec]);          // e.g. the name was deleted
  const d = useDividends(name, latest), { data, rows, guess, from, busy } = d;

  const schedule = data?.schedule, snap = data?.snap ?? null, last = data?.marks[0];
  // LSEG's list moves by the day at most, so one answer a day is enough; the button comes back tomorrow.
  const asked = schedule?.asked_ts ?? schedule?.fetched_ts, askedAt = asked ? utcDate(asked.slice(0, 19)) : null;
  const askedToday = askedAt?.toDateString() === new Date().toDateString();
  const reason = data?.rlhf?.status === "ready" ? null : data?.rlhf?.reason ?? "Not available.";
  const has: Record<Curve, boolean> = { mark: !!last, lseg: !!schedule?.dividends.length, forwards: !!guess, rlhf: !reason };
  const why: Record<Curve, string> = { mark: "Nothing contributed yet", lseg: "LSEG lists nothing for this name yet", forwards: data?.noCheck || "Being worked out", rlhf: reason ?? "" };
  const announced = from === "mark" ? rows.filter(announcedSince).length : 0;
  const newer = !!data && !!latest && latest > (data.snapshot ?? "");
  const add = () => {
    if (!schedule) return;
    const days = schedule.trading_days, at = days.filter((x) => x <= expiry).length - 1;
    d.add(schedule.dividends.length && at >= 0 ? days[at] : nextDate(rows, days));                // before the expiry in view, or the next in a list being typed in
  };

  const table = data && schedule && (
    <div className="panel">
      <div className="names-bar"><strong>{data.name} dividends and repo</strong>
        <span className="muted">started from {STARTED[from]}{d.touched ? ", edited" : ""}
          {!schedule.fetched_ts ? " · nothing from LSEG yet: get its list, or add dividends yourself" : schedule.dividends.length ? "" : " · LSEG lists no dividends, so add your own if there are any"}</span></div>
      {announced > 0 && <div className="curve-msg warn-text">LSEG has announced {announced === 1 ? "a dividend" : `${announced} dividends`} differently since you contributed. Yours {announced === 1 ? "is" : "are"} set to
        {" "}LSEG's here; contribute to use {announced === 1 ? "it" : "them"}.</div>}
      <DividendTable rows={rows} tradingDays={schedule.trading_days} expiries={(snap?.expiries ?? []).map((x) => x.expiry)} contributed={d.base?.repo ?? null}
        repo={d.repo} start={snap?.market.discount_spread ?? schedule.repo} guessRepo={guess?.repo ?? null} guessRepoError={guess?.repo_error ?? null} rlhfReason={reason}
        onRow={d.change} onRemove={d.remove} onAdd={add} onRepo={d.setRepo} />
      {reason && <div className="curve-msg muted off-note">3 RLHF: {reason}</div>}
      <ContributePanel name={data.name} marks={data.marks} fits={!!rec && !rec.force_european && rec.exercise_style !== "E"} busy={busy === "Saving…" || busy === "Asking LSEG…"} onSave={d.contribute} onOpen={d.reopen} />
    </div>
  );
  return (
    <div className="side-stack">
      <div className="toolbar">
        <label className="field"><span className="field-label">Underlying</span>
          <select value={name} onChange={(e) => { setName(e.target.value); setExpiry(""); }}>{names.map((n) => <option key={n.name}>{n.name}</option>)}</select></label>
        {data && <div className="field"><span className="field-label">Start from</span>
          <div className="seg" role="group" aria-label="Start from">
            {CURVES.map((c) => <button key={c} type="button" className={c === from ? "active" : ""} aria-pressed={c === from} disabled={!has[c]}
              title={has[c] ? `Set your dividends and repo to: ${CURVE_NAMES[c]}` : why[c]} onClick={() => void d.start(c)}>{CURVE_NAMES[c]}{c === "rlhf" && reason ? " (not ready)" : ""}</button>)}
          </div></div>}
        <span className="spacer" />
        {schedule && <button type="button" className={schedule.fetched_ts ? "btn-secondary" : "btn"} disabled={!!busy || askedToday} onClick={d.fetchLseg}
          title={askedToday ? "Available again tomorrow" : askedAt ? `Last fetched ${askedAt.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}` : undefined}>
          {askedToday ? `LSEG dividends fetched ${clock(askedAt!)}` : "Get LSEG dividends"}</button>}
      </div>

      {(d.error || busy || d.note) && <div className={`note${d.error ? " error" : ""}`} role="status">{d.error || busy || d.note}</div>}
      {newer && d.touched && <div className="note">A newer snap is in ({fmtTs(latest).slice(5, 16)}). <button type="button" className="link-btn" onClick={() => void d.load()}>Open it</button>, which drops your edits.</div>}

      {!snap && table}
      {data && !snap && <div className="panel"><div className="muted empty">Nothing to check these against yet. {data.noCheck} You can still contribute.</div></div>}
      {snap && <CarryCheck snap={snap} rows={rows} repo={d.repo} level={d.level} guess={guess} base={d.base ? "Contributed" : has.lseg ? CURVE_NAMES.lseg : "No dividends"} rlhfReason={reason} expiry={expiry} setExpiry={setExpiry}>{table}</CarryCheck>}
    </div>
  );
}
