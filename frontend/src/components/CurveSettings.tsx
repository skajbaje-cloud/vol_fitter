import { useEffect, useState } from "react";
import { curveProblems, parseTenors } from "../lib/rates";
import type { RateCurve, RateCurveIn } from "../types";

interface Props {
  curve: RateCurve | null;                 // null: a new curve, starting from `start`
  start: RateCurveIn;
  onSave: (c: RateCurveIn) => Promise<void>;
  onCancel?: () => void;
}

const settingsOf = (c: RateCurveIn): RateCurveIn => ({
  currency: c.currency, label: c.label, ric_pattern: c.ric_pattern, tenors: c.tenors, quote_field: c.quote_field,
  history_field: c.history_field, compounding: c.compounding, timezone: c.timezone, days: c.days, enabled: c.enabled, is_default: c.is_default,
});

/** Which LSEG curve a currency uses, and how to read it. New settings apply from the next snap. */
export function CurveSettings({ curve, start, onSave, onCancel }: Props) {
  const saved = settingsOf(curve ?? start);
  const key = JSON.stringify(saved);
  const [draft, setDraft] = useState(saved);
  const [tenors, setTenors] = useState(saved.tenors.join(", "));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { const s: RateCurveIn = JSON.parse(key); setDraft(s); setTenors(s.tenors.join(", ")); setError(""); }, [key]);

  const next = { ...draft, label: draft.label.trim(), ric_pattern: draft.ric_pattern.trim(), tenors: parseTenors(tenors) };
  const problems = curveProblems(next);
  const dirty = JSON.stringify(next) !== key;
  const text = (k: "currency" | "label" | "ric_pattern" | "quote_field" | "history_field" | "timezone", label: string, disabled = false, hint = "") => (
    <label className="field" title={hint || undefined}><span className="field-label">{label}</span>
      <input value={draft[k]} disabled={disabled} spellCheck={false}
        onChange={(e) => setDraft({ ...draft, [k]: k === "currency" ? e.target.value.toUpperCase() : e.target.value })} /></label>
  );
  async function save() {
    setBusy(true); setError("");
    try { await onSave(next); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <div className="panel">
      <div className="panel-head">{curve ? `Settings · ${curve.name}` : "Add a curve"}</div>
      <div className="panel-body curve-settings">
        {text("currency", "Currency", !!curve)}
        {text("label", "Name")}
        {text("ric_pattern", "RIC pattern", false, "{tenor} is replaced by each tenor")}
        <label className="field"><span className="field-label">Yields compound</span>
          <select value={draft.compounding} onChange={(e) => setDraft({ ...draft, compounding: e.target.value as RateCurveIn["compounding"] })}>
            <option value="annual">annually</option><option value="continuous">continuously</option>
          </select></label>
        {text("quote_field", "Live field")}
        {text("history_field", "History field")}
        {text("timezone", "Time zone")}
        <label className="check-field"><input type="checkbox" checked={draft.is_default} disabled={!!curve?.is_default}
          onChange={(e) => setDraft({ ...draft, is_default: e.target.checked })} />Default for {draft.currency || "its currency"}</label>
        <label className="field wide"><span className="field-label">Tenors, short to long</span>
          <input value={tenors} spellCheck={false} onChange={(e) => setTenors(e.target.value)} /></label>
      </div>
      <div className="names-foot">
        <span className={error ? "error-text" : problems.length ? "warn-text" : "muted"}>
          {error || problems.join(" ") || (curve ? "Changes apply from the next snap. Stored snaps keep their values." : "")}</span>
        {onCancel && <button type="button" className="btn-secondary" onClick={onCancel}>Cancel</button>}
        {curve && <button type="button" className="btn-secondary" disabled={!dirty || busy}
          onClick={() => { setDraft(saved); setTenors(saved.tenors.join(", ")); setError(""); }}>Revert</button>}
        <button type="button" className="btn" disabled={busy || problems.length > 0 || (!!curve && !dirty)} onClick={save}>
          {curve ? "Save settings" : "Add curve"}</button>
      </div>
    </div>
  );
}
