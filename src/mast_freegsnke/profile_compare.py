"""Profile-level compare (A4): FreeGSNKE 1D profiles vs FAIR-MAST EFIT++ archive,
the Thomson pressure-source audit, and the li–beta_N operational diagram.

Honesty rules (each is also declared in the produced JSON)
----------------------------------------------------------
- Archive ``q`` is published as ``q(r) at z=0`` (EFM_Q(R)) on the midplane
  chord, NOT vs psi_norm: it is mapped to psiN through the psi(R, 0) field with
  the chord bounded by the psi=psi_b crossings. Both inboard/outboard branches
  are kept; their spread is reported as the archive-side resolution quality.
- Archive ``dpressure_dpsi`` / ``f_df_dpsi`` are psiN-native
  (dims ``psi_norm``) in Pa*rad/Wb. freegs4e's ``pressure()`` integrates
  pprime with the SAME formula (p = (psi_a - psi_b) * integral of pprime from
  psiN to 1, p(edge)=0), so pprime and p are compared directly, no conversion.
- FF' is shape-only: the archive units attr ("rad * T") is truncated metadata
  and is not trusted for an absolute scale.
- psi_a from the magnetic axis, psi_b from the X-point(s) (psi is constant on
  the separatrix). Volumes use the archived LCFS polygon mask — validated
  against the published ``volume`` scalar (ratio reported).
- Thomson publishes channel R only (no Z): channels map at Z=0 (midplane,
  unverified). p_e units verified against n_e*T_e*e (ratio reported).
- The archive carries NO uncertainty arrays: deltas are reported without sigma.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _HAS_MPL = True
except Exception:  # pragma: no cover
    _HAS_MPL = False

try:
    import xarray as xr

    _HAS_XR = True
except Exception:  # pragma: no cover
    xr = None  # type: ignore
    _HAS_XR = False

PSIN_STATIONS = (0.3, 0.5, 0.7, 0.9, 0.95)
CHARGE_C = 1.602176634e-19
TROYON_G = 3.5  # Troyon (1984) limit constant, declared — not fitted here


class ProfileCompareError(ValueError):
    pass


# --------------------------------------------------------------------------
# Thomson
# --------------------------------------------------------------------------
def load_thomson_at_time(
    cache_dir: Path, t_s: Optional[float], *, group: str = "thomson_scattering"
) -> Dict[str, Any]:
    """Nearest-time Thomson p_e/R snapshot. Returns honest status dict."""
    out: Dict[str, Any] = {
        "ok": False,
        "R_m": None,
        "p_e_Pa": None,
        "t_s": None,
        "channel_z_policy": "assume_midplane_z0_unverified",
        "errors": {},
        "notes": [],
    }
    if not _HAS_XR:
        out["errors"]["xarray"] = "xarray/zarr unavailable"
        return out
    zpath = Path(cache_dir) / f"{group}.zarr"
    if not zpath.is_dir():
        out["errors"]["group"] = f"missing {zpath}"
        return out
    ds = None
    try:
        ds = xr.open_zarr(zpath, consolidated=False)
        for req in ("time", "major_radius", "p_e"):
            if req not in ds:
                out["errors"]["var"] = f"{group} lacks {req}"
                return out
        t = np.asarray(ds["time"].values, dtype=float)
        if t_s is None:
            j = int(np.flatnonzero(np.isfinite(t))[0])
        else:
            finite = np.flatnonzero(np.isfinite(t))
            j = int(finite[int(np.argmin(np.abs(t[finite] - float(t_s))))])
        r = np.asarray(ds["major_radius"].values, dtype=float).ravel()
        pe = np.asarray(ds["p_e"].values, dtype=float)
        if pe.ndim == 2:
            pe = pe[:, j]
        n = min(r.size, pe.size)
        r, pe = r[:n], pe[:n]
        good = np.isfinite(r) & np.isfinite(pe) & (pe > 0.0)
        if not bool(np.any(good)):
            out["errors"]["samples"] = "no finite positive p_e at selected time"
            return out
        # Unit verification: p_e should equal n_e * T_e * e (Pa).
        if "n_e" in ds and "t_e" in ds:
            ne = np.asarray(ds["n_e"].values, dtype=float)
            te = np.asarray(ds["t_e"].values, dtype=float)
            if ne.ndim == 2:
                ne = ne[:, j]
            if te.ndim == 2:
                te = te[:, j]
            m = good[: min(n, ne.size, te.size)] & np.isfinite(ne[:n]) & np.isfinite(te[:n])
            m &= (ne[:n] > 0) & (te[:n] > 0)
            if bool(np.any(m)):
                ratio = pe[:n][m] / (ne[:n][m] * te[:n][m] * CHARGE_C)
                med = float(np.median(ratio))
                out["p_e_unit_check_ratio"] = med
                if abs(med - 1.0) > 0.05:
                    out["errors"]["p_e_units"] = (
                        f"p_e/(n_e*T_e*e) median={med:.4f} — units not Pa, audit blocked"
                    )
                    return out
                out["notes"].append(
                    f"p_e units verified Pa: median p_e/(n_e*T_e*e)={med:.4f}"
                )
        out.update(
            ok=True,
            R_m=[float(x) for x in r[good]],
            p_e_Pa=[float(x) for x in pe[good]],
            t_s=float(t[j]),
        )
        out["notes"].append(
            "channel Z not published in Level-2 thomson group — Z=0 midplane "
            "assumed for psiN mapping (unverified)"
        )
        return out
    except Exception as e:  # noqa: BLE001
        out["errors"]["load"] = f"{type(e).__name__}: {e}"
        return out
    finally:
        if ds is not None:
            try:
                ds.close()
            except Exception:  # pragma: no cover
                pass


# --------------------------------------------------------------------------
# Archive side
# --------------------------------------------------------------------------
def _interp2d(r_grid: np.ndarray, z_grid: np.ndarray, psi2d: np.ndarray):
    from scipy.interpolate import RegularGridInterpolator

    return RegularGridInterpolator(
        (r_grid, z_grid), psi2d, method="linear", bounds_error=False
    )


def _lcfs_crossings_z0(
    r_grid: np.ndarray, row_psi: np.ndarray, psi_b: float, i_axis: int
) -> Tuple[Optional[float], Optional[float]]:
    """psi=psi_b crossings on the z=0 row, inboard and outboard of the axis."""

    def cross(start: int, step: int) -> Optional[float]:
        rng = range(start, len(r_grid) if step > 0 else -1, step)
        for i in rng:
            a, b = row_psi[i - step], row_psi[i]
            if a == b:
                continue
            if (a - psi_b) * (b - psi_b) <= 0.0:
                f = (psi_b - a) / (b - a)
                return float(r_grid[i - step] + f * (r_grid[i] - r_grid[i - step]))
        return None

    return cross(i_axis, -1), cross(i_axis, +1)


def extract_archive_profiles(
    ds: Any,
    idx: int,
    *,
    lcfs: Optional[Tuple[np.ndarray, np.ndarray]],
    scalars: Dict[str, Any],
    midplane_R: Optional[Sequence[float]] = None,
) -> Dict[str, Any]:
    """Archive profiles at time index ``idx`` with validation metadata."""
    out: Dict[str, Any] = {
        "ok": False,
        "errors": {},
        "notes": [],
        "validation": {},
    }
    r_grid = np.asarray(ds["major_radius"].values, dtype=float)
    z_grid = np.asarray(ds["z"].values, dtype=float)
    psi2d = np.asarray(ds["psi"].values, dtype=float)
    if psi2d.ndim == 3:
        # dims (z, major_radius, time) in the published store
        dims = list(getattr(ds["psi"], "dims", ()))
        if dims and dims[0] in ("z", "Z"):
            psi2d = psi2d[:, :, idx].T  # -> [R, Z]
        else:
            psi2d = psi2d[idx]
    itp = _interp2d(r_grid, z_grid, psi2d)

    mr = scalars.get("magnetic_axis_r")
    mz = scalars.get("magnetic_axis_z")
    if mr is None or mz is None:
        out["errors"]["axis"] = "magnetic_axis_r/z missing from snapshot scalars"
        return out
    psi_a = float(itp([[float(mr), float(mz)]])[0])

    # psi_b from X-point(s): psi is constant on the separatrix.
    if "x_point_r" not in ds or "x_point_z" not in ds:
        out["errors"]["x_point"] = "x_point_r/x_point_z missing — psi_b unavailable"
        return out
    xr_ = np.asarray(ds["x_point_r"].values, dtype=float)
    xz_ = np.asarray(ds["x_point_z"].values, dtype=float)
    if xr_.ndim == 2:
        xp = np.column_stack([xr_[:, idx], xz_[:, idx]])
    else:
        xp = np.column_stack([xr_, xz_])
    psi_x = np.asarray(itp(xp), dtype=float)
    psi_x = psi_x[np.isfinite(psi_x)]
    if psi_x.size == 0:
        out["errors"]["x_point"] = "psi at X-points not interpolable"
        return out
    psi_b = float(np.mean(psi_x))
    dpsi = psi_b - psi_a
    if not math.isfinite(dpsi) or dpsi == 0.0:
        out["errors"]["dpsi"] = f"degenerate psi span (dpsi={dpsi})"
        return out
    out["psi_axis_Wb_per_rad"] = psi_a
    out["psi_bndry_Wb_per_rad"] = psi_b
    out["dpsi_Wb_per_rad"] = float(dpsi)
    out["validation"]["xpoint_psi_spread"] = float(np.max(psi_x) - np.min(psi_x))

    # Optional midplane samples (e.g. Thomson channel R at assumed Z=0) -> psiN.
    if midplane_R is not None:
        try:
            r = np.asarray(midplane_R, dtype=float).ravel()
            ps = (
                np.asarray(
                    itp(np.column_stack([r, np.zeros_like(r)])), dtype=float
                )
                - psi_a
            ) / dpsi
            out["midplane_psin"] = [
                float(x) if np.isfinite(x) else None for x in ps
            ]
        except Exception as e:  # noqa: BLE001
            out["errors"]["midplane_psin"] = f"{type(e).__name__}: {e}"

    # --- pprime / ffprime: psiN-native -----------------------------------
    psin = np.asarray(ds["psi_norm"].values, dtype=float)
    if psin.ndim != 1 or not bool(np.all(np.diff(psin) > 0)):
        out["errors"]["psi_norm"] = "psi_norm not a monotonic 1D coordinate"
        return out
    out["psin"] = [float(x) for x in psin]

    def _at_time(vals: np.ndarray, dims: Sequence[str]) -> np.ndarray:
        """Slice a (..., time) array at idx, time axis by name or trailing axis."""
        if vals.ndim == 1:
            return vals
        if "time" in dims:
            return np.take(vals, idx, axis=list(dims).index("time"))
        return np.take(vals, idx, axis=-1)

    try:
        pp = np.asarray(ds["dpressure_dpsi"].values, dtype=float)
        dims = tuple(getattr(ds["dpressure_dpsi"], "dims", ()))
        out["pprime_Pa_per_Wb2pi"] = [float(x) for x in _at_time(pp, dims)]
    except Exception as e:  # noqa: BLE001
        out["errors"]["pprime"] = f"{type(e).__name__}: {e}"
    try:
        ff = np.asarray(ds["f_df_dpsi"].values, dtype=float)
        dims = tuple(getattr(ds["f_df_dpsi"], "dims", ()))
        out["ffprime_shape"] = [float(x) for x in _at_time(ff, dims)]
    except Exception as e:  # noqa: BLE001
        out["errors"]["ffprime"] = f"{type(e).__name__}: {e}"

    # --- p(psiN): p(edge)=0, same formula as freegs4e pressure() ---------
    if "pprime_Pa_per_Wb2pi" in out:
        try:
            pp = np.asarray(out["pprime_Pa_per_Wb2pi"], dtype=float)
            # p(psiN) = integral from psiN to 1 of pprime * dpsi  (dpsi<0 body)
            p = np.array(
                [float(np.trapezoid(pp[i:] * dpsi, psin[i:])) for i in range(len(psin))]
            )
            p = -p  # -> positive body, p(1)=0  (validated against W/V + thomson)
            out["p_Pa"] = [float(x) for x in p]
            out["notes"].append(
                "archive p(psiN) = -integral_psiN^1 dpressure_dpsi * dpsi "
                "(p at psiN=1 = 0; same boundary condition as freegs4e pressure())"
            )
        except Exception as e:  # noqa: BLE001
            out["errors"]["p"] = f"{type(e).__name__}: {e}"

    # --- q: midplane chord -> psiN (both branches) ------------------------
    try:
        q_all = np.asarray(ds["q"].values, dtype=float)
        dims = tuple(getattr(ds["q"], "dims", ()))
        q = _at_time(q_all, dims)
        i0 = int(np.argmin(np.abs(z_grid - 0.0)))
        row_psi = psi2d[:, i0]  # psi(R, Z=0)
        i_axis = int(np.argmin(np.abs(r_grid - float(mr))))
        r_in, r_out = _lcfs_crossings_z0(r_grid, row_psi, psi_b, i_axis)
        if r_in is None or r_out is None:
            out["errors"]["q_chord"] = "psi=psi_b crossing not found on z=0 row"
        else:
            # profile_r in the store is the normalized chord coordinate.
            pr = np.linspace(0.0, 1.0, len(q))
            r_chord = r_in + pr * (r_out - r_in)
            psin_q = (
                np.asarray(
                    itp(np.column_stack([r_chord, np.zeros_like(r_chord)])), dtype=float
                )
                - psi_a
            ) / dpsi
            i_axq = int(np.argmin(np.abs(psin_q)))
            left = slice(0, i_axq + 1)
            right = slice(i_axq, len(q))

            def _branch(sl: slice) -> Tuple[np.ndarray, np.ndarray]:
                ps, qs = psin_q[sl], np.asarray(q, dtype=float)[sl]
                o = np.argsort(ps)
                return ps[o], qs[o]

            lp, lq = _branch(left)
            rp, rq = _branch(right)
            grid = np.clip(np.asarray(psin, dtype=float), 0.0, 1.0)
            lv = np.interp(grid, lp, lq)
            rv = np.interp(grid, rp, rq)
            out["q_psin_inboard"] = [float(x) for x in lv]
            out["q_psin_outboard"] = [float(x) for x in rv]
            out["q_psin"] = [float(x) for x in 0.5 * (lv + rv)]
            out["q_branch_spread"] = [float(x) for x in np.abs(lv - rv)]
            out["notes"].append(
                "archive q is EFM_Q(R) on the z=0 chord: mapped to psiN via "
                "psi(R,0) between the psi=psi_b crossings; inboard/outboard "
                "branches averaged (q is a flux function), spread = resolution"
            )
            # Validation vs published scalars
            q95_s = scalars.get("q95")
            if q95_s:
                v = float(np.interp(0.95, np.asarray(psin), 0.5 * (lv + rv)))
                out["validation"]["q95_from_profile"] = v
                out["validation"]["q95_scalar"] = float(q95_s)
                out["validation"]["q95_rel_err"] = abs(v - float(q95_s)) / float(q95_s)
            qa_s = scalars.get("q_axis")
            if qa_s:
                out["validation"]["q_axis_from_profile"] = float(q[i_axq])
                out["validation"]["q_axis_scalar"] = float(qa_s)
    except Exception as e:  # noqa: BLE001
        out["errors"]["q"] = f"{type(e).__name__}: {e}"

    # --- polygon-masked dV(psiN) + volume validation ----------------------
    try:
        from matplotlib.path import Path as MPath

        if lcfs is None:
            raise ValueError("lcfs polyline unavailable")
        poly = MPath(np.column_stack([np.asarray(lcfs[0]), np.asarray(lcfs[1])]))
        RR, ZZ = np.meshgrid(r_grid, z_grid, indexing="ij")
        inside = poly.contains_points(
            np.column_stack([RR.ravel(), ZZ.ravel()])
        ).reshape(RR.shape)
        psin2d = (psi2d - psi_a) / dpsi
        dR = float(r_grid[1] - r_grid[0])
        dZ = float(z_grid[1] - z_grid[0])
        dv = 2.0 * np.pi * RR * dR * dZ
        vols = []
        for k in psin:
            vols.append(float(dv[inside & (psin2d <= float(k))].sum()))
        vols = np.asarray(vols, dtype=float)
        out["volume_cum_m3"] = [float(x) for x in vols]
        vol_pub = scalars.get("volume")
        if vol_pub:
            ratio = float(vols[-1]) / float(vol_pub)
            out["validation"]["volume_grid_vs_published_ratio"] = ratio
            if abs(ratio - 1.0) > 0.05:
                out["notes"].append(
                    f"volume_grid/published={ratio:.3f} outside 5% — dV audit "
                    "carries grid-resolution bias"
                )
        out["notes"].append(
            "dV from psiN<=k cells inside the archived LCFS polygon "
            "(65x65 grid; resolution-limited)"
        )
    except Exception as e:  # noqa: BLE001
        out["errors"]["dV"] = f"{type(e).__name__}: {e}"

    out["ok"] = all(
        f in out
        for f in ("pprime_Pa_per_Wb2pi", "p_Pa", "q_psin", "volume_cum_m3")
    )
    return out


def load_summary_ip(cache_dir: Path, t_s: Optional[float], *, group: str = "summary") -> Optional[float]:
    """Nearest-time total plasma current from L2 ``summary`` (A) — Troyon limit input."""
    if not _HAS_XR:
        return None
    zpath = Path(cache_dir) / f"{group}.zarr"
    if not zpath.is_dir():
        return None
    ds = None
    try:
        ds = xr.open_zarr(zpath, consolidated=False)
        if "ip" not in ds or "time" not in ds:
            return None
        t = np.asarray(ds["time"].values, dtype=float)
        ip = np.asarray(ds["ip"].values, dtype=float).ravel()
        n = min(t.size, ip.size)
        t, ip = t[:n], ip[:n]
        good = np.isfinite(t) & np.isfinite(ip)
        if not bool(np.any(good)):
            return None
        cand = np.flatnonzero(good)
        if t_s is None:
            j = int(cand[0])
        else:
            j = int(cand[int(np.argmin(np.abs(t[cand] - float(t_s))))])
        return float(ip[j])
    except Exception:  # noqa: BLE001
        return None
    finally:
        if ds is not None:
            try:
                ds.close()
            except Exception:  # pragma: no cover
                pass


# --------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------
def profile_match_metrics(
    grid: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    *,
    band: Tuple[float, float] = (0.05, 0.95),
) -> Dict[str, Any]:
    """Pointwise compare of two profiles on a shared psiN grid (pure)."""
    grid = np.asarray(grid, dtype=float)
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    m = np.isfinite(grid) & np.isfinite(a) & np.isfinite(b)
    m &= (grid >= band[0]) & (grid <= band[1])
    if int(m.sum()) < 3:
        return {"ok": False, "error": "insufficient_overlapping_finite_samples"}
    g, x, y = grid[m], a[m], b[m]
    dx = float(np.trapezoid(np.abs(x - y), g))
    dy = float(np.trapezoid(np.abs(y), g))
    rel_l2 = dx / dy if dy > 0.0 else None
    if float(np.std(x)) > 0 and float(np.std(y)) > 0:
        r = float(np.corrcoef(x, y)[0, 1])
    else:
        r = None
    stations = {}
    for s in PSIN_STATIONS:
        if band[0] <= s <= band[1]:
            stations[f"{s:.2f}"] = {
                "a": float(np.interp(s, g, x)),
                "b": float(np.interp(s, g, y)),
            }
            stations[f"{s:.2f}"]["delta"] = (
                stations[f"{s:.2f}"]["a"] - stations[f"{s:.2f}"]["b"]
            )
    return {
        "ok": True,
        "band": [band[0], band[1]],
        "n_points": int(m.sum()),
        "rel_l1_integral": rel_l2,
        "pearson_r": r,
        "stations": stations,
    }


def troyon_beta_n_limit(*, ip_A: float, a_m: float, b0_t: float, g: float = TROYON_G) -> Optional[float]:
    """Troyon (1984): beta_t[%] = g * I_p[MA] / (a[m] B0[T]) -> beta_N limit = g."""
    if not all(math.isfinite(v) and v > 0 for v in (ip_A, a_m, b0_t)):
        return None
    return float(g)


def beta_n_from(beta_t_fraction: Optional[float], a_m: Optional[float], b0_t: Optional[float], ip_A: Optional[float]) -> Optional[float]:
    """beta_N = 100 * beta_t * a * B0 / Ip  (archive EFM_BETAN definition).

    ``ip_A`` is total plasma current in A; the archive description divides by
    Ip in MA, so the conversion is explicit here.
    """
    vals = (beta_t_fraction, a_m, b0_t, ip_A)
    if any(v is None for v in vals):
        return None
    bt, a, b0, ip = (float(v) for v in vals)
    if not all(math.isfinite(v) and v > 0 for v in (a, b0, ip)) or not math.isfinite(bt):
        return None
    return 100.0 * bt * a * b0 / (ip / 1.0e6)


# --------------------------------------------------------------------------
# Build the full report
# --------------------------------------------------------------------------
def build_profile_compare(
    *,
    shot: int,
    t_efit: Optional[float],
    archive: Dict[str, Any],
    bundle: Optional[Dict[str, Any]],
    thomson: Optional[Dict[str, Any]],
    fg_scalars: Optional[Dict[str, Any]],
    archive_scalars: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble the profile-compare + pressure-audit report (honest statuses)."""
    rep: Dict[str, Any] = {
        "shot": int(shot),
        "t_efit": t_efit,
        "ok": False,
        "rows": [],
        "pressure_audit": {},
        "li_beta_n": {},
        "notes": [],
        "errors": [],
        "archive_validation": (archive or {}).get("validation", {}),
    }
    arch = archive or {}
    if bundle is None:
        rep["errors"].append(
            "fg_profile_bundle_unavailable: forward_replay did not produce "
            "profile_bundle.json — profile rows limited to archive side"
        )

    def _arch(field: str) -> Optional[np.ndarray]:
        v = arch.get(field)
        return None if v is None else np.asarray(v, dtype=float)

    def _fg(field: str) -> Optional[np.ndarray]:
        if not bundle:
            return None
        v = bundle.get(field)
        return None if v is None else np.asarray(v, dtype=float)

    def _fg_ps() -> Optional[np.ndarray]:
        if not bundle:
            return None
        v = bundle.get("psin")
        return None if v is None else np.asarray(v, dtype=float)

    arch_ps = _arch("psin")
    fg_ps = _fg_ps()

    def _row(
        name: str,
        unit: str,
        mode: str,
        arch_vals: Optional[np.ndarray],
        fg_vals: Optional[np.ndarray],
        arch_grid: Optional[np.ndarray],
        fg_grid: Optional[np.ndarray],
        note: str = "",
    ) -> None:
        row: Dict[str, Any] = {
            "profile": name,
            "unit": unit,
            "mode": mode,
            "note": note,
            "archive": "ok" if arch_vals is not None else "unavailable",
            "freegsnke": "ok" if fg_vals is not None else "unavailable",
            "metrics": None,
        }
        if arch_vals is not None and fg_vals is not None and arch_grid is not None and fg_grid is not None:
            # common grid = archive psiN nodes inside FG's range
            gmin = max(float(np.nanmin(arch_grid)), float(np.nanmin(fg_grid)))
            gmax = min(float(np.nanmax(arch_grid)), float(np.nanmax(fg_grid)))
            gg = np.linspace(max(gmin, 0.001), min(gmax, 0.999), 201)
            a_i = np.interp(gg, arch_grid, arch_vals)
            b_i = np.interp(gg, fg_grid, fg_vals)
            if mode == "shape_only":
                na, nb = np.max(np.abs(a_i)), np.max(np.abs(b_i))
                if na > 0:
                    a_i = a_i / na
                if nb > 0:
                    b_i = b_i / nb
                row["note"] = (
                    (note + "; ") if note else ""
                ) + "shape_only: each side normalized by its own max (archive units attr untrusted)"
            row["metrics"] = profile_match_metrics(gg, a_i, b_i)
            row["metrics_ok"] = bool(row["metrics"].get("ok"))
        rep["rows"].append(row)

    _row("q", "-", "absolute", _arch("q_psin"), _fg("q"), arch_ps, fg_ps,
         "archive q = chord-mapped branch mean (spread in archive_validation)")
    _row("p", "Pa", "absolute", _arch("p_Pa"), _fg("p_Pa"), arch_ps, fg_ps,
         "both sides p(psiN=1)=0")
    _row("pprime", "Pa*rad/Wb", "absolute", _arch("pprime_Pa_per_Wb2pi"),
         _fg("pprime_Pa_per_Wb2pi"), arch_ps, fg_ps,
         "both sides are dp/dpsi with psi in Wb/rad (freegs4e pressure() identity)")
    _row("ffprime", "-", "shape_only", _arch("ffprime_shape"), _fg("ffprime"),
         arch_ps, fg_ps)

    # ---------------- pressure-source audit -------------------------------
    audit: Dict[str, Any] = {"ok": False, "notes": [], "errors": []}
    fg_phys = (fg_scalars or {}).get("scalars") or {}
    w_fg = fg_phys.get("stored_energy_J")
    w_dia = archive_scalars.get("wmhd")
    audit["W_dia_archive_J"] = w_dia
    audit["W_fg_J"] = w_fg
    audit["W_dia_note"] = (
        "archive wmhd = EFM_WPLASMD 'Plasma Diamagnetic Energy' — includes "
        "fast-ion content; FG stored_energy_J = integral of the thermal p "
        "profile — NOT the same quantity"
    )
    # archive thermal W = sum p * dV over the psiN grid
    p_a = _arch("p_Pa")
    vcum = _arch("volume_cum_m3")
    if p_a is not None and vcum is not None and arch_ps is not None:
        dvi = np.diff(np.concatenate([[0.0], vcum]))
        if dvi.shape == p_a.shape and np.all(dvi >= -1e-9):
            w_th_arch = float(np.sum(p_a * dvi))
            audit["W_thermal_archive_J"] = w_th_arch
            audit["W_dia_minus_thermal_J"] = (
                float(w_dia) - w_th_arch if w_dia is not None else None
            )
            audit["notes"].append(
                "W_thermal_archive = sum(archive p * dV) on the 65-node psiN "
                "grid (polygon volumes) — thermal counterpart of W_dia"
            )
            if w_fg is not None:
                audit["W_fg_vs_thermal_archive_rel"] = (
                    (float(w_fg) - w_th_arch) / w_th_arch if w_th_arch else None
                )
    # thomson electron W over the covered range
    th = thomson or {}
    if th.get("ok") and p_a is not None and vcum is not None and arch_ps is not None:
        try:
            r = np.asarray(th["R_m"], dtype=float)
            pe = np.asarray(th["p_e_Pa"], dtype=float)
            # map R -> psiN using the archive psi field is done upstream;
            # thomson dict carries "psin" when mapping succeeded
            psin_th = np.asarray(th.get("psin") or [], dtype=float)
            if psin_th.size == r.size and psin_th.size > 0:
                m = np.isfinite(psin_th) & (psin_th >= 0.0) & (psin_th <= 1.0)
                o = np.argsort(psin_th[m])
                ps_s, pe_s = psin_th[m][o], pe[m][o]
                cover = float(ps_s[-1])
                dvi = np.diff(np.concatenate([[0.0], vcum]))
                pe_grid = np.interp(arch_ps, ps_s, pe_s)
                mask = arch_ps <= cover
                w_e = float(np.sum(pe_grid[mask] * dvi[mask]))
                w_th_masked = float(
                    np.sum(np.asarray(p_a, dtype=float)[mask] * dvi[mask])
                )
                audit["thomson_psiN_covered"] = cover
                audit["W_electron_thomson_J"] = w_e
                audit["W_thermal_archive_same_range_J"] = w_th_masked
                audit["W_electron_vs_archive_thermal_rel"] = (
                    (w_e - w_th_masked) / w_th_masked if w_th_masked else None
                )
                audit["notes"].append(
                    "W_electron from Thomson p_e mapped at Z=0 with flux-surface "
                    "constancy, integrated only over the covered psiN range "
                    "(no extrapolation); archive thermal restricted to the same range"
                )
                # station table: p_e vs archive p vs FG p
                st = {}
                for s in PSIN_STATIONS:
                    if s <= cover:
                        st[f"{s:.2f}"] = {
                            "p_e_thomson_Pa": float(np.interp(s, ps_s, pe_s)),
                            "p_archive_Pa": float(np.interp(s, arch_ps, np.asarray(p_a, dtype=float))),
                        }
                        if fg_ps is not None and _fg("p_Pa") is not None:
                            st[f"{s:.2f}"]["p_freegsnke_Pa"] = float(
                                np.interp(s, fg_ps, _fg("p_Pa"))
                            )
                audit["stations_Pa"] = st
        except Exception as e:  # noqa: BLE001
            audit["errors"].append(f"thomson_audit:{type(e).__name__}:{e}")
    audit["ok"] = not audit["errors"]
    rep["pressure_audit"] = audit

    # ---------------- li-beta_N diagram data ------------------------------
    lb: Dict[str, Any] = {"ok": False, "notes": [], "errors": []}
    li_a = archive_scalars.get("li")
    bn_a = archive_scalars.get("beta_tor_normal")
    a_a = archive_scalars.get("minor_radius")
    b0_a = archive_scalars.get("bvac_rmag")
    ip_a = archive_scalars.get("ip_A") or archive_scalars.get("ip")
    # archive ip: summary channel not in snapshot — allow explicit pass-in
    ip_a = archive_scalars.get("ip_summary_A", ip_a)
    pt = {"li": li_a, "beta_n": bn_a, "side": "archive_efit"}
    fg_pt: Dict[str, Any] = {"side": "freegsnke"}
    if fg_phys:
        a_f = fg_phys.get("minor_radius_m")
        rax = fg_phys.get("r_axis_m")
        b0_f = None
        if bundle and bundle.get("fvac_Tm") is not None and rax:
            b0_f = float(bundle["fvac_Tm"]) / float(rax)
        bn_f = beta_n_from(
            fg_phys.get("beta_t"), a_f, b0_f, fg_phys.get("ip_A")
        )
        fg_pt.update(
            li=fg_phys.get("li"), beta_n=bn_f, b0_T=b0_f, a_m=a_f,
            ip_A=fg_phys.get("ip_A"),
        )
        lb["beta_n_method_fg"] = (
            "100*toroidalBeta1*minorRadius*(fvac/Raxis)/Ip — archive EFM_BETAN "
            "definition applied to FG quantities"
        )
    lim = None
    if ip_a and a_a and b0_a:
        # archive EFM_BVAC_RMAG is signed (field-direction convention) —
        # the Troyon limit uses the vacuum-field magnitude |B0|
        lim = troyon_beta_n_limit(
            ip_A=float(ip_a), a_m=float(a_a), b0_t=abs(float(b0_a))
        )
    lb.update(
        ok=True,
        points=[p for p in (pt, fg_pt) if p.get("li") is not None and p.get("beta_n") is not None],
        troyon_g=TROYON_G,
        troyon_limit_beta_n=lim,
        troyon_note=(
            "Troyon (1984) beta_N,max = g with g=3.5 declared (not fitted); "
            "limit uses archive Ip/a/|B0| (EFM_BVAC_RMAG is signed = field "
            "direction; magnitude used)"
        ),
    )
    if not lb["points"]:
        lb["ok"] = False
        lb["errors"].append("no (li, beta_N) points resolvable")
    rep["li_beta_n"] = lb

    rep["ok"] = len(rep["errors"]) == 0 and len(rep["rows"]) > 0
    return rep


