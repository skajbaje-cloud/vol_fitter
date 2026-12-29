import { useMemo, useRef } from "react";
import type { CarryVols } from "../types";
import { Plot, SERIES_COLORS, axis } from "./Plot";

const CALLS = SERIES_COLORS[0], PUTS = SERIES_COLORS[1], MODEL = "#c3c2b7", IMPLIED = "#77766c";
interface Props { vols: CarryVols; T: number; implied: number; model: number; slot: string; sds: number }     // slot: name, snap and expiry on screen; sds: how far out strikes go
interface Quote { k: number; x: number; bid: number | null; ask: number | null }

/** Bid-ask vols of calls and puts by strike under the carry being edited. Where the two ranges overlap, the forward fits. */
export function CallPutVolChart({ vols, T, implied, model, slot: shownAs, sds }: Props) {
  const held = useRef({ slot: "", lo: 0, hi: 0, left: 0, right: 0 });
  const slot = `${shownAs} ${sds}`;
  const { data, layout } = useMemo(() => {
    const all = vols.strike.map((k, i) => ({ k, cb: vols.call_bid[i], ca: vols.call_ask[i], pb: vols.put_bid[i], pa: vols.put_ask[i] }));
    const mid = (a: number | null, b: number | null) => (a != null && b != null ? (a + b) / 2 : null);
    const atm = [...all].sort((a, b) => Math.abs(a.k - implied) - Math.abs(b.k - implied)).map((r) => mid(r.cb, r.ca) ?? mid(r.pb, r.pa)).find((v) => v != null) ?? 0.25;

    // The axes hold still while a slider moves, so what moves is the quotes. They are set again when it stops.
    const h = held.current, full = vols.scope === "full";
    if (h.slot !== slot || full) {
      const reach = sds * atm * Math.sqrt(T);
      if (h.slot !== slot) Object.assign(h, { slot, left: implied * Math.exp(-reach), right: implied * Math.exp(reach) });
      // Out-of-the-money quotes set the height: in the money, a cent of price can be a whole vol point.
      const seen = all.filter((r) => r.k > h.left && r.k < h.right).flatMap((r) => (r.k >= implied ? [r.cb, r.ca] : [r.pb, r.pa])).filter((v): v is number => v != null);
      const lo = Math.min(...seen, atm), hi = Math.max(...seen, atm), pad = Math.max(0.12 * (hi - lo), 0.004);
      Object.assign(h, { lo: Math.max(lo - pad, 0), hi: hi + pad });
    }
    const shown = all.filter((r) => r.k >= h.left && r.k <= h.right);
    const steps = shown.slice(1).map((r, i) => r.k - shown[i].k).sort((a, b) => a - b);
    const apart = 0.16 * (steps[Math.floor(steps.length / 2)] ?? 0), size = shown.length > 70 ? 5 : 7;      // calls left of the strike, puts right

    const side = (label: string, color: string, quotes: Quote[]) => {
      const both = quotes.filter((q) => q.bid != null && q.ask != null);
      const marks = (which: "bid" | "ask") => {
        const pts = quotes.filter((q) => q[which] != null);
        return {
          type: "scatter", mode: "markers", name: `${label} ${which}`, x: pts.map((q) => q.x), y: pts.map((q) => q[which]), customdata: pts.map((q) => q.k),
          marker: { color, size, symbol: which === "bid" ? "triangle-down" : "triangle-up-open", line: { color, width: 1.2 } },
          hovertemplate: `K %{customdata:,.6~g}<br>%{y:.2%}<extra>${label} ${which}</extra>`,
        };
      };
      return [{
        type: "scatter", mode: "lines", showlegend: false, hoverinfo: "skip", line: { color, width: 2 }, opacity: 0.55,
        x: both.flatMap((q) => [q.x, q.x, null]), y: both.flatMap((q) => [q.bid, q.ask, null]),
      }, marks("bid"), marks("ask")];
    };
    const at = (x: number, color: string, dash: string) => ({ type: "line", xref: "x", yref: "paper", x0: x, x1: x, y0: 0, y1: 1, line: { color, width: 1, dash } });
    const close = Math.abs(implied - model) < 0.06 * (h.right - h.left), left = model <= implied;
    const note = (x: number, text: string, color: string, onLeft: boolean) => ({ x, y: 1, yref: "paper", text, showarrow: false, font: { size: 10.5, color }, xanchor: onLeft ? "right" : "left", yanchor: "top" });
    return {
      data: [
        ...side("Call", CALLS, shown.map((r) => ({ k: r.k, x: r.k - apart, bid: r.cb, ask: r.ca }))),
        ...side("Put", PUTS, shown.map((r) => ({ k: r.k, x: r.k + apart, bid: r.pb, ask: r.pa }))),
      ],
      layout: {
        margin: { l: 58, r: 16, t: 30, b: 42 }, showlegend: true, legend: { orientation: "h", x: 0, y: 1.1 },
        xaxis: axis({ title: { text: "Strike" }, range: [h.left, h.right], zeroline: false }),
        yaxis: axis({ title: { text: "Implied vol" }, tickformat: h.hi - h.lo < 0.06 ? ".1%" : ".0%", range: [h.lo, h.hi], zeroline: false }),
        shapes: [at(implied, IMPLIED, "dot"), at(model, MODEL, "solid")],
        annotations: [note(model, " your forward ", MODEL, close ? left : true), note(implied, " implied ", IMPLIED, close ? !left : false)],
      },
    };
  }, [vols, T, implied, model, slot, sds]);
  return <Plot data={data} layout={layout} height={380} />;
}
