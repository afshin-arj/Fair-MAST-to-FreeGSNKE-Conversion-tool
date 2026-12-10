"""v11.40.0 — Lao85_np1 profile basis (archive_lao_np1), zeta/eta scorecard metrics,
Pentland-style summary mode label, and basis plumbing (make_profiles fail-fast)."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from mast_freegsnke.efit_profile_fit import (
    ProfileFitError,
    _fit_lao_np1,
    build_profile_trajectory_from_efit,
)
from mast_freegsnke.execution_authority import write_execution_authority
from mast_freegsnke.profile_basis import (
    BASIS_CONSTRAIN,
    BASIS_LAO_NP1,
    SUPPORTED_BASES,
    make_profiles,
    profile_knobs_for_solve,
)
from mast_freegsnke.profile_trajectory import (
    BASIS_TYPES,
    FIT_MODES,
    ProfileKnot,
    ProfileTrajectory,
    interpolate_profile_at,
    load_profile_trajectory_policy,
    write_profile_trajectory,
)

REPO = Path(__file__).resolve().parents[1]


def _lao_model(pn: np.ndarray, c0: float, c1: float) -> np.ndarray:
    """Lao85 np=1 with alpha_logic (matches freegs4e initialize_profile)."""
    return c0 * (1.0 - pn**2) + c1 * (pn - pn**2)


def _make_lao_archive(
    tmp_path: Path,
    *,
    with_ff: bool = True,
    psi_dims_first: str = "major_radius",
) -> tuple[Path, Path]:
    """Synthetic FAIR-MAST-like equilibrium archive with exact Lao np=1 profiles."""
    xr = pytest.importorskip("xarray")
    inputs = tmp_path / "inputs"
    inputs.mkdir(exist_ok=True)
    write_execution_authority(inputs, metrics_n_times=4)
    (inputs / "window.json").write_text(
        json.dumps({"t_start": 0.1, "t_end": 0.9}), encoding="utf-8"
    )

    t = np.linspace(0.0, 1.0, 5)
    pn = np.linspace(0.0, 1.0, 41)
    a0, a1 = 4.0e4, -2.5e4  # Pa/(Wb/2pi) — constant across time for exact recovery
    b0, b1 = 0.6, -0.4
    pprime = _lao_model(pn, a0, a1)  # (psi,)
    ffprime = _lao_model(pn, b0, b1)

    # psi field linear in R so bilinear sampling at axis/xpoint is exact:
    # psi_axis = 0.05 at R=0.6, psi_xpoint = -0.03 at R=1.1 => dpsi = 0.08
    R = np.linspace(0.1, 1.5, 21)
    Z = np.linspace(-1.5, 1.5, 21)
    psi = 0.05 - 0.08 * (R[:, None] - 0.6) / 0.5 + 0.0 * Z[None, :]  # (R, Z)
    if psi_dims_first == "z":
        # Real FAIR-MAST archives store psi as (z, major_radius, time)
        psi_data = psi.T
        psi_dims = ("z", "major_radius", "time")
    else:
        psi_data = psi
        psi_dims = ("major_radius", "z", "time")
    psi3 = np.repeat(psi_data[:, :, None], t.size, axis=2)

    data = {
        "dpressure_dpsi": (("psi_norm", "time"), np.repeat(pprime[:, None], t.size, axis=1)),
        "psi_norm": ("psi_norm", pn),
        "time": ("time", t),
        "major_radius": ("major_radius", R),
        "z": ("z", Z),
        "psi": (psi_dims, psi3),
        "magnetic_axis_r": ("time", np.full(t.size, 0.6)),
        "magnetic_axis_z": ("time", np.zeros(t.size)),
        "x_point_r": (("point", "time"), np.full((2, t.size), 1.1)),
        "x_point_z": (("point", "time"), np.full((2, t.size), -0.6)),
    }
    if with_ff:
        data["f_df_dpsi"] = (("psi_norm", "time"), np.repeat(ffprime[:, None], t.size, axis=1))
    ds = xr.Dataset(data)
    cache = tmp_path / "cache"
    cache.mkdir(exist_ok=True)
    ds.to_zarr(cache / "equilibrium.zarr", mode="w")
    return inputs, cache


def test_fit_mode_and_basis_sets() -> None:
    assert "archive_lao_np1" in FIT_MODES
    assert FIT_MODES >= {"archive_profiles", "scalar_bridge", "auto"}
    assert BASIS_TYPES == {"ConstrainPaxisIp", "Lao85_np1"}
    assert SUPPORTED_BASES == frozenset({"ConstrainPaxisIp", "Lao85_np1"})


def test_shipped_policy_v120_mentions_lao_and_fairmast_vars() -> None:
    pol = load_profile_trajectory_policy(REPO / "configs" / "profile_trajectory_authority.json")
    assert pol.authority_version == "1.2.0"
    assert pol.basis_type == "Lao85_np1"
    assert "dpressure_dpsi" in pol.pprime_vars
    assert "f_df_dpsi" in pol.ffprime_vars
    assert "psi_norm" in pol.psi_n_vars
    assert "archive_lao_np1" in pol.notes


def test_fit_lao_np1_recovers_exact_coefficients() -> None:
    pn = np.linspace(0.0, 1.0, 41)
    y = _lao_model(pn, 4.0e4, -2.5e4)
    out = _fit_lao_np1(pn, y)
    assert out is not None
    coeffs, rms = out
    assert coeffs[0] == pytest.approx(4.0e4, rel=1e-9)
    assert coeffs[1] == pytest.approx(-2.5e4, rel=1e-9)
    assert rms < 1e-12
    # Degenerate input is an honest None, not a fabricated fit
    assert _fit_lao_np1(pn[:2], y[:2]) is None


def test_archive_lao_np1_fit_recovers_archive(tmp_path: Path) -> None:
    from dataclasses import replace

    inputs, cache = _make_lao_archive(tmp_path)
    pol = load_profile_trajectory_policy(REPO / "configs" / "profile_trajectory_authority.json")
    pol = replace(pol, basis_type="Lao85_np1", fit_mode="auto", n_knots=3, require=True)
    traj = build_profile_trajectory_from_efit(
        inputs_dir=inputs, cache_dir=cache, policy=pol, shot=30201
    )
    assert traj.status == "ok"
    assert traj.basis_type == "Lao85_np1"
    assert traj.fit_mode_used == "archive_lao_np1"
    assert len(traj.knots) == 3
    for k in traj.knots:
        assert k.lao_alpha is not None and len(k.lao_alpha) == 2
        assert k.lao_beta is not None and len(k.lao_beta) == 2
        # Exact recovery of the injected archive coefficients
        assert k.lao_alpha[0] == pytest.approx(4.0e4, rel=1e-6)
        assert k.lao_alpha[1] == pytest.approx(-2.5e4, rel=1e-6)
        assert k.lao_beta[0] == pytest.approx(0.6, rel=1e-6)
        assert k.lao_beta[1] == pytest.approx(-0.4, rel=1e-6)
        # paxis = |(2/3)a0 + (1/6)a1| * dpsi = 22500 * 0.08 = 1800 Pa (exact)
        assert k.paxis_Pa == pytest.approx(1800.0, rel=1e-6)
        # Monotone ConstrainPaxisIp approximation is recorded for consumers
        assert k.alpha_m > 0.0 and k.alpha_n > 0.0
        assert k.residual is not None
        assert k.residual.get("alphas_source") == "efit_lao_np1_fit"
        assert k.residual.get("dpsi_axis_xpoint_Wb2pi") == pytest.approx(0.08, rel=1e-9)
    prov = traj.provenance
    assert prov.get("fit_mode_used") == "archive_lao_np1"
    assert prov.get("lao_np1", {}).get("basis") == "Lao85_np1"

    # Round-trip + interpolation carry the basis tag and coefficients
    import tempfile

    from mast_freegsnke.profile_trajectory import load_profile_trajectory

    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td)
        write_profile_trajectory(out_dir, traj)
        loaded = load_profile_trajectory(
            out_dir / "profile_trajectory_authority" / "profile_trajectory.json"
        )
        assert loaded.content_sha256() == traj.content_sha256()
        mid = interpolate_profile_at(loaded, 0.5)
        assert mid["basis"] == "Lao85_np1"
        assert len(mid["lao_alpha"]) == 2 and len(mid["lao_beta"]) == 2
        assert mid["lao_alpha"][0] == pytest.approx(4.0e4, rel=1e-9)
        assert mid["paxis"] > 0.0 and mid["alpha_m"] > 0.0


def test_archive_lao_np1_reversed_psi_dims(tmp_path: Path) -> None:
    """Real FAIR-MAST archives store psi as (z, major_radius, time) — must still fit."""
    from dataclasses import replace

    inputs, cache = _make_lao_archive(tmp_path, psi_dims_first="z")
    pol = load_profile_trajectory_policy(REPO / "configs" / "profile_trajectory_authority.json")
    pol = replace(pol, basis_type="Lao85_np1", fit_mode="auto", n_knots=3, require=True)
    traj = build_profile_trajectory_from_efit(
        inputs_dir=inputs, cache_dir=cache, policy=pol, shot=30201
    )
    assert traj.status == "ok"
    assert len(traj.knots) == 3
    for k in traj.knots:
        assert k.paxis_Pa == pytest.approx(1800.0, rel=1e-6)
        assert k.residual.get("dpsi_axis_xpoint_Wb2pi") == pytest.approx(0.08, rel=1e-6)


def test_auto_mode_selection_by_basis(tmp_path: Path) -> None:
    from dataclasses import replace

    inputs, cache = _make_lao_archive(tmp_path)
    pol = load_profile_trajectory_policy(REPO / "configs" / "profile_trajectory_authority.json")
    # ConstrainPaxisIp basis + p' present -> archive_profiles (FAIR-MAST names wired)
    pol_c = replace(
        pol, fit_mode="auto", basis_type="ConstrainPaxisIp", n_knots=3, require=True
    )
    traj = build_profile_trajectory_from_efit(
        inputs_dir=inputs, cache_dir=cache, policy=pol_c, shot=1
    )
    assert traj.status == "ok"
    assert traj.fit_mode_used == "archive_profiles"


def test_lao_mode_requires_ffprime_soft_skip(tmp_path: Path) -> None:
    from dataclasses import replace

    inputs, cache = _make_lao_archive(tmp_path, with_ff=False)
    pol = load_profile_trajectory_policy(REPO / "configs" / "profile_trajectory_authority.json")
    pol = replace(pol, basis_type="Lao85_np1", fit_mode="archive_lao_np1", n_knots=3, require=False)
    traj = build_profile_trajectory_from_efit(
        inputs_dir=inputs, cache_dir=cache, policy=pol, shot=1
    )
    assert traj.status == "skipped_insufficient_archive"
    assert traj.provenance.get("reason") == "ffprime_missing"


def test_basis_mode_mismatch_fails_fast(tmp_path: Path) -> None:
    from dataclasses import replace

    inputs, cache = _make_lao_archive(tmp_path)
    pol = load_profile_trajectory_policy(REPO / "configs" / "profile_trajectory_authority.json")
    # archive_lao_np1 declared but basis is ConstrainPaxisIp: blocking error
    pol_a = replace(
        pol, fit_mode="archive_lao_np1", basis_type="ConstrainPaxisIp", n_knots=3, require=True
    )
    with pytest.raises(ProfileFitError, match="Lao85_np1"):
        build_profile_trajectory_from_efit(inputs_dir=inputs, cache_dir=cache, policy=pol_a, shot=1)
    # archive_profiles declared but basis is Lao85_np1: blocking error
    pol_b = replace(pol, basis_type="Lao85_np1", fit_mode="archive_profiles", n_knots=3, require=True)
    with pytest.raises(ProfileFitError, match="ConstrainPaxisIp"):
        build_profile_trajectory_from_efit(inputs_dir=inputs, cache_dir=cache, policy=pol_b, shot=1)


def test_lao_trajectory_requires_knot_coefficients() -> None:
    traj = ProfileTrajectory(
        authority_name="profile_trajectory",
        authority_version="1.2.0",
        basis_type="Lao85_np1",
        fit_mode_used="archive_lao_np1",
        interpolation="linear",
        status="ok",
        knots=[
            ProfileKnot(0.0, 1000.0, 0.5, 1.8, 1.2),
            ProfileKnot(1.0, 2000.0, 0.5, 1.8, 1.2),
        ],
    )
    with pytest.raises(ValueError, match="lao_alpha"):
        traj.validate()


def test_profile_knobs_for_solve_preserves_basis() -> None:
    out = profile_knobs_for_solve(
        {
            "basis": BASIS_LAO_NP1,
            "paxis": 1.0,
            "fvac": 0.5,
            "alpha_m": 1.8,
            "alpha_n": 1.2,
            "lao_alpha": [4.0e4, -2.5e4],
            "lao_beta": [0.6, -0.4],
        }
    )
    assert out["basis"] == BASIS_LAO_NP1
    assert out["lao_alpha"] == [4.0e4, -2.5e4]
    # Default basis stays ConstrainPaxisIp and carries no lao arrays
    out_c = profile_knobs_for_solve(
        {"paxis": 1.0, "fvac": 0.5, "alpha_m": 1.8, "alpha_n": 1.2}
    )
    assert out_c["basis"] == BASIS_CONSTRAIN
    assert "lao_alpha" not in out_c
    with pytest.raises(ValueError, match="unsupported profile basis"):
        profile_knobs_for_solve({"basis": "MysteryBasis", "paxis": 1.0, "fvac": 0.5,
                                 "alpha_m": 1.0, "alpha_n": 1.0})
    with pytest.raises(ValueError, match="2-element"):
        profile_knobs_for_solve(
            {
                "basis": BASIS_LAO_NP1,
                "paxis": 1.0,
                "fvac": 0.5,
                "alpha_m": 1.8,
                "alpha_n": 1.2,
                "lao_alpha": [1.0],
                "lao_beta": [1.0, 2.0],
            }
        )


def test_make_profiles_selects_basis(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list = []

    class _FakeConstrain:
        def __init__(self, **kw):
            self.kw = kw
            calls.append(("ConstrainPaxisIp", kw))

    class _FakeLao:
        def __init__(self, **kw):
            self.kw = kw
            calls.append(("Lao85", kw))

    fake_jtor = types.ModuleType("freegsnke.jtor_update")
    fake_jtor.ConstrainPaxisIp = _FakeConstrain
    fake_jtor.Lao85 = _FakeLao
    fake_pkg = types.ModuleType("freegsnke")
    fake_pkg.jtor_update = fake_jtor
    monkeypatch.setitem(sys.modules, "freegsnke", fake_pkg)
    monkeypatch.setitem(sys.modules, "freegsnke.jtor_update", fake_jtor)

    eq = object()
    p = make_profiles(
        eq=eq,
        Ip=9.0e5,
        knobs={"paxis": 2.0e3, "fvac": 0.5, "alpha_m": 1.8, "alpha_n": 1.2},
    )
    assert isinstance(p, _FakeConstrain)
    assert calls[-1][1]["Ip"] == 9.0e5

    p2 = make_profiles(
        eq=eq,
        Ip=9.0e5,
        knobs={
            "basis": BASIS_LAO_NP1,
            "paxis": 1800.0,
            "fvac": 0.5,
            "alpha_m": 1.5,
            "alpha_n": 1.1,
            "lao_alpha": [4.0e4, -2.5e4],
            "lao_beta": [0.6, -0.4],
        },
    )
    assert isinstance(p2, _FakeLao)
    assert calls[-1][0] == "Lao85"
    assert calls[-1][1]["alpha"] == [4.0e4, -2.5e4]
    assert calls[-1][1]["beta"] == [0.6, -0.4]
    # paxis/alpha_m knobs are NOT silently passed to the Lao basis
    assert "paxis" not in calls[-1][1]

    with pytest.raises(ValueError, match="unsupported profile basis"):
        make_profiles(eq=eq, Ip=1.0, knobs={"basis": "Nope", "paxis": 1.0,
                                            "fvac": 0.5, "alpha_m": 1.0, "alpha_n": 1.0})
    with pytest.raises(ValueError, match="2-element"):
        make_profiles(
            eq=eq,
            Ip=1.0,
            knobs={"basis": BASIS_LAO_NP1, "paxis": 1.0, "fvac": 0.5,
                   "alpha_m": 1.0, "alpha_n": 1.0, "lao_alpha": [1.0], "lao_beta": [2.0]},
        )


def test_pentland_zeta_eta_concentric_circles() -> None:
    from mast_freegsnke.shape_scorecard import pentland_zeta_eta

    th = np.linspace(0.0, 2.0 * np.pi, 181)
    r_ref = 1.0 * np.cos(th)
    z_ref = 1.0 * np.sin(th)
    r_cmp = 1.05 * np.cos(th)
    z_cmp = 1.05 * np.sin(th)
    out = pentland_zeta_eta(
        r_ref, z_ref, r_cmp, z_cmp, axis_r=0.0, axis_z=0.0, n_angles=360, grid_n=512
    )
    # Equal-angle radius difference is 0.05 m (chord-vs-arc bias ~ 0.05*(1-cos1°))
    assert out["zeta_max_m"] == pytest.approx(0.05, abs=2e-4)
    assert out["zeta_median_m"] == pytest.approx(0.05, abs=2e-4)
    assert out["n_angles"] == 360
    # Eta (paper eq. 5.2): (A2 - A1)/(A1 + A2) = (1.05^2-1)/(1.05^2+1) = 0.0488
    assert out["eta_domain_mismatch"] == pytest.approx(0.0488, abs=0.015)


def test_zeta_clockwise_reference_starting_below_minus_pi() -> None:
    """Shot-30204 regression: atan2 branch of the start point flips the window.

    The archived reference polyline for shot 30204 starts at atan2 ≈ -179.76°
    and runs clockwise, so its unwrapped window lands at [-540°, -180°]; a naive
    one-turn extension only reached +180° and every theta in (180°, 360°) clamped
    to the inboard point (zeta_max = 1.22 m against a 3 cm boundary). Labels must
    be rotated by whole turns (same geometric ray) so the pairing covers the full
    circle.
    """
    from mast_freegsnke.shape_scorecard import pentland_zeta_eta

    n = 180
    # reference: clockwise from geometric 180.24° (atan2 -> -179.76°), r = 1
    phi_e = np.radians(180.24) - np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    r_e, z_e = np.cos(phi_e), np.sin(phi_e)
    # comparison: clockwise from geometric 89.73° (atan2 -> +89.73°), r = 1.05
    phi_f = np.radians(89.73) - np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    r_f, z_f = 1.05 * np.cos(phi_f), 1.05 * np.sin(phi_f)

    out = pentland_zeta_eta(r_e, z_e, r_f, z_f, axis_r=0.0, axis_z=0.0, n_angles=360)
    assert out["zeta_max_m"] == pytest.approx(0.05, abs=2e-4)
    assert out["zeta_median_m"] == pytest.approx(0.05, abs=2e-4)


def test_pentland_zeta_eta_identical_zero_and_axis_missing() -> None:
    from mast_freegsnke.shape_scorecard import pentland_zeta_eta

    th = np.linspace(0.0, 2.0 * np.pi, 181)
    r = 1.2 * np.cos(th) + 0.6
    z = 0.9 * np.sin(th)
    out = pentland_zeta_eta(r, z, r, z, axis_r=0.6, axis_z=0.0)
    assert out["zeta_max_m"] == pytest.approx(0.0, abs=1e-9)
    assert out["eta_domain_mismatch"] == 0.0
    # No axis -> zeta null with reason, never an invented reference
    out2 = pentland_zeta_eta(r, z, r, z, axis_r=float("nan"), axis_z=float("nan"))
    assert out2["zeta_max_m"] is None
    assert out2["eta_domain_mismatch"] is None
    assert out2["note"] == "magnetic_axis_unavailable_for_zeta"


def test_build_shape_scorecard_includes_zeta_eta() -> None:
    from mast_freegsnke.shape_scorecard import build_shape_scorecard

    th = np.linspace(0.0, 2.0 * np.pi, 181)
    r1, z1 = 0.6 + 0.4 * np.cos(th), 0.9 * np.sin(th)
    r2, z2 = 0.6 + 0.43 * np.cos(th), 0.93 * np.sin(th)
    sc = build_shape_scorecard(
        efit_scalars={"magnetic_axis_r": 0.6, "magnetic_axis_z": 0.0},
        efit_lcfs=(r1, z1),
        freegsnke_lcfs=(r2, z2),
        freegsnke_shape={"magnetic_axis_r": 0.6, "magnetic_axis_z": 0.0},
        psi_convention="Wb/2pi",
        compare_mode="forward_replay",
        validation_reference="arXiv:2407.12432",
    )
    ze = sc["pentland_zeta_eta"]
    assert ze["zeta_max_m"] is not None and ze["zeta_max_m"] > 0.0
    assert ze["eta_domain_mismatch"] is not None
    names = [r["quantity"] for r in sc["rows"]]
    assert "lcfs_zeta_max" in names
    assert "lcfs_eta_domain_mismatch" in names
    # lcfs_distance keys consumed by presentation_advisories stay present
    assert "mean_nn_symmetric_m" in sc["lcfs_distance"]


def test_summary_mode_label_follows_scorecard(tmp_path: Path) -> None:
    from mast_freegsnke.shot_summary import write_shot_expert_overlay

    run = tmp_path / "SHOT"
    (run / "04_efit_compare").mkdir(parents=True)
    (run / "04_efit_compare" / "shape_scorecard.json").write_text(
        json.dumps({"compare_mode": "forward_replay"}), encoding="utf-8"
    )
    write_shot_expert_overlay(run, shot=30201)
    md = (run / "01_summary" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "Mode: **forward_replay**" in md
    assert "not Pentland forward-replay" not in md

    (run / "04_efit_compare" / "shape_scorecard.json").write_text(
        json.dumps({"compare_mode": "reconstruction_vs_archive"}), encoding="utf-8"
    )
    write_shot_expert_overlay(run, shot=30201)
    md = (run / "01_summary" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "Mode: **reconstruction_vs_archive** (not Pentland forward-replay)" in md

    (run / "04_efit_compare" / "shape_scorecard.json").unlink()
    write_shot_expert_overlay(run, shot=30201)
    md = (run / "01_summary" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "Mode: not determined" in md


def test_templates_route_profiles_through_make_profiles() -> None:
    fwd = (REPO / "templates" / "forward_run.py.tpl").read_text(encoding="utf-8")
    assert "make_profiles" in fwd
    assert "profile_knobs_for_solve" in fwd
    assert "ConstrainPaxisIp(" not in fwd
    assert "from freegsnke.jtor_update import ConstrainPaxisIp" not in fwd
    assert '"basis": "ConstrainPaxisIp"' in fwd

    evo = (REPO / "templates" / "evolutive_run.py.tpl").read_text(encoding="utf-8")
    assert "Lao85_np1" in evo
    assert "monotone" in evo
    assert "profile_trajectory_basis_used_by_nlsteepper" in evo
    assert "disclosed approximation" in evo

    replay = (REPO / "src" / "mast_freegsnke" / "efit_forward_replay.py").read_text(
        encoding="utf-8"
    )
    assert "profile_knobs_for_solve" in replay
    assert "make_profiles" in replay
    assert "uncertainty_budget_skipped:basis_not_ConstrainPaxisIp" in replay


def test_science_audit_surfaces_lao_basis(tmp_path: Path) -> None:
    from mast_freegsnke.science_audit import profile_trajectory_audit

    run = tmp_path / "SHOT"
    d = run / "inputs" / "profile_trajectory_authority"
    d.mkdir(parents=True)
    (d / "profile_trajectory.json").write_text(
        json.dumps(
            {
                "authority_name": "profile_trajectory",
                "authority_version": "1.2.0",
                "basis_type": "Lao85_np1",
                "fit_mode_used": "archive_lao_np1",
                "interpolation": "linear",
                "status": "ok",
                "knots": [
                    {
                        "t_s": 0.1,
                        "paxis_Pa": 1800.0,
                        "fvac": 0.5,
                        "alpha_m": 1.5,
                        "alpha_n": 1.1,
                        "residual": {"alphas_source": "efit_lao_np1_fit"},
                        "lao_alpha": [4.0e4, -2.5e4],
                        "lao_beta": [0.6, -0.4],
                    }
                ],
                "provenance": {"pprime_var": "dpressure_dpsi", "ffprime_var": "f_df_dpsi"},
            }
        ),
        encoding="utf-8",
    )
    out = profile_trajectory_audit(run)
    assert out["available"] is True
    assert out["basis_type"] == "Lao85_np1"
    assert out["alphas_from_pprime"] is True
    assert "archive_lao_np1" in out["note"]