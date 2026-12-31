import { fmtNum } from "../lib/format";
import { changes, fmtBp } from "../lib/rates";
import type { CurvePoint } from "../types";

export function RateCurveTable({ points, before, beforeLabel }: { points: CurvePoint[]; before?: CurvePoint[]; beforeLabel: string | null }) {
  const moved = changes(points, before);
  return (
    <div className="table-scroll">
      <table className="stats-table">
        <thead><tr><th>Tenor</th><th>Maturity</th><th>Years</th><th>LSEG yield, %</th><th>Zero rate, % continuous</th>
          <th>Change, bp{beforeLabel && <span className="sub"> since {beforeLabel}</span>}</th></tr></thead>
        <tbody>
          {points.map((p) => (
            <tr key={p.tenor}>
              <td className="mono">{p.tenor}</td><td className="mono">{p.maturity}</td><td className="mono">{fmtNum(p.tenor_years, 3)}</td>
              <td className="mono">{fmtNum(p.quote, 3)}</td><td className="mono">{fmtNum(100 * p.zero_rate, 3)}</td>
              <td className="mono">{fmtBp(moved.get(p.tenor))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
