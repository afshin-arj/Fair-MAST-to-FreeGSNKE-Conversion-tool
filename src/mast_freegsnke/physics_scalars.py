"""Derived physics scalars from a solved FreeGS/FreeGSNKE equilibrium (A1) and
Ip force-balance closure vs measured Ip (A2).

Philosophy
----------
Every value here is *computed from the solved equilibrium or measured channels* —
nothing is defaulted. When a method is unavailable or raises, the field is
``None`` and the reason lands in ``errors`` (never a silent 0.0, never a guess).

Definitions are taken from ``freegs4e.equilibrium.Equilibrium`` (the FreeGSNKE
solver's own methods); method names are recorded in ``method_table`` so a
reviewer can trace each number to its formula. Multiple internal-inductance
definitions are reported under ``li_all`` because conventions differ across
codes (EFIT li(3) vs Fiesta/Topeol variants) — the primary ``li`` is the
R_geom-based ``internalInductance3``, and consumers must treat the archive
delta as convention-sensitive until the EFIT++ convention is cited.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

# Deterministic psin nodes for q(psin): freegs4e warns that psin = 0 and 1 are
# numerically bad for find_safety, so we never query the endpoints.
Q_PSIN_NODES = np.linspace(0.005, 0.995, 199)

# Primary internal inductance: freegs4e internalInductance3
#   li = 2 * integral(Bpol^2 dV) / (mu0^2 * Ip^2 * R_geom)   (Fiesta/Topeol family)
LI_PRIMARY = "li3"
LI_METHODS = {
    "li1": "internalInductance1",
    "li2": "internalInductance2",
    "li3": "internalInductance3",
    "li4": "internalInductance4",
    "li5": "internalInductance5",
}

_SCALAR_METHODS = {
    "ip_A": ("plasmaCurrent", ()),
    "beta_n": ("normalised_total_Beta", ()),
    "beta_p": ("poloidalBeta1", ()),
    "beta_t": ("toroidalBeta1", ()),
    "elongation_eff": ("effectiveElongation", ()),
    "elongation_geo": ("geometricElongation", ()),
    "minor_radius_m": ("minorRadius", ()),
    "aspect_ratio": ("aspectRatio", ()),
    "plasma_volume_m3": ("plasmaVolume", ()),
    "r_axis_m": ("Rmagnetic", ()),
    "z_axis_m": ("Zmagnetic", ()),
}


def _call(eq: Any, name: str, args: tuple = ()) -> tuple:
    """Return (value_as_float | None, error | None) for one eq method/attr."""
    try:
        v = getattr(eq, name)
        if callable(v):
            v = v(*args)
        return float(v), None
    except Exception as e:  # noqa: BLE001 — best-effort evidence, never crash
        return None, f"{type(e).__name__}: {e}"


def extract_physics_scalars(eq: Any) -> Dict[str, Any]:
    """Extract derived physics scalars from a solved equilibrium.

    Returns a JSON-serializable dict::

        {
          "ok": bool,             # q95 and ip_A both present
          "scalars": {...},       # each field float | None
          "li_all": {...},        # all five freegs4e li definitions
          "errors": {method: "ExcType: msg"},
          "notes": [str, ...],
          "method_table": {scalar: "eq.<method> ..."},
        }

    Never raises; never invents.
    """
    scalars: Dict[str, Optional[float]] = {k: None for k in _SCALAR_METHODS}
    scalars["q0"] = None
    scalars["q95"] = None
    scalars["stored_energy_J"] = None
    out: Dict[str, Any] = {
        "ok": False,
        "scalars": scalars,
        "li_all": {},
        "errors": {},
        "notes": [],
        "method_table": {},
    }
    if eq is None:
        out["notes"].append("no_equilibrium_object")
        return out

    # --- safety factor profile (A1) -------------------------------------
    # Finite-node policy: freegs4e q() can return non-finite values at some
    # nodes (e.g. near-separatrix divergence). Each scalar is computed only
    # where the profile is defined, and every excluded node range is declared
    # in notes — never silently dropped, never bridged without a local bracket.
    try:
        q_fn = getattr(eq, "q")
        q_arr = np.asarray(q_fn(np.asarray(Q_PSIN_NODES, dtype=float)), dtype=float)
        if q_arr.shape != Q_PSIN_NODES.shape:
            raise ValueError(f"q() returned shape={q_arr.shape}, expected {Q_PSIN_NODES.shape}")
        finite = np.isfinite(q_arr)
        if not bool(np.all(finite)):
            bad = Q_PSIN_NODES[~finite]
            out["notes"].append(
                "q_nonfinite_nodes:"
                f"{int((~finite).sum())}/{len(Q_PSIN_NODES)} at psin "
                f"[{float(np.min(bad)):.3f},{float(np.max(bad)):.3f}] "
                "- q scalars computed from finite nodes only"
            )
        # q0 = nearest-to-axis node (psin=0 itself is excluded per freegs4e docstring)
        if bool(finite[0]):
            scalars["q0"] = float(q_arr[0])
            out["method_table"]["q0"] = "eq.q(psin) at psin=0.005 (axis limit excluded)"
        else:
            out["errors"]["q0"] = "q_nonfinite_at_axis_node_psin_0.005"
        # q95 needs a local finite bracket about 0.95 — a hole at the 95%
        # surface itself makes q(0.95) unreliable, so report None, never bridge.
        f_psin = Q_PSIN_NODES[finite]
        f_q = q_arr[finite]
        has_lo = bool(np.any((f_psin >= 0.94) & (f_psin <= 0.95)))
        has_hi = bool(np.any((f_psin >= 0.95) & (f_psin <= 0.96)))
        if has_lo and has_hi:
            scalars["q95"] = float(np.interp(0.95, f_psin, f_q))
            out["method_table"]["q95"] = (
                "eq.q(psin) linear interp at psin=0.95 over finite nodes"
            )
        else:
            out["errors"]["q95"] = "q95_local_bracket_psin_0.94_0.96_nonfinite"
        out["notes"].append(
            "q0_nearest_axis_node_not_axis_limit; q at psin=0/1 avoided (freegs4e warning)"
        )
    except Exception as e:  # noqa: BLE001
        out["errors"]["q"] = f"{type(e).__name__}: {e}"

    # --- named scalar methods ------------------------------------------
    for field, (method, args) in _SCALAR_METHODS.items():
        val, err = _call(eq, method, args)
        scalars[field] = val
        if err is not None:
            out["errors"][method] = err
        else:
            out["method_table"][field] = f"eq.{method}()"

    # --- internal inductance (all definitions; primary = li3) -----------
    for li_key, method in LI_METHODS.items():
        val, err = _call(eq, method)
        out["li_all"][li_key] = val
        if err is not None:
            out["errors"][method] = err
        else:
            out["method_table"][li_key] = f"eq.{method}()"
    if out["li_all"].get(LI_PRIMARY) is not None:
        scalars["li"] = out["li_all"][LI_PRIMARY]
        out["method_table"]["li"] = (
            f"eq.{LI_METHODS[LI_PRIMARY]}() (R_geom-based; archive li convention "
            "not cited — delta is convention-sensitive)"
        )
    else:
        out["errors"]["li_primary"] = f"{LI_PRIMARY} unavailable"

    # --- stored (MHD) energy W = integral(p dV) --------------------------
    # Mirrors freegs4e's own beta integrals: dV = 2*pi*R*dR*dZ on the solver
    # grid, masked to the core with the same limiter_core_mask the public
    # poloidalBeta*/toroidalBeta* methods use. Computed from the solved
    # equilibrium only; when the grid/mask surface is unavailable the field
    # stays None with the reason in errors (never a guessed energy).
    try:
        r_grid = np.asarray(eq.R, dtype=float)
        z_grid = np.asarray(eq.Z, dtype=float)
        dr = float(eq.dR)
        dz = float(eq.dZ)
        mask = np.asarray(eq._profiles.limiter_core_mask, dtype=float)
        p_grid = np.asarray(eq.pressure(eq.psiNRZ(r_grid, z_grid)), dtype=float)
        dv = 2.0 * np.pi * r_grid * dr * dz
        scalars["stored_energy_J"] = float(np.sum(p_grid * dv * mask))
        out["method_table"]["stored_energy_J"] = (
            "sum(p * 2*pi*R*dR*dZ * core_mask) on the freegs4e grid "
            "(same mask family as eq.poloidalBeta*/toroidalBeta*)"
        )
        out["notes"].append(
            "stored_energy_J = integral(p dV) of the profile pressure — archive "
            "counterpart EFM_WPLASMD (diamagnetic) may differ in fast-ion content; "
            "delta is convention-sensitive"
        )
    except Exception as e:  # noqa: BLE001 — best-effort evidence, never crash
        out["errors"]["stored_energy"] = f"{type(e).__name__}: {e}"

    out["notes"].append(
        "beta_n = freegs4e normalised_total_Beta = (1/poloidalBeta1 + 1/toroidalBeta1)^-1"
    )
    out["notes"].append(
        "beta_p/beta_t = freegs4e poloidalBeta1/toroidalBeta1 (Fiesta/Topeol "
        "area-integral definitions, raw fractions) — scorecard deltas vs the "
        "archive EFIT++ columns are convention-sensitive"
    )
    out["ok"] = scalars["q95"] is not None and scalars["ip_A"] is not None
    return out


def ip_closure(
    *,
    eq_ip_A: Optional[float],
    measured_ip_A: Optional[float],
    t_s: Optional[float] = None,
    source: Optional[str] = None,
) -> Dict[str, Any]:
    """Force-balance closure: equilibrium Ip vs measured Ip (A2).

    ``ok`` requires both values; missing pieces become ``None`` + honest notes
    (UNMEASURED semantics — never a silent 0.0). ``source`` declares where the
    comparison channel came from (provenance, never inferred).
    """
    notes = []
    if eq_ip_A is None:
        notes.append("eq_ip_unavailable")
    if measured_ip_A is None:
        notes.append("measured_ip_unavailable_never_invent")
    delta = None
    rel = None
    if eq_ip_A is not None and measured_ip_A is not None:
        delta = float(eq_ip_A) - float(measured_ip_A)
        if float(measured_ip_A) != 0.0:
            rel = 100.0 * delta / abs(float(measured_ip_A))
        else:
            notes.append("measured_ip_zero_rel_undefined")
        if rel is not None and abs(rel) < 1e-6:
            notes.append(
                "delta_near_zero: Ip imposed by the profile basis to solver "
                "precision — this closure verifies constraint satisfaction, "
                "not an independent measurement"
            )
    ok = eq_ip_A is not None and measured_ip_A is not None
    return {
        "ip_eq_A": None if eq_ip_A is None else float(eq_ip_A),
        "ip_measured_A": None if measured_ip_A is None else float(measured_ip_A),
        "delta_A": delta,
        "rel_pct": rel,
        "t_s": None if t_s is None else float(t_s),
        "source": source,
        "ok": ok,
        "notes": notes,
    }
