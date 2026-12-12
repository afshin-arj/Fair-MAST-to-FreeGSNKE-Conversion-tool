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


def _as_profile_array(arr: Any, n: int, name: str) -> np.ndarray:
    """Coerce a freegs4e profile return to shape (n,) or raise.

    freegs4e methods are inconsistent about shapes: ``pressure()`` returns
    ``(1, N)`` for array input while ``q()``/``pprime()`` return ``(N,)``.
    Squeeze the singleton axes, then enforce the size — never silently
    reshape a genuinely wrong result.
    """
    a = np.squeeze(np.asarray(arr, dtype=float))
    if a.shape != (n,):
        raise ValueError(f"{name} returned shape={np.shape(arr)}, expected ({n},)")
    return a


def q_profile(eq: Any, psin: Any, notes: Optional[list] = None) -> np.ndarray:
    """Safety factor on a psiN grid, normalized by the solve's own boundary.

    ``freegs4e.critical.find_safety`` re-derives its psiN normalization from
    ``find_critical``'s *first* X-point. For limiter configurations — or when
    the nearest critical point is an external coil-field saddle — that psi
    value is not the plasma boundary: every surface above the true boundary
    is mislabeled and q goes nonfinite (shot 30202: 116/199 nodes at
    psin >= 0.42 while the true LCFS sits at psin = 0.317).

    Passing explicit ``opoint``/``xpoint`` built from the solve's
    ``psi_axis``/``psi_bndry`` (set by ``GS.solve`` finalize from the
    Jtor boundary detection) fixes the normalization. For diverted
    equilibria ``psi_bndry`` *is* the primary X-point psi, so the explicit
    path is bit-identical to the default — no behavior change there.

    Falls back to ``eq.q(psin)`` (the library default) whenever the explicit
    path is unavailable: missing solve references, missing freegs4e, or a
    find_safety failure. Never raises; never invents a profile.
    """
    psin = np.asarray(psin, dtype=float)

    def _default() -> np.ndarray:
        return np.asarray(eq.q(psin), dtype=float)

    try:
        psi_axis = float(eq.psi_axis)
        psi_bndry = float(eq.psi_bndry)
        if not (np.isfinite(psi_axis) and np.isfinite(psi_bndry)):
            return _default()
        if psi_axis == psi_bndry:
            return _default()  # degenerate normalization
        from freegs4e import critical as _critical
    except Exception:  # noqa: BLE001 — missing refs or no freegs4e here
        return _default()

    # Axis position: ray origins for the surface trace.
    r0 = z0 = None
    try:
        opt = getattr(eq, "opt", None)
        if opt is not None and len(opt):
            r0, z0 = float(opt[0][0]), float(opt[0][1])
    except Exception:  # noqa: BLE001
        r0 = z0 = None
    if r0 is None or z0 is None:
        try:
            r0, z0 = float(eq.Rmagnetic()), float(eq.Zmagnetic())
        except Exception:  # noqa: BLE001
            return _default()

    # X-point: keep the real position when its psi matches the solve
    # boundary (diverted case -> identical to the library default);
    # otherwise use a deterministic synthetic marker whose only effect is
    # the theta-grid rotation (the psi value is what normalizes).
    xpt = getattr(eq, "xpt", None)
    xr = zr = None
    try:
        if xpt is not None and len(xpt):
            x_psi = float(xpt[0][2])
            if abs(x_psi - psi_bndry) <= 1.0e-12 * max(1.0, abs(psi_bndry)):
                xr, zr = float(xpt[0][0]), float(xpt[0][1])
    except Exception:  # noqa: BLE001
        xr = zr = None
    overridden = xr is None
    if xr is None:
        xr, zr = r0, z0 - 1.0

    try:
        q = np.asarray(
            _critical.find_safety(
                eq,
                psinorm=psin,
                opoint=[(r0, z0, psi_axis)],
                xpoint=[(xr, zr, psi_bndry)],
            ),
            dtype=float,
        )
        if q.shape != psin.shape:
            raise ValueError(f"find_safety returned shape={q.shape}")
        if notes is not None and overridden:
            notes.append(
                "q_normalized_by_solve_psi_bndry: find_safety default X-point "
                "normalization unavailable/misleading (limiter configuration "
                "or external saddle psi != psi_bndry); q computed with the "
                "solve psi_axis/psi_bndry"
            )
        return q
    except Exception:  # noqa: BLE001 — explicit path failed, use library
        return _default()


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
        q_arr = np.asarray(
            q_profile(eq, np.asarray(Q_PSIN_NODES, dtype=float), notes=out["notes"]),
            dtype=float,
        )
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
            out["method_table"]["q0"] = (
                "q_profile(psin) at psin=0.005 — find_safety with solve "
                "psi_axis/psi_bndry (axis limit excluded)"
            )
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
                "q_profile(psin) linear interp at 0.95 over finite nodes — "
                "find_safety with solve psi_axis/psi_bndry"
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


