// Client-side state for the Underlyings table: names typed in but not yet registered,
// and the keys used to tick rows (pending and registered rows share one selection).
import type { ChainCheck, ExpiryFilter, ForwardSource, NameLookup } from "../types";

export const RIC_RE = /^[A-Za-z0-9.^=_\-]{1,32}$/;      // mirrors web/schemas_names.py
export const CHAIN_RE = /^[A-Za-z0-9.^=_\-#*+:]{1,64}$/;

export interface PendingName {
  ric: string;
  lookupJob: number | null;
  lookup: NameLookup | null;      // null while LSEG is being asked
  lookupError: string;
  chain: string;
  display_name: string;
  group_name: string;
  expiry_filter: ExpiryFilter;
  active: boolean;
  timezone: string;               // IANA zone; pre-filled from the look-up's guess
  parent_name: string;            // "" = not coupled
  currency: string;               // pre-filled from the look-up
  forward_source: ForwardSource;
  force_european: boolean;
}

/** Fits price it as American: European isn't forced, and LSEG says its options are American. */
export const pricedAmerican = (n: { force_european: boolean; exercise_style: "A" | "E" | null }) => !n.force_european && n.exercise_style === "A";

export type PendingState = "looking" | "notfound" | "choose" | "ready";

export const pendingKey = (ric: string) => `p:${ric}`;
export const nameKey = (name: string) => `n:${name}`;

/** Split pasted text on commas, spaces or new lines; keep order, drop repeats. */
export function parseRics(text: string): { rics: string[]; bad: string[] } {
  const parts = [...new Set(text.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean))];
  return { rics: parts.filter((r) => RIC_RE.test(r)), bad: parts.filter((r) => !RIC_RE.test(r)) };
}

export function newPending(ric: string, lookupJob: number | null): PendingName {
  return {
    ric, lookupJob, lookup: null, lookupError: "", chain: "", display_name: "", group_name: "",
    expiry_filter: "all", active: true, timezone: "", parent_name: "", currency: "", forward_source: "implied",
    force_european: true,
  };
}

export function applyLookup(p: PendingName, l: NameLookup): PendingName {
  const best = l.candidates.find((c) => c.preferred);
  return {
    ...p, lookup: l, chain: p.chain || best?.chain_ric || "", display_name: p.display_name || l.display_name || "",
    timezone: p.timezone || l.timezone_guess || "",
    currency: p.currency || l.currency || "",
  };
}

export function pendingState(p: PendingName): PendingState {
  if (p.lookupError || (p.lookup && !p.lookup.found)) return "notfound";
  if (!p.lookup) return "looking";
  return CHAIN_RE.test(p.chain) ? "ready" : "choose";
}

export const isToday = (ts: string | null) => !!ts && ts.slice(0, 10) === new Date().toLocaleDateString("en-CA");

export function checkSummary(c: ChainCheck): string {
  const range = c.last_expiry ? ` · to ${c.last_expiry.slice(0, 7)}` : "";
  return `${c.n_options.toLocaleString()} options · ${c.n_expiries} expiries${range}`;
}
