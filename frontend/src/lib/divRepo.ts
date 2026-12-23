// Text forms of div repo inputs, for pasting into and out of the Div repo tab's editors.
//   rates: one point a line, "<tenor> <rate %>"; tenor in years (0.25) or with a unit (1W, 3M, 1Y)
//   divs:  one a line, "<YYYY-MM-DD> <cash amount> [projected]" (announced unless it says projected)
// Rates are stored continuously compounded as decimals; the editor shows and takes percent.
import type { DivPoint, RatePoint } from "../types";

export interface Parsed<T> { rows: T[]; errors: string[] }

const UNIT: Record<string, number> = { D: 1 / 365, W: 7 / 365, M: 1 / 12, Y: 1 };

function tenorYears(s: string): number | null {
  const m = /^(\d+(?:\.\d+)?)([DWMY])?$/i.exec(s);
  if (!m) return null;
  return Number(m[1]) * (m[2] ? UNIT[m[2].toUpperCase()] : 1);
}

const lines = (text: string) =>
  text.split("\n").map((l, i) => ({ n: i + 1, parts: l.replace(/#.*/, "").trim().split(/[\s,;\t]+/).filter(Boolean) }))
    .filter((l) => l.parts.length);

export function parseRates(text: string): Parsed<RatePoint> {
  const rows: RatePoint[] = [], errors: string[] = [];
  for (const { n, parts } of lines(text)) {
    const t = tenorYears(parts[0]), r = Number(parts[1]?.replace("%", ""));
    if (t == null || parts.length !== 2 || !Number.isFinite(r)) errors.push(`line ${n}: want "<tenor> <rate %>"`);
    else if (rows.some((p) => Math.abs(p.tenor_years - t) < 1e-9)) errors.push(`line ${n}: tenor ${parts[0]} twice`);
    else rows.push({ tenor_years: t, rate: r / 100 });
  }
  return { rows: rows.sort((a, b) => a.tenor_years - b.tenor_years), errors };
}

export function parseDivs(text: string): Parsed<DivPoint> {
  const rows: DivPoint[] = [], errors: string[] = [];
  for (const { n, parts } of lines(text)) {
    const [d, a, k] = parts;
    const amount = Number(a);
    const kind = (k ?? "announced").toLowerCase();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(d) || Number.isNaN(Date.parse(d)) || !Number.isFinite(amount) || amount < 0
      || parts.length > 3 || (kind !== "announced" && kind !== "projected")) {
      errors.push(`line ${n}: want "<YYYY-MM-DD> <amount> [projected]"`);
    } else rows.push({ ex_date: d, amount, kind });
  }
  return { rows: rows.sort((a, b) => a.ex_date.localeCompare(b.ex_date)), errors };
}

export const formatRates = (rows: RatePoint[]) =>
  rows.map((p) => `${+p.tenor_years.toFixed(6)}  ${+(p.rate * 100).toFixed(6)}`).join("\n");

export const formatDivs = (rows: DivPoint[]) =>
  rows.map((d) => `${d.ex_date}  ${d.amount}${d.kind === "projected" ? "  projected" : ""}`).join("\n");
