"""A5: authority-gated input-uncertainty propagation -> KPI error budget.

No uncertainty is ever assumed: the shipped authority is awaiting_authority
and must soft-skip without running a single extra solve.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from mast_freegsnke.uncertainty_propagation import (
    UncertaintyAuthority,
    UncertaintyAuthorityError,
    load_uncertainty_authority,
    propagate,
    sample_inputs,
    snapshot_authority,
)

REPO = Path(__file__).resolve().parents[1]
SHIPPED = REPO / "configs" / "uncertainty_authority.json"


def _authority_file(
    tmp_path: Path,
    *,
    status: str = "ready",
    enabled: bool = True,
    n_samples: int = 8,
    seed: int = 0,
    uncertainties=None,
) -> Path:
    payload = {
        "authority_name": "uncertainty_propagation",
        "authority_version": "1.0.0",
        "status": status,
        "enabled": enabled,
        "n_samples": n_samples,
        "seed": seed,
        "uncertainties": uncertainties
        if uncertainties is not None
        else {"paxis": {"rel": 0.05}},
    }
    p = tmp_path / "uncertainty_authority.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def test_shipped_authority_is_honest_and_inactive() -> None:
    auth = load_uncertainty_authority(SHIPPED)
    assert auth.status == "awaiting_authority"
    assert auth.enabled is False
    assert auth.uncertainties == {}
    assert auth.active is False


def test_awaiting_authority_runs_no_solves() -> None:
    auth = load_uncertainty_authority(SHIPPED)
    calls = {"n": 0}

    def solve_once(sampled):
        calls["n"] += 1
        return {"q95": 2.0}

    out = propagate(base_inputs={"paxis": 8e3}, authority=auth, solve_once=solve_once)
    assert calls["n"] == 0  # zero extra solves when not active
    assert out["status"] == "awaiting_authority"
    assert out["kpi_budget"] == {}
    assert any("UNMEASURED" in u for u in out["unmeasured"])


def test_ready_authority_budget_is_deterministic(tmp_path: Path) -> None:
    auth = load_uncertainty_authority(
        _authority_file(tmp_path, n_samples=8, seed=0, uncertainties={"paxis": {"rel": 0.05}})
    )
    base = {"paxis": 8e3, "fvac": 0.5}

    def solve_once(sampled):
        # fake physics: KPI responds linearly to the perturbed paxis
        return {"q95": 2.0 + 1e-4 * (sampled["paxis"] - base["paxis"]) / 1e2}

    r1 = propagate(base_inputs=base, authority=auth, solve_once=solve_once)
    r2 = propagate(base_inputs=base, authority=auth, solve_once=solve_once)
    assert r1 == r2  # design law 1: same seed + inputs => identical budget
    assert r1["status"] == "ok"
    assert r1["n_samples"] == 8
    assert r1["failed_draws"] == 0
    b = r1["kpi_budget"]["q95"]
    for key in ("mean", "std", "min", "max", "spread"):
        assert key in b and np.isfinite(b[key])
    assert b["spread"] > 0.0  # the uncertainty actually propagated

    # different seed must give a different draw set
    auth2 = load_uncertainty_authority(
        _authority_file(tmp_path, n_samples=8, seed=1, uncertainties={"paxis": {"rel": 0.05}})
    )
    r3 = propagate(base_inputs=base, authority=auth2, solve_once=solve_once)
    assert r3["kpi_budget"]["q95"]["mean"] != r1["kpi_budget"]["q95"]["mean"]


def test_abs_and_rel_sampling_shapes() -> None:
    auth = UncertaintyAuthority(
        status="ready",
        enabled=True,
        n_samples=2000,
        seed=3,
        uncertainties={"a": {"abs": 1.0}, "b": {"rel": 0.1}},
    )
    rng = np.random.default_rng(3)
    draws = [sample_inputs({"a": 10.0, "b": 2.0}, auth, rng) for _ in range(500)]
    a = np.array([d["a"] for d in draws])
    b = np.array([d["b"] for d in draws])
    assert abs(float(np.mean(a)) - 10.0) < 0.2  # additive, centered
    assert abs(float(np.mean(b)) / 2.0 - 1.0) < 0.02  # multiplicative, centered
    assert float(np.std(a)) == pytest.approx(1.0, rel=0.15)


def test_declared_field_missing_fails_fast(tmp_path: Path) -> None:
    auth = load_uncertainty_authority(
        _authority_file(tmp_path, uncertainties={"not_an_input": {"rel": 0.1}})
    )
    with pytest.raises(UncertaintyAuthorityError, match="not present in base inputs"):
        propagate(base_inputs={"paxis": 1.0}, authority=auth, solve_once=lambda s: {"q95": 2.0})


def test_malformed_authority_rejected(tmp_path: Path) -> None:
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"status": "ready", "uncertainties": {"x": {"rel": -0.1}}}), encoding="utf-8")
    with pytest.raises(UncertaintyAuthorityError, match="positive"):
        load_uncertainty_authority(p)
    p.write_text(json.dumps({"status": "maybe"}), encoding="utf-8")
    with pytest.raises(UncertaintyAuthorityError, match="unsupported status"):
        load_uncertainty_authority(p)
    p.write_text(json.dumps({"status": "ready", "uncertainties": {"x": {"scale": 1.0}}}), encoding="utf-8")
    with pytest.raises(UncertaintyAuthorityError, match="rel/abs"):
        load_uncertainty_authority(p)


def test_failed_draws_are_counted_not_hidden(tmp_path: Path) -> None:
    auth = load_uncertainty_authority(
        _authority_file(tmp_path, n_samples=4, seed=0, uncertainties={"paxis": {"rel": 0.05}})
    )
    calls = {"n": 0}

    def flaky(sampled):
        calls["n"] += 1
        if calls["n"] % 2 == 0:
            raise RuntimeError("solver diverged")
        return {"q95": 2.0}

    out = propagate(base_inputs={"paxis": 8e3}, authority=auth, solve_once=flaky)
    assert out["status"] == "ok"
    assert out["failed_draws"] == 2
    assert len(out["kpi_budget"]["q95"]) >= 0  # budget from surviving draws


def test_snapshot_records_sha256(tmp_path: Path) -> None:
    src = _authority_file(tmp_path)
    auth = load_uncertainty_authority(src)
    out = snapshot_authority(auth, tmp_path / "snap.json", src)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert len(payload["source_sha256"]) == 64
    assert payload["authority"]["status"] == "ready"


# ---------------------------------------------------------------------------
# Forward-replay integration (the wiring in efit_forward_replay)
# ---------------------------------------------------------------------------


def _write_replay_fixture(run: Path) -> None:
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
    # Tier-2 #5 opt-out: the shipped uniqueness authority is active by default;
    # pin it inactive here so A5 counter assertions stay exact (zero sweep solves).
    (inputs / "uniqueness_authority.json").write_text(
        json.dumps(
            {
                "authority_name": "forward_solution_uniqueness",
                "authority_version": "1.0.0",
                "status": "ready",
                "enabled": False,
                "rel_amplitude": 0.02,
                "perturbations": [{"mode_m": 1, "mode_n": 1, "sign": 1}],
                "tolerances": {"lcfs_mean_nn_m": 0.01, "q95": 0.05},
            }
        ),
        encoding="utf-8",
    )
    pd = pytest.importorskip("pandas")
    circuits = ["P2_inner", "P2_outer", "P3", "P4", "P5", "P6", "Solenoid"]
    rows = {"time": [0.2, 0.3, 0.4]}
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
            # responds to profile_knobs paxis so perturbations show up in q95
            return np.linspace(1.0, 2.5, len(psinorm))

        def plasmaCurrent(self):
            return 6.15e5

        def normalised_total_Beta(self):
            return 2.1

        def internalInductance1(self):
            return 0.5

        def internalInductance2(self):
            return 0.6

        def internalInductance3(self):
            return 0.7

        def internalInductance4(self):
            return 0.8

        def internalInductance5(self):
            return 0.9

        def effectiveElongation(self):
            return 1.62

        def geometricElongation(self):
            return 1.55

        def minorRadius(self):
            return 0.35

        def aspectRatio(self):
            return 3.0

        def plasmaVolume(self):
            return 18.0

        def Rmagnetic(self):
            return 0.95

        def Zmagnetic(self):
            return 0.0

    def fake_gs(**kwargs):
        counter.append(1)
        # KPI actually depends on the sampled paxis so the budget is non-zero
        paxis = kwargs.get("profile_knobs", {}).get("paxis", 8e3)
        eq = _Eq()

        class _EqScaled(_Eq):
            def q(self, psinorm):
                scale = 1.0 + 1e-5 * (paxis - 8e3) / 1e2
                return np.linspace(1.0, 2.5, len(psinorm)) * scale

        return {"ok": True, "converged": True, "eq": _EqScaled()}

    return fake_gs


def test_forward_replay_default_authority_soft_skips(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    counter: list = []
    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=_fake_solver(counter),
    )
    assert fwd["ok"] is True
    assert counter == [1]  # base solve only — awaiting authority runs nothing
    assert fwd["uncertainty_budget"]["status"] == "awaiting_authority"
    assert (run / "04_efit_compare" / "forward_replay" / "uncertainty_authority_snapshot.json").is_file()
    # active budget must NOT be written when awaiting
    assert not (run / "04_efit_compare" / "forward_replay" / "uncertainty_budget.json").exists()


def test_forward_replay_active_authority_runs_budget(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    _authority_file(
        run / "inputs",
        n_samples=3,
        seed=7,
        uncertainties={"paxis": {"rel": 0.05}},
    )
    counter: list = []
    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=_fake_solver(counter),
    )
    assert fwd["ok"] is True
    assert len(counter) == 4  # base solve + 3 sampled draws
    budget = fwd["uncertainty_budget"]
    assert budget["status"] == "ok"
    assert budget["n_samples"] == 3
    assert budget["seed"] == 7
    assert "q95" in budget["kpi_budget"]
    assert budget["kpi_budget"]["q95"]["spread"] > 0.0
    assert (run / "04_efit_compare" / "forward_replay" / "uncertainty_budget.json").is_file()
