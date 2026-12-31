import type {
  DynamicsMark, DynamicsRow, ExpiryFit, FitCoverage, FitMode, JobOut, NameIn, NameOut, NamePatch, ParamHistoryRow, ScheduleItemIn, ScheduleOut, SchedulerStatus,
  GpiqSurface, ReportOut, SmileOut, SplineExpiry, CoupledName, CoupledRunMode, CoupledSurface, StrategyScript,
  DivRepoForward, DivRepoKind, DivRepoVersion, DivRepoVersionIn, ForwardSource,
  CarryDiv, CarryGuess, CarryLevel, CarryMark, CarryMarkIn, CarryRlhf, CarrySchedule, CarrySnap, CarryVols, CarryVolsIn, DivFetch,
  BoxOut, RateCurve, RateCurveIn, RateScheduleRow, RateSnap, SpreadMark, SpreadPoint, RateSnapDetail,
} from "./types";

// Relative URLs: the page is always served from the same origin as the API
// (FastAPI in prod/tunnel, Vite's /api proxy in dev), so nothing is hardcoded.
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail: unknown = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return (res.status === 204 ? undefined : res.json()) as Promise<T>;
}

// A snapshot's maturities and smiles never change once written, so cache them.
const cache = new Map<string, Promise<unknown>>();
function cached<T>(url: string): Promise<T> {
  let p = cache.get(url) as Promise<T> | undefined;
  if (!p) {
    p = request<T>(url);
    cache.set(url, p);
    p.catch(() => cache.delete(url));
  }
  return p;
}

const enc = encodeURIComponent;

