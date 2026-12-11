"""Paper-style shape-control scorecard (arXiv:2407.12432 metrics family).

Compares FreeGSNKE vs FAIR-MAST EFIT++ archive quantities when present.
Never invents missing FreeGSNKE or EFIT fields — reports null + note.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


def midplane_radii(
    r: np.ndarray,
    z: np.ndarray,
    *,
    z_ref: float = 0.0,
    z_tol: float = 0.05,
) -> Dict[str, Optional[float]]:
    """Inner/outer midplane R from an LCFS polyline near z_ref.

    Matches the spirit of Pentland et al. shape targets (midplane radii).
    """
    r = np.asarray(r, dtype=float).ravel()
    z = np.asarray(z, dtype=float).ravel()
    m = np.isfinite(r) & np.isfinite(z)
    r, z = r[m], z[m]
    if r.size < 3:
        return {"R_in_m": None, "R_out_m": None, "z_ref_m": float(z_ref), "n_points_used": 0}
    near = np.abs(z - float(z_ref)) <= float(z_tol)
    if near.sum() < 2:
        # fallback: take points with smallest |z - z_ref|
        order = np.argsort(np.abs(z - float(z_ref)))
        take = order[: max(4, min(12, r.size))]
        rr = r[take]
    else:
        rr = r[near]
    return {
        "R_in_m": float(np.min(rr)),
        "R_out_m": float(np.max(rr)),
        "z_ref_m": float(z_ref),
        "n_points_used": int(rr.size),
    }


def polyline_mean_nearest_distance_m(
    r_a: np.ndarray,
    z_a: np.ndarray,
    r_b: np.ndarray,
    z_b: np.ndarray,
) -> Dict[str, Optional[float]]:
    """Symmetric mean nearest-neighbour distance between two polylines [m]."""
    a = np.column_stack([np.asarray(r_a, dtype=float).ravel(), np.asarray(z_a, dtype=float).ravel()])
    b = np.column_stack([np.asarray(r_b, dtype=float).ravel(), np.asarray(z_b, dtype=float).ravel()])
    a = a[np.isfinite(a).all(axis=1)]
    b = b[np.isfinite(b).all(axis=1)]
    if a.shape[0] < 3 or b.shape[0] < 3:
        return {
            "mean_nn_A_to_B_m": None,
            "mean_nn_B_to_A_m": None,
            "mean_nn_symmetric_m": None,
            "max_nn_symmetric_m": None,
        }

    def _nn_stats(src: np.ndarray, dst: np.ndarray) -> Tuple[float, float]:
        # chunked to avoid huge allocations
        dmin = np.empty(src.shape[0], dtype=float)
        chunk = 256
        for i0 in range(0, src.shape[0], chunk):
            i1 = min(i0 + chunk, src.shape[0])
            diff = src[i0:i1, None, :] - dst[None, :, :]
            d2 = np.sum(diff * diff, axis=2)
            dmin[i0:i1] = np.sqrt(np.min(d2, axis=1))
        return float(np.mean(dmin)), float(np.max(dmin))

    ab_mean, ab_max = _nn_stats(a, b)
    ba_mean, ba_max = _nn_stats(b, a)
    return {
        "mean_nn_A_to_B_m": ab_mean,
        "mean_nn_B_to_A_m": ba_mean,
        "mean_nn_symmetric_m": 0.5 * (ab_mean + ba_mean),
        "max_nn_symmetric_m": max(ab_max, ba_max),
    }


def _closed_loop(r: np.ndarray, z: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Ensure the polyline closes (append first point when first != last)."""
    r = np.asarray(r, dtype=float).ravel()
    z = np.asarray(z, dtype=float).ravel()
    m = np.isfinite(r) & np.isfinite(z)
    r, z = r[m], z[m]
    if r.size >= 3 and (r[0] != r[-1] or z[0] != z[-1]):
        r = np.concatenate([r, r[:1]])
        z = np.concatenate([z, z[:1]])
    return r, z


