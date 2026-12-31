import { useEffect, useState } from "react";
import { CarryCheck } from "../components/CarryCheck";
import { ContributePanel } from "../components/ContributePanel";
import { DividendTable } from "../components/DividendTable";
import { CURVES, CURVE_NAMES, announcedSince, nextDate, type Curve } from "../lib/carry";
import { fmtTs } from "../lib/format";
import { utcDate } from "../lib/tz";
import { useDividends } from "../lib/useDividends";
import { CURVE_HELP } from "../lib/carryHelp";
import type { NameOut, StartedFrom } from "../types";

const STARTED: Record<StartedFrom, string> = { mark: "the last contribution", lseg: "LSEG's list", forwards: "the fit to forwards", rlhf: "the RLHF curve", manual: "nothing" };
const clock = (d: Date) => d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

/** Ex-dates and the day a snap counts from follow New York, so other markets wait until theirs are built. */
const isUs = (n: NameOut) => (n.timezone ? n.timezone === "America/New_York" : (n.currency ?? "USD") === "USD");
const LATER = "Not US: to be built later, needs their own trading days";

/** Dividends: get LSEG's list or type your own, contribute it, and check the latest contribution against the latest snap. */
export function DividendsPage({ names }: { names: NameOut[] }) {
  const us = names.filter(isUs), others = names.filter((n) => !isUs(n));
  const [name, setName] = useState(us[0]?.name ?? "");
  const [expiry, setExpiry] = useState("");
  const rec = us.find((n) => n.name === name), latest = rec?.last_snapshot_ts ?? null;
  useEffect(() => { if (us.length && !rec) setName(us[0].name); }, [names, rec]);          // e.g. the name was deleted
  const d = useDividends(name, latest), { data, rows, guess, from, busy } = d;

  const schedule = data?.schedule, snap = data?.snap ?? null;
  // LSEG's list moves by the day at most, so one answer a day is enough; the button comes back tomorrow.
  const asked = schedule?.asked_ts ?? schedule?.fetched_ts, askedAt = asked ? utcDate(asked.slice(0, 19)) : null;
  const askedToday = askedAt?.toDateString() === new Date().toDateString();
  const reason = data?.rlhf?.status === "ready" ? null : data?.rlhf?.reason ?? "Not available.";
  const why: Record<Curve, string> = { mark: "Nothing contributed yet.", lseg: "Not fetched from LSEG yet.", rlhf: reason ?? "",
    forwards: data?.noCheck || (d.base || schedule?.fetched_ts ? "Being worked out." : "Needs LSEG's list or a contribution to start from.") };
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
        <span className="muted">set to {STARTED[from]}{d.touched ? ", edited" : ""}
          {!schedule.fetched_ts ? " · nothing from LSEG yet: get its list, or add dividends yourself" : schedule.dividends.length ? "" : " · LSEG lists no dividends, so add your own if there are any"}</span>
        <span className="spacer" />
        <div className="set-to"><span className="muted">Set sliders to</span>
          <div className="seg" role="group" aria-label="Set sliders to">
            {CURVES.map((c) => { const on = c === from && !d.touched && d.repos[c] != null; return (
              <button key={c} type="button" className={on ? "active" : ""} aria-pressed={on} disabled={d.repos[c] == null} title={`${d.repos[c] == null ? why[c] : "Puts these dividends and repo on your sliders. Nothing is saved until you contribute."}\n\n${CURVE_HELP[c]}`}
                onClick={() => void d.start(c)}>{CURVE_NAMES[c]}{c === "rlhf" && reason ? " (not ready)" : ""}</button>); })}
          </div></div></div>
      {announced > 0 && <div className="curve-msg warn-text">LSEG has announced {announced === 1 ? "a dividend" : `${announced} dividends`} differently since you contributed. Yours {announced === 1 ? "is" : "are"} set to
        {" "}LSEG's here; contribute to use {announced === 1 ? "it" : "them"}.</div>}
      <DividendTable rows={rows} tradingDays={schedule.trading_days} expiries={(snap?.expiries ?? []).map((x) => x.expiry)} why={why}
        repo={d.repo} repos={d.repos} repoError={guess?.repo_error ?? null} start={snap?.market.discount_spread ?? schedule.repo}
        onRow={d.change} onRemove={d.remove} onAdd={add} onRepo={d.setRepo} />
      {reason && <div className="curve-msg muted off-note">3 RLHF: {reason}</div>}
      <ContributePanel name={data.name} marks={data.marks} fits={!!rec && !rec.force_european && rec.exercise_style !== "E"} busy={busy === "Saving…" || busy === "Asking LSEG…"} onSave={d.contribute} onOpen={d.reopen} />
    </div>
  );
  return (
    <div className="side-stack">
      <div className="toolbar">
        <label className="field"><span className="field-label">Underlying</span>
          <select value={name} onChange={(e) => { setName(e.target.value); setExpiry(""); }}>
            {us.map((n) => <option key={n.name}>{n.name}</option>)}
            {others.length > 0 && <optgroup label={LATER} disabled>{others.map((n) => <option key={n.name} disabled>{n.name}</option>)}</optgroup>}
          </select></label>
        {others.length > 0 && <span className="toolbar-text">US names only for now. The {others.length} others are greyed out: we have to build their markets' trading days later.</span>}
        <span className="spacer" />
        {schedule && <button type="button" className={schedule.fetched_ts ? "btn-secondary" : "btn"} disabled={!!busy || askedToday} onClick={d.fetchLseg}
          title={askedToday ? "Available again tomorrow" : askedAt ? `Last fetched ${askedAt.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}` : undefined}>
          {askedToday ? `LSEG dividends fetched ${clock(askedAt!)}` : "Get LSEG dividends"}</button>}
      </div>

      {(d.error || busy || d.note) && <div className={`note${d.error ? " error" : ""}`} role="status">{d.error || busy || d.note}</div>}
      {newer && d.touched && <div className="note">A newer snap is in ({fmtTs(latest).slice(5, 16)}). <button type="button" className="link-btn" onClick={() => void d.load()}>Open it</button>, which drops your edits.</div>}

      {!snap && table}
      {data && !snap && <div className="panel"><div className="muted empty">Nothing to check these against yet. {data.noCheck} You can still contribute.</div></div>}
      {snap && <CarryCheck snap={snap} rows={rows} repo={d.repo} level={d.level} guess={guess} curves={d.curves} why={why} expiry={expiry} setExpiry={setExpiry}>{table}</CarryCheck>}
    </div>
  );
}
