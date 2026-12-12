"""Stall attribution (item 3): post-solve decomposition for stalled GS solves.

Scope is deliberately honest: the Newton-Krylov solver exposes a single
scalar residual (relative_change); it is not term-decomposable after the
fact. ``build_stall_attribution`` decomposes the observable post-solve
agreement instead — boundary distance vs archive LCFS, q95/li/beta_N
relative deltas vs the archive — and says so in ``method_note``. Ip closure
is reported but never used for dominance: the profile basis imposes Ip, so
its delta is ~0 by construction.
"""

import pytest

from mast_freegsnke.stall_attribution import build_stall_attribution


def _fwd(converged=False, rel=5.1e-3, tol=1e-6):
    return {
        "converged": converged,
        "rel_change": rel,
        "solver": {
            "forward_target_relative_tolerance": tol,
            "max_solving_iterations": 50,
        },
        "ip_closure": {"rel_pct": -1.29e-14, "ok": True},
        "physics_scalars": {"scalars": {"q95": 6.47, "li": 0.73}},
        "notes": ["gs_stalled_above_declared_tol: ..."],
    }


def _scorecard(mean_nn_m=0.012):
    return {"lcfs_distance": {"mean_nn_symmetric_m": mean_nn_m}}


def _archive(q95=5.57, li=0.85, bn=2.1, minor_radius=0.45):
    return {
        "q95": q95,
        "li": li,
        "beta_tor_normal": bn,
        "minor_radius": minor_radius,
    }


def test_none_without_forward_replay():
    assert build_stall_attribution(None, _scorecard(), _archive()) is None


def test_stalled_flag_and_declared_tol():
    rep = build_stall_attribution(_fwd(), _scorecard(), _archive())
    assert rep["stalled"] is True
    assert rep["converged"] is False
    assert rep["declared_tol"] == pytest.approx(1e-6)
    assert rep["rel_change"] == pytest.approx(5.1e-3)


def test_not_stalled_when_converged():
    rep = build_stall_attribution(
        _fwd(converged=True, rel=5e-7), _scorecard(), _archive()
    )
    assert rep["stalled"] is False


def test_dominant_term_is_largest_relative_disagreement():
    # boundary: 0.020 m / 0.45 m = 4.4%; q95: |6.47-5.57|/5.57 = 16.2%
    rep = build_stall_attribution(_fwd(), _scorecard(mean_nn_m=0.020), _archive())
    assert rep["dominant_term"] == "q95_rel_delta"
    assert rep["terms"]["q95_rel_delta"] == pytest.approx(1.62e-1, rel=1e-2)
    assert rep["terms"]["boundary_rel"] == pytest.approx(0.020 / 0.45, rel=1e-6)


def test_no_material_disagreement_reported_honestly():
    # everything agrees within 5% -> the plateau is not explained by
    # observable disagreement; must not invent a dominant term
    rep = build_stall_attribution(
        _fwd(rel=2e-3),
        _scorecard(mean_nn_m=0.005),   # 1.1% of minor radius
        _archive(q95=6.47 * 1.01, li=0.73 * 1.01, bn=2.1),
    )
    assert rep["stalled"] is True
    assert rep["dominant_term"] == "none_material"


def test_ip_closure_never_dominates():
    # even with a huge fake ip delta, the by-construction note keeps it out
    fwd = _fwd()
    fwd["ip_closure"] = {"rel_pct": 37.0, "ok": True}
    rep = build_stall_attribution(fwd, _scorecard(mean_nn_m=0.001), _archive())
    assert rep["terms"]["ip_closure_rel_pct"] == 37.0
    assert "by construction" in rep["terms"]["ip_closure_note"]
    assert rep["dominant_term"] != "ip_closure_rel_pct"


def test_method_note_declares_scope():
    rep = build_stall_attribution(_fwd(), _scorecard(), _archive())
    note = rep["method_note"]
    assert "post-solve" in note
    assert "not term-decomposable" in note or "not decomposable" in note


def test_missing_scorecard_terms_reported_as_none_not_invented():
    rep = build_stall_attribution(_fwd(), None, _archive())
    assert rep["terms"]["boundary_rel"] is None
    # q95/li/beta still available from archive + physics scalars
    assert rep["terms"]["q95_rel_delta"] is not None
    # dominance uses only available terms
    assert rep["dominant_term"] in {"q95_rel_delta", "li_rel_delta",
                                    "beta_n_rel_delta", "none_material"}


def test_missing_archive_scalars_do_not_crash():
    rep = build_stall_attribution(_fwd(), _scorecard(), {})
    assert rep["terms"]["q95_rel_delta"] is None
    assert rep["dominant_term"] in {None, "none_material", "boundary_rel"}
