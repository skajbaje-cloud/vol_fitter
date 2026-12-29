import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { CallPutVolChart } from "../components/CallPutVolChart";
import { ContributePanel } from "../components/ContributePanel";
import { DividendTable } from "../components/DividendTable";
import { ExpiryStrip } from "../components/ExpiryStrip";
import { ForwardTable } from "../components/ForwardTable";
import { NameSnapshotFields, useNameSnapshot } from "../components/NameSnapshotPicker";
import { Seg } from "../components/Seg";
import { CURVE_NAMES, cents, fmtDate, marketText, paid, repoFrom, rowsFrom, rowsFromMark, startExpiry, toMarked, volGap, type Curve, type DivRow } from "../lib/carry";
import { fmtDay } from "../lib/rates";
import { utcDate } from "../lib/tz";
import { useCarryVols } from "../lib/useCarryVols";
import type { CarryGuess, CarryMark, CarryRlhf, CarrySchedule, NameOut, StartedFrom } from "../types";

interface Loaded { schedule: CarrySchedule; guess: CarryGuess | null; rlhf: CarryRlhf | null; marks: CarryMark[] }
const CURVES: Curve[] = ["lseg", "forwards", "rlhf"];

/** Dividends: three starting curves for a name's dividends and repo, and yours on sliders under its call and put vols. */
export function DividendsPage({ names }: { names: NameOut[] }) {
  const picker = useNameSnapshot(names), { name, snapshot } = picker;
  const [data, setData] = useState<Loaded | null>(null);
  const [rows, setRows] = useState<DivRow[]>([]);
  const [repo, setRepo] = useState(0);
  const [level, setLevel] = useState<number | null>(null);         // the stock level the forwards start from; holds still while sliders move
  const [from, setFrom] = useState<StartedFrom>("forwards");
  const [touched, setTouched] = useState(false);
  const [expiry, setExpiry] = useState("");
  const [reach, setReach] = useState<"near" | "wide">("near");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const turn = useRef(0), added = useRef(0);

  const start = useCallback((curve: Curve, d: Loaded) => {
    const r = rowsFrom(curve, d.schedule, d.guess, d.rlhf?.dividends ?? []);
    setFrom(curve); setRows(r); setRepo(repoFrom(curve, d.schedule.market, d.guess, d.rlhf?.repo ?? null)); setLevel(d.guess?.level ?? null); setTouched(false);
    return r;
  }, []);

  /** A contribution's dividends and repo carry over to later snaps. Its stock level holds only on its own snap, curve and spread. */
  const open = useCallback(async (m: CarryMark, d: Loaded) => {
    const r = rowsFromMark(m, d.schedule, d.guess, d.rlhf?.dividends ?? []), { name, snapshot_ts, market: k } = d.schedule, mine = turn.current;
    const same = m.snapshot_ts === snapshot_ts && m.curve_snap_id === k.curve_snap_id && m.discount_mark_id === k.discount_mark_id;
    const at = same ? m.level : (await api.carryLevel({ name, snapshot_ts, repo: m.repo, dividends: paid(r) })).level;
    if (mine === turn.current) { setFrom("mark"); setRows(r); setRepo(m.repo); setLevel(at); setTouched(false); }
    return r;
  }, []);

  const load = useCallback(async () => {
    if (!name || !snapshot) return;
    const mine = ++turn.current, stale = () => mine !== turn.current;
    setData(null); setRows([]); setError(""); setBusy("Reading the snap…");
    try {
      const [schedule, rlhf, marks] = await Promise.all([api.carrySchedule(name, snapshot), api.carryRlhf(name), api.carryMarks(name, snapshot)]);
      if (stale()) return;
      let guess: CarryGuess | null = null;
      if (schedule.fetched_ts) {
        setBusy("Fitting dividends and repo to the forwards…");
        try { guess = await api.carryGuess(name, snapshot); } catch (e) { if (!stale()) setError((e as Error).message); }
        if (stale()) return;
      }
      const d = { schedule, guess, rlhf, marks }, dates = schedule.expiries.map((x) => x.expiry);
      const own = marks.find((m) => m.in_force && m.snapshot_ts === schedule.snapshot_ts);        // this very snap was contributed from
      const r = own ? await open(own, d) : start(guess ? "forwards" : "lseg", d);
      setExpiry((e) => (dates.includes(e) ? e : startExpiry(dates, r)));
      setData(d);
    } catch (e) { if (!stale()) setError((e as Error).message); } finally { if (!stale()) setBusy(""); }
  }, [name, snapshot, start, open]);
  useEffect(() => { setNote(""); void load(); }, [load]);

  async function fetchLseg() {
    setBusy("Asking LSEG…"); setError(""); setNote("");
    try {
      const [r] = await api.fetchDividends([name]);
      if (r.status === "failed") { setError(`LSEG: ${r.detail}`); setBusy(""); return; }
      await load();
      setNote(`${r.status === "new" ? "Stored" : "Nothing has changed since the last fetch"}: ${r.detail}.`);
    } catch (e) { setError((e as Error).message); setBusy(""); }
  }

  const guess = data?.guess ?? null, schedule = data?.schedule ?? null, market = schedule?.market;
  const query = useMemo(() => (guess && level && expiry ? { name: guess.name, snapshot_ts: guess.snapshot_ts, level, repo, expiry, dividends: paid(rows) } : null), [guess, level, expiry, repo, rows]);
  const { vols, settled, error: volError } = useCarryVols(query);

  const forwards = useMemo(() => {
    if (!schedule || !guess) return [];
    const model = new Map((vols?.forwards ?? []).map((f) => [f.expiry, f.model]));
    const read = new Map((settled?.forwards ?? []).map((f) => [f.expiry, f]));
    return schedule.expiries.flatMap(({ expiry: e, T }) => {
      const g = guess.forwards.find((f) => f.expiry === e), implied = read.get(e)?.forward ?? g?.forward;
      return implied == null ? [] : [{ expiry: e, T, implied, error: read.get(e)?.error ?? g?.error ?? 0, mine: model.get(e) ?? g?.model ?? implied, guess: g }];
    });
  }, [schedule, guess, vols, settled]);
  const strip = forwards.map((f, i) => {
    const since = i ? forwards[i - 1].expiry : market!.trade_date;
    return { expiry: f.expiry, gap: volGap(f.implied, f.mine, f.T), miss: f.implied - f.mine, error: f.error, nDivs: rows.filter((r) => r.amount > 0 && r.date > since && r.date <= f.expiry).length };
  });
  const now = forwards.find((f) => f.expiry === expiry);

  const change = (key: string, patch: Partial<DivRow>) => { setTouched(true); setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch, ...(patch.amount != null ? { amount: cents(patch.amount) } : {}) } : r))); };
  function add() {
    if (!schedule) return;
    const days = schedule.trading_days, at = days.filter((d) => d <= expiry).length - 1;
    const row: DivRow = { key: `m${++added.current}`, kind: "manual", basis: "added by you", lsegDate: null, lseg: null, forwards: null, rlhf: null, from: null,
      date: days[Math.max(at, 0)], amount: cents(rows.length ? rows[rows.length - 1].amount : 0.1), locked: false };
    setTouched(true); setRows((rs) => [...rs, row]);
  }

  const again = (m: CarryMark) => { if (!data) return; setBusy("Opening the contribution…"); setError(""); setNote(""); open(m, data).catch((e: Error) => setError(e.message)).finally(() => setBusy("")); };
  async function contribute(text: string): Promise<boolean> {
    if (!data || level == null) return false;
    const { schedule: s } = data, m = s.market;
    setBusy("Saving…"); setError(""); setNote("");
    try {
      const out = await api.contributeCarry(s.name, { snapshot_ts: s.snapshot_ts, curve_snap_id: m.curve_snap_id, discount_mark_id: m.discount_mark_id,
        level, repo, started_from: from, dividends: toMarked(rows), note: text });
      setData((d) => (d && d.schedule === s ? { ...d, marks: out.marks } : d));
      if (out.warning) setError(out.warning); else setNote(`Contributed for ${s.name}.`);
      return true;
    } catch (e) { setError((e as Error).message); return false; } finally { setBusy(""); }
  }
  const last = data?.marks.find((m) => m.in_force);
  // LSEG's list moves by the day at most, so one answer a day is enough; the button comes back tomorrow.
  const asked = schedule?.asked_ts ?? schedule?.fetched_ts, askedAt = asked ? utcDate(asked.slice(0, 19)) : null;
  const askedToday = askedAt?.toDateString() === new Date().toDateString();

  const reason = data?.rlhf?.status === "ready" ? null : data?.rlhf?.reason ?? "Not available.";
  const has = (c: Curve) => (c === "rlhf" ? !reason : c === "forwards" ? !!guess : !!schedule?.fetched_ts);
  return (
    <div className="side-stack">
      <div className="toolbar">
        <NameSnapshotFields picker={picker} names={names} step />
        {data && schedule?.fetched_ts && <div className="field"><span className="field-label">Start from</span>
          <div className="seg" role="group" aria-label="Start from">
            {CURVES.map((c) => <button key={c} type="button" className={c === from ? "active" : ""} aria-pressed={c === from} disabled={!has(c)}
              title={c === "rlhf" && reason ? reason : `Set your dividends and repo to curve ${CURVE_NAMES[c]}`} onClick={() => start(c, data)}>{CURVE_NAMES[c]}{c === "rlhf" && reason ? " (not ready)" : ""}</button>)}
            {last && <button type="button" className={from === "mark" ? "active" : ""} aria-pressed={from === "mark"} disabled={!!busy}
              title={`Contributed from the ${fmtDay(last.market_ts)} ${last.market_ts.slice(11, 16)} snap`} onClick={() => again(last)}>{CURVE_NAMES.mark}</button>}
          </div></div>}
        <span className="spacer" />
        {schedule && <button type="button" className={schedule.fetched_ts ? "btn-secondary" : "btn"} disabled={!!busy || askedToday} onClick={fetchLseg}
          title={askedToday ? "Available again tomorrow" : askedAt ? `Last fetched ${askedAt.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}` : undefined}>
          {askedToday ? `LSEG dividends fetched ${askedAt!.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : "Get LSEG dividends"}</button>}
      </div>

      {(error || busy || note) && <div className={`note${error ? " error" : ""}`} role="status">{error || busy || note}</div>}
      {data && schedule && !schedule.fetched_ts && !busy && <div className="panel"><div className="muted empty">No LSEG dividends stored for {name} yet. Get them first; the curves start from there.</div></div>}

      {market && guess && now && (
        <div className="panel">
          <div className="names-bar">
            <strong>{name} {fmtDate(expiry)}</strong>
            <span className="muted">{fmtDay(market.market_ts)} {market.market_ts.slice(11, 16)} New York · {marketText(market)}</span>
            <span className="spacer" />
            <Seg label="Strikes" value={reach} onChange={setReach} options={[{ value: "near", label: "Near the money" }, { value: "wide", label: "All strikes" }]} />
          </div>
          <ExpiryStrip items={strip} value={expiry} onChange={setExpiry} />
          <div className="curve-msg muted">Call vols minus put vols under your curve, in vol points. <b className="calls">Blue</b>: calls above puts, so your forward is too low there
            (dividends too big or repo too low). <b className="puts">Orange</b>: too high. Grey: closer than the quotes can tell. Dots are dividends since the expiry before.</div>
          {volError && <div className="curve-msg warn-text">{volError}</div>}
          <div className="chart-box">{vols && vols.expiry === expiry ? <CallPutVolChart vols={vols} T={now.T} implied={now.implied} model={now.mine} slot={`${name} ${snapshot} ${expiry}`} sds={reach === "near" ? 1 : 2.6} />
            : <div className="muted empty">{volError ? "No vols for this curve." : "Working out vols…"}</div>}</div>
        </div>
      )}

      {data && schedule?.fetched_ts && (
        <div className="panel">
          <div className="names-bar"><strong>Dividends and repo</strong>
            <span className="muted">started from {CURVE_NAMES[from]}{touched ? ", edited" : ""}{schedule.dividends.length ? "" : " · LSEG lists no dividends"}</span></div>
          <DividendTable rows={rows} tradingDays={schedule.trading_days} expiries={schedule.expiries.map((x) => x.expiry)}
            repo={repo} start={schedule.market.discount_spread} guessRepo={guess?.repo ?? null} guessRepoError={guess?.repo_error ?? null} rlhfReason={reason}
            onRow={change} onRemove={(key) => { setTouched(true); setRows((rs) => rs.filter((r) => r.key !== key)); }} onAdd={add} onRepo={(v) => { setTouched(true); setRepo(v); }} />
          {reason && <div className="curve-msg muted off-note">3 RLHF: {reason}</div>}
          {guess && <ContributePanel marks={data.marks} busy={!!busy} onSave={contribute} onOpen={again} />}
        </div>
      )}
      {forwards.length > 0 && <div className="panel"><div className="names-bar"><strong>Forwards</strong><span className="muted">model minus implied; amber is more than the quotes' own error</span></div>
        <ForwardTable rows={forwards} value={expiry} rlhfReason={reason} onChange={setExpiry} /></div>}
    </div>
  );
}
