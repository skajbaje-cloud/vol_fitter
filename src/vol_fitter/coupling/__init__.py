"""Multi-expiry coupling of an underlying's law from its per-expiry smiles (docs/plans/covered_call_coupling_plan.md)."""
from vol_fitter.coupling.calibrate import calibrate, steps_table, trials_table
from vol_fitter.coupling.marginals import marginal_from_samples, marginal_from_smile
from vol_fitter.coupling.models import (CouplingConfig, CouplingError, CouplingResult, LambdaTrial, MarketMarginal,
                                        NigShape, StepFit)

__all__ = ["CouplingConfig", "CouplingError", "CouplingResult", "LambdaTrial", "MarketMarginal", "NigShape", "StepFit",
           "calibrate", "marginal_from_samples", "marginal_from_smile", "steps_table", "trials_table"]