# --------------------------------------------------------------------------
# Writers
# --------------------------------------------------------------------------
def write_profile_compare(out_dir: Path, rep: Dict[str, Any], *, shot: int) -> List[str]:
    """Write profile_compare.json/.csv + plots; returns relative-ish paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: List[str] = []
    jp = out_dir / "profile_compare.json"
    jp.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    written.append(str(jp))
    try:
        import pandas as pd

        rows = []
        for r in rep.get("rows") or []:
            m = r.get("metrics") or {}
            rows.append(
                {
                    "profile": r.get("profile"),
                    "unit": r.get("unit"),
                    "mode": r.get("mode"),
                    "archive": r.get("archive"),
                    "freegsnke": r.get("freegsnke"),
                    "rel_l1_integral": m.get("rel_l1_integral"),
                    "pearson_r": m.get("pearson_r"),
                    "note": r.get("note"),
                }
            )
        cp = out_dir / "profile_compare.csv"
        pd.DataFrame(rows).to_csv(cp, index=False)
        written.append(str(cp))
    except Exception:  # pragma: no cover
        pass
    return written


def write_profile_plots(
    out_dir: Path,
    rep: Dict[str, Any],
    *,
    shot: int,
    arch: Dict[str, Any],
    bundle: Optional[Dict[str, Any]],
    thomson: Optional[Dict[str, Any]],
) -> List[str]:
    if not _HAS_MPL:
        return []
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: List[str] = []

    def _a(f: str) -> Optional[np.ndarray]:
        v = (arch or {}).get(f)
        return None if v is None else np.asarray(v, dtype=float)

    def _f(f: str) -> Optional[np.ndarray]:
        v = (bundle or {}).get(f) if bundle else None
        return None if v is None else np.asarray(v, dtype=float)

    aps = _a("psin")
    fps = _f("psin")
    specs = [
        ("q", "q", "-", "q(psiN)"),
        ("p_Pa", "p_Pa", "Pa", "p(psiN)"),
        ("pprime_Pa_per_Wb2pi", "pprime_Pa_per_Wb2pi", "Pa·rad/Wb", "p'(psiN)"),
        ("ffprime_shape", "ffprime", "-", "FF' (shape-only)"),
    ]
    fig, axes = plt.subplots(2, 2, figsize=(10, 7.5))
    for ax, (af, ff, unit, title) in zip(axes.ravel(), specs):
        av, fv = _a(af), _f(ff)
        if av is not None and aps is not None:
            if af == "ffprime_shape":
                n = np.max(np.abs(av))
                if n > 0:
                    av = av / n
            ax.plot(aps, av, "k-", lw=1.4, label="EFIT++ archive")
        if fv is not None and fps is not None:
            if ff == "ffprime":
                n = np.max(np.abs(fv))
                if n > 0:
                    fv = fv / n
            ax.plot(fps, fv, "r--", lw=1.4, label="FreeGSNKE")
        ax.set_xlabel("ψN")
        ax.set_ylabel(unit)
        ax.set_title(title, fontsize=10)
        ax.grid(True, alpha=0.35)
        ax.legend(fontsize=7, frameon=False)
    fig.suptitle(f"Shot {shot}: profile-level compare at t≈{rep.get('t_efit')}")
    fig.tight_layout()
    p = out_dir / "profiles_compare.png"
    fig.savefig(p, dpi=140, bbox_inches="tight")
    plt.close(fig)
    written.append(str(p))

    # pressure audit panel
    audit = rep.get("pressure_audit") or {}
    st = audit.get("stations_Pa") or {}
    if st:
        xs = [float(k) for k in st]
        fig, ax = plt.subplots(figsize=(7, 4.5))
        ax.plot(xs, [st[k].get("p_e_thomson_Pa") for k in st], "o-", label="Thomson p_e (Z=0)")
        ax.plot(xs, [st[k].get("p_archive_Pa") for k in st], "s-", label="EFIT++ p (thermal)")
        if any("p_freegsnke_Pa" in st[k] for k in st):
            ax.plot(xs, [st[k].get("p_freegsnke_Pa") for k in st], "^--", label="FreeGSNKE p")
        ax.set_xlabel("ψN")
        ax.set_ylabel("Pa")
        ax.set_title(f"Shot {shot}: pressure-source audit", fontsize=10)
        ax.grid(True, alpha=0.35)
        ax.legend(fontsize=8, frameon=False)
        fig.tight_layout()
        p = out_dir / "pressure_audit.png"
        fig.savefig(p, dpi=140, bbox_inches="tight")
        plt.close(fig)
        written.append(str(p))

    # li-beta_N diagram
    lb = rep.get("li_beta_n") or {}
    pts = lb.get("points") or []
    if pts:
        fig, ax = plt.subplots(figsize=(6.5, 5))
        for pt in pts:
            mk = "ks" if pt.get("side") == "archive_efit" else "ro"
            lab = "EFIT++ archive" if pt.get("side") == "archive_efit" else "FreeGSNKE"
            ax.plot(pt.get("li"), pt.get("beta_n"), mk, ms=9, label=lab)
        lim = lb.get("troyon_limit_beta_n")
        if lim:
            ax.axhline(lim, color="0.4", ls=":", lw=1.2,
                       label=f"Troyon limit (g={lb.get('troyon_g')})")
        ax.set_xlabel("li")
        ax.set_ylabel("βN")
        ax.set_title(f"Shot {shot}: li–βN operational point", fontsize=10)
        ax.grid(True, alpha=0.35)
        ax.legend(fontsize=8, frameon=False)
        fig.tight_layout()
        p = out_dir / "li_beta_n.png"
        fig.savefig(p, dpi=140, bbox_inches="tight")
        plt.close(fig)
        written.append(str(p))
    return written