def pentland_zeta_eta(
    r_ref: np.ndarray,
    z_ref: np.ndarray,
    r_cmp: np.ndarray,
    z_cmp: np.ndarray,
    *,
    axis_r: float,
    axis_z: float,
    n_angles: int = 360,
    grid_n: int = 512,
) -> Dict[str, Any]:
    """Pentland et al. (arXiv:2407.12432) boundary metrics ζ and η (Sec. 5).

    ζ (eq. 5.1): largest Euclidean distance between corresponding (R, Z) points
    on the two LCFS resampled at 360 equal geometric poloidal angles about the
    magnetic axis (absolute rays, periodic ±2π angle extension so both curves
    are evaluated on the same rays); returns max / p95 / median [m].
    η (eq. 5.2): non-overlapping (symmetric-difference) area divided by the
    SUM of the two domain areas, on a deterministic bounding-box grid —
    dimensionless in [0, 1].

    Deterministic (fixed grid, fixed angle set); returns nulls + reason when
    inputs are unusable — never invents an axis or a metric.
    """
    out: Dict[str, Any] = {
        "zeta_max_m": None,
        "zeta_p95_m": None,
        "zeta_median_m": None,
        "n_angles": 0,
        "eta_domain_mismatch": None,
        "eta_grid_n": int(grid_n),
        "reference": "Pentland et al. arXiv:2407.12432 Sec. 5 (zeta ~3.5 cm, eta <= 0.01)",
        "note": None,
    }
    ar = _finite(axis_r)
    az = _finite(axis_z)
    if ar is None or az is None:
        out["note"] = "magnetic_axis_unavailable_for_zeta"
        return out
    a_r, a_z = _closed_loop(r_ref, z_ref)
    b_r, b_z = _closed_loop(r_cmp, z_cmp)
    if a_r.size < 4 or b_r.size < 4:
        out["note"] = "lcfs_polyline_too_short"
        return out

    # --- zeta: resample both at equal geometric angles about the axis -------
    ang_a = np.unwrap(np.arctan2(a_z - az, a_r - ar))
    ang_b = np.unwrap(np.arctan2(b_z - az, b_r - ar))
    if ang_a[-1] < ang_a[0]:
        a_r, a_z, ang_a = a_r[::-1], a_z[::-1], ang_a[::-1]
    if ang_b[-1] < ang_b[0]:
        b_r, b_z, ang_b = b_r[::-1], b_z[::-1], ang_b[::-1]
    span_a = float(ang_a[-1] - ang_a[0])
    if not (2.0 * math.pi * 0.75 <= abs(span_a) <= 2.0 * math.pi * 1.25):
        out["note"] = "reference_polyline_angle_span_not_2pi"
        return out
    # Periodic ±2π extension so any absolute angle pairs with the point on the
    # same geometric ray — the two curves' polylines start at unrelated
    # positions, and a naive single-window interp silently clamps half the
    # circle (pairing opposite sides of the boundary).
    def _ext(ang: np.ndarray, rr: np.ndarray, zz: np.ndarray):
        # Window coverage: each polyline's unwrapped window [s, s+2π] can start
        # anywhere (atan2 branch of the start point + traversal direction — on
        # shot 30204 the reference starts at −179.76° running clockwise, so a
        # naive one-turn extension only reached +180° and half the theta grid
        # clamped to the inboard point). Rotate the LABELS by whole turns so the
        # window starts in [0, 2π): a full-turn label shift pairs the same
        # geometric ray, so pairing truth is preserved; then one ±2π extension
        # provably covers [0, 2π). A second extension turn is cheap insurance.
        shift0 = -2.0 * math.pi * math.floor(float(ang[0]) / (2.0 * math.pi))
        shifts = np.array([-2.0 * math.pi, 0.0, 2.0 * math.pi, 4.0 * math.pi]) + shift0
        ang_e = np.concatenate([ang + s for s in shifts])
        rr_e = np.tile(rr, len(shifts))
        zz_e = np.tile(zz, len(shifts))
        order = np.argsort(ang_e)
        return ang_e[order], rr_e[order], zz_e[order]

    ang_a_e, ar_e, az_e = _ext(ang_a, a_r, a_z)
    ang_b_e, br_e, bz_e = _ext(ang_b, b_r, b_z)
    theta = np.linspace(0.0, 2.0 * math.pi, int(n_angles), endpoint=False)
    ca_r = np.interp(theta, ang_a_e, ar_e)
    ca_z = np.interp(theta, ang_a_e, az_e)
    cb_r = np.interp(theta, ang_b_e, br_e)
    cb_z = np.interp(theta, ang_b_e, bz_e)
    d = np.hypot(ca_r - cb_r, ca_z - cb_z)
    d = d[np.isfinite(d)]
    if d.size:
        out["zeta_max_m"] = float(np.max(d))
        out["zeta_p95_m"] = float(np.percentile(d, 95.0))
        out["zeta_median_m"] = float(np.median(d))
        out["n_angles"] = int(d.size)

    # --- eta: symmetric-difference / SUM of areas on a deterministic grid ----
    try:
        from matplotlib.path import Path as _MplPath
    except Exception:
        out["note"] = (out.get("note") or "") + ";eta_requires_matplotlib"
        return out
    all_r = np.concatenate([a_r, b_r])
    all_z = np.concatenate([a_z, b_z])
    r0, r1 = float(np.min(all_r)), float(np.max(all_r))
    z0, z1 = float(np.min(all_z)), float(np.max(all_z))
    if not (r1 > r0 and z1 > z0):
        out["note"] = (out.get("note") or "") + ";eta_degenerate_bbox"
        return out
    mr = 0.05 * (r1 - r0)
    mz = 0.05 * (z1 - z0)
    gx = np.linspace(r0 - mr, r1 + mr, int(grid_n))
    gy = np.linspace(z0 - mz, z1 + mz, int(grid_n))
    GX, GZ = np.meshgrid(gx, gy, indexing="ij")
    pts = np.column_stack([GX.ravel(), GZ.ravel()])
    inside_a = _MplPath(np.column_stack([a_r, a_z])).contains_points(pts)
    inside_b = _MplPath(np.column_stack([b_r, b_z])).contains_points(pts)
    n_a = int(np.count_nonzero(inside_a))
    n_b = int(np.count_nonzero(inside_b))
    n_ab = int(np.count_nonzero(inside_a & inside_b))
    # Paper eq. 5.2: non-overlapping area / SUM of the two areas (|A1| + |A2|).
    area_sum = n_a + n_b
    if area_sum <= 0:
        out["note"] = (out.get("note") or "") + ";eta_empty_domains"
        return out
    symdiff = n_a + n_b - 2 * n_ab
    out["eta_domain_mismatch"] = float(symdiff) / float(area_sum)
    return out


