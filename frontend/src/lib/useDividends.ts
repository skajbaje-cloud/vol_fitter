import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { CarryGuess, CarryMark, CarryRlhf, CarrySchedule, CarrySnap, StartedFrom } from "../types";
import { ADDED, CURVES, cents, dividendRows, fitStart, paid, startAt, toMarked, withFit, type Curve, type DivRow, type PerCurve } from "./carry";

interface Loaded {
  name: string; schedule: CarrySchedule; rlhf: CarryRlhf | null; marks: CarryMark[];
  snapshot: string | null;        // the newest one
  snap: CarrySnap | null;         // null: nothing to check against, and why
  noCheck: string;
}

type Forwards = Map<string, number>;         // by expiry
const there = (curve: Curve, d: Loaded, mark: CarryMark | null) => (curve === "mark" ? !!mark : curve === "lseg" ? !!d.schedule.fetched_ts : curve === "rlhf" && d.rlhf?.status === "ready");
const repoAt = (curve: Curve, d: Loaded, mark: CarryMark | null, guess: CarryGuess | null) =>
  (curve === "mark" ? mark?.repo : curve === "forwards" ? guess?.repo : curve === "rlhf" ? d.rlhf?.repo : null) ?? d.snap?.market.discount_spread ?? d.schedule.repo;

/** One name's dividends and repo: LSEG's list, what was last contributed and yours. They need no snap; when there is one, the newest is
 *  opened to check them against and to fit them to. */
