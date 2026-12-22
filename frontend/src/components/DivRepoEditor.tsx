import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { formatDivs, formatRates, parseDivs, parseRates } from "../lib/divRepo";
import { fmtTs } from "../lib/format";
import type { DivRepoKind, DivRepoVersion } from "../types";

const PLACEHOLDER: Record<DivRepoKind, string> = {
  discount: "1M  4.30\n3M  4.25\n1Y  4.00\n2Y  3.80",
  repo: "1Y  0.50",
  divs: "2027-01-20  0.42\n2027-02-18  0.40  projected",
};

const today = () => new Date().toISOString().slice(0, 10);
const textOf = (kind: DivRepoKind, v: DivRepoVersion | undefined) =>
  !v ? "" : kind === "divs" ? formatDivs(v.divs) : formatRates(v.rates);

interface Props {
  kind: DivRepoKind;
  keyName: string;             // a currency for discount curves, a name for repo and divs
  title: string;
  hint: string;
  onSaved: () => void;
}

/** One div repo input: pick a stored version (newest first) or edit and save a new one. Nothing is overwritten. */
export function DivRepoEditor({ kind, keyName, title, hint, onSaved }: Props) {
  const [versions, setVersions] = useState<DivRepoVersion[] | null>(null);
  const [shown, setShown] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [asOf, setAsOf] = useState(today());
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");

  const load = useCallback((pick?: number) => {
    api.divRepoVersions(kind, keyName).then((vs) => {
      setVersions(vs);
      const v = vs.find((x) => x.version_id === pick) ?? vs[0];
      setShown(v?.version_id ?? null); setText(textOf(kind, v));
    }, (e: Error) => setError(e.message));
  }, [kind, keyName]);
  useEffect(() => { setError(""); setMsg(""); setVersions(null); load(); }, [load]);

  const cur = versions?.find((v) => v.version_id === shown);
  const parsed = useMemo(() => (kind === "divs" ? parseDivs(text) : parseRates(text)), [kind, text]);
  const dirty = text.trim() !== textOf(kind, cur).trim();
  const empty = parsed.rows.length === 0;

  async function save() {
    setError(""); setMsg("");
    try {
      const v = await api.saveDivRepo(kind, keyName, {
        as_of: asOf, note: note || null, ...(kind === "divs" ? { divs: parseDivs(text).rows } : { rates: parseRates(text).rows }),
      });
      setNote(""); setMsg(`Saved as version ${v.version_id}, in force from ${v.as_of}.`);
      load(v.version_id); onSaved();
    } catch (e) { setError((e as Error).message); }
  }

  return (
    <div className="panel">
      <div className="names-bar">
        <span className="panel-head">{title}</span>
        {versions && versions.length > 0 ? (
          <select aria-label={`${title} version`} value={shown ?? ""} onChange={(e) => {
            const v = versions.find((x) => x.version_id === Number(e.target.value));
            setShown(v?.version_id ?? null); setText(textOf(kind, v));
          }}>
            {versions.map((v, i) => <option key={v.version_id} value={v.version_id}>
              from {v.as_of} · entered {fmtTs(v.entered_ts).slice(0, 16)}{v.note ? ` · ${v.note}` : ""}{i === 0 ? " (newest)" : ""}
            </option>)}
          </select>
        ) : <span className="muted">{versions ? "none stored yet" : "Loading…"}</span>}
      </div>
      <div className="div-repo-editor">
        <textarea className="script-editor mono" spellCheck={false} value={text} aria-label={title}
          placeholder={PLACEHOLDER[kind]} rows={Math.min(18, Math.max(5, text.split("\n").length + 1))}
          onChange={(e) => setText(e.target.value)} />
        <div className="div-repo-side">
          <span className="muted">{hint}</span>
          {parsed.errors.map((e) => <span key={e} className="warn-text">{e}</span>)}
          {!parsed.errors.length && !empty && <span className="muted">{parsed.rows.length} {kind === "divs" ? "dividends" : "points"}</span>}
          <label className="field"><span className="field-label">In force from</span>
            <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label>
          <label className="field"><span className="field-label">Note</span>
            <input value={note} maxLength={255} placeholder="optional" onChange={(e) => setNote(e.target.value)} /></label>
          <div className="row-actions">
            <button type="button" className="btn-secondary" disabled={!dirty} onClick={() => setText(textOf(kind, cur))}>Revert</button>
            <button type="button" className="btn" disabled={!asOf || parsed.errors.length > 0 || (kind === "discount" && empty)
              || (!dirty && asOf === cur?.as_of)} onClick={save}
              title="Stores a new version; older ones are kept">Save as new version</button>
          </div>
          {(error || msg) && <span className={error ? "error-text" : "muted"}>{error || msg}</span>}
        </div>
      </div>
    </div>
  );
}