def extract_profile_bundle(
    eq: Any, *, midplane_R: Optional[Any] = None
) -> Dict[str, Any]:
    """1D profile bundle for the profile-level compare (A4).

    Runs inside the freegsnke venv against the solved ``freegs4e`` Equilibrium.
    Same honesty pattern as :func:`extract_physics_scalars`: never raises, every
    failed surface lands in ``errors`` with the field left ``None``.

    Surfaces (all on the declared ``Q_PSIN_NODES`` grid):
      - ``q``                     q_profile(psin) — find_safety normalized by
                                  the solve's psi_axis/psi_bndry (see helper)
      - ``p_Pa``                  eq.pressure(psin)          [Pa, p(edge)=0]
      - ``pprime_Pa_per_Wb2pi``   eq.pprime(psin)            [dp/dpsi, Wb/rad]
      - ``ffprime``               eq.ffprime(psin)           [shape-only compare]
      - psi reference (Wb/rad), fvac, R axis (for beta_N / unit audits)
      - optional midplane samples for Thomson channel mapping (Z=0 assumed)
    """
    out: Dict[str, Any] = {
        "ok": False,
        "psin": [float(x) for x in Q_PSIN_NODES],
        "q": None,
        "p_Pa": None,
        "pprime_Pa_per_Wb2pi": None,
        "ffprime": None,
        "psi_axis_Wb_per_rad": None,
        "psi_bndry_Wb_per_rad": None,
        "fvac_Tm": None,
        "r_axis_m": None,
        "midplane": None,
        "errors": {},
        "notes": [],
        "method_table": {},
    }
    if eq is None:
        out["notes"].append("no_equilibrium_object")
        return out
    nodes = np.asarray(Q_PSIN_NODES, dtype=float)
    for field, method in (
        ("q", "q"),
        ("p_Pa", "pressure"),
        ("pprime_Pa_per_Wb2pi", "pprime"),
        ("ffprime", "ffprime"),
    ):
        try:
            if method == "q":
                arr = np.asarray(
                    q_profile(eq, nodes, notes=out["notes"]), dtype=float
                )
                if arr.shape != nodes.shape:
                    raise ValueError(f"q() returned shape={arr.shape}")
                out["method_table"][field] = (
                    "q_profile(psin) — find_safety with solve "
                    "psi_axis/psi_bndry on Q_PSIN_NODES"
                )
            else:
                fn = getattr(eq, method)
                arr = _as_profile_array(fn(nodes), nodes.size, f"{method}()")
                out["method_table"][field] = f"eq.{method}(psin) on Q_PSIN_NODES"
            out[field] = [float(x) for x in arr]
        except Exception as e:  # noqa: BLE001
            out["errors"][field] = f"{type(e).__name__}: {e}"
    try:
        out["psi_axis_Wb_per_rad"] = float(eq.psi_axis)
        out["psi_bndry_Wb_per_rad"] = float(eq.psi_bndry)
        out["method_table"]["psi_ref"] = "eq.psi_axis / eq.psi_bndry (set by GS solve)"
    except Exception as e:  # noqa: BLE001
        out["errors"]["psi_ref"] = f"{type(e).__name__}: {e}"
    try:
        # Vacuum field at the magnetic axis — same definition as archive
        # EFM_BVAC_RMAG (Bvac(rmag) = F_vac / R_mag).
        out["fvac_Tm"] = float(eq.fvac())
        out["r_axis_m"] = float(eq.Rmagnetic())
        out["method_table"]["bvac_at_raxis"] = "eq.fvac() / eq.Rmagnetic()"
    except Exception as e:  # noqa: BLE001
        out["errors"]["bvac"] = f"{type(e).__name__}: {e}"
    if midplane_R is not None:
        try:
            r = np.asarray(midplane_R, dtype=float).ravel()
            psin = _as_profile_array(
                eq.psiNRZ(r, np.zeros_like(r)), r.size, "psiNRZ()"
            )
            p = _as_profile_array(
                eq.pressure(np.clip(psin, 0.0, 1.0)), r.size, "pressure()"
            )
            out["midplane"] = {
                "R_m": [float(x) for x in r],
                "psin": [float(x) for x in psin],
                "p_Pa": [float(x) for x in p],
                "inside_lcfs": [bool(x <= 1.0) for x in psin],
            }
            out["method_table"]["midplane"] = (
                "eq.psiNRZ(R, 0) + eq.pressure(clip(psin, 0, 1))"
            )
            out["notes"].append(
                "midplane_samples: Level-2 thomson group publishes channel R only "
                "(no Z) — Z=0 midplane assumed, mapping unverified"
            )
        except Exception as e:  # noqa: BLE001
            out["errors"]["midplane"] = f"{type(e).__name__}: {e}"
    out["ok"] = all(
        out[f] is not None for f in ("q", "p_Pa", "pprime_Pa_per_Wb2pi")
    )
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