def _finite(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except Exception:
        return None
    return v if math.isfinite(v) else None


def _first_present(scalars: Dict[str, Any], *keys: str) -> Optional[float]:
    """First finite value among ``keys`` (archive var-name aliases, e.g.
    ``beta_tor_normal`` vs legacy ``beta_normal``). None when absent — never
    defaulted."""
    for k in keys:
        v = _finite(scalars.get(k))
        if v is not None:
            return v
    return None


def extract_freegsnke_shape_targets(eq: Any) -> Dict[str, Any]:
    """Best-effort shape targets from a FreeGS/FreeGSNKE equilibrium object."""
    out: Dict[str, Any] = {
        "magnetic_axis_r": None,
        "magnetic_axis_z": None,
        "x_point_r": None,
        "x_point_z": None,
        "R_in_m": None,
        "R_out_m": None,
        "notes": [],
    }
    if eq is None:
        out["notes"].append("no_equilibrium_object")
        return out

    # Magnetic axis — attrs, then FreeGSNKE/FreeGS APIs
    for pair in (
        ("Raxis", "Zaxis"),
        ("magnetic_axis_r", "magnetic_axis_z"),
    ):
        ra, za = getattr(eq, pair[0], None), getattr(eq, pair[1], None)
        if ra is not None and za is not None:
            out["magnetic_axis_r"] = _finite(ra)
            out["magnetic_axis_z"] = _finite(za)
            break
    if out["magnetic_axis_r"] is None:
        for meth_name in ("magneticAxis", "magnetic_axis"):
            meth = getattr(eq, meth_name, None)
            if not callable(meth):
                continue
            try:
                ax = meth()
                arr = np.asarray(ax, dtype=float).ravel()
                if arr.size >= 2:
                    out["magnetic_axis_r"] = _finite(arr[0])
                    out["magnetic_axis_z"] = _finite(arr[1])
                    break
            except Exception:
                out["notes"].append(f"{meth_name}_failed")
    # FreeGS often stores opt as (R,Z) of O-point
    opt = getattr(eq, "_opt", None) or getattr(eq, "opt", None)
    if out["magnetic_axis_r"] is None and opt is not None:
        try:
            arr = np.asarray(opt, dtype=float).ravel()
            if arr.size >= 2:
                out["magnetic_axis_r"] = _finite(arr[0])
                out["magnetic_axis_z"] = _finite(arr[1])
        except Exception:
            out["notes"].append("opt_parse_failed")

    # X-point(s): FreeGSNKE 3.0.1 uses eq.xpt / _profiles.xpt (not x_points).
    xpts = (
        getattr(eq, "xpt", None)
        or getattr(getattr(eq, "_profiles", None), "xpt", None)
        or getattr(eq, "x_points", None)
        or getattr(eq, "xpoints", None)
    )
    if xpts is not None:
        try:
            pts = []
            for xp in xpts:
                if hasattr(xp, "R"):
                    pts.append((float(xp.R), float(xp.Z)))
                else:
                    a = np.asarray(xp, dtype=float).ravel()
                    if a.size >= 2:
                        pts.append((float(a[0]), float(a[1])))
            if pts:
                if out["magnetic_axis_r"] is not None and out["magnetic_axis_z"] is not None:
                    pts = sorted(
                        pts,
                        key=lambda p: (p[0] - out["magnetic_axis_r"]) ** 2
                        + (p[1] - out["magnetic_axis_z"]) ** 2,
                    )
                out["x_point_r"] = _finite(pts[0][0])
                out["x_point_z"] = _finite(pts[0][1])
                if len(pts) > 1:
                    out["x_points_all"] = [[float(p[0]), float(p[1])] for p in pts]
        except Exception:
            out["notes"].append("xpoint_parse_failed")
    # Prefer opt from FreeGSNKE naming when axis still missing
    if out["magnetic_axis_r"] is None:
        opt2 = getattr(getattr(eq, "_profiles", None), "opt", None) or getattr(eq, "opt", None)
        if opt2 is not None:
            try:
                row = np.asarray(opt2[0], dtype=float).ravel()
                if row.size >= 2:
                    out["magnetic_axis_r"] = _finite(row[0])
                    out["magnetic_axis_z"] = _finite(row[1])
            except Exception:
                out["notes"].append("profiles_opt_parse_failed")

    # Midplane from boundary / FreeGSNKE APIs
    r = getattr(eq, "rboundary", None) or getattr(eq, "Rbound", None)
    z = getattr(eq, "zboundary", None) or getattr(eq, "Zbound", None)
    if r is None or z is None:
        for meth_name in ("innerOuterSeparatrix", "inner_outer_separatrix"):
            meth = getattr(eq, meth_name, None)
            if not callable(meth):
                continue
            try:
                io = meth()
                arr = np.asarray(io, dtype=float).ravel()
                if arr.size >= 2:
                    out["R_in_m"] = _finite(min(arr[0], arr[1]))
                    out["R_out_m"] = _finite(max(arr[0], arr[1]))
                    out["notes"].append(f"midplane_from_{meth_name}")
                    break
            except Exception:
                out["notes"].append(f"{meth_name}_failed")
    if out["R_in_m"] is None and r is not None and z is not None:
        z_ref = out["magnetic_axis_z"] if out["magnetic_axis_z"] is not None else 0.0
        mid = midplane_radii(np.asarray(r), np.asarray(z), z_ref=float(z_ref))
        out["R_in_m"] = mid["R_in_m"]
        out["R_out_m"] = mid["R_out_m"]
        out["midplane"] = mid
    elif out["R_in_m"] is None:
        out["notes"].append("no_boundary_for_midplane")
    return out


def shape_from_lcfs_polyline(
    r: np.ndarray,
    z: np.ndarray,
    *,
    z_ref: Optional[float] = None,
) -> Dict[str, Any]:
    """Fill midplane Rin/Rout from an LCFS polyline when no ``eq`` object exists.

    Does **not** invent magnetic axis or X-point from the polyline.
    """
    out: Dict[str, Any] = {
        "magnetic_axis_r": None,
        "magnetic_axis_z": None,
        "x_point_r": None,
        "x_point_z": None,
        "R_in_m": None,
        "R_out_m": None,
        "notes": ["shape_from_lcfs_polyline_midplane_only"],
    }
    zr = 0.0 if z_ref is None else float(z_ref)
    mid = midplane_radii(np.asarray(r), np.asarray(z), z_ref=zr)
    out["R_in_m"] = mid["R_in_m"]
    out["R_out_m"] = mid["R_out_m"]
    out["midplane"] = mid
    return out


def build_shape_scorecard(
    *,
    efit_scalars: Dict[str, Any],
    efit_lcfs: Optional[Tuple[np.ndarray, np.ndarray]],
    freegsnke_lcfs: Optional[Tuple[np.ndarray, np.ndarray]],
    freegsnke_shape: Optional[Dict[str, Any]],
    psi_convention: str,
    compare_mode: str,
    validation_reference: str,
    t_efit: Optional[float] = None,
    t_freegsnke: Optional[float] = None,
    time_align_note: Optional[str] = None,
    freegsnke_physics: Optional[Dict[str, Any]] = None,
    ip_closure: Optional[Dict[str, Any]] = None,
    drive_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble arXiv:2407.12432-style shape scorecard (reconstruction vs archive).

    ``freegsnke_physics`` is the A1 ``extract_physics_scalars`` payload; when
    absent the FreeGSNKE column stays ``None`` (never invented).
    ``drive_mode`` labels the forward drive (measured_pf_active_only vs
    measured_pf_plus_static_conductors) — declared provenance, never inferred.
    """
    rows: List[Dict[str, Any]] = []

    def _row(name: str, efit_v: Any, fg_v: Any, unit: str = "") -> None:
        ev = _finite(efit_v)
        fv = _finite(fg_v)
        delta = None if (ev is None or fv is None) else float(fv - ev)
        rows.append(
            {
                "quantity": name,
                "unit": unit,
                "efit_archive": ev,
                "freegsnke": fv,
                "delta_freegsnke_minus_efit": delta,
                "available": ev is not None or fv is not None,
            }
        )

    fg = dict(freegsnke_shape or {})
    # Fill midplane from FG LCFS when eq-derived shape is incomplete
    if freegsnke_lcfs is not None and (fg.get("R_in_m") is None or fg.get("R_out_m") is None):
        z_ref = _finite(fg.get("magnetic_axis_z"))
        if z_ref is None:
            z_ref = _finite(efit_scalars.get("magnetic_axis_z"))
        filled = shape_from_lcfs_polyline(
            freegsnke_lcfs[0], freegsnke_lcfs[1], z_ref=z_ref
        )
        if fg.get("R_in_m") is None:
            fg["R_in_m"] = filled.get("R_in_m")
        if fg.get("R_out_m") is None:
            fg["R_out_m"] = filled.get("R_out_m")
        notes = list(fg.get("notes") or [])
        notes.extend(filled.get("notes") or [])
        fg["notes"] = notes

    # A1 physics scalars (FreeGSNKE-derived); empty dict when unavailable.
    fp: Dict[str, Any] = dict((freegsnke_physics or {}).get("scalars") or {})
    fp_errors: List[str] = sorted((freegsnke_physics or {}).get("errors") or {})

    _row("magnetic_axis_r", efit_scalars.get("magnetic_axis_r"), fg.get("magnetic_axis_r"), "m")
    _row("magnetic_axis_z", efit_scalars.get("magnetic_axis_z"), fg.get("magnetic_axis_z"), "m")
    _row("x_point_r", efit_scalars.get("x_point_r"), fg.get("x_point_r"), "m")
    _row("x_point_z", efit_scalars.get("x_point_z"), fg.get("x_point_z"), "m")
    _row("elongation", efit_scalars.get("elongation"), fp.get("elongation_eff"), "")
    if fp.get("elongation_eff") is not None:
        rows[-1]["note"] = (
            "FreeGSNKE = freegs4e effectiveElongation (volume-based); archive "
            "elongation convention not cited — delta is convention-sensitive"
        )
    _row("minor_radius", efit_scalars.get("minor_radius"), fp.get("minor_radius_m"), "m")
    _row("q95", efit_scalars.get("q95"), fp.get("q95"), "")
    _row(
        "q0",
        _first_present(efit_scalars, "q_axis", "q0"),
        fp.get("q0"),
        "",
    )
    if _first_present(efit_scalars, "q_axis", "q0") is not None:
        rows[-1]["note"] = (
            "archive = zarr q_axis (EFM_Q_AXIS); FreeGSNKE = eq.q at psin=0.005 "
            "(axis limit excluded per freegs4e)"
        )
    _row(
        "beta_normal",
        _first_present(efit_scalars, "beta_tor_normal", "beta_normal"),
        fp.get("beta_n"),
        "",
    )
    if fp.get("beta_n") is not None or _first_present(
        efit_scalars, "beta_tor_normal", "beta_normal"
    ) is not None:
        rows[-1]["note"] = (
            "archive = zarr beta_tor_normal (ITER beta_N = 100*beta_tor*a*B0/Ip); "
            "FreeGSNKE beta_n = freegs4e normalised_total_Beta = "
            "(1/poloidalBeta1+1/toroidalBeta1)^-1 — different definitions, "
            "delta is a reference not a like-for-like comparison"
        )
    _row("beta_pol", efit_scalars.get("beta_pol"), fp.get("beta_p"), "")
    if fp.get("beta_p") is not None or efit_scalars.get("beta_pol") is not None:
        rows[-1]["note"] = (
            "archive = EFIT betap 4*integral(p dV)/(R0*mu0*Ip^2) (volume-weighted); "
            "FreeGSNKE = freegs4e poloidalBeta1 8*pi*integral(p dR dZ)/(mu0*Ip^2) "
            "(Fiesta/Topeol, area-weighted) — delta convention-sensitive"
        )
    _row(
        "beta_tor",
        efit_scalars.get("beta_tor"),
        None if fp.get("beta_t") is None else float(fp.get("beta_t")) * 100.0,
        "%",
    )
    if fp.get("beta_t") is not None or efit_scalars.get("beta_tor") is not None:
        rows[-1]["note"] = (
            "archive = zarr beta_tor in % (EFM_BETAT; magnitude cross-checked "
            "against beta_tor_normal = 100*beta_tor*a*B0/Ip); FreeGSNKE = freegs4e "
            "toroidalBeta1 fraction scaled x100 for this row; area- vs "
            "volume-weighted definitions differ — delta convention-sensitive"
        )
    _row("wmhd", efit_scalars.get("wmhd"), fp.get("stored_energy_J"), "J")
    if fp.get("stored_energy_J") is not None or efit_scalars.get("wmhd") is not None:
        rows[-1]["note"] = (
            "archive = EFM_WPLASMD diamagnetic energy [J]; FreeGSNKE = "
            "integral(p dV) core-masked on the solver grid (profile pressure) — "
            "fast-ion/profile-source conventions can differ — delta "
            "convention-sensitive"
        )
    _row("li", efit_scalars.get("li"), fp.get("li"), "")
    if fp.get("li") is not None:
        rows[-1]["note"] = (
            "FreeGSNKE = freegs4e internalInductance3 (R_geom-based); archive li "
            "convention not cited — delta is convention-sensitive"
        )
    _row("ip_A", efit_scalars.get("ip"), fp.get("ip_A"), "A")
    if fp.get("ip_A") is not None and efit_scalars.get("ip") is None:
        rows[-1]["note"] = (
            "FreeGSNKE eq.plasmaCurrent(); archive shape scalars carry no Ip "
            "(zarr ip_rating is an EFIT rating by Ip, not a current — never used)"
        )

    efit_mid = None
    if efit_lcfs is not None:
        z_ref = _finite(efit_scalars.get("magnetic_axis_z")) or 0.0
        efit_mid = midplane_radii(efit_lcfs[0], efit_lcfs[1], z_ref=z_ref)
        _row("R_in_midplane", efit_mid.get("R_in_m"), fg.get("R_in_m"), "m")
        _row("R_out_midplane", efit_mid.get("R_out_m"), fg.get("R_out_m"), "m")
    else:
        _row("R_in_midplane", None, fg.get("R_in_m"), "m")
        _row("R_out_midplane", None, fg.get("R_out_m"), "m")

    lcfs_metrics: Dict[str, Any] = {}
    zeta_eta: Dict[str, Any] = {}
    if efit_lcfs is not None and freegsnke_lcfs is not None:
        lcfs_metrics = polyline_mean_nearest_distance_m(
            efit_lcfs[0], efit_lcfs[1], freegsnke_lcfs[0], freegsnke_lcfs[1]
        )
        _row(
            "lcfs_mean_nn_symmetric",
            None,
            lcfs_metrics.get("mean_nn_symmetric_m"),
            "m",
        )
        # put the metric only under freegsnke column as the distance itself
        rows[-1]["efit_archive"] = None
        rows[-1]["delta_freegsnke_minus_efit"] = None
        rows[-1]["note"] = "symmetric mean nearest-neighbour LCFS distance"

        # Pentland Sec. 5 boundary metrics (zeta: equal-angle max distance;
        # eta: domain mismatch fraction). Angle reference = archive magnetic
        # axis when cited; else null + reason (never invent an axis).
        axis_r = _finite(efit_scalars.get("magnetic_axis_r"))
        axis_z = _finite(efit_scalars.get("magnetic_axis_z"))
        if axis_r is None or axis_z is None:
            axis_r = _finite(fg.get("magnetic_axis_r"))
            axis_z = _finite(fg.get("magnetic_axis_z"))
        zeta_eta = pentland_zeta_eta(
            efit_lcfs[0],
            efit_lcfs[1],
            freegsnke_lcfs[0],
            freegsnke_lcfs[1],
            axis_r=float("nan") if axis_r is None else axis_r,
            axis_z=float("nan") if axis_z is None else axis_z,
        )
        if zeta_eta.get("zeta_max_m") is not None:
            _row("lcfs_zeta_max", None, zeta_eta.get("zeta_max_m"), "m")
            rows[-1]["efit_archive"] = None
            rows[-1]["delta_freegsnke_minus_efit"] = None
            rows[-1]["note"] = (
                "max boundary distance at equal geometric poloidal angles about the "
                "magnetic axis (Pentland eq. 5.1); reference <0.035 m"
            )
        if zeta_eta.get("eta_domain_mismatch") is not None:
            _row("lcfs_eta_domain_mismatch", None, zeta_eta.get("eta_domain_mismatch"), "")
            rows[-1]["efit_archive"] = None
            rows[-1]["delta_freegsnke_minus_efit"] = None
            rows[-1]["note"] = (
                "non-overlapping area / sum of the two domain areas "
                "(Pentland eq. 5.2); "
                "reference <= 0.01"
            )

    if compare_mode == "forward_replay":
        mode_note = (
            "forward_replay: FreeGSNKE forward GS at compare time driven by measured PF "
            "currents (FAIR-MAST pf_active via coil_map) + ADR-004 profile_trajectory "
            "(EFIT++ archive fit; basis declared — ConstrainPaxisIp or Lao85_np1), "
            "scored vs archived EFIT++ shapes. "
            "This is the Pentland-style matched-drive compare (arXiv:2407.12432 spirit); "
            "remaining residual is solver/grid/basis/geometry — not unrelated currents/profiles."
        )
        if drive_mode == "measured_pf_plus_static_conductors":
            mode_note += (
                " Static Level-2 pf_passive conductor currents are also driven "
                "(ADR-005 static path — the paper's conductor setup; no ρ, NaN marker)."
            )
        elif drive_mode == "measured_pf_active_only":
            mode_note += (
                " Conductors: active-coil drive only (conductor_drive absent/disabled)."
            )
    elif compare_mode == "reconstruction_vs_archive":
        mode_note = (
            "reconstruction_vs_archive: FreeGSNKE inverse/forward from FAIR-MAST magnetics "
            "vs archived EFIT++ shapes. Prefer compare_mode=both/forward_replay when "
            "profile_trajectory is available for a matched-drive Pentland-style scorecard."
        )
    else:
        mode_note = str(compare_mode)

    return {
        "compare_mode": compare_mode,
        "compare_mode_note": mode_note,
        "drive_mode": drive_mode,
        "psi_convention": psi_convention,
        "psi_convention_note": (
            "FreeGSNKE and EFIT++ use poloidal flux in Wb/2π (Pentland et al. arXiv:2407.12432). "
            "Do not mix with codes that report ψ in Wb without the 2π factor. "
            "Side-by-side filled contours use independent relative scales unless labeled otherwise."
        ),
        "validation_reference": validation_reference,
        "t_efit_s": t_efit,
        "t_freegsnke_s": t_freegsnke,
        "time_align_note": time_align_note,
        "efit_midplane": efit_mid,
        "lcfs_distance": lcfs_metrics,
        "pentland_zeta_eta": zeta_eta,
        "freegsnke_shape_notes": list(fg.get("notes") or []),
        "freegsnke_physics_errors": fp_errors,
        "ip_closure": ip_closure,
        "rows": rows,
        "n_rows_with_both": sum(
            1
            for r in rows
            if r.get("efit_archive") is not None and r.get("freegsnke") is not None
        ),
    }
