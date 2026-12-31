import { useState } from "react";
import { bpText } from "../lib/carry";
import { fmtTs } from "../lib/format";
import type { CarryMark } from "../types";

const short = (ts: string) => fmtTs(ts).slice(5, 16);
function what(m: CarryMark): string {
  const paid = m.dividends.filter((d) => d.amount > 0).length, edits = m.dividends.filter((d) => d.edited).length;
  return `repo ${bpText(m.repo)}, ${paid} dividend${paid === 1 ? "" : "s"}${edits ? ` (${edits} edited)` : ""}`;
}

interface Props {
  name: string; marks: CarryMark[];
  fits: boolean;                  // the name's fits price on the contribution
  busy: boolean; onSave: (note: string) => Promise<boolean>; onOpen: (m: CarryMark) => void;
}

/** Save the dividends and repo on screen, and open what was saved before. Nothing else has to be there first. */
export function ContributePanel({ name, marks, fits, busy, onSave, onOpen }: Props) {
  const [note, setNote] = useState("");
  const last = marks[0];
  return (
    <div className="contribute">
      <div className="contribute-row">
        <input value={note} maxLength={255} placeholder="Note (optional)" aria-label="Note" onChange={(e) => setNote(e.target.value)} />
        <button type="button" className="btn" disabled={busy} onClick={() => { void onSave(note).then((ok) => ok && setNote("")); }}>Contribute dividends and repo</button>
        <span className="muted">{last ? `Last contributed ${short(last.entered_ts)}: ${what(last)}.` : "Nothing contributed yet."}{" "}
          {fits ? `The next fit of ${name} and Excel use the latest one.` : `Excel uses the latest one; ${name}'s fits don't.`}</span>
      </div>
      {marks.length > 0 && <details className="spread-past"><summary>{marks.length} contributed</summary>
        <ul>{marks.map((m) => <li key={m.mark_id}>{short(m.entered_ts)}: {what(m)}
          <span className="muted"> · for snaps from {short(m.snapshot_ts)}{m.note ? ` · ${m.note}` : ""}</span>{" "}
          <button type="button" className="link-btn" disabled={busy} onClick={() => onOpen(m)}>Open</button></li>)}</ul></details>}
    </div>
  );
}
