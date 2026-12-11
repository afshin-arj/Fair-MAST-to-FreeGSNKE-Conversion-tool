"""Report-only physics audit flags (A3).

Thresholds are *declared constants* used solely to annotate the certify report —
they never adjust a solve, never change a residual, and missing inputs become
UNMEASURED entries (never a silent pass, never a silent 0.0).

Flag severities
---------------
- ``yellow``: physics-risk annotation that keeps certify at YELLOW (not RED —
  these are derived checks on top of an honest reconstruction, not failures).
- ``info``: context a reviewer should see (e.g. expected sawtooth regime).

Reference bounds (report-only):
- q95 < 2.0            — classic low-q disruption-risk boundary for tokamaks.
- beta_N > 3.5         — above the conservative Troyon limit (~2.5-3.5 range).
- q0 < 1.0             — sawtooth-unstable core is expected, not an error.
- |Ip closure| > 10 %  — equilibrium vs measured Ip disagreement worth review.
- elongation > 1.4 with no passives — vertical-stability risk (ADR-005: passives
  are honestly empty until classic-MAST vessel rho is cited).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

Q95_DISRUPTION_RISK = 2.0
BETA_N_TROYON_UPPER = 3.5
Q0_SAWTOOTH = 1.0
IP_CLOSURE_REL_PCT_RISK = 10.0
ELONGATION_NO_PASSIVE_RISK = 1.4
# Greenwald fraction (n_e / n_G): report-only regime context. n/n_G ~ 1 is the
# nominal Greenwald density; >1.5 sits in density-limit/MARFE disruption
# territory for classic tokamaks. Never a solve input.
GREENWALD_INFO = 1.0
GREENWALD_YELLOW = 1.5

_NO_PASSIVE_STATUSES = {"awaiting_authority", "unknown", "none", "empty", "missing"}


def _finite(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def _resolve(
    scalars: Optional[Dict[str, Any]],
    archive_scalars: Optional[Dict[str, Any]],
    fg_key: str,
    archive_key: str,
) -> Optional[float]:
    """Prefer the FreeGSNKE-derived value; fall back to the EFIT++ archive."""
    v = _finite((scalars or {}).get(fg_key))
    if v is not None:
        return v
    return _finite((archive_scalars or {}).get(archive_key))


def evaluate_physics_flags(
    *,
    scalars: Optional[Dict[str, Any]] = None,
    archive_scalars: Optional[Dict[str, Any]] = None,
    ip_closure: Optional[Dict[str, Any]] = None,
    passive_status: Optional[str] = None,
    density: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate report-only physics flags from derived scalars.

    ``density`` is the declared line-average/Greenwald block from
    :func:`mast_freegsnke.efit_compare.load_greenwald_fraction` (``None`` or
    ``ok=false`` keeps the Greenwald fraction in ``unmeasured``).

    Returns ``{"flags": [...], "unmeasured": [...], "evaluated": [...],
    "density": ...}``. Missing inputs are declared in ``unmeasured`` — never
    silently passed.
    """
    flags: List[Dict[str, Any]] = []
    unmeasured: List[str] = []
    evaluated: List[str] = []

    def add(flag: str, severity: str, message: str, value: Optional[float]) -> None:
        flags.append(
            {"flag": flag, "severity": severity, "message": message, "value": value}
        )

    # q95 / disruption risk
    q95 = _resolve(scalars, archive_scalars, "q95", "q95")
    if q95 is None:
        unmeasured.append("q95 (no FreeGSNKE physics scalars and no archive value)")
    else:
        evaluated.append("q95")
        if q95 < Q95_DISRUPTION_RISK:
            add(
                "q95_below_2_disruption_risk",
                "yellow",
                f"q95={q95:.3f} < {Q95_DISRUPTION_RISK} (low-q disruption-risk boundary)",
                q95,
            )

    # beta_N / Troyon — prefer the archive ITER beta_N (100*beta_tor*a*B0/Ip),
    # whose definition matches the 3.5 threshold; freegs4e's
    # normalised_total_Beta = (1/poloidalBeta1+1/toroidalBeta1)^-1 is a
    # different quantity that can never approach the Troyon bound, so the
    # FreeGSNKE value is only a fallback when the archive is absent.
    beta_n = _finite((archive_scalars or {}).get("beta_tor_normal"))
    if beta_n is None:
        beta_n = _finite((archive_scalars or {}).get("beta_normal"))
    if beta_n is None:
        beta_n = _finite((scalars or {}).get("beta_n"))
    if beta_n is None:
        unmeasured.append("beta_normal (no FreeGSNKE physics scalars and no archive value)")
    else:
        evaluated.append("beta_normal")
        if beta_n > BETA_N_TROYON_UPPER:
            add(
                "beta_n_above_3p5_conservative_troyon",
                "yellow",
                f"beta_N={beta_n:.3f} > {BETA_N_TROYON_UPPER} (conservative Troyon bound)",
                beta_n,
            )

    # q0 / sawtooth regime (FreeGSNKE-derived only — archive q0 not in scope)
    q0 = _finite((scalars or {}).get("q0"))
    if q0 is None:
        unmeasured.append("q0 (FreeGSNKE physics scalars unavailable)")
    else:
        evaluated.append("q0")
        if q0 < Q0_SAWTOOTH:
            add(
                "q0_below_1_sawtooth_core",
                "info",
                f"q0={q0:.3f} < 1 (sawtooth-unstable core expected — regime context)",
                q0,
            )

    # Ip force-balance closure (A2)
    if not isinstance(ip_closure, dict) or not ip_closure.get("ok"):
        unmeasured.append("ip_closure (equilibrium or measured Ip unavailable)")
    else:
        rel = _finite(ip_closure.get("rel_pct"))
        if rel is None:
            unmeasured.append("ip_closure rel_pct (measured Ip is zero — relative undefined)")
        else:
            evaluated.append("ip_closure")
            if abs(rel) > IP_CLOSURE_REL_PCT_RISK:
                add(
                    "ip_closure_rel_gt_10pct",
                    "yellow",
                    f"|Ip_eq - Ip_meas|/|Ip_meas| = {abs(rel):.2f}% > "
                    f"{IP_CLOSURE_REL_PCT_RISK}% (force-balance closure off)",
                    rel,
                )

    # vertical stability with empty passives (ADR-005)
    if passive_status is not None:
        vflag = vertical_stability_flag(scalars, passive_status=passive_status)
        if vflag is not None:
            flags.append(vflag)

    # density vs Greenwald limit (declared L2 summary channel)
    dens_frac = None
    if isinstance(density, dict) and density.get("ok"):
        dens_frac = _finite(density.get("fraction"))
    if dens_frac is None:
        why = (
            "no n_e channel wired into the pipeline"
            if density is None
            else str((density or {}).get("reason") or "density block unavailable")
        )
        unmeasured.append(f"greenwald_fraction ({why}) — UNMEASURED, not 0")
    else:
        evaluated.append("greenwald_fraction")
        channel = str(density.get("channel") or "declared n_e channel")
        if dens_frac > GREENWALD_YELLOW:
            add(
                "greenwald_fraction_above_1p5_density_limit_risk",
                "yellow",
                f"n_e/n_G={dens_frac:.2f} > {GREENWALD_YELLOW} (density-limit risk region; "
                f"channel: {channel})",
                dens_frac,
            )
        elif dens_frac >= GREENWALD_INFO:
            add(
                "greenwald_fraction_at_or_above_1",
                "info",
                f"n_e/n_G={dens_frac:.2f} >= {GREENWALD_INFO} (at/above nominal Greenwald "
                f"density; channel: {channel})",
                dens_frac,
            )

    return {"flags": flags, "unmeasured": unmeasured, "evaluated": evaluated, "density": density}


def vertical_stability_flag(
    scalars: Optional[Dict[str, Any]],
    *,
    passive_status: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Elongated plasma + empty passives -> vertical-drift risk note (ADR-005).

    Returns the flag dict or ``None`` (passives cited, round plasma, or
    elongation unknown — never guessed).
    """
    if passive_status is None or str(passive_status).lower() not in _NO_PASSIVE_STATUSES:
        return None
    el = _finite((scalars or {}).get("elongation_eff")) or _finite(
        (scalars or {}).get("elongation_geo")
    )
    if el is None:
        return None
    if el <= ELONGATION_NO_PASSIVE_RISK:
        return None
    return {
        "flag": "elongated_no_passives_vertical_risk",
        "severity": "yellow",
        "message": (
            f"elongation={el:.3f} > {ELONGATION_NO_PASSIVE_RISK} with no passive structures "
            "(passive_resistivity awaiting citation, ADR-005) — vertical-stability risk; "
            "evolutive soft-stop remains the honest guard"
        ),
        "value": el,
    }
