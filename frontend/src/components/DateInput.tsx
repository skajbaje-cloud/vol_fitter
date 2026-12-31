import { useState } from "react";

/** A typed or picked trading day. While it's typed, only complete dates in range take effect; others are left alone. */
export function DateInput({ label, value, days, onChange }: { label: string; value: string; days: string[]; onChange: (day: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const first = days[0], last = days[days.length - 1];
  return <input type="date" className="date-input" aria-label={label} value={draft ?? value} min={first} max={last} onBlur={() => setDraft(null)}
    onChange={(e) => {
      const typed = e.target.value;
      setDraft(typed);
      if (typed >= first && typed <= last) onChange(days.find((d) => d >= typed)!);
    }} />;
}
