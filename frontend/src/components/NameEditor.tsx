import type { ReactNode } from "react";
import { CHAIN_RE } from "../lib/names";
import { allZones, offsetLabel, tzAbbr } from "../lib/tz";
import type { ChainCandidate, ExpiryFilter, ForwardSource } from "../types";
import { Seg } from "./Seg";

export interface NameDraft {
  chain: string; display_name: string; group_name: string; expiry_filter: ExpiryFilter; timezone: string;
  parent_name: string;            // "" = not coupled
  currency: string;               // "" = none set
  forward_source: ForwardSource;
  force_european: boolean;
}

export interface CheckView { busy: boolean; text: string; warn?: boolean }

interface Props {
  id: string;
  value: NameDraft;
  candidates?: ChainCandidate[];
  groups: string[];
  parents: string[];              // names it can be coupled to
  check: CheckView | null;
  style?: "A" | "E" | null;       // its options' exercise style, from LSEG; null: not known yet
  onChange: (d: NameDraft) => void;
  onCheck: () => void;
  actions: ReactNode;
}

const FORWARD_OPTIONS = [
  { value: "implied" as const, label: "Implied" },
  { value: "div_repo" as const, label: "Div repo" },
];

const EUROPEAN_OPTIONS = [{ value: "on" as const, label: "On" }, { value: "off" as const, label: "Off" }];

const STYLE_TEXT = { A: "LSEG: American options", E: "LSEG: European options" };

function pricerHint(force: boolean, style: "A" | "E" | null): { text: string; warn?: boolean } {
  if (force) return { text: `${style ? `${STYLE_TEXT[style]}. ` : ""}Every option is priced as European` };
  if (style === "A") return { text: `${STYLE_TEXT.A}, priced with early exercise. Needs dividends contributed on the Dividends tab` };
  if (style === "E") return { text: `${STYLE_TEXT.E}, priced as before` };
  return { text: "Exercise style not known yet: snapshot it once before fitting", warn: true };
}

const EXPIRY_OPTIONS = [
  { value: "all" as const, label: "All listed" },
  { value: "monthly" as const, label: "Monthlies only" },
];

/** Inline editor shown under a row: which chain, what to call it, which group, which expiries. */
export function NameEditor({ id, value, candidates, groups, parents, check, style = null, onChange, onCheck, actions }: Props) {
  const set = (patch: Partial<NameDraft>) => onChange({ ...value, ...patch });
  const listed = candidates?.some((c) => c.chain_ric === value.chain) ?? false;
  const chainOk = CHAIN_RE.test(value.chain);
  const zoneOk = !value.timezone || allZones().includes(value.timezone);
  const zoneHint = !value.timezone ? "Needed for scheduled snaps" : zoneOk ? `${tzAbbr(value.timezone)} · ${offsetLabel(value.timezone)} now` : "Not a known time zone";

  const hint = pricerHint(value.force_european, style);
  const american = !value.force_european && style === "A";

  return (
    <div className="name-editor">
      <fieldset className="ne-chains">
        <legend className="field-label">Chain RIC</legend>
        {candidates?.map((c) => (
          <label key={c.chain_ric} className="ne-cand">
            <input type="radio" name={`${id}-chain`} checked={value.chain === c.chain_ric} onChange={() => set({ chain: c.chain_ric })} />
            <span className="mono">{c.chain_ric}</span>
            {c.preferred && <span className="tag">best match</span>}
            <span className="muted ne-title">{c.title}</span>
          </label>
        ))}
        <label className="ne-cand">
          {!!candidates?.length && <input type="radio" name={`${id}-chain`} checked={!listed} onChange={() => set({ chain: "" })} />}
          <input className="ne-custom" value={listed ? "" : value.chain} placeholder="0#ROOT*.U"
            aria-label="Chain RIC" onChange={(e) => set({ chain: e.target.value.trim() })} />
        </label>
        <div className="ne-check">
          <button type="button" className="btn-secondary" onClick={onCheck} disabled={!chainOk || check?.busy}>
            {check?.busy ? "Checking…" : "Check chain"}
          </button>
          <span className={check?.warn ? "warn-text" : "muted"}>
            {check?.text ?? "Expands the chain and counts its options. Large chains take a few minutes."}
          </span>
        </div>
      </fieldset>
      <div className="ne-fields">
        <label className="field"><span className="field-label">Display name</span>
          <input value={value.display_name} onChange={(e) => set({ display_name: e.target.value })} /></label>
        <label className="field"><span className="field-label">Group</span>
          <input value={value.group_name} list={`${id}-groups`} placeholder="US single"
            onChange={(e) => set({ group_name: e.target.value })} />
          <datalist id={`${id}-groups`}>{groups.map((g) => <option key={g} value={g} />)}</datalist></label>
        <label className="field"><span className="field-label">Time zone</span>
          <input value={value.timezone} list={`${id}-zones`} placeholder="America/New_York"
            onChange={(e) => set({ timezone: e.target.value.trim() })} />
          <datalist id={`${id}-zones`}>{allZones().map((z) => <option key={z} value={z} />)}</datalist>
          <span className={zoneOk ? "muted" : "warn-text"}>{zoneHint}</span></label>
        <div className="field"><span className="field-label">Expiries</span>
          <Seg label="Expiries" value={value.expiry_filter} options={EXPIRY_OPTIONS} onChange={(v) => set({ expiry_filter: v })} /></div>
        <label className="field"><span className="field-label">Currency</span>
          <input value={value.currency} placeholder="USD" maxLength={3} aria-label="Currency"
            onChange={(e) => set({ currency: e.target.value.trim().toUpperCase() })} />
          <span className={!value.currency || /^[A-Z]{3}$/.test(value.currency) ? "muted" : "warn-text"}>Picks the discount curve (Div repo tab)</span></label>
        <div className="field"><span className="field-label">Forward</span>
          <Seg label="Forward" value={value.forward_source} options={FORWARD_OPTIONS} onChange={(v) => set({ forward_source: v })} />
          <span className="muted">{american ? "Not used: American fits read their own from the quotes" : value.forward_source === "div_repo" ? "Fits use the div repo forward at each snapshot's spot" : "Fits use the snapshot's put-call parity forward"}</span></div>
        <div className="field"><span className="field-label">Force European</span>
          <Seg label="Force European" value={value.force_european ? "on" : "off"} options={EUROPEAN_OPTIONS} onChange={(v) => set({ force_european: v === "on" })} />
          <span className={hint.warn ? "warn-text" : "muted"}>{hint.text}</span></div>
        <label className="field"><span className="field-label">Coupled to</span>
          <select value={value.parent_name} aria-label="Coupled to" onChange={(e) => set({ parent_name: e.target.value })}>
            <option value="">Not coupled: fitted to its own quotes</option>
            {[...new Set([...parents, ...(value.parent_name ? [value.parent_name] : [])])].map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
          <span className="muted">{value.parent_name ? `Fit models its surface from ${value.parent_name}'s, by its script (Coupled tab)` : "\u00a0"}</span></label>
        <div className="ne-actions">{actions}</div>
      </div>
    </div>
  );
}
