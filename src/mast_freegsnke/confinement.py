"""Confinement H-factor (item 4): tau_E and IPB98(y,2) H98y2 from FAIR-MAST Level-2.

History: v11.43.0 shipped the four-item physics upgrade WITHOUT tau_E because a
Level-2-only scan found no auxiliary heating channel. A thorough FAIR-MAST search
(consolidated metadata of all five Level-2 shot stores, all 34 Level-1 UDA groups,
the tokamark/v1 copy, and the fairmast-meta signal catalogues) then found
``summary/power_nbi`` (UDA ``ANB_TOT_SUM_POWER``, W) present for 30202-30205 and
genuinely absent for 30201 (no Level-1 ``anb`` group; Level-1 ``esm/p_aux`` is the
fill sentinel -1e7; the tokamark summary has no NBI channel). This block therefore:

- computes tau_E for shots whose Level-2 summary carries heating power;
- emits a STRUCTURED NULL (``status=blocked_missing_aux_power`` with the summary
  variable inventory as evidence) for shots without it — never an invented P_aux,
  never a P_ohm-only tau_E that would silently understate P_heat if NBI fired.

Definitions (declared, deterministic — no smoothing, no fits, no timestamps):

- ``tau_E(t) = W(t) / (P_heat(t) - dW/dt(t))`` with ``P_heat = P_ohm + P_nbi``
- ``dW/dt = np.gradient(W, t)`` on the FULL equilibrium time series, windowed
  afterwards (two-sided differences inside the window; one-sided only at the
  ends of the full series, not at the window edges)
- **W thermal** = ``sum(p(psiN) * dV(psiN))`` over the 65-node psiN grid, the
  same construction as the profile-compare pressure archive (p from the archive
  ``dpressure_dpsi`` integral with p(psiN=1)=0, dV polygon-masked inside the
  archived LCFS). PRIMARY for H98y2: IPB98(y,2) was fitted to tau_E built on
  the MHD (kinetic/thermal) stored energy, and MAST's own Level-1 ESM
  ``h_iter98pby2`` channel is consistent with this convention.
- **W diamagnetic** = archive ``wmhd`` (EFM_WPLASMD "Plasma Diamagnetic
  Energy", includes fast-ion content). Reported alongside; H98y2 is also given
  on this basis so the convention choice is visible, never silent.

::

  H98y2 = tau_E / tau_E98
  tau_E98 = C * Ip^0.93 * Bt^0.15 * P^-0.69 * ne^0.41 * R^1.97 * eps^0.19

The coefficients ``(0.0562, 0.93, 0.15, -0.69, 0.41, 1.97, 0.19)`` and their
citation (ITER Physics Basis, Nucl. Fusion 39 (1999) 2175, Eq. 11 — IPB98(y,2)
ELMy H-mode scaling) are declared in the efit_compare authority v1.7, not
hardcoded as magic numbers here. Units: Ip MA, Bt T, P MW, ne 1e19 m^-3, R m,
eps = a/R.

Policies (authority v1.7, always echoed in the output):

- ``ne``  = ``line_average_n_e`` used as the volume-average proxy (declared;
  MAST's own ESM H-factor channel is built on the same line-average ne_bar)
- ``R0``  = ``(rpsi100_in + rpsi100_out) / 2`` — geometric LCFS midplane
  centre (fallback ``magnetic_axis_r``, flagged in ``r0_policy_actual``)
- aggregation = median over the analysis window (``inputs/window.json``)
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

try:
    import xarray as xr

    _HAS_XR = True
except Exception:  # pragma: no cover
    xr = None  # type: ignore
    _HAS_XR = False

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _HAS_MPL = True
except Exception:  # pragma: no cover
    _HAS_MPL = False

# Published IPB98(y,2) fallback ONLY when the authority does not carry the
# coefficients (the shipped authority v1.7 always does — see load_efit_compare_authority).
IPB98Y2_COEFFS_DEFAULT: Tuple[float, ...] = (0.0562, 0.93, 0.15, -0.69, 0.41, 1.97, 0.19)
IPB98Y2_REFERENCE_DEFAULT = (
    "IPB98(y,2): ITER Physics Basis, Nucl. Fusion 39 (1999) 2175, Eq. (11)"
)
IPB98Y2_UNITS = (
    "Ip MA; Bt T; P MW (P_ohm+P_nbi); ne 1e19 m^-3; R m; eps=a/R"
)

NE_POLICY_ALLOWED = ("line_average_as_volume_average_proxy",)
W_POLICY_ALLOWED = ("thermal_primary_diamagnetic_reported",)
R0_POLICY_ALLOWED = ("lcfs_midplane_mean", "magnetic_axis_r")


# ---------------------------------------------------------------------------
# Level-2 summary loader
# ---------------------------------------------------------------------------
def load_summary_confinement(cache_dir: Path, *, group: str = "summary") -> Dict[str, Any]:
    """Load heating/kinetic channels from the Level-2 ``summary`` zarr.

    Missing ``power_nbi`` is NOT an error here — the variable inventory is
    returned so the builder can emit the structured block with evidence.
    """
    if not _HAS_XR:
        return {"ok": False, "error": "xarray_unavailable", "vars": []}
    zpath = Path(cache_dir) / f"{group}.zarr"
    if not zpath.is_dir():
        return {"ok": False, "error": "summary_zarr_missing", "vars": []}
    ds = None
    try:
        ds = xr.open_zarr(str(zpath), consolidated=False)
        vars_ = sorted(str(v) for v in ds.data_vars)
        missing = [v for v in ("time", "power_ohm", "line_average_n_e", "ip") if v not in ds]
        if missing:
            return {
                "ok": False,
                "error": "channels_missing:" + ",".join(missing),
                "vars": vars_,
            }
        return {
            "ok": True,
            "error": None,
            "vars": vars_,
            "time": np.asarray(ds["time"].values, dtype=float),
            "power_ohm_W": np.asarray(ds["power_ohm"].values, dtype=float).ravel(),
            "power_nbi_W": (
                np.asarray(ds["power_nbi"].values, dtype=float).ravel()
                if "power_nbi" in ds
                else None
            ),
            "line_average_n_e_m3": np.asarray(
                ds["line_average_n_e"].values, dtype=float
            ).ravel(),
            "ip_A": np.asarray(ds["ip"].values, dtype=float).ravel(),
        }
    except Exception as e:  # noqa: BLE001 — report-only loader
        return {"ok": False, "error": f"{type(e).__name__}:{e}", "vars": []}
    finally:
        if ds is not None:
            try:
                ds.close()
            except Exception:  # pragma: no cover
                pass


# ---------------------------------------------------------------------------
# IPB98(y,2) scaling
# ---------------------------------------------------------------------------
def ipb98y2_tau_e(
    coeffs: Sequence[float],
    *,
    ip_A: Any,
    bt_T: Any,
    p_heat_W: Any,
    ne_m3: Any,
    r_m: Any,
    a_m: Any,
) -> np.ndarray:
    """Pointwise IPB98(y,2) energy confinement time (s); NaN where undefined."""
    if len(coeffs) != 7:
        raise ValueError(f"ipb98y2 needs 7 coefficients (got {len(coeffs)})")
    c, e_ip, e_bt, e_p, e_ne, e_r, e_eps = (float(x) for x in coeffs)
    ip_ma = np.asarray(ip_A, dtype=float) / 1.0e6
    bt = np.abs(np.asarray(bt_T, dtype=float))
    p_mw = np.asarray(p_heat_W, dtype=float) / 1.0e6
    ne_19 = np.asarray(ne_m3, dtype=float) / 1.0e19
    r = np.asarray(r_m, dtype=float)
    a = np.asarray(a_m, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        eps = np.divide(a, r)
        tau = (
            c
            * np.power(ip_ma, e_ip)
            * np.power(bt, e_bt)
            * np.power(p_mw, e_p)
            * np.power(ne_19, e_ne)
            * np.power(r, e_r)
            * np.power(eps, e_eps)
        )
    tau = np.asarray(tau, dtype=float)
    tau[~np.isfinite(tau) | (tau <= 0.0)] = np.nan
    return tau


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _interp_no_extrap(y: np.ndarray, ty: np.ndarray, tx: np.ndarray) -> np.ndarray:
    """Linear interpolation of ``y(ty)`` onto ``tx``; NaN OUTSIDE the ty extent.

    Edge-clamping is a silent convention — points beyond the summary time
    extent are masked instead of extrapolated.
    """
    y = np.asarray(y, dtype=float)
    ty = np.asarray(ty, dtype=float)
    good = np.isfinite(ty) & np.isfinite(y)
    out = np.full(np.shape(tx), np.nan, dtype=float)
    if good.sum() < 2:
        return out
    o = np.argsort(ty[good])
    ys, ts = y[good][o], ty[good][o]
    inside = (tx >= ts[0]) & (tx <= ts[-1])
    out[inside] = np.interp(tx[inside], ts, ys)
    return out


def _median(a: np.ndarray) -> Optional[float]:
    a = np.asarray(a, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return None
    return float(np.median(a))


def _json_num(v: Any) -> Optional[float]:
    """float for JSON, ``None`` when not finite (never NaN/Infinity literals)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _window_mask(times: np.ndarray, window: Optional[Sequence[float]]) -> np.ndarray:
    m = np.isfinite(times)
    if window is None:
        return np.zeros(times.shape, dtype=bool)
    t0, t1 = float(window[0]), float(window[1])
    return m & (times >= t0) & (times <= t1)


