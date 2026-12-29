interface Tick { at: number; label: string; strong?: boolean }
interface Props {
  label: string; value: number; min: number; max: number; step: number; ticks?: Tick[]; disabled?: boolean;
  text?: string;                  // read out instead of the number
  onChange: (v: number) => void;
}

const THUMB = 14;                 // px; the thumb's centre stays half of this inside each end

/** A range slider with marks under its track. */
export function TickSlider({ label, value, min, max, step, ticks = [], disabled, text, onChange }: Props) {
  const place = (at: number) => { const f = (at - min) / (max - min || 1); return `calc(${THUMB / 2}px + (100% - ${THUMB}px) * ${f.toFixed(4)})`; };
  return (
    <div className="tick-slider">
      <input type="range" aria-label={label} aria-valuetext={text} min={min} max={max} step={step} value={value} disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))} />
      <div className="ticks" aria-hidden="true">
        {ticks.filter((t) => t.at >= min && t.at <= max).map((t) => <i key={`${t.at} ${t.label}`} className={t.strong ? "strong" : ""} style={{ left: place(t.at) }} title={t.label} />)}
      </div>
    </div>
  );
}
