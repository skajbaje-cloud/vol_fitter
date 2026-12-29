import { useEffect, useState } from "react";
import { api } from "../api";
import { ParamsPanel } from "../components/ParamsPanel";
import { Seg, X_OPTIONS } from "../components/Seg";
import { SeriesPanel } from "../components/SeriesPanel";
import { type BaseMode, SmileChart, predictable } from "../components/SmileChart";
import { SmileGrid } from "../components/SmileGrid";
import { seriesLabel } from "../lib/format";
import type { Compare, DynamicsMark, ForwardSource, NameOut, SeriesSpec, SmileOut, XMode } from "../types";

interface Props {
  names: NameOut[];
  series: SeriesSpec[];
  setSeries: (updater: (prev: SeriesSpec[]) => SeriesSpec[]) => void;
  /** Bumped when a fresh series is loaded in here from elsewhere ("Plot" buttons, grid cells). */
  resetKey: number;
  onOpenInPlots: (spec: Omit<SeriesSpec, "id" | "baseline">) => void;
}

type View = "single" | "grid";
type ForwardView = "fit" | ForwardSource;
const FORWARD_VIEWS = [
  { value: "fit" as const, label: "As fitted" }, { value: "implied" as const, label: "Implied" },
  { value: "div_repo" as const, label: "Div repo" },
];

export function PlotsPage({ names, series, setSeries, resetKey, onOpenInPlots }: Props) {
  const [view, setView] = useState<View>("single");
  const [xMode, setXMode] = useState<XMode>("delta");
  const [compare, setCompare] = useState<Compare>("diff");
  const [baseMode, setBaseMode] = useState<BaseMode>("quoted");
  const [fwd, setFwd] = useState<ForwardView>("fit");
  const [marks, setMarks] = useState<DynamicsMark[]>([]);
  useEffect(() => { api.dynamics().then(setMarks, () => setMarks([])); }, []);
  useEffect(() => setView("single"), [resetKey]);
  const [focusedId, setFocusedId] = useState<number | null>(null);
  const [smiles, setSmiles] = useState<Record<number, SmileOut | undefined>>({});
  const [errors, setErrors] = useState<Record<number, string>>({});

  useEffect(() => {
    let live = true;
    series.forEach((s) => {
      api.smile(s.name, s.snapshot, s.expiry, fwd === "fit" ? undefined : fwd).then(
        (smile) => {
          if (!live) return;
          setSmiles((m) => ({ ...m, [s.id]: smile }));
          setErrors((e) => Object.fromEntries(Object.entries(e).filter(([k]) => Number(k) !== s.id)));
        },
        (err: Error) => {
          if (live) setErrors((e) => ({ ...e, [s.id]: err.message }));
        },
      );
    });
    return () => { live = false; };
  }, [series, fwd]);

  async function addSeries() {
    // New series defaults to the same smile one snapshot earlier -- the most common comparison.
    const from = series.find((s) => s.id === focusedId) ?? series[series.length - 1];
    const snaps = await api.snapshots(from.name);
    const older = snaps[snaps.indexOf(from.snapshot) + 1] ?? from.snapshot;
    const id = Math.max(...series.map((s) => s.id)) + 1;
    setSeries((prev) => [...prev, { ...from, id, snapshot: older, baseline: false }]);
    setFocusedId(id);
  }

  const focused = series.find((s) => s.id === focusedId) ?? series[series.length - 1];
  const baseline = series.find((s) => s.baseline) ?? series[0];
  const canPredict = series.some((s) => predictable(s, baseline));
  const viewSwitch = (
    <div className="field"><span className="field-label">View</span>
      <Seg label="View" value={view} onChange={setView} options={[{ value: "single", label: "Single" }, { value: "grid", label: "Grid" }]} />
    </div>
  );

  return (
    <>
      <div hidden={view !== "single"}>
        <div className="toolbar">
          {viewSwitch}
          <div className="field"><span className="field-label">X axis</span>
            <Seg label="X axis" value={xMode} options={X_OPTIONS} onChange={setXMode} />
          </div>
          <div className="field" title="The forward the quotes and the curve's strikes are put on. As fitted: the one each expiry was fitted on (the name's own setting if not fitted). Div repo: built from the snapshot's spot and the name's div repo (Div repo tab), quote IVs recomputed. A name fitted as American opens on its American forwards and vols; Implied shows it as European.">
            <span className="field-label">Forward</span>
            <Seg label="Forward" value={fwd} options={FORWARD_VIEWS} onChange={setFwd} />
          </div>
          {series.length > 1 && (
            <div className="field" title="Lower panel: each series' mid (or fitted curve, for a fitted series) against the baseline's. Pick the baseline in the series list.">
              <span className="field-label">Compare to baseline</span>
              <Seg label="Compare to baseline" value={compare} onChange={setCompare} options={[
                { value: "diff", label: "Difference" }, { value: "ratio", label: "Ratio" }]} />
            </div>
          )}
          {canPredict && (
            <div className="field" title="Predicted: the baseline's fit moved to each later (or earlier) snapshot's forward by the smile-dynamics model, so the lower panel shows only what the model did not expect. Needs the same underlying and expiry.">
              <span className="field-label">Baseline</span>
              <Seg label="Baseline" value={baseMode} onChange={setBaseMode} options={[
                { value: "quoted", label: "As quoted" }, { value: "predicted", label: "Predicted" }]} />
            </div>
          )}
        </div>

        <div className="plots-layout">
          <div className="panel chart-box">
            <SmileChart series={series} smiles={smiles} xMode={xMode} compare={compare}
              baseMode={canPredict ? baseMode : "quoted"} names={names} marks={marks} />
            {series.filter((s) => errors[s.id]).map((s) => <div key={s.id} className="note error">{seriesLabel(s)}: {errors[s.id]}</div>)}
          </div>
          <div className="side-stack">
            <SeriesPanel series={series} names={names} focusedId={focused?.id ?? null} showBaseline={series.length > 1}
              onChange={setSeries} onFocus={setFocusedId} onAdd={addSeries} />
            <ParamsPanel smile={focused ? smiles[focused.id] : undefined} />
          </div>
        </div>
      </div>
      {view === "grid" && <SmileGrid names={names} viewSwitch={viewSwitch} onOpenInPlots={onOpenInPlots} />}
    </>
  );
}