export function useDividends(name: string, latest: string | null) {
  const [data, setData] = useState<Loaded | null>(null);
  const [base, setBase] = useState<CarryMark | null>(null);        // the contribution on screen; null: LSEG's list
  const [all, setAll] = useState<DivRow[]>([]);                    // every curve's dividends
  const [rows, setRows] = useState<DivRow[]>([]);                  // yours
  const [repo, setRepo] = useState(0);
  const [guess, setGuess] = useState<CarryGuess | null>(null);
  const [curves, setCurves] = useState<Partial<Record<Curve, Forwards>>>({});      // forwards of the ones that aren't fitted
  const [level, setLevel] = useState<number | null>(null);         // the stock level the forwards start from; holds still while sliders move
  const [from, setFrom] = useState<StartedFrom>("lseg");
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(""), [error, setError] = useState(""), [note, setNote] = useState("");
  const turn = useRef(0), added = useRef(0);

  /** Put a contribution, or LSEG's list, on screen; then solve its stock level on the snap and fit it to the forwards. */
  const open = useCallback(async (d: Loaded, mark: CarryMark | null) => {
    const mine = ++turn.current, stale = () => mine !== turn.current;
    const union = dividendRows(d.schedule, mark, d.rlhf?.dividends ?? []), curve: Curve = mark ? "mark" : "lseg", begin = startAt(curve, union);
    const s0 = repoAt(curve, d, mark, null), on = { name: d.name, snapshot_ts: d.snapshot ?? "" };
    setData(d); setBase(mark); setAll(union); setRows(begin); setRepo(s0); setFrom(mark || union.length ? curve : "manual"); setTouched(false); setGuess(null); setCurves({}); setLevel(null);
    if (!d.snap) { setBusy(""); return; }
    const solve = async (c: Curve, rows: DivRow[]) => {
      const got = await api.carryLevel({ ...on, repo: repoAt(c, d, mark, null), dividends: paid(rows) });
      if (!stale() && there(c, d, mark)) setCurves((all) => ({ ...all, [c]: new Map(got.forwards.map((f) => [f.expiry, f.model])) }));
      return got.level;
    };
    try {
      setBusy("Reading the snap's forwards…");
      const level = await solve(curve, begin);
      if (stale()) return;
      setLevel(level);
      if (!there(curve, d, mark)) return;                              // neither LSEG's list nor a contribution: nothing to fit
      setBusy("Fitting dividends and repo to the forwards…");
      const rest = (["lseg", "rlhf"] as const).filter((c) => c !== curve && there(c, d, mark));
      const [g] = await Promise.all([api.carryGuess({ ...on, dividends: fitStart(begin).map(({ key: _, ...d }) => d) }), ...rest.map((c) => solve(c, startAt(c, union)))]);
      if (stale()) return;
      setGuess(g); setAll((a) => withFit(a, begin, g)); setRows((a) => withFit(a, begin, g));
    } catch (e) { if (!stale()) setError((e as Error).message); } finally { if (!stale()) setBusy(""); }
  }, []);

  const load = useCallback(async () => {
    if (!name) return;
    const mine = ++turn.current, stale = () => mine !== turn.current;
    setData(null); setError(""); setBusy("Reading dividends…");
    try {
      const [snaps, marks, rlhf] = await Promise.all([api.snapshots(name), api.carryMarks(name), api.carryRlhf(name)]);
      const snapshot = snaps[0] ?? null;
      const [schedule, snap] = await Promise.all([api.carrySchedule(name, snapshot),
        snapshot ? api.carrySnap(name, snapshot).catch((e: Error) => e.message) : `${name} has no priced snap yet.`]);
      if (stale()) return;
      const checked = typeof snap !== "string";
      await open({ name, schedule, rlhf, marks, snapshot, snap: checked ? snap : null, noCheck: checked ? "" : snap }, marks[0] ?? null);
    } catch (e) { if (!stale()) { setError((e as Error).message); setBusy(""); } }
  }, [name, open]);

  // A newer snap is opened by itself, unless that would lose what's being edited.
  const editing = useRef(false);
  editing.current = touched && data?.name === name;
  useEffect(() => { if (!editing.current) { setNote(""); void load(); } }, [load, latest]);

  async function start(curve: Curve) {
    if (!data) return;
    if (curve === "mark" && !base) return void open(data, data.marks[0]);
    const r = startAt(curve, all), s = repoAt(curve, data, base, guess);
    setFrom(curve); setRows(r); setRepo(s); setTouched(false); setError("");
    if (curve === "forwards" && guess) setLevel(guess.level);
    else if (data.snap) {
      const mine = turn.current;
      try {
        const got = await api.carryLevel({ name: data.name, snapshot_ts: data.snap.snapshot_ts, repo: s, dividends: paid(r) });
        if (mine === turn.current) setLevel(got.level);
      } catch (e) { if (mine === turn.current) setError((e as Error).message); }
    }
  }

  async function fetchLseg() {
    setBusy("Asking LSEG…"); setError(""); setNote("");
    try {
      const [r] = await api.fetchDividends([name]);
      if (r.status === "failed") { setError(`LSEG: ${r.detail}`); setBusy(""); return; }
      await load();
      setNote(`${r.status === "new" ? "Stored" : "Nothing has changed since the last fetch"}: ${r.detail}.`);
    } catch (e) { setError((e as Error).message); setBusy(""); }
  }

  async function contribute(text: string): Promise<boolean> {
    if (!data) return false;
    setBusy("Saving…"); setError(""); setNote("");
    try {
      const out = await api.contributeCarry(data.name, { repo, started_from: from, dividends: toMarked(rows), note: text });
      if (out.warning) setError(out.warning); else setNote(`Contributed for ${data.name}.`);
      void open({ ...data, marks: out.marks }, out.marks[0]);
      return true;
    } catch (e) { setError((e as Error).message); setBusy(""); return false; }
  }

  const change = (key: string, patch: Partial<DivRow>) => {
    setTouched(true);
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch, ...(patch.amount != null ? { amount: cents(patch.amount) } : {}) } : r)));
  };
  const remove = (key: string) => { setTouched(true); setRows((rs) => rs.filter((r) => r.key !== key)); };
  const add = (date: string) => {
    setTouched(true);
    setRows((rs) => [...rs, { key: `m${++added.current}`, kind: "manual", basis: ADDED, lsegDate: null, lseg: null, mark: null, forwards: null, rlhf: null, from: null,
      date, amount: cents(rs.length ? rs[rs.length - 1].amount : 0.1), locked: false }]);
  };
  const setOwnRepo = (v: number) => { setTouched(true); setRepo(v); };
  const reopen = (m: CarryMark) => { if (data) { setNote(""); setError(""); void open(data, m); } };
  const repos = Object.fromEntries(CURVES.map((c) => [c, data && (c === "forwards" ? !!guess : there(c, data, base)) ? repoAt(c, data, base, guess) : null])) as PerCurve<number>;
  return { data, base, rows, repo, repos, level, guess, curves, from, touched, busy, error, note, load, start, reopen, fetchLseg, contribute, change, remove, add, setRepo: setOwnRepo };
}
