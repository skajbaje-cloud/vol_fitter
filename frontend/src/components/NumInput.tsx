import { useEffect, useRef, useState } from "react";

interface Props { label: string; value: number; digits: number; min?: number; max?: number; disabled?: boolean; onChange: (v: number) => void }

/** A typed number that follows its slider, except while it's being typed in. Takes effect on Enter or on leaving. */
export function NumInput({ label, value, digits, min = -Infinity, max = Infinity, disabled, onChange }: Props) {
  const shown = value.toFixed(digits);
  const [text, setText] = useState(shown);
  const typing = useRef(false);
  useEffect(() => { if (!typing.current) setText(shown); }, [shown]);
  const commit = () => {
    typing.current = false;
    const v = Number(text.replace("−", "-"));
    if (text.trim() && Number.isFinite(v) && v >= min && v <= max && text !== shown) onChange(v); else setText(shown);
  };
  return <input className="num-input mono" inputMode="decimal" aria-label={label} value={text} disabled={disabled}
    onFocus={() => { typing.current = true; }} onChange={(e) => setText(e.target.value)} onBlur={commit}
    onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} />;
}
