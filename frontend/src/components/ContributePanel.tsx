import { useState } from "react";
import { bpText } from "../lib/carry";
import { fmtTs } from "../lib/format";
import { fmtDay } from "../lib/rates";
import type { CarryMark } from "../types";

const when = (m: CarryMark) => `${fmtDay(m.market_ts)} ${m.market_ts.slice(11, 16)}`;
function what(m: CarryMark): string {
  const paid = m.dividends.filter((d) => d.amount > 0).length, edits = m.dividends.filter((d) => d.edited).length;
  return `repo ${bpText(m.repo)}, ${paid} dividend${paid === 1 ? "" : "s"}${edits ? ` (${edits} edited)` : ""}`;
}

/** Save the dividends and repo on screen, and open what was saved before. */
export function ContributePanel({ marks, busy, onSave, onOpen }: { marks: CarryMark[]; busy: boolean; onSave: (note: string) => Promise<boolean>; onOpen: (m: CarryMark) => void }) {
  const [note, setNote] = useState("");
  const now = marks.find((m) => m.in_force);
  return (
    <div className="contribute">
      <div className="contribute-row">
        <input value={note} maxLength={255} placeholder="Note (optional)" aria-label="Note" onChange={(e) => setNote(e.target.value)} />
        <button type="button" className="btn" disabled={busy} onClick={() => { void onSave(note).then((ok) => ok && setNote("")); }}>Contribute dividends and repo</button>
        <span className="muted">{now ? `Last contributed from the ${when(now)} snap: ${what(now)}.` : "Nothing contributed yet."} Fits don't use contributions yet.</span>
      </div>
      {marks.length > 0 && <details className="spread-past"><summary>{marks.length} contributed</summary>
        <ul>{marks.map((m) => <li key={m.mark_id}>{when(m)} snap: {what(m)}
          <span className="muted"> · entered {fmtTs(m.entered_ts).slice(5, 16)}{m.note ? ` · ${m.note}` : ""}{m.in_force ? " · in force" : ""}</span>{" "}
          <button type="button" className="link-btn" disabled={busy} onClick={() => onOpen(m)}>Open</button></li>)}</ul></details>}
    </div>
  );
}
