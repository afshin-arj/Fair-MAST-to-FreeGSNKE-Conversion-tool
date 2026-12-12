"""Post-solve stall attribution for the forward FreeGSNKE replay (item 3).

When the forward GS solve stops above the declared tolerance
(``gs_stalled_above_declared_tol``), this block says *which observable
physics term disagrees most* — so a stall is diagnosable instead of a bare
``converged=false``.

Honest scope (declared in ``method_note``): the Newton-Krylov solver
exposes a single scalar residual (``relative_change``); it is not
term-decomposable after the fact. What IS decomposable post-solve is the
agreement between the stalled solution and the archived EFIT++ equilibrium:

- ``boundary_rel``   mean nearest-neighbour LCFS distance vs archive,
                     normalised by the plasma minor radius (dimensionless)
- ``q95_rel_delta``  |q95_FG - q95_archive| / q95_archive
- ``li_rel_delta``   |li_FG - li_archive| / li_archive
- ``beta_n_rel_delta`` archive-ITER beta_N definition applied to FG
                     quantities (100*beta_t*a*B0/Ip with B0=fvac/Raxis)
                     vs archive ``beta_tor_normal``

``ip_closure`` is reported but never used for dominance: the profile basis
imposes Ip, so its delta is ~0 **by construction** (constraint
satisfaction, not an independent measurement) — a note says exactly that.

``dominant_term`` = largest relative disagreement among the available
terms, or ``none_material`` when everything agrees within
``MATERIAL_REL`` (the stall then is a solver fixed-point plateau not
explained by observable disagreement). Never invents a term: unavailable
terms are ``None``.
"""

from typing import Any, Dict, Optional

# Relative disagreement above which a term is considered material.
MATERIAL_REL = 0.05

_METHOD_NOTE = (
    "post-solve agreement decomposition of the stalled forward replay vs the "
    "archived EFIT++; the NK solver residual (relative_change) is a single "
    "scalar and is not term-decomposable after the fact. dominance ranks "
    "dimensionless relative disagreements only; ip_closure is excluded "
    "(imposed by the profile basis - delta ~0 by construction)"
)


def _rel_delta(fg: Optional[float], arc: Optional[float]) -> Optional[float]:
    if fg is None or arc is None:
        return None
    try:
        fg = float(fg)
        arc = float(arc)
    except (TypeError, ValueError):
        return None
    if arc == 0.0 or not (fg == fg) or not (arc == arc):  # NaN-safe
        return None
    return abs(fg - arc) / abs(arc)


def _fair_beta_n(fwd: Dict[str, Any]) -> Optional[float]:
    """Archive EFM_BETAN definition applied to FG quantities.

    beta_N = 100 * beta_t * a * B0 / Ip_MA  with B0 = fvac / R_axis
    (same construction as profile_compare.beta_n_from).
    """
    scal = ((fwd.get("physics_scalars") or {}).get("scalars") or {})
    knobs = fwd.get("profile_knobs") or {}
    beta_t = scal.get("beta_t")
    a_m = scal.get("minor_radius_m")
    r_axis = scal.get("r_axis_m")
    ip_a = scal.get("ip_A") if scal.get("ip_A") is not None else fwd.get("Ip_A")
    fvac = knobs.get("fvac")
    if None in (beta_t, a_m, r_axis, ip_a, fvac):
        return None
    try:
        b0 = float(fvac) / float(r_axis)
        return 100.0 * float(beta_t) * float(a_m) * b0 / (float(ip_a) / 1.0e6)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def build_stall_attribution(
    forward_replay: Optional[Dict[str, Any]],
    shape_scorecard: Optional[Dict[str, Any]],
    archive_scalars: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Build the ``stall_attribution`` block, or ``None`` without a replay.

    Parameters
    ----------
    forward_replay :
        The persisted forward-replay result (``FORWARD_REPLAY.json``) with
        ``converged`` / ``rel_change`` / ``solver`` / ``physics_scalars``.
    shape_scorecard :
        Shape scorecard with ``lcfs_distance.mean_nn_symmetric_m``.
    archive_scalars :
        Archived EFIT++ scalar values (``q95``, ``li``,
        ``beta_tor_normal``, ``minor_radius``).
    """
    if not forward_replay:
        return None
    converged = bool(forward_replay.get("converged"))
    rel = forward_replay.get("rel_change")
    try:
        rel_f = float(rel) if rel is not None else None
    except (TypeError, ValueError):
        rel_f = None
    solver = forward_replay.get("solver") or {}
    tol = solver.get("forward_target_relative_tolerance")
    try:
        tol_f = float(tol) if tol is not None else None
    except (TypeError, ValueError):
        tol_f = None
    stalled = (not converged) or (
        rel_f is not None and tol_f is not None and rel_f > tol_f
    )

    # --- terms (all dimensionless; unavailable -> None, never invented) ---
    terms: Dict[str, Any] = {}

    ip_closure = forward_replay.get("ip_closure") or {}
    terms["ip_closure_rel_pct"] = ip_closure.get("rel_pct")
    terms["ip_closure_note"] = (
        "Ip imposed by the profile basis - delta ~0 by construction; "
        "constraint satisfaction, not an independent measurement"
    )

    minor_radius = archive_scalars.get("minor_radius")
    if minor_radius is None:
        scal = ((forward_replay.get("physics_scalars") or {}).get("scalars") or {})
        minor_radius = scal.get("minor_radius_m")
    mean_nn = None
    if shape_scorecard:
        mean_nn = (shape_scorecard.get("lcfs_distance") or {}).get(
            "mean_nn_symmetric_m"
        )
    boundary_rel: Optional[float] = None
    if mean_nn is not None and minor_radius:
        try:
            if float(minor_radius) != 0.0:
                boundary_rel = abs(float(mean_nn)) / float(minor_radius)
        except (TypeError, ValueError):
            boundary_rel = None
    terms["boundary_mean_nn_m"] = mean_nn
    terms["boundary_rel"] = boundary_rel

    scal = ((forward_replay.get("physics_scalars") or {}).get("scalars") or {})
    terms["q95_rel_delta"] = _rel_delta(scal.get("q95"), archive_scalars.get("q95"))
    terms["li_rel_delta"] = _rel_delta(scal.get("li"), archive_scalars.get("li"))
    terms["beta_n_rel_delta"] = _rel_delta(
        _fair_beta_n(forward_replay), archive_scalars.get("beta_tor_normal")
    )

    # --- dominance over the comparable physics terms only -----------------
    candidates = {
        k: v
        for k, v in (
            ("boundary_rel", terms["boundary_rel"]),
            ("q95_rel_delta", terms["q95_rel_delta"]),
            ("li_rel_delta", terms["li_rel_delta"]),
            ("beta_n_rel_delta", terms["beta_n_rel_delta"]),
        )
        if v is not None
    }
    if not candidates:
        dominant: Optional[str] = "none_material"
    else:
        best = max(candidates, key=lambda k: candidates[k])
        dominant = best if candidates[best] > MATERIAL_REL else "none_material"

    return {
        "stalled": bool(stalled),
        "converged": converged,
        "rel_change": rel_f,
        "declared_tol": tol_f,
        "max_solving_iterations": solver.get("max_solving_iterations"),
        "terms": terms,
        "dominant_term": dominant,
        "material_rel": MATERIAL_REL,
        "method_note": _METHOD_NOTE,
    }
