import { type KeyboardEvent, useEffect, useState } from "react";
import { api } from "../api";
import type { StrategyScript } from "../types";

/** Tab in a textarea indents by four spaces instead of leaving the field. */
function indent(e: KeyboardEvent<HTMLTextAreaElement>, set: (v: string) => void) {
  if (e.key !== "Tab") return;
  e.preventDefault();
  const t = e.currentTarget, a = t.selectionStart, b = t.selectionEnd;
  set(t.value.slice(0, a) + "    " + t.value.slice(b));
  requestAnimationFrame(() => { t.selectionStart = t.selectionEnd = a + 4; });
}

/** One fund's strategy script. Runs use the saved file, so the page is told when there are unsaved changes. */
export function ScriptEditor({ name, onSaved, onDirty }: { name: string; onSaved: () => void; onDirty: (dirty: boolean) => void }) {
  const [file, setFile] = useState<StrategyScript | null>(null);
  const [source, setSource] = useState("");
  const [error, setError] = useState("");
  const adopt = (s: StrategyScript) => { setFile(s); setSource(s.source); };
  useEffect(() => { api.coupledScript(name).then(adopt, (e) => setError((e as Error).message)); }, [name]);

  const changed = !!file && source !== file.source;
  useEffect(() => { onDirty(changed); return () => onDirty(false); }, [changed, onDirty]);

  async function save() {
    setError("");
    try { adopt(await api.saveCoupledScript(name, source)); onSaved(); } catch (e) { setError((e as Error).message); }
  }
  return (
    <div className="panel">
      <div className="names-bar">
        <span className="panel-title">Strategy script</span>
        <span className="muted mono" title={file?.path}>{!file ? "" : !file.exists ? "a template, not saved yet" : changed ? "unsaved changes" : ""}</span>
        <span className="spacer" />
        {file && !file.editable && <span className="warn-text">Read-only here: scripts can be saved only on the machine running the console.</span>}
        <button type="button" className="btn-secondary" disabled={!changed} onClick={() => setSource(file!.source)}>Revert</button>
        <button type="button" className="btn-secondary" disabled={!file?.editable || (file.exists && !changed)} onClick={save}>Save</button>
      </div>
      {error && <div className="curve-msg error-text coupled-msg">{error}</div>}
      <textarea className="script-editor mono" spellCheck={false} value={source} readOnly={!file?.editable} aria-label="Strategy script"
        rows={Math.min(40, Math.max(16, source.split("\n").length + 1))}
        onChange={(e) => setSource(e.target.value)} onKeyDown={(e) => indent(e, setSource)} />
    </div>
  );
}