const post = <T>(url: string, body: unknown, method = "POST") =>
  request<T>(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  names: () => request<NameOut[]>("api/names"),
  snapshots: (name: string) => request<string[]>(`api/names/${enc(name)}/snapshots`),
  maturities: (name: string, snapshot: string) =>
    cached<string[]>(`api/names/${enc(name)}/snapshots/${enc(snapshot)}/maturities`),
  /** forward left out: the one the expiry was fitted on (the name's own setting if it isn't fitted). */
  smile: (name: string, snapshot: string, expiry: string, forward?: ForwardSource) =>
    cached<SmileOut>(`api/smile?${new URLSearchParams({ name, snapshot_ts: snapshot, expiry, ...(forward ? { forward } : {}) })}`),
  jobs: () => request<JobOut[]>("api/jobs"),
  job: (id: number) => request<JobOut>(`api/jobs/${id}`),
  runSnapshots: (names: string[]) => post<JobOut[]>("api/snapshots/run", { names }),
  registerNames: (body: NameIn[]) => post<NameOut[]>("api/names", body),
  patchName: (name: string, patch: NamePatch) => post<NameOut>(`api/names/${enc(name)}`, patch, "PATCH"),
  /** Soft delete: hidden everywhere, data kept; registering the RIC again restores it. */
  deleteName: (name: string) => request<void>(`api/names/${enc(name)}`, { method: "DELETE" }),
  lookup: (rics: string[]) => post<JobOut>("api/names/lookup", { rics }),
  checkChain: (name: string, chain_ric: string) => post<JobOut>("api/names/check", { name, chain_ric }),
  schedule: () => request<ScheduleOut>("api/schedule"),
  saveSchedule: (items: ScheduleItemIn[]) => post<ScheduleOut>("api/schedule", { items }, "PUT"),
  schedulerStatus: () => request<SchedulerStatus>("api/scheduler/status"),
  pauseScheduler: (paused: boolean) => post<SchedulerStatus>("api/scheduler/pause", { paused }),
  /** Every fit starts from (and anchors to) the previous snapshot's fit. */
  runFits: (names: string[], mode: FitMode, snapshot_ts?: string) =>
    post<JobOut[]>("api/fits/run", { names, mode, anchor: true, snapshot_ts }),
  fitCoverage: () => request<FitCoverage[]>("api/fits/coverage"),
  /** Not cached: the model overlay changes on a refit (the server caches the spline fits themselves). */
  splineStudy: (name: string, snapshot: string) => request<SplineExpiry[]>(`api/spline/${enc(name)}/${enc(snapshot)}`),
  expiryFits: (name: string, snapshot: string) => request<ExpiryFit[]>(`api/fits/${enc(name)}/${enc(snapshot)}`),
  /** Every expiry of every snapshot in [start, end] (naive ISO timestamps, both optional), oldest first. Not cached: new snapshots land. */
  paramHistory: (name: string, start?: string, end?: string) => {
    const q = new URLSearchParams();
    if (start) q.set("start", start);
    if (end) q.set("end", end);
    return request<ParamHistoryRow[]>(`api/fits/history/${enc(name)}?${q}`);
  },
  /** Current dynamics marks, one per name group. */
  dynamics: () => request<DynamicsMark[]>("api/dynamics"),
  /** Trial estimate over [start, end] (naive ISO; omitted = open); nothing is stored. ~20 s on all history. */
  estimateDynamics: (body: { start?: string; end?: string; p_max: number }) => post<DynamicsRow[]>("api/dynamics/estimate", body),
  /** Store these trial rows as their groups' current marks; returns the marks after saving. */
  saveDynamics: (rows: DynamicsRow[]) => post<DynamicsMark[]>("api/dynamics/save", { rows }),
  logs: () => request<string[]>("api/logs"),
  couplingReports: () => request<ReportOut[]>("api/reports/coupling"),
  couplingReportUrl: (run: string) => `api/reports/coupling/${enc(run)}`,
  gpiqRuns: () => request<ReportOut[]>("api/reports/gpiq"),
  gpiqSurface: (run: string) => request<GpiqSurface>(`api/reports/gpiq/${enc(run)}`),
  coupledNames: () => request<CoupledName[]>("api/coupled"),
  coupledScript: (name: string) => request<StrategyScript>(`api/coupled/${enc(name)}/script`),
  saveCoupledScript: (name: string, source: string) => post<StrategyScript>(`api/coupled/${enc(name)}/script`, { source }, "PUT"),
  /** preview: files only; latest: also stored as the name's fit (its surface everywhere else). */
  /** What a run on this parent fit would start from. */
  coupledInputs: (name: string, parentTs: string) => request<CoupledName>(`api/coupled/${enc(name)}/inputs?${new URLSearchParams({ parent_ts: parentTs })}`),
  /** The last closes of every coupled name and its parent, from LSEG. */
  getCloses: () => post<JobOut>("api/coupled/closes", {}),
  runCoupled: (name: string, mode: CoupledRunMode, parent_ts: string | null) => post<JobOut>(`api/coupled/${enc(name)}/run`, { mode, parent_ts }),
  coupledRuns: (name: string) => request<ReportOut[]>(`api/coupled/${enc(name)}/runs`),
  coupledSurface: (name: string, run: string) => request<CoupledSurface>(`api/coupled/${enc(name)}/runs/${enc(run)}`),
  /** Every version, newest first; key is a currency for discount curves, a name for repo and divs. */
  divRepoVersions: (kind: DivRepoKind, key: string) => request<DivRepoVersion[]>(`api/div-repo/${kind}/${enc(key)}`),
  saveDivRepo: (kind: DivRepoKind, key: string, body: DivRepoVersionIn) => post<DivRepoVersion>(`api/div-repo/${kind}/${enc(key)}`, body),
  divRepoCurrencies: () => request<string[]>("api/div-repo/currencies"),
  /** A snapshot's implied forwards next to the div repo's (its latest snapshot if none is given). */
  divRepoForward: (name: string, snapshot?: string) =>
    request<DivRepoForward>(`api/div-repo/forward?${new URLSearchParams({ name, ...(snapshot ? { snapshot_ts: snapshot } : {}) })}`),
  rateCurves: () => request<RateCurve[]>("api/rates/curves"),
  addRateCurve: (c: RateCurveIn) => post<RateCurve>("api/rates/curves", c),
  saveRateCurve: (id: number, c: RateCurveIn) => post<RateCurve>(`api/rates/curves/${id}`, c, "PUT"),
  snapRateCurve: (id: number) => post<JobOut>(`api/rates/curves/${id}/snap`, {}),
  backfillRateCurve: (id: number, start: string, end: string) => post<JobOut>(`api/rates/curves/${id}/backfill`, { start, end }),
  rateSchedule: () => request<RateScheduleRow[]>("api/rates/schedule"),
  saveRateSchedule: (curveId: number, s: Omit<ScheduleItemIn, "name">) => post<RateScheduleRow[]>(`api/rates/schedule/${curveId}`, s, "PUT"),
  /** Names with European options, whose call/put pairs show the discounting spread. */
  boxNames: () => request<string[]>("api/rates/box/names"),
  box: (name: string, snapshot: string) => request<BoxOut>(`api/rates/box?${new URLSearchParams({ name, snapshot_ts: snapshot })}`),
  spreadMarks: (currency: string, house: string) => request<SpreadMark[]>(`api/rates/discount-spread/${currency}?clearing_house=${house}`),
  saveSpreadMark: (currency: string, m: { clearing_house: string; applies_from: string; points: SpreadPoint[] }) =>
    post<SpreadMark[]>(`api/rates/discount-spread/${currency}`, m),
  /** LSEG's dividends from today on, or from the day of the snap they will be checked against. */
  carrySchedule: (name: string, snapshot: string | null) =>
    request<CarrySchedule>(`api/carry/${enc(name)}/schedule${snapshot ? `?${new URLSearchParams({ snapshot_ts: snapshot })}` : ""}`),
  carrySnap: (name: string, snapshot: string) => request<CarrySnap>(`api/carry/${enc(name)}/snap?${new URLSearchParams({ snapshot_ts: snapshot })}`),
  /** Dividends and repo moved to fit the snap's forwards, each held weakly to the amount given. */
  carryGuess: (body: { name: string; snapshot_ts: string; dividends: Omit<CarryDiv, "basis">[] }) => post<CarryGuess>("api/carry/first-guess", body),
  carryRlhf: (name: string) => request<CarryRlhf>(`api/carry/${enc(name)}/rlhf`),
  carryVols: (body: CarryVolsIn) => post<CarryVols>("api/carry/vols", body),
  /** The starting level that fits dividends and repo already set to this snap's forwards. */
  carryLevel: (body: { name: string; snapshot_ts: string; repo: number; dividends: { ex_date: string; amount: number }[] }) => post<CarryLevel>("api/carry/level", body),
  /** The latest first. */
  carryMarks: (name: string) => request<CarryMark[]>(`api/carry/${enc(name)}/marks`),
  contributeCarry: (name: string, m: CarryMarkIn) => post<{ mark_id: number; warning: string | null; marks: CarryMark[] }>(`api/carry/${enc(name)}/marks`, m),
  fetchDividends: (names: string[]) => post<DivFetch[]>("api/carry/dividends/fetch", { names }),
  /** Newest first, unusable ones included. */
  rateSnaps: (id: number) => request<RateSnap[]>(`api/rates/curves/${id}/snaps?limit=500`),
  rateSnap: (snapId: number) => request<RateSnapDetail>(`api/rates/snaps/${snapId}`),
  /** A fit rewrites a snapshot's params, so cached smiles (which carry them) must be re-read. */
  forgetSmiles: () => { for (const k of [...cache.keys()]) if (k.startsWith("api/smile?")) cache.delete(k); },
};

export function nearestExpiry(expiries: string[], target: string): string | undefined {
  const t = Date.parse(target);
  return [...expiries].sort((a, b) => Math.abs(Date.parse(a) - t) - Math.abs(Date.parse(b) - t))[0];
}
