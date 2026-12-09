"""Forward-solve uniqueness basin sweep (Tier-2 #5).

Unit tests for the declared authority, the deterministic perturbation math,
the root comparison/verdict, plus integration through the forward replay,
certify warnings, and the offline preview stage.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pytest

from mast_freegsnke.uniqueness_sweep import (
    UniquenessAuthority,
    UniquenessAuthorityError,
    apply_psi_perturbation,
    load_uniqueness_authority,
    normalize_root,
    perturbation_amplitude_wb_per_rad,
    perturbation_pattern,
    resolve_uniqueness_authority_path,
    run_uniqueness_sweep,
    snapshot_uniqueness_authority,
)

REPO = Path(__file__).resolve().parents[1]
SHIPPED = REPO / "configs" / "uniqueness_authority.json"


def _payload(**over: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "authority_name": "forward_solution_uniqueness",
        "authority_version": "1.0.0",
        "status": "ready",
        "enabled": True,
        "rel_amplitude": 0.02,
        "perturbations": [
            {"mode_m": 1, "mode_n": 1, "sign": 1},
            {"mode_m": 2, "mode_n": 1, "sign": -1},
        ],
        "tolerances": {
            "lcfs_mean_nn_m": 0.01,
            "q95": 0.05,
            "ip_A": 5000.0,
        },
    }
    payload.update(over)
    return payload


def _authority_file(tmp_path: Path, **over: Any) -> Path:
    p = tmp_path / "uniqueness_authority.json"
    p.write_text(json.dumps(_payload(**over)), encoding="utf-8")
    return p


def _auth(**over: Any) -> UniquenessAuthority:
    perts = over.pop(
        "perturbations",
        [{"mode_m": 1, "mode_n": 1, "sign": 1}],
    )
    tols = over.pop("tolerances", {"lcfs_mean_nn_m": 0.01, "q95": 0.05, "ip_A": 5000.0})
    return UniquenessAuthority(
        authority_name="forward_solution_uniqueness",
        authority_version="1.0.0",
        status=over.pop("status", "ready"),
        enabled=over.pop("enabled", True),
        rel_amplitude=over.pop("rel_amplitude", 0.02),
        perturbations=tuple(perts),
        tolerances=tols,
    )


def _root(
    *,
    q95: float = 5.0,
    ip_A: float = 3.0e5,
    lcfs_R: Optional[np.ndarray] = None,
    lcfs_Z: Optional[np.ndarray] = None,
    converged: bool = True,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "converged": converged,
        "rel_change": 1e-9 if converged else 0.5,
        "kpis": {"q95": q95, "ip_A": ip_A},
        "lcfs_R": lcfs_R,
        "lcfs_Z": lcfs_Z,
        "error": error,
    }


def _circle(n: int = 64, dR: float = 0.0) -> Any:
    th = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    return (0.9 + dR + 0.5 * np.cos(th), 0.4 * np.sin(th))


# --------------------------------------------------------------------------
# Authority: shipped config + fail-fast validation
# --------------------------------------------------------------------------


def test_shipped_authority_is_active_declared_method_parameters() -> None:
    auth = load_uniqueness_authority(SHIPPED)
    assert auth.status == "ready"
    assert auth.enabled is True
    assert auth.active is True
    assert len(auth.perturbations) == 2
    assert auth.rel_amplitude > 0.0
    assert "root-discrimination" in auth.basis
    for tol in auth.tolerances.values():
        assert tol > 0.0
    # tolerances cover the declared KPI set (lcfs + physics scalars)
    assert "lcfs_mean_nn_m" in auth.tolerances
    assert "q95" in auth.tolerances


@pytest.mark.parametrize(
    ("payload_over", "match"),
    [
        ({"status": None}, "status must be"),
        ({"status": ""}, "status must be"),
        ({"enabled": "yes"}, "enabled must be a boolean"),
        ({"rel_amplitude": 0.0}, "rel_amplitude"),
        ({"rel_amplitude": "big"}, "rel_amplitude"),
        ({"perturbations": {}}, "perturbations must be a list"),
        ({"perturbations": [{"mode_m": 1, "bogus": 1}]}, "allows only keys"),
        ({"perturbations": [{"mode_m": 0, "mode_n": 1}]}, "mode_m"),
        ({"perturbations": [{"mode_m": 1, "mode_n": 1, "sign": 2}]}, "sign"),
        ({"perturbations": []}, "empty"),
        ({"tolerances": {}}, "tolerances must be"),
        ({"tolerances": {"q95": -0.1}}, "tolerances.q95"),
        ({"tolerances": {"q95": "small"}}, "tolerances.q95"),
    ],
)
def test_malformed_authority_fails_fast(tmp_path: Path, payload_over: Dict[str, Any], match: str) -> None:
    p = tmp_path / "a.json"
    p.write_text(json.dumps(_payload(**payload_over)), encoding="utf-8")
    with pytest.raises(UniquenessAuthorityError, match=match):
        load_uniqueness_authority(p)


def test_not_json_and_missing_file_fail_fast(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(UniquenessAuthorityError, match="invalid JSON"):
        load_uniqueness_authority(bad)
    with pytest.raises(UniquenessAuthorityError, match="not found"):
        load_uniqueness_authority(tmp_path / "missing.json")
    lst = tmp_path / "list.json"
    lst.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(UniquenessAuthorityError, match="root must be an object"):
        load_uniqueness_authority(lst)


def test_resolve_path_prefers_run_snapshot_then_repo_then_package(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    local = inputs / "uniqueness_authority.json"
    local.write_text("{}", encoding="utf-8")
    assert resolve_uniqueness_authority_path(inputs, REPO) == local

    empty = tmp_path / "empty"
    empty.mkdir()
    assert resolve_uniqueness_authority_path(empty, REPO) == (
        REPO / "configs" / "uniqueness_authority.json"
    )
    # package fallback (repo_root=None) still finds the shipped copy
    assert resolve_uniqueness_authority_path(empty, None) == SHIPPED


def test_snapshot_records_source_sha256(tmp_path: Path) -> None:
    src = _authority_file(tmp_path)
    auth = load_uniqueness_authority(src)
    snap = snapshot_uniqueness_authority(auth, tmp_path / "snap.json", src)
    obj = json.loads(snap.read_text(encoding="utf-8"))
    assert obj["source_sha256"] == hashlib.sha256(src.read_bytes()).hexdigest()
    assert obj["authority"]["status"] == "ready"
    assert obj["authority"]["perturbations"][0]["mode_m"] == 1


# --------------------------------------------------------------------------
# Perturbation math (pure, deterministic)
# --------------------------------------------------------------------------


def test_amplitude_is_fraction_of_mu0_ip_scale() -> None:
    # 0.02 * (2e-7 H/m) * 3e5 A = 1.2e-3 Wb/rad
    assert perturbation_amplitude_wb_per_rad(0.02, 3.0e5) == pytest.approx(1.2e-3)
    # sign of Ip never matters (absolute value)
    assert perturbation_amplitude_wb_per_rad(0.02, -3.0e5) == pytest.approx(1.2e-3)


def test_pattern_is_bounded_and_hits_unit_amplitude() -> None:
    R = np.linspace(0.2, 1.6, 15)
    Z = np.linspace(-1.0, 1.0, 15)
    Rg, Zg = np.meshgrid(R, Z, indexing="ij")
    pat = perturbation_pattern(
        Rg, Zg, Rmin=0.2, Rmax=1.6, Zmin=-1.0, Zmax=1.0, mode_m=1, mode_n=1
    )
    assert pat.shape == Rg.shape
    assert np.max(np.abs(pat)) <= 1.0 + 1e-12
    # rbar=0.5, zbar=0.5 (mid-box): sin(pi/2)*cos(pi/2)=0 -> node line
    i = len(R) // 2
    j = len(Z) // 2
    assert pat[i, j] == pytest.approx(0.0, abs=1e-12)
    # rbar=0.5, zbar=0.0 (Z=Zmin edge): sin(pi/2)*cos(0)=1 -> unit amplitude
    assert pat[i, 0] == pytest.approx(1.0, abs=1e-12)
    # rbar=0.5, zbar=0.0: sin(pi/2)*cos(0)=1 -> unit amplitude point
    pat2 = perturbation_pattern(
        Rg, Zg, Rmin=0.2, Rmax=1.6, Zmin=-1.0, Zmax=1.0, mode_m=1, mode_n=2
    )
    assert np.max(pat2) <= 1.0 + 1e-12


def test_apply_psi_perturbation_mutates_guess_and_rebuilds_spline() -> None:
    class _Eq:
        pass

    eq = _Eq()
    Rg, Zg = np.meshgrid(np.linspace(0.2, 1.6, 9), np.linspace(-1.0, 1.0, 9), indexing="ij")
    eq.R = Rg
    eq.Z = Zg
    eq.Rmin, eq.Rmax, eq.Zmin, eq.Zmax = 0.2, 1.6, -1.0, 1.0
    eq.plasma_psi = np.zeros((9, 9))
    eq.psi_func_interp = "stale-spline"
    eq.solved = True

    spec = {"rel_amplitude": 0.02, "mode_m": 1, "mode_n": 1, "sign": 1}
    applied = apply_psi_perturbation(eq, spec, ip_A=3.0e5)

    amp = 0.02 * 2.0e-7 * 3.0e5
    expected = amp * perturbation_pattern(
        Rg, Zg, Rmin=0.2, Rmax=1.6, Zmin=-1.0, Zmax=1.0, mode_m=1, mode_n=1
    )
    np.testing.assert_allclose(eq.plasma_psi, expected, rtol=0, atol=1e-15)
    assert applied["amplitude_wb_per_rad"] == pytest.approx(amp)
    assert eq.solved is False
    # constructor-time spline cache was rebuilt from the perturbed array
    assert eq.psi_func_interp is not None and eq.psi_func_interp != "stale-spline"
    np.testing.assert_allclose(
        eq.psi_func_interp(Rg[:, 0], Zg[0, :]), eq.plasma_psi, rtol=0, atol=1e-9
    )


# --------------------------------------------------------------------------
# normalize_root
# --------------------------------------------------------------------------


def test_normalize_root_from_venv_style_payload() -> None:
    gs = {
        "converged": True,
        "rel_change": 2e-7,
        "physics_scalars": {
            "scalars": {"q95": 4.2, "ip_A": 3.1e5, "beta_n": 1.4, "junk": "x"}
        },
        "lcfs_R": np.array([1.0, 1.1]),
        "lcfs_Z": np.array([0.0, 0.1]),
    }
    rec = normalize_root(gs, extract_scalars=lambda e: {}, extract_lcfs=lambda e: None)
    assert rec["converged"] is True
    assert rec["rel_change"] == pytest.approx(2e-7)
    assert rec["kpis"]["q95"] == pytest.approx(4.2)
    assert rec["kpis"]["ip_A"] == pytest.approx(3.1e5)
    assert "junk" not in rec["kpis"]
    np.testing.assert_array_equal(rec["lcfs_R"], np.array([1.0, 1.1]))


def test_normalize_root_from_in_process_eq() -> None:
    gs = {
        "converged": True,
        "eq": object(),
        "physics_scalars": {"scalars": {"q95": 5.0}},
    }
    rec = normalize_root(
        gs,
        extract_scalars=lambda e: {"scalars": {"q95": 5.5, "li": 0.9}},
        extract_lcfs=lambda e: (np.array([0.5, 0.6]), np.array([0.0, 0.1])),
    )
    # in-process extraction wins over the stale payload copy
    assert rec["kpis"]["q95"] == pytest.approx(5.5)
    assert rec["kpis"]["li"] == pytest.approx(0.9)
    assert rec["lcfs_R"] is not None


def test_normalize_root_rejects_non_dict() -> None:
    rec = normalize_root(None, extract_scalars=lambda e: {}, extract_lcfs=lambda e: None)
    assert rec["converged"] is False
    assert "unexpected_root_result" in rec["error"]


# --------------------------------------------------------------------------
# Sweep verdicts
# --------------------------------------------------------------------------


def test_inactive_authority_runs_zero_solves() -> None:
    calls = {"n": 0}

    def solve_root(spec):
        calls["n"] += 1
        return _root()

    out = run_uniqueness_sweep(
        authority=_auth(enabled=False), baseline=_root(), solve_root=solve_root, ip_A=3e5
    )
    assert calls["n"] == 0
    assert out["status"] == "not_run"
    assert out["unique"] is None
    assert out["reason"] == "enabled=false"


def test_identical_roots_are_unique_and_deterministic() -> None:
    def solve_root(spec):
        # a well-behaved solver returns to the same root from a perturbed start
        assert spec["rel_amplitude"] == 0.02
        assert spec["sign"] in (1, -1)
        assert spec["amplitude_wb_per_rad"] > 0.0
        return _root()

    r1 = run_uniqueness_sweep(
        authority=_auth(), baseline=_root(), solve_root=solve_root, ip_A=3e5
    )
    r2 = run_uniqueness_sweep(
        authority=_auth(), baseline=_root(), solve_root=solve_root, ip_A=3e5
    )
    assert r1 == r2  # design law 1: identical report, no RNG
    assert r1["status"] == "ok"
    assert r1["unique"] is True
    assert len(r1["roots"]) == 1
    assert r1["assessed"]["q95"]["within"] is True
    assert r1["assessed"]["q95"]["max_abs_dev"] == pytest.approx(0.0)
    assert r1["assessed"]["ip_A"]["within"] is True
    # lcfs missing everywhere -> honestly unmeasured, not silently passing
    assert "lcfs_mean_nn_m" in r1["unmeasured"]


def test_diverged_root_triggers_nonunique_verdict() -> None:
    def solve_root(spec):
        return _root(q95=5.5)  # 0.5 off vs baseline 5.0, tolerance 0.05

    out = run_uniqueness_sweep(
        authority=_auth(), baseline=_root(q95=5.0), solve_root=solve_root, ip_A=3e5
    )
    assert out["status"] == "ok"
    assert out["unique"] is False
    assert out["reason"] == "roots_diverged"
    assert out["diverged_kpis"] == ["q95"]
    assert out["assessed"]["q95"]["within"] is False
    assert out["assessed"]["q95"]["max_abs_dev"] == pytest.approx(0.5)
    assert out["assessed"]["ip_A"]["within"] is True


def test_lcfs_divergence_beyond_tolerance_is_nonunique() -> None:
    b_R, b_Z = _circle()
    r_R, r_Z = _circle(dR=0.05)  # 5 cm shift vs 1 cm tolerance

    def solve_root(spec):
        return _root(lcfs_R=r_R, lcfs_Z=r_Z)

    out = run_uniqueness_sweep(
        authority=_auth(),
        baseline=_root(lcfs_R=b_R, lcfs_Z=b_Z),
        solve_root=solve_root,
        ip_A=3e5,
    )
    assert out["status"] == "ok"
    assert out["unique"] is False
    assert out["assessed"]["lcfs_mean_nn_m"]["within"] is False
    dev = out["assessed"]["lcfs_mean_nn_m"]["max_abs_dev"]
    assert dev > 0.01  # beyond the declared tolerance
    assert dev <= 0.05 + 1e-9  # bounded by the imposed 5 cm shift


def test_failed_perturbed_root_is_inconclusive_not_unique() -> None:
    def solve_root(spec):
        raise RuntimeError("solver stalled")

    out = run_uniqueness_sweep(
        authority=_auth(), baseline=_root(), solve_root=solve_root, ip_A=3e5
    )
    assert out["status"] == "inconclusive"
    assert out["unique"] is None
    assert out["reason"] == "root_not_converged"
    assert "RuntimeError" in out["roots"][0]["error"]
    assert any("not converge" in n for n in out["notes"])

    # non-converged record (no exception) is equally inconclusive
    out2 = run_uniqueness_sweep(
        authority=_auth(),
        baseline=_root(),
        solve_root=lambda spec: _root(converged=False),
        ip_A=3e5,
    )
    assert out2["status"] == "inconclusive"
    assert out2["unique"] is None


def test_no_assessable_kpi_is_inconclusive() -> None:
    empty_root = {"converged": True, "kpis": {}, "lcfs_R": None, "lcfs_Z": None, "error": None}
    out = run_uniqueness_sweep(
        authority=_auth(),
        baseline=_root(),  # usable baseline (q95/ip_A present)
        solve_root=lambda spec: dict(empty_root),
        ip_A=3e5,
    )
    assert out["status"] == "inconclusive"
    assert out["reason"] == "no_assessable_kpi"
    assert out["unique"] is None
    assert "q95" in out["unmeasured"]


def test_unusable_baseline_never_calls_solver() -> None:
    calls = {"n": 0}

    def solve_root(spec):
        calls["n"] += 1
        return _root()

    out = run_uniqueness_sweep(
        authority=_auth(),
        baseline={"converged": True, "kpis": {}, "lcfs_R": None, "lcfs_Z": None},
        solve_root=solve_root,
        ip_A=3e5,
    )
    assert calls["n"] == 0
    assert out["status"] == "inconclusive"
    assert out["reason"] == "baseline_root_unavailable"


# --------------------------------------------------------------------------
# Integration: forward replay, certify, preview
# --------------------------------------------------------------------------


def _write_replay_fixture(run: Path) -> None:
    """Minimal inputs for run_efit_forward_replay (mirrors A5 fixture)."""
    from mast_freegsnke.execution_authority import write_execution_authority
    from mast_freegsnke.profile_trajectory import (
        ProfileKnot,
        ProfileTrajectory,
        write_profile_trajectory,
    )

    inputs = run / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    write_execution_authority(inputs, metrics_n_times=5)
    traj = ProfileTrajectory(
        authority_name="profile_trajectory",
        authority_version="1.0.0",
        status="ok",
        fit_mode_used="scalar_bridge",
        basis_type="ConstrainPaxisIp",
        interpolation="linear",
        knots=[
            ProfileKnot(t_s=0.2, paxis_Pa=8e3, fvac=0.5, alpha_m=1.8, alpha_n=1.2),
            ProfileKnot(t_s=0.4, paxis_Pa=9e3, fvac=0.5, alpha_m=1.8, alpha_n=1.2),
        ],
    )
    write_profile_trajectory(inputs, traj)
    pd = pytest.importorskip("pandas")
    circuits = ["P2_inner", "P2_outer", "P3", "P4", "P5", "P6", "Solenoid"]
    rows: Dict[str, Any] = {"time": [0.2, 0.3, 0.4]}
    for c in circuits:
        rows[c] = [1e3, 1.1e3, 1.2e3]
    pd.DataFrame(rows).to_csv(inputs / "pf_currents.csv", index=False)
    pd.DataFrame({"time": [0.2, 0.3, 0.4], "Ip": [6e5, 6.1e5, 6.2e5]}).to_csv(
        inputs / "ip.csv", index=False
    )
    machine = run / "machine"
    machine.mkdir(exist_ok=True)
    (machine / "active_coils.pickle").write_bytes(b"x")


def _fake_solver(counter: list):
    th = np.linspace(0, 2 * np.pi, 40)
    rr = 0.9 + 0.3 * np.cos(th)
    zz = 0.35 * np.sin(th)

    class _Eq:
        plasma_psi = np.ones((8, 8))
        R = np.linspace(0.2, 1.5, 8)
        Z = np.linspace(-1, 1, 8)
        nx = ny = 8
        rboundary = rr
        zboundary = zz
        Raxis = 0.95
        Zaxis = 0.0

        def psi(self):
            return self.plasma_psi * 2.0

        def q(self, psinorm):
            return np.linspace(1.0, 2.5, len(psinorm))

        def aspectRatio(self):
            return 3.0

        def plasmaVolume(self):
            return 18.0

        def Rmagnetic(self):
            return 0.95

        def Zmagnetic(self):
            return 0.0

    def fake_gs(**kwargs):
        counter.append(kwargs.get("psi_perturbation"))
        return {"ok": True, "converged": True, "eq": _Eq()}

    return fake_gs


def test_forward_replay_active_sweep_runs_perturbed_restarts(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    # declare an ACTIVE sweep for this run (shipped default is active too)
    (run / "inputs" / "uniqueness_authority.json").write_text(
        json.dumps(_payload()), encoding="utf-8"
    )
    counter: list = []
    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=_fake_solver(counter),
    )
    assert fwd["ok"] is True
    # baseline + 2 perturbed restarts
    assert len(counter) == 3
    assert counter[0] is None  # baseline keeps the default initial guess
    assert counter[1]["mode_m"] == 1
    assert counter[2]["sign"] == -1

    sw = fwd["uniqueness_sweep"]
    assert sw["status"] == "ok"
    assert sw["unique"] is True  # fake solver returns to the same root
    assert sw["n_perturbations"] == 2
    out = run / "04_efit_compare" / "forward_replay"
    assert (out / "uniqueness_sweep.json").is_file()
    snap = json.loads((out / "uniqueness_authority_snapshot.json").read_text(encoding="utf-8"))
    assert snap["source_sha256"] == hashlib.sha256(
        (run / "inputs" / "uniqueness_authority.json").read_bytes()
    ).hexdigest()


def test_forward_replay_inactive_sweep_is_zero_extra_solves(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    (run / "inputs" / "uniqueness_authority.json").write_text(
        json.dumps(_payload(enabled=False)), encoding="utf-8"
    )
    counter: list = []
    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=_fake_solver(counter),
    )
    assert fwd["ok"] is True
    assert len(counter) == 1  # base solve only
    sw = fwd["uniqueness_sweep"]
    assert sw["status"] == "not_run"
    assert sw["unique"] is None
    assert sw["reason"] == "enabled=false"
    out = run / "04_efit_compare" / "forward_replay"
    assert not (out / "uniqueness_sweep.json").exists()
    # snapshot provenance still recorded
    assert (out / "uniqueness_authority_snapshot.json").is_file()


def test_forward_replay_malformed_uniqueness_authority_blocks(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    (run / "inputs" / "uniqueness_authority.json").write_text(
        json.dumps(_payload(tolerances={})), encoding="utf-8"
    )
    counter: list = []
    with pytest.raises(UniquenessAuthorityError, match="tolerances"):
        run_efit_forward_replay(
            run_dir=run,
            t_s=0.3,
            machine_dir=run / "machine",
            solve_gs_fn=_fake_solver(counter),
        )


def test_certify_warns_on_nonunique_roots(tmp_path: Path) -> None:
    from mast_freegsnke.certify import certify_run_dir

    out = tmp_path / "04_efit_compare" / "forward_replay"
    out.mkdir(parents=True)
    (out / "uniqueness_sweep.json").write_text(
        json.dumps(
            {
                "status": "ok",
                "unique": False,
                "n_perturbations": 2,
                "diverged_kpis": ["q95"],
            }
        ),
        encoding="utf-8",
    )
    rep = certify_run_dir(tmp_path, skip_replay=True, skip_reviewer_pack=True)
    assert "forward_solution_nonunique" in rep["warnings"]
    chk = rep["checks"]["forward_solution_uniqueness"]
    assert chk["unique"] is False
    assert chk["diverged_kpis"] == ["q95"]


def test_certify_warns_when_sweep_inconclusive(tmp_path: Path) -> None:
    from mast_freegsnke.certify import certify_run_dir

    out = tmp_path / "04_efit_compare" / "forward_replay"
    out.mkdir(parents=True)
    (out / "uniqueness_sweep.json").write_text(
        json.dumps({"status": "inconclusive", "unique": None, "reason": "root_not_converged"}),
        encoding="utf-8",
    )
    rep = certify_run_dir(tmp_path, skip_replay=True, skip_reviewer_pack=True)
    assert "forward_solution_uniqueness_inconclusive" in rep["warnings"]
    assert "forward_solution_nonunique" not in rep["warnings"]


def test_certify_silent_when_roots_agree(tmp_path: Path) -> None:
    from mast_freegsnke.certify import certify_run_dir

    out = tmp_path / "04_efit_compare" / "forward_replay"
    out.mkdir(parents=True)
    (out / "uniqueness_sweep.json").write_text(
        json.dumps({"status": "ok", "unique": True, "n_perturbations": 2}),
        encoding="utf-8",
    )
    rep = certify_run_dir(tmp_path, skip_replay=True, skip_reviewer_pack=True)
    assert "forward_solution_nonunique" not in rep["warnings"]
    assert "forward_solution_uniqueness_inconclusive" not in rep["warnings"]
    assert rep["checks"]["forward_solution_uniqueness"]["unique"] is True
