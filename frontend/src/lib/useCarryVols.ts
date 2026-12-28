import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { CarryVols, CarryVolsIn } from "../types";

const SETTLE_MS = 220;
export type VolsQuery = Omit<CarryVolsIn, "scope">;

/** Vols that follow the sliders. One request at a time and always for the newest position: the strikes near the money
 *  while something moves, then the whole chain, with implied forwards read again, once it stops. */
export function useCarryVols(query: VolsQuery | null) {
  const [vols, setVols] = useState<CarryVols | null>(null);
  const [settled, setSettled] = useState<CarryVols | null>(null);
  const [error, setError] = useState("");
  const next = useRef<CarryVolsIn | null>(null), wanted = useRef<VolsQuery | null>(null), busy = useRef(false);

  const pump = useCallback(async () => {
    if (busy.current) return;
    busy.current = true;
    while (next.current) {
      const ask = next.current;
      next.current = null;
      const current = () => wanted.current?.name === ask.name && wanted.current.snapshot_ts === ask.snapshot_ts;
      try {
        const got = await api.carryVols(ask);
        if (!current()) continue;
        setVols(got); setError("");
        if (ask.scope === "full") setSettled(got);
      } catch (e) {
        if (current()) setError((e as Error).message);
      }
    }
    busy.current = false;
  }, []);

  const snap = query && `${query.name} ${query.snapshot_ts}`;
  useEffect(() => { setVols(null); setSettled(null); setError(""); }, [snap]);
  useEffect(() => {
    wanted.current = query;
    if (!query) { next.current = null; return; }
    next.current = { ...query, scope: "near" };
    void pump();
    const t = setTimeout(() => { next.current = { ...query, scope: "full" }; void pump(); }, SETTLE_MS);
    return () => clearTimeout(t);
  }, [query, pump]);

  return { vols, settled, error };
}
