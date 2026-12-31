import { useEffect, useMemo, useState, type ReactNode } from "react";
import { bpsOf, fmtDate, marketText, paid, startExpiry, volGap, type Curve, type DivRow } from "../lib/carry";
import { fmtDay } from "../lib/rates";
import { useCarryVols } from "../lib/useCarryVols";
import type { CarryGuess, CarrySnap } from "../types";
import { CallPutVolChart } from "./CallPutVolChart";
import { ExpiryStrip } from "./ExpiryStrip";
import { ForwardTable, type ForwardRow } from "./ForwardTable";
import { Seg } from "./Seg";

interface Props {
  snap: CarrySnap; rows: DivRow[]; repo: number; level: number | null; guess: CarryGuess | null;
  curves: Partial<Record<Curve, Map<string, number>>>;       // forwards of the curves that aren't fitted
  why: Record<Curve, string>;     // for a curve that isn't there
  expiry: string; setExpiry: (e: string) => void;
  children: ReactNode;            // the sliders, between the chart they move and the table of forwards
}

function useForwards({ snap, rows, repo, level, guess, curves, expiry }: Pick<Props, "snap" | "rows" | "repo" | "level" | "guess" | "curves" | "expiry">) {
  const query = useMemo(() => (level && snap.expiries.some((e) => e.expiry === expiry) ? { name: snap.name, snapshot_ts: snap.snapshot_ts, level, repo, expiry, dividends: paid(rows) } : null),
    [snap, level, expiry, repo, rows]);
  const { vols, settled, error } = useCarryVols(query);
  const forwards = useMemo(() => {
    const model = new Map((vols?.forwards ?? []).map((f) => [f.expiry, f.model])), read = new Map((settled?.forwards ?? []).map((f) => [f.expiry, f]));
    const out: ForwardRow[] = [];
    for (const { expiry: e, T } of snap.expiries) {
      const g = guess?.forwards.find((f) => f.expiry === e), implied = read.get(e)?.forward ?? g?.forward, mine = model.get(e);
      if (implied == null || mine == null) continue;
      const off = (c: Curve) => { const F = curves[c]?.get(e); return F == null ? null : F - implied; };
      const since = out[out.length - 1]?.expiry ?? snap.market.trade_date;                    // the days the pricing counts too: after the one before, up to this one
      const divs = rows.filter((r) => r.amount > 0 && r.date > since && r.date <= e), sum = divs.reduce((s, d) => s + d.amount, 0);
      out.push({ expiry: e, T, implied, error: read.get(e)?.error ?? g?.error ?? 0, mine, divs, miss: { mark: off("mark"), lseg: off("lseg"), forwards: g ? g.model - g.forward : null, rlhf: off("rlhf") },
        cumulative: (out[out.length - 1]?.cumulative ?? 0) + sum });
    }
    return out;
  }, [snap, rows, guess, curves, vols, settled]);
  return { vols, error, forwards };
}

/** The dividends and repo on screen against the newest snap: call and put vols at one expiry, and every expiry's forward. */
export function CarryCheck({ snap, rows, repo, level, guess, curves, why, expiry, setExpiry, children }: Props) {
  const [reach, setReach] = useState<"near" | "wide">("near");
  const { vols, error, forwards } = useForwards({ snap, rows, repo, level, guess, curves, expiry });
  useEffect(() => { if (!snap.expiries.some((e) => e.expiry === expiry)) setExpiry(startExpiry(snap.expiries.map((e) => e.expiry), rows)); }, [snap]);
  const { market } = snap, spot = market.spot ?? level ?? 1, now = forwards.find((f) => f.expiry === expiry);
  const strip = forwards.map((f) => ({ expiry: f.expiry, gap: volGap(f.implied, f.mine, f.T), miss: bpsOf(f.implied - f.mine, spot), error: bpsOf(f.error, spot), nDivs: f.divs.length }));
  return (
    <>
      <div className="panel">
        <div className="names-bar">
          <strong>Against the latest snap{expiry ? `, ${fmtDate(expiry)}` : ""}</strong>
          <span className="muted">{fmtDay(market.market_ts)} {market.market_ts.slice(11, 16)} New York · {marketText(market)}</span>
          <span className="spacer" />
          <Seg label="Strikes" value={reach} onChange={setReach} options={[{ value: "near", label: "Near the money" }, { value: "wide", label: "All strikes" }]} />
        </div>
        {strip.length > 0 && <ExpiryStrip items={strip} value={expiry} onChange={setExpiry} />}
        <div className="curve-msg muted">Call vols minus put vols under your curve, in vol points. <b className="calls">Blue</b>: calls above puts, so your forward is too low there
          (dividends too big or repo too low). <b className="puts">Orange</b>: too high. Grey: closer than the quotes can tell. Dots are dividends since the expiry before.</div>
        {error && <div className="curve-msg warn-text">{error}</div>}
        <div className="chart-box">{now && vols && vols.expiry === expiry
          ? <CallPutVolChart vols={vols} T={now.T} implied={now.implied} model={now.mine} slot={`${snap.name} ${snap.snapshot_ts} ${expiry}`} sds={reach === "near" ? 1 : 2.6} />
          : <div className="muted empty">{error ? "No vols for this curve." : "Working out vols…"}</div>}</div>
      </div>
      {children}
      {forwards.length > 0 && <div className="panel"><div className="names-bar"><strong>Forwards</strong><span className="muted">stock price in the snap {spot.toFixed(2)} · miss is each forward minus implied; amber is more than the quotes' own error</span></div>
        <ForwardTable rows={forwards} spot={spot} value={expiry} why={why} onChange={setExpiry} /></div>}
    </>
  );
}
