# Distributions of skew and kappas (2026-11-18)

Data: 4,631 fitted expiries, 74 names, 10 days (2026-11-06 → 11-17). Only 11-16 covers every name. These are
mostly independent per-expiry fits, using the latest snapshot per name per day, status ok, ≥ 80% inside.
"Well-quoted" means the quotes decided the parameter: ≥ 3 tight (half-spread ≤ 2 vol) two-sided strikes in
that region (the pin flags backfilled on 2026-11-17). Units: vol points; rsd = 1.4826 × MAD.

## 1. Groups sit apart; within a group κ is fairly flat in T

| | skew | κ_put | κ_call |
|---|---|---|---|
| Index | +3.1 to +4.8 | 3.2–3.6 | 0.8–1.4 |
| US Single | +2.1 to +2.7 (0.6 beyond 1y) | ≈ 2.0 | ≈ 1.1 (0.3 beyond 1y) |
| US ETF | +1.5 → −0.3 beyond 1y | 1.3–2.5 | 1.0 → −0.2 beyond 1y |
| Asia Single | ≈ −0.2 | ≈ 1.8 | ≈ 1.7 |

The Index figures look tight partly because only 4–6 names repeat across days.

## 2. Names differ far more than they move day to day

| group | between names | within one name | same expiry, day to day |
|---|---|---|---|
| Asia Single | 1.1–1.3 | 0.2 | 0.4 |
| US Single | 0.6–0.7 | 0.4–0.7 | 0.4 |
| US ETF | 0.6–1.1 | 0.5 | 0.5–0.7 |

A name's own recent level is about 5× tighter than its group for Asia singles, and 1.5–2× tighter for US names.
A band around the name's own yesterday was considered and not adopted (2026-11-18): the user is wary of damping
genuine day-to-day moves.

## 3. κ / σ_atm clusters better for κ_call, not for κ_put

κ moves with ATM vol (correlation ≈ 0.5). Scaling by σ_atm roughly halves the across-name CV of κ_call
(Index 0.45 → 0.20, US ETF 1.06 → 0.52). It does nothing, or slightly worse, for κ_put.

## 4. A 2σ group band (leave-one-name-out, 2026-11-16)

- Half-width ≈ 1.2–2.6 vol.
- Outside the band: 5–20% of well-quoted expiries (Index 17–40%, n = 5 names), by a median of only 0.14–0.45.
  For poorly quoted expiries it's 19–43%, by 0.8–1.9.
- Normal tails would put 5% outside 2σ; the excess reflects lasting differences between names.
- It catches gross failures (2202.HK κ_put −6 vol vs a band edge of ≈ −0.6) and only nudges well-quoted fits.

Adopted 2026-11-18 as a penalty that is zero inside the band: `GROUP_BAND_NSIGMA` (2), around yesterday's group median.
