"""Golden-shot physics regression (A4).

Freezes the real shot-30201 FAIR-MAST EFIT++ archive inputs + scorecard rows
(from a local run whose artifacts are NOT committed) into a committed fixture,
then re-derives the scorecard to catch regressions in the compare math.

Philosophy notes:
- Recorded deltas (e.g. lcfs_mean_nn_symmetric = 0.153 m) are *facts from that
  run*, not endorsed as adequate.
- Published physics tolerances (arXiv:2407.12432) are deliberately NOT
  transcribed into the fixture — inventing them would violate design law 4.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "golden_shot_30201_scorecard.json"


def _load() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_golden_fixture_schema_and_provenance() -> None:
    fx = _load()
    assert fx["schema"] == "golden_shape_scorecard_fixture_v1"
    prov = fx["provenance"]
    assert prov["shot"] == 30201
    assert "EFIT++" in prov["archive"]
    assert "2407.12432" in (prov["validation_reference"] or "")
    assert "do not invent" in prov["tolerance_policy"]
    assert prov["builder"].endswith("build_golden_fixture.py")
    # inputs needed for a full recompute
    for key in (
        "efit_scalars",
        "efit_lcfs",
        "freegsnke_lcfs",
        "freegsnke_shape",
        "compare_mode",
        "psi_convention",
    ):
        assert key in fx["inputs"], key
    assert fx["expected"]["rows"]
    # every non-null expected value is finite (honest numbers only)
    for row in fx["expected"]["rows"]:
        for key in ("efit_archive", "freegsnke", "delta_freegsnke_minus_efit"):
            v = row.get(key)
            if v is not None:
                assert math.isfinite(v), (row["quantity"], key, v)


def _recompute(fx: dict) -> dict:
    from mast_freegsnke.shape_scorecard import build_shape_scorecard

    inp = fx["inputs"]
    return build_shape_scorecard(
        efit_scalars=inp["efit_scalars"],
        efit_lcfs=(inp["efit_lcfs"]["r"], inp["efit_lcfs"]["z"]),
        freegsnke_lcfs=(inp["freegsnke_lcfs"]["r"], inp["freegsnke_lcfs"]["z"]),
        freegsnke_shape=inp["freegsnke_shape"],
        psi_convention=inp["psi_convention"],
        compare_mode=inp["compare_mode"],
        validation_reference=inp["validation_reference"],
        t_efit=inp["t_efit_s"],
        t_freegsnke=inp["t_freegsnke_s"],
        time_align_note=inp["time_align_note"],
        # golden run predates A1 physics scalars -> no physics injected
        freegsnke_physics=None,
        ip_closure=None,
    )


def _close(a, b) -> None:
    if a is None or b is None:
        assert a is None and b is None, (a, b)
    else:
        assert float(a) == pytest.approx(float(b), rel=1e-9, abs=1e-12)


def test_golden_scorecard_recomputes_deterministically() -> None:
    fx = _load()
    card = _recompute(fx)
    got = {r["quantity"]: r for r in card["rows"]}

    for row in fx["expected"]["rows"]:
        assert row["quantity"] in got, row["quantity"]
        g = got[row["quantity"]]
        for key in ("efit_archive", "freegsnke", "delta_freegsnke_minus_efit"):
            _close(g.get(key), row.get(key))
        assert g["available"] == row["available"], row["quantity"]

    # LCFS metric block reproduces exactly
    for key, val in (fx["expected"]["lcfs_distance"] or {}).items():
        _close(card["lcfs_distance"].get(key), val)
    for key, val in (fx["expected"]["efit_midplane"] or {}).items():
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            _close(card["efit_midplane"].get(key), val)
    assert card["n_rows_with_both"] == fx["expected"]["n_rows_with_both"]


def test_golden_without_physics_still_invents_nothing() -> None:
    """A1 rows exist but stay null when no physics payload is supplied."""
    card = _recompute(_load())
    got = {r["quantity"]: r for r in card["rows"]}
    for name in ("q0", "beta_normal", "ip_A"):
        assert name in got, name
        assert got[name]["freegsnke"] is None, name
        assert got[name]["delta_freegsnke_minus_efit"] is None, name
    # li: archive side is real (0.8957) but FG side must stay null
    assert got["li"]["efit_archive"] is not None
    assert got["li"]["freegsnke"] is None


def test_golden_recompute_with_physics_fills_new_columns() -> None:
    """Sanity: injecting a physics payload fills FG cells and raises both-side count."""
    from mast_freegsnke.physics_scalars import ip_closure

    fx = _load()
    inp = fx["inputs"]
    phys = {
        "scalars": {
            "q95": 5.4,
            "q0": 1.0,
            "beta_n": 2.0,
            "li": 0.91,
            "ip_A": 1.9e5,
            "elongation_eff": 1.85,
            "minor_radius_m": 0.60,
        }
    }
    from mast_freegsnke.shape_scorecard import build_shape_scorecard

    card = build_shape_scorecard(
        efit_scalars=inp["efit_scalars"],
        efit_lcfs=(inp["efit_lcfs"]["r"], inp["efit_lcfs"]["z"]),
        freegsnke_lcfs=(inp["freegsnke_lcfs"]["r"], inp["freegsnke_lcfs"]["z"]),
        freegsnke_shape=inp["freegsnke_shape"],
        psi_convention=inp["psi_convention"],
        compare_mode=inp["compare_mode"],
        validation_reference=inp["validation_reference"],
        t_efit=inp["t_efit_s"],
        t_freegsnke=inp["t_freegsnke_s"],
        time_align_note=inp["time_align_note"],
        freegsnke_physics=phys,
        ip_closure=ip_closure(eq_ip_A=1.9e5, measured_ip_A=None, t_s=0.29),
    )
    got = {r["quantity"]: r for r in card["rows"]}
    assert got["q95"]["freegsnke"] == pytest.approx(5.4)
    assert got["q95"]["delta_freegsnke_minus_efit"] == pytest.approx(
        5.4 - fx["inputs"]["efit_scalars"]["q95"]
    )
    assert card["n_rows_with_both"] > fx["expected"]["n_rows_with_both"]
    # closure present but honest: measured Ip unknown here
    assert card["ip_closure"]["ok"] is False
    assert card["ip_closure"]["ip_measured_A"] is None
