"""Explicit FreeGSNKE profile-basis construction — never silently substitute a basis.

Basis tags carried by trajectory / solve knobs:

- ``ConstrainPaxisIp`` (default): paxis, fvac, alpha_m, alpha_n knobs
  (FreeGSNKE ``ConstrainPaxisIp``; monotone shape family).
- ``Lao85_np1``: Lao (1985) np=nF=1 polynomial basis as used by magnetics-only
  EFIT++ (Pentland et al., arXiv:2407.12432, Sec. 4); knobs carry
  ``lao_alpha``/``lao_beta`` — 2 free coefficients each, in archive units
  (dpressure_dpsi [Pa*rad/Wb], f_df_dpsi [rad*T]). FreeGSNKE class:
  ``freegsnke.jtor_update.Lao85`` with ``alpha_logic=True``/``beta_logic=True``
  (the appended -sum term enforces p'(1) = FF'(1) = 0).

Every consumer that builds a profile object from knobs must go through
``make_profiles`` so an unsupported basis fails fast instead of silently
falling back to ConstrainPaxisIp.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping

BASIS_CONSTRAIN = "ConstrainPaxisIp"
BASIS_LAO_NP1 = "Lao85_np1"
SUPPORTED_BASES = frozenset({BASIS_CONSTRAIN, BASIS_LAO_NP1})


def _basis_of(knobs: Mapping[str, Any]) -> str:
    basis = str(knobs.get("basis") or BASIS_CONSTRAIN)
    if basis not in SUPPORTED_BASES:
        raise ValueError(
            f"unsupported profile basis {basis!r} (supported: {sorted(SUPPORTED_BASES)})"
        )
    return basis


def profile_knobs_for_solve(knobs: Mapping[str, Any]) -> Dict[str, Any]:
    """JSON-safe knobs dict preserving basis + Lao coefficients for solve plumbing.

    ConstrainPaxisIp consumers receive the same scalars as before (``basis``
    added); Lao85 consumers additionally receive ``lao_alpha``/``lao_beta``.
    """
    basis = _basis_of(knobs)
    out: Dict[str, Any] = {
        "basis": basis,
        "paxis": float(knobs["paxis"]),
        "fvac": float(knobs["fvac"]),
        "alpha_m": float(knobs["alpha_m"]),
        "alpha_n": float(knobs["alpha_n"]),
    }
    if basis == BASIS_LAO_NP1:
        out["lao_alpha"] = [float(c) for c in (knobs.get("lao_alpha") or ())]
        out["lao_beta"] = [float(c) for c in (knobs.get("lao_beta") or ())]
        if len(out["lao_alpha"]) != 2 or len(out["lao_beta"]) != 2:
            raise ValueError(
                f"{BASIS_LAO_NP1} knobs require 2-element lao_alpha and lao_beta "
                f"(got {len(out['lao_alpha'])}/{len(out['lao_beta'])})"
            )
    return out


def make_profiles(*, eq: Any, Ip: float, knobs: Mapping[str, Any]) -> Any:
    """Construct the FreeGSNKE profile object declared by ``knobs['basis']``.

    Raises ``ValueError`` for an unknown basis or missing/invalid coefficients —
    never silently substitutes another basis.
    """
    basis = _basis_of(knobs)
    if basis == BASIS_CONSTRAIN:
        from freegsnke.jtor_update import ConstrainPaxisIp  # type: ignore

        return ConstrainPaxisIp(
            eq=eq,
            paxis=float(knobs["paxis"]),
            Ip=float(Ip),
            fvac=float(knobs["fvac"]),
            alpha_m=float(knobs["alpha_m"]),
            alpha_n=float(knobs["alpha_n"]),
        )
    # BASIS_LAO_NP1
    from freegsnke.jtor_update import Lao85  # type: ignore

    alpha = [float(c) for c in (knobs.get("lao_alpha") or ())]
    beta = [float(c) for c in (knobs.get("lao_beta") or ())]
    if len(alpha) != 2 or len(beta) != 2:
        raise ValueError(
            f"{BASIS_LAO_NP1} requires 2-element lao_alpha and lao_beta "
            f"(got {len(alpha)}/{len(beta)})"
        )
    if not all(c == c for c in alpha + beta):
        raise ValueError(f"{BASIS_LAO_NP1} coefficients must be finite numbers")
    return Lao85(eq=eq, Ip=float(Ip), fvac=float(knobs["fvac"]), alpha=alpha, beta=beta)
