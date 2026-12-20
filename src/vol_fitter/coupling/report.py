"""Validation plots for the coupling (PNG): one figure per step k >= 2, plus the NIG shape fit."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from vol_fitter.coupling import chain, nig  # noqa: E402
from vol_fitter.coupling.marginals import model_smile_error  # noqa: E402
from vol_fitter.coupling.models import CouplingResult  # noqa: E402

COND_QUANTILES = (0.01, 0.10, 0.25, 0.50, 0.75, 0.90, 0.99)
# diverging: down months orange, median gray, up months blue (dark = further out)
COND_COLORS = ("#b4471b", "#f47230", "#f7a67e", "#8a8a8a", "#84b9f3", "#257de0", "#0f4a96")
MARKET, MODEL = "#191919", "#257de0"
INK2, GRID = "#666666", "#e7e7e7"


def _style(ax) -> None:
    ax.grid(True, color=GRID, linewidth=0.6)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#c2c2c2")
    ax.tick_params(colors=INK2, labelsize=8)
    ax.xaxis.label.set_color(INK2)
    ax.yaxis.label.set_color(INK2)


def plot_step(res: CouplingResult, k: int, path: Path) -> None:
    st, mg, shape = res.steps[k - 1], res.marginals[k - 1], res.shape
    z_prev, y = res.Z[:, k - 2], res.Y[:, k - 1]
    fig = plt.figure(figsize=(16, 8.5), constrained_layout=True)
    gs = fig.add_gridspec(3, 3, height_ratios=[1, 1, 1])
    ax_d = fig.add_subplot(gs[:, 0])
    ax_v, ax_h = fig.add_subplot(gs[:2, 1]), fig.add_subplot(gs[2, 1])
    ax_s, ax_e = fig.add_subplot(gs[:2, 2]), fig.add_subplot(gs[2, 2])

    zq = np.quantile(z_prev, COND_QUANTILES)
    sig = chain.sigma_k(zq, st.v0, st.beta, st.z_mean_prev, shape, k)
    mu = chain.mu_k(sig, shape)
    x = np.linspace(mu.min() - 5 * sig.max(), mu.max() + 4 * sig.max(), 600)
    for q, zz, s, m, c in zip(COND_QUANTILES, zq, sig, mu, COND_COLORS):
        ax_d.plot(x, nig.pdf(shape, (x - m) / s) / s, color=c, linewidth=2,
                  label=f"{q:>4.0%} z={zz:+.3f}  vol {s / np.sqrt(st.tau):.1%}")
    ax_d.set_xlabel(f"Z_{k} = ln(S_T{k}/S_T{k-1}) - ln(F{k}/F{k-1})")
    ax_d.set_ylabel("density")
    ax_d.set_title(f"Z_{k} | Z_{k-1} = z\nat quantiles of Z_{k-1}", fontsize=10)
    ax_d.legend(fontsize=8, frameon=False, loc="upper left", title="quantile of Z_prev", title_fontsize=8)

    lo, hi = np.quantile(z_prev, [0.001, 0.999])
    zz = np.linspace(lo, hi, 300)
    ax_v.plot(zz, 100 * chain.sigma_k(zz, st.v0, st.beta, st.z_mean_prev, shape, k) / np.sqrt(st.tau),
              color=MODEL, linewidth=2)
    ax_v.axhline(100 * st.cond_atm_vol, color=INK2, linewidth=1, linestyle=":")
    ax_v.set_ylabel("conditional vol (%, ann.)")
    ax_v.set_title(f"sigma_{k}(z)/sqrt(tau)\nv0 = {st.v0:.3g}, beta = {st.beta:.3g}, "
                   f"cond ATM vol {st.cond_atm_vol:.1%}", fontsize=10)
    ax_h.hist(z_prev[(z_prev >= lo) & (z_prev <= hi)], bins=120, density=True, color="#b6d5f8", edgecolor="none")
    ax_h.set_xlim(ax_v.get_xlim())
    ax_h.set_xlabel(f"z = Z_{k-1}")
    ax_h.set_ylabel("density of Z_prev")

    zs, mkt, model = model_smile_error(y, mg, res.config)
    ax_s.plot(zs, 100 * mkt, color=MARKET, linewidth=2, label="market")
    ax_s.plot(zs, 100 * model, color=MODEL, linewidth=2, linestyle="--", label="model (paths)")
    ax_s.set_ylabel("implied vol (%)")
    ax_s.legend(fontsize=8, frameon=False)
    ax_s.set_title(f"Y_{k} marginal ({mg.expiry})\nW1 = {st.w1:.2e},  vol RMS = {st.vol_rmse:.2f} pts, "
                   f"max {st.vol_max:.2f}", fontsize=10)
    ax_e.axhline(0, color="#c2c2c2", linewidth=1)
    ax_e.plot(zs, 100 * (model - mkt), color=MODEL, linewidth=2)
    ax_e.set_xlabel("z = Phi^-1(call delta)  (positive = low strikes)")
    ax_e.set_ylabel("model - market (vol pts)")
    for ax in (ax_d, ax_v, ax_h, ax_s, ax_e):
        _style(ax)
    fig.suptitle(f"Step {k}: {res.marginals[k - 2].expiry} -> {mg.expiry}  (tau = {st.tau:.4f})", fontsize=12)
    fig.savefig(path, dpi=110)
    plt.close(fig)


def plot_shape(res: CouplingResult, path: Path) -> None:
    mg = res.marginals[res.config.shape_step - 1]
    shape = res.shape
    kmid, dens = mg.pdf()
    mean, sd = res.shape_loc
    if not np.isfinite(sd):          # shape given, not fitted: place it by the market's quantiles
        u = nig.trimmed_u(2000, res.config.u_lo)
        sd, mean = np.polyfit(nig.quantile(shape, u), mg.quantile(u), 1)
    keep = dens > 1e-8
    fig, ax = plt.subplots(figsize=(9, 5.5), constrained_layout=True)
    ax.semilogy(kmid[keep], dens[keep], color=MARKET, linewidth=2, label="market (smile)")
    xx = np.linspace(kmid[keep].min(), kmid[keep].max(), 800)
    ax.semilogy(xx, nig.pdf(shape, (xx - mean) / sd) / sd, color=MODEL, linewidth=2, linestyle="--",
                label="fitted NIG")
    ax.set_ylim(dens[keep].max() * 1e-7, dens[keep].max() * 3)
    ax.set_xlabel(f"Y_1 = ln(S/F) at {mg.expiry}")
    ax.set_ylabel("density (log scale)")
    ax.set_title(f"NIG shape: skew s = {shape.s:.3f}, excess kurtosis = {shape.kappa:.3f}, W1 = {res.shape_w1:.2e}",
                 fontsize=10)
    ax.legend(frameon=False, fontsize=9)
    _style(ax)
    fig.savefig(path, dpi=110)
    plt.close(fig)


def write_report(res: CouplingResult, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = [out_dir / "shape_nig.png"]
    plot_shape(res, paths[0])
    for k in range(2, len(res.steps) + 1):
        p = out_dir / f"step_{k:02d}.png"
        plot_step(res, k, p)
        paths.append(p)
    return paths