def _col(scalar_cols: Dict[str, Any], key: str) -> np.ndarray:
    """Named series from ``scalar_cols`` as float array (empty when absent).

    Never uses ``dict.get(...) or []`` — that raises on multi-element arrays.
    """
    v = scalar_cols.get(key)
    if v is None:
        return np.empty(0, dtype=float)
    return np.asarray(v, dtype=float)


# ---------------------------------------------------------------------------
# W_thermal(t) over the window (archive p * dV, same construction as the
# profile-compare pressure audit)
# ---------------------------------------------------------------------------
def compute_window_w_thermal(
    *,
    ds: Any,
    times: np.ndarray,
    scalar_cols: Dict[str, np.ndarray],
    window: Optional[Sequence[float]],
    lcfs_vars: Sequence[str],
) -> Optional[np.ndarray]:
    """``W_thermal(t) = sum(p * dV)`` at each window time, NaN elsewhere.

    Reuses ``profile_compare.extract_archive_profiles`` (the audited p(psiN)
    integral + polygon-masked dV). Returns ``None`` when nothing could be
    extracted — the builder then falls back to the diamagnetic channel with
    an explicit flag (never a silent convention switch).
    """
    from .efit_compare import _extract_lcfs_at  # lazy: efit_compare imports this module
    from .profile_compare import extract_archive_profiles

    if window is None:
        return None
    w = np.full(len(times), np.nan, dtype=float)
    need = ("magnetic_axis_r", "magnetic_axis_z", "x_point_r", "x_point_z")
    for i, t in enumerate(times):
        if not (float(window[0]) <= float(t) <= float(window[1])):
            continue
        if not np.isfinite(float(t)):
            continue
        scal: Dict[str, Any] = {}
        ok = True
        for k in need:
            v = scalar_cols.get(k)
            if v is None or i >= len(v) or not np.isfinite(float(v[i])):
                ok = False
                break
            scal[k] = float(v[i])
        if not ok:
            continue
        # extras used only for validation inside the extractor
        for k in ("q95", "q_axis", "volume", "minor_radius"):
            v = scalar_cols.get(k)
            if v is not None and i < len(v) and np.isfinite(float(v[i])):
                scal[k] = float(v[i])
        try:
            lcfs = _extract_lcfs_at(ds, i, lcfs_vars[0], lcfs_vars[1])
            prof = extract_archive_profiles(ds, i, lcfs=lcfs, scalars=scal)
        except Exception:  # noqa: BLE001 — per-time extraction is report-only
            continue
        p = prof.get("p_Pa")
        vcum = prof.get("volume_cum_m3")
        if not p or not vcum:
            continue
        p_a = np.asarray(p, dtype=float)
        dvi = np.diff(np.concatenate([[0.0], np.asarray(vcum, dtype=float)]))
        if dvi.shape != p_a.shape or not bool(np.all(dvi >= -1e-9)):
            continue
        w[i] = float(np.sum(p_a * dvi))
    if not bool(np.any(np.isfinite(w))):
        return None
    return w


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------
def build_confinement(
    *,
    shot: int,
    times: np.ndarray,
    scalar_cols: Dict[str, np.ndarray],
    summary: Dict[str, Any],
    window: Optional[Sequence[float]],
    auth: Any,
    w_thermal_J: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """Build the ``confinement`` block (report-only, never raises on physics).

    Parameters
    ----------
    times, scalar_cols :
        Equilibrium time series as assembled by ``run_efit_compare`` (the
        authority-declared ``shape_scalars`` columns on the native grid).
    summary :
        Output of :func:`load_summary_confinement`.
    window :
        ``(t_start, t_end)`` from ``inputs/window.json``, or ``None``.
    auth :
        ``EfitCompareAuthority`` (v1.7) carrying the declared IPB98(y,2)
        coefficients and policies.
    w_thermal_J :
        Optional ``W_thermal(t)`` from :func:`compute_window_w_thermal`.
    """
    times = np.asarray(times, dtype=float)
    coeffs = tuple(
        float(c)
        for c in getattr(auth, "ipb98y2_coeffs", IPB98Y2_COEFFS_DEFAULT)
    )
    reference = str(
        getattr(auth, "ipb98y2_reference", IPB98Y2_REFERENCE_DEFAULT)
    )
    ne_policy = str(getattr(auth, "confinement_ne_policy", NE_POLICY_ALLOWED[0]))
    w_policy = str(getattr(auth, "confinement_w_policy", W_POLICY_ALLOWED[0]))
    r0_policy = str(getattr(auth, "confinement_r0_policy", R0_POLICY_ALLOWED[0]))

    policies = {
        "ne": ne_policy,
        "w": w_policy,
        "r0": r0_policy,
        "aggregation": "median_over_window",
        "gradient": "np_gradient_full_equilibrium_series_windowed_after",
        "summary_interp": "linear_no_extrapolation_outside_summary_time_extent",
    }
    notes: List[str] = [
        "tau_E = W/(P_ohm+P_nbi-dW/dt); dW/dt via np.gradient on the full "
        "equilibrium time series (no smoothing, no fits)",
        f"ne policy: {ne_policy} — line_average_n_e stands in for the "
        "volume-average ne of IPB98(y,2) (MAST ESM h_iter98pby2 uses the "
        "same line-average ne_bar)",
        f"W convention: {w_policy} — thermal sum(p*dV) primary "
        "(IPB98(y,2) W_MHD is the kinetic/MHD stored energy); archive "
        "wmhd=EFM_WPLASMD (diamagnetic, includes fast ions) reported alongside",
        "P_heat = P_ohm + P_nbi from Level-2 summary (coupled power; no "
        "ICRH/ECRH channel exists in any public FAIR-MAST source for these shots)",
        f"IPB98(y,2) reference: {reference}",
    ]

    def _blocked(status: str, reason: str) -> Dict[str, Any]:
        return {
            "ok": False,
            "status": status,
            "reason": reason,
            "shot": int(shot),
            "window": (
                {
                    "t_start_s": _json_num(window[0]),
                    "t_end_s": _json_num(window[1]),
                }
                if window is not None
                else None
            ),
            "summary_vars": list(summary.get("vars") or []),
            "power_medians_W": None,
            "inputs_medians": None,
            "w_convention_primary": None,
            "regime_flag": None,
            "tau_e_s": None,
            "ipb98y2": None,
            "policies": policies,
            "trace": {},
            "notes": notes + [f"blocked: {reason}"],
        }

    # --- blocking checks (structured nulls, never invented numbers) -------
    if window is None:
        return _blocked(
            "blocked_missing_window",
            "analysis window unavailable (inputs/window.json has no t_start/t_end)",
        )
    if not summary.get("ok"):
        return _blocked(
            "blocked_summary_unavailable",
            f"Level-2 summary unavailable: {summary.get('error')}",
        )
    if summary.get("power_nbi_W") is None:
        return _blocked(
            "blocked_missing_aux_power",
            "summary/power_nbi absent — no declared auxiliary heating power "
            "for this shot (FAIR-MAST search: no level-2 power_nbi, no "
            "level-1 anb group, esm/p_aux is a fill sentinel); tau_E and "
            "H98y2 are NOT computed rather than inventing P_aux",
        )
    wmhd = _col(scalar_cols, "wmhd")
    if wmhd.size != times.size or not bool(np.any(np.isfinite(wmhd))):
        return _blocked(
            "blocked_missing_wmhd",
            "archive equilibrium wmhd (EFM_WPLASMD) unavailable — stored "
            "energy channel missing from shape_scalars or all-non-finite",
        )

    # --- windowed series --------------------------------------------------
    mask = _window_mask(times, window)
    n_win = int(mask.sum())
    if n_win < 2:
        return _blocked(
            "no_valid_points",
            f"fewer than 2 equilibrium samples inside the analysis window "
            f"({n_win})",
        )

    t_sum = np.asarray(summary["time"], dtype=float)
    p_ohm = _interp_no_extrap(summary["power_ohm_W"], t_sum, times)
    p_nbi = _interp_no_extrap(summary["power_nbi_W"], t_sum, times)
    ne = _interp_no_extrap(summary["line_average_n_e_m3"], t_sum, times)
    ip = _interp_no_extrap(summary["ip_A"], t_sum, times)
    p_heat = p_ohm + p_nbi

    # --- R0 policy --------------------------------------------------------
    r0_policy_actual = r0_policy
    r0 = np.full(times.shape, np.nan, dtype=float)
    if r0_policy == "lcfs_midplane_mean":
        rin = _col(scalar_cols, "rpsi100_in")
        rout = _col(scalar_cols, "rpsi100_out")
        if rin.size == times.size and rout.size == times.size:
            r0 = 0.5 * (rin + rout)
        else:
            r0_policy_actual = "magnetic_axis_r_fallback"
            r_axis = _col(scalar_cols, "magnetic_axis_r")
            if r_axis.size == times.size:
                r0 = r_axis
    elif r0_policy == "magnetic_axis_r":
        r_axis = _col(scalar_cols, "magnetic_axis_r")
        if r_axis.size == times.size:
            r0 = r_axis
    if not bool(np.any(np.isfinite(r0[mask]))):
        return _blocked(
            "blocked_missing_r0",
            "major radius R0 unavailable (rpsi100_in/out and magnetic_axis_r "
            "missing or non-finite in the window)",
        )
    policies["r0_actual"] = r0_policy_actual
    if r0_policy_actual != r0_policy:
        notes.append(
            f"R0 policy {r0_policy} unavailable → fallback "
            f"{r0_policy_actual} (declared, not silent)"
        )

    a_m = _col(scalar_cols, "minor_radius")
    if a_m.size != times.size:
        return _blocked(
            "blocked_missing_minor_radius",
            "archive minor_radius unavailable from shape_scalars",
        )
    bt = _col(scalar_cols, "bvac_rmag")
    if bt.size != times.size:
        return _blocked(
            "blocked_missing_bvac_rmag",
            "archive bvac_rmag (Troyon/IpB98 Bt source) unavailable",
        )

    # --- tau_E on both W conventions -------------------------------------
    w_th: Optional[np.ndarray] = None
    if w_thermal_J is not None:
        w_arr = np.asarray(w_thermal_J, dtype=float)
        if w_arr.size == times.size:
            w_th = w_arr

    def _tau_e(w: np.ndarray, dw: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """(tau_E, valid) for a stored-energy series with its dW/dt."""
        denom = p_heat - dw
        valid = mask & np.isfinite(w) & np.isfinite(denom) & (denom > 0.0)
        tau = np.full(times.shape, np.nan, dtype=float)
        tau[valid] = w[valid] / denom[valid]
        return tau, valid

    dw_dia = np.gradient(wmhd, times)
    tau_dia, valid_dia = _tau_e(wmhd, dw_dia)

    dw_th: Optional[np.ndarray] = None
    tau_th: Optional[np.ndarray] = None
    valid_th: Optional[np.ndarray] = None
    if w_th is not None and bool(np.any(np.isfinite(w_th[mask]))):
        dw_th = np.gradient(w_th, times)
        tau_th, valid_th = _tau_e(w_th, dw_th)

    if tau_th is not None and bool(np.any(valid_th)):
        primary_tau, primary_valid, w_convention = tau_th, valid_th, "thermal"
    else:
        primary_tau, primary_valid, w_convention = (
            tau_dia,
            valid_dia,
            "diamagnetic_fallback",
        )
        notes.append(
            "thermal W unavailable for this window (p/dV extraction failed) — "
            "H98y2 computed on the diamagnetic wmhd basis and flagged"
        )

    if not bool(np.any(primary_valid)):
        return _blocked(
            "no_valid_points",
            "no window samples with positive loss power "
            "(P_heat - dW/dt <= 0 everywhere)",
        )

    # --- IPB98(y,2) pointwise on the primary validity set -----------------
    h98 = np.full(times.shape, np.nan, dtype=float)
    tau98 = np.full(times.shape, np.nan, dtype=float)
    if w_convention == "thermal":
        tau98[primary_valid] = ipb98y2_tau_e(
            coeffs,
            ip_A=ip[primary_valid],
            bt_T=bt[primary_valid],
            p_heat_W=p_heat[primary_valid],
            ne_m3=ne[primary_valid],
            r_m=r0[primary_valid],
            a_m=a_m[primary_valid],
        )
        h98[primary_valid] = primary_tau[primary_valid] / tau98[primary_valid]
    tau98_dia = np.full(times.shape, np.nan, dtype=float)
    h98_dia = np.full(times.shape, np.nan, dtype=float)
    tau98_dia[valid_dia] = ipb98y2_tau_e(
        coeffs,
        ip_A=ip[valid_dia],
        bt_T=bt[valid_dia],
        p_heat_W=p_heat[valid_dia],
        ne_m3=ne[valid_dia],
        r_m=r0[valid_dia],
        a_m=a_m[valid_dia],
    )
    h98_dia[valid_dia] = tau_dia[valid_dia] / tau98_dia[valid_dia]

    h98_med = _median(h98 if w_convention == "thermal" else h98_dia)
    if h98_med is None:
        return _blocked(
            "no_valid_points",
            "IPB98(y,2) tau_E98 undefined on all valid samples "
            "(non-finite scaling inputs)",
        )

    # --- assembled report --------------------------------------------------
    win = mask & primary_valid
    if w_convention == "thermal":
        dwdt_primary = dw_th
        tau98_primary = tau98
        h98_primary = h98
    else:
        dwdt_primary = dw_dia
        tau98_primary = tau98_dia
        h98_primary = h98_dia
    # Regime advisory (report-only, authority-declared threshold): when most of
    # the heating goes into building W, the window sits on a formation/ramp
    # transient and the stationary IPB98(y,2) regime does not apply — the
    # number is still reported, never silently dropped.
    transient_frac = float(
        getattr(auth, "confinement_transient_dwdt_frac", 0.5) or 0.5
    )
    dwdt_med = _median(dwdt_primary[mask]) if dwdt_primary is not None else None
    p_heat_med = _median(p_heat[mask])
    regime = "ok"
    if (
        dwdt_med is not None
        and p_heat_med is not None
        and p_heat_med > 0.0
        and abs(dwdt_med) > transient_frac * p_heat_med
    ):
        regime = "ramp_transient"
        notes.append(
            f"|dW/dt| median {abs(dwdt_med) / 1e6:.3f} MW exceeds "
            f"{transient_frac:.0%} of P_heat {p_heat_med / 1e6:.3f} MW — the "
            "window sits on a formation/ramp transient; H98y2 is reported but "
            "the stationary IPB98(y,2) H-mode regime does not apply"
        )
    if n_win < 5:
        notes.append(
            f"thin window: only {n_win} equilibrium samples — the declared "
            "median aggregation is weak (sample count always reported)"
        )
    rep: Dict[str, Any] = {
        "ok": True,
        "status": "ok",
        "reason": None,
        "shot": int(shot),
        "window": {
            "t_start_s": _json_num(window[0]),
            "t_end_s": _json_num(window[1]),
            "n_window_samples": n_win,
            "n_valid_primary": int(win.sum()),
        },
        "summary_vars": list(summary.get("vars") or []),
        "power_medians_W": {
            "p_ohm": _median(p_ohm[mask]),
            "p_nbi": _median(p_nbi[mask]),
            "p_heat": _median(p_heat[mask]),
            "dwdt_primary_W": _median(dwdt_primary[mask]) if dwdt_primary is not None else None,
        },
        "inputs_medians": {
            "ip_MA": _median(ip[win] / 1.0e6),
            "bt_T": _median(np.abs(bt[win])),
            "ne_1e19_m3": _median(ne[win] / 1.0e19),
            "R0_m": _median(r0[win]),
            "a_m": _median(a_m[win]),
            "eps": _median(a_m[win] / r0[win]),
        },
        "w_convention_primary": w_convention,
        "regime_flag": regime,
        "tau_e_s": {
            "primary_median": _median(primary_tau[win]),
            "thermal_median": _median(tau_th[win]) if tau_th is not None else None,
            "diamagnetic_median": _median(tau_dia[valid_dia]),
            "n_valid_thermal": int(valid_th.sum()) if valid_th is not None else 0,
            "n_valid_diamagnetic": int(valid_dia.sum()),
        },
        "ipb98y2": {
            "h98y2": h98_med,
            "h98y2_diamagnetic": _median(h98_dia),
            "tau_e98_median_s": _median(tau98[win]) if w_convention == "thermal" else _median(tau98_dia[valid_dia]),
            "coefficients": [float(c) for c in coeffs],
            "reference": reference,
            "units": IPB98Y2_UNITS,
        },
        "policies": policies,
        "trace": {
            "t_s": [float(x) for x in times[mask]],
            "p_ohm_W": [_json_num(x) for x in p_ohm[mask]],
            "p_nbi_W": [_json_num(x) for x in p_nbi[mask]],
            "p_heat_W": [_json_num(x) for x in p_heat[mask]],
            "w_thermal_J": [_json_num(x) for x in (w_th[mask] if w_th is not None else [np.nan] * n_win)],
            "w_dia_J": [_json_num(x) for x in wmhd[mask]],
            "tau_e_thermal_s": [_json_num(x) for x in (tau_th[mask] if tau_th is not None else [np.nan] * n_win)],
            "tau_e_dia_s": [_json_num(x) for x in tau_dia[mask]],
            "tau_e98_s": [_json_num(x) for x in (tau98[mask] if w_convention == "thermal" else tau98_dia[mask])],
            "h98y2": [_json_num(x) for x in (h98[mask] if w_convention == "thermal" else h98_dia[mask])],
        },
        "notes": notes,
    }
    return rep


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------
def write_confinement(out_dir: Path, rep: Dict[str, Any], *, shot: int) -> List[str]:
    """Write ``confinement.json`` (+ ``confinement.csv`` when a trace exists)."""
    written: List[str] = []
    out_dir = Path(out_dir)
    p = out_dir / "confinement.json"
    p.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    written.append(str(p))

    tr = rep.get("trace") or {}
    t_s = tr.get("t_s") or []
    if t_s:
        cols = [
            "t_s", "p_ohm_W", "p_nbi_W", "p_heat_W",
            "w_thermal_J", "w_dia_J",
            "tau_e_thermal_s", "tau_e_dia_s", "tau_e98_s", "h98y2",
        ]
        cp = out_dir / "confinement.csv"
        with cp.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for row in zip(*(tr.get(c) or [None] * len(t_s) for c in cols)):
                w.writerow(["" if v is None else repr(v) for v in row])
        written.append(str(cp))
    return written


def write_confinement_plots(
    out_dir: Path, rep: Dict[str, Any], *, shot: int
) -> List[str]:
    """Write ``tau_e_trace.png`` (powers + tau_E vs IPB98(y,2))."""
    if not _HAS_MPL or not rep.get("ok"):
        return []
    tr = rep.get("trace") or {}
    t = np.asarray(tr.get("t_s") or [], dtype=float)
    if t.size < 2:  # a single point has no line to draw; 2+ is a valid segment
        return []

    def _arr(key: str) -> np.ndarray:
        v = tr.get(key) or []
        a = np.asarray([np.nan if x is None else x for x in v], dtype=float)
        return a if a.size == t.size else np.full(t.size, np.nan)

    p_ohm = _arr("p_ohm_W") / 1.0e6
    p_nbi = _arr("p_nbi_W") / 1.0e6
    p_heat = _arr("p_heat_W") / 1.0e6
    tau_th = _arr("tau_e_thermal_s") * 1.0e3
    tau_dia = _arr("tau_e_dia_s") * 1.0e3
    tau98 = _arr("tau_e98_s") * 1.0e3

    h98 = ((rep.get("ipb98y2") or {}).get("h98y2"))
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    ax1.plot(t, p_ohm, lw=1.2, label="P_ohm (summary)")
    ax1.plot(t, p_nbi, lw=1.2, label="P_NBI (summary)")
    ax1.plot(t, p_heat, lw=1.6, color="k", label="P_heat")
    ax1.set_ylabel("MW")
    ax1.grid(True, alpha=0.35)
    ax1.legend(fontsize=8, frameon=False)
    ax1.set_title(
        f"Shot {shot}: energy confinement — H98y2 = {h98:.2f}"
        if h98 is not None
        else f"Shot {shot}: energy confinement",
        fontsize=10,
    )
    ax2.plot(t, tau_th, lw=1.4, label="τ_E thermal (Σp·dV)")
    ax2.plot(t, tau_dia, lw=1.1, ls="--", label="τ_E diamagnetic (wmhd)")
    ax2.plot(t, tau98, lw=1.2, ls=":", color="0.3", label="IPB98(y,2) τ_E98")
    ax2.set_ylabel("ms")
    ax2.set_xlabel("t (s)")
    ax2.grid(True, alpha=0.35)
    ax2.legend(fontsize=8, frameon=False)
    fig.tight_layout()
    out_dir = Path(out_dir)
    p = out_dir / "tau_e_trace.png"
    fig.savefig(p, dpi=140, bbox_inches="tight")
    plt.close(fig)
    return [str(p)]
