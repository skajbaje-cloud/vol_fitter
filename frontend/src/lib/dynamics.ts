// Client-side copy of vol_fitter/dynamics/model.py: how the fitted smile moves when the forward moves.
//   u = -ln(F_to / F_from) / (atm sqrt(T))          the move in z, from pre-move atm and T
//   atm + lam_a skew u + del_a u^2,   skew + lam_s (kappa_put + kappa_call) u,   kappa + nu u
// Coefficients come from the dynamics_coefs table (one current mark per name group, "ALL" as fallback).
import type { DynamicsMark, NameOut } from "../types";
import type { ZParams } from "./zquad";

export const ALL_GROUPS = "ALL";

/** The name's group mark, or the pooled one when its group has none. */
export function markFor(name: string, names: NameOut[], marks: DynamicsMark[]): DynamicsMark | null {
  const group = names.find((n) => n.name === name)?.group_name;
  return marks.find((m) => m.group_name === group) ?? marks.find((m) => m.group_name === ALL_GROUPS) ?? null;
}

export const zMove = (fFrom: number, fTo: number, atm: number, T: number) => -Math.log(fTo / fFrom) / (atm * Math.sqrt(T));

export function predictParams(p: ZParams, u: number, c: DynamicsMark): ZParams {
  return {
    atm: p.atm + c.lam_a * p.skew * u + c.del_a * u * u,
    skew: p.skew + c.lam_s * (p.kp + p.kc) * u,
    kp: p.kp + c.nu_p * u,
    kc: p.kc + c.nu_c * u,
  };
}
