"""Physics program tests: scalars (A1), Ip closure (A2), audit flags (A3), scorecard wiring.

Derived quantities only — every field must be computed from a declared source or
reported as None/UNMEASURED. Never invented.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from mast_freegsnke.physics_scalars import (
    Q_PSIN_NODES,
    extract_physics_scalars,
    ip_closure,
)
from mast_freegsnke.physics_flags import (
    evaluate_physics_flags,
    vertical_stability_flag,
)


# ---------------------------------------------------------------------------
# extract_physics_scalars (A1)
# ---------------------------------------------------------------------------


def test_extract_physics_scalars_none_is_honest() -> None:
    out = extract_physics_scalars(None)
    assert out["ok"] is False
    assert "no_equilibrium_object" in out["notes"]
    assert all(v is None for v in out["scalars"].values())
    assert out["li_all"] == {}


class _FakeEq:
    """Duck-typed equilibrium exposing the freegs4e method surface used by A1."""

    def q(self, psinorm: np.ndarray) -> np.ndarray:
        # Recorded so tests can assert we never query psin=0/1 (freegs4e warns).
        _FakeEq.last_psin = np.asarray(psinorm, dtype=float)
        return np.linspace(1.0, 2.5, len(psinorm))

    def plasmaCurrent(self) -> float:
        return 6.15e5

    def normalised_total_Beta(self) -> float:
        return 2.1

    def poloidalBeta1(self) -> float:
        return 0.49

    def toroidalBeta1(self) -> float:
        return 0.096

    def internalInductance1(self) -> float:
        return 0.5

    def internalInductance2(self) -> float:
        return 0.6

    def internalInductance3(self) -> float:
        return 0.7

    def internalInductance4(self) -> float:
        return 0.8

    def internalInductance5(self) -> float:
        return 0.9

    def effectiveElongation(self) -> float:
        return 1.62

    def geometricElongation(self) -> float:
        return 1.55

    def minorRadius(self) -> float:
        return 0.35

    def aspectRatio(self) -> float:
        return 3.0

    def plasmaVolume(self) -> float:
        return 18.0

    def Rmagnetic(self) -> float:
        return 0.95

    def Zmagnetic(self) -> float:
        return 0.0

    # --- stored-energy surface (mirrors freegs4e grid layout: 2D ij-mesh) --
    R = np.full((4, 4), 0.9)
    Z = np.full((4, 4), 0.1)
    dR = 0.1
    dZ = 0.1

    class _Profiles:
        limiter_core_mask = np.ones((4, 4))

    _profiles = _Profiles()

    def psiNRZ(self, r_grid: np.ndarray, z_grid: np.ndarray) -> np.ndarray:
        return np.zeros_like(np.asarray(r_grid, dtype=float))

    def pressure(self, psin: np.ndarray) -> np.ndarray:
        return np.full_like(np.asarray(psin, dtype=float), 1000.0)


def test_extract_physics_scalars_fake_eq_values() -> None:
    out = extract_physics_scalars(_FakeEq())
    s = out["scalars"]
    assert out["ok"] is True
    # q95 from interpolation of the q(psin) profile — computed, not guessed.
    q_arr = np.linspace(1.0, 2.5, len(Q_PSIN_NODES))
    assert s["q95"] == pytest.approx(float(np.interp(0.95, Q_PSIN_NODES, q_arr)))
    assert s["q0"] == pytest.approx(float(q_arr[0]))
    assert s["ip_A"] == pytest.approx(6.15e5)
    assert s["beta_n"] == pytest.approx(2.1)
    assert s["beta_p"] == pytest.approx(0.49)
    assert s["beta_t"] == pytest.approx(0.096)
    # stored energy: sum(p * 2*pi*R*dR*dZ * mask) = 1000 * 2pi*0.9*0.1*0.1 * 16
    assert s["stored_energy_J"] == pytest.approx(
        1000.0 * 2.0 * np.pi * 0.9 * 0.1 * 0.1 * 16
    )
    assert s["li"] == pytest.approx(0.7)  # primary = li3 (R_geom definition)
    assert out["li_all"] == {
        "li1": 0.5,
        "li2": 0.6,
        "li3": 0.7,
        "li4": 0.8,
        "li5": 0.9,
    }
    assert s["elongation_eff"] == pytest.approx(1.62)
    assert s["elongation_geo"] == pytest.approx(1.55)
    assert s["minor_radius_m"] == pytest.approx(0.35)
    assert s["aspect_ratio"] == pytest.approx(3.0)
    assert s["plasma_volume_m3"] == pytest.approx(18.0)
    assert s["r_axis_m"] == pytest.approx(0.95)
    assert s["z_axis_m"] == pytest.approx(0.0)
    assert out["errors"] == {}


def test_extract_physics_scalars_never_queries_psin_0_or_1() -> None:
    _FakeEq.last_psin = None
    extract_physics_scalars(_FakeEq())
    psin = _FakeEq.last_psin
    assert psin is not None
    # freegs4e q() explicitly warns that psin = 0 and 1 are numerically bad.
    assert float(np.min(psin)) > 0.0
    assert float(np.max(psin)) < 1.0


def test_extract_physics_scalars_partial_failure_never_crashes() -> None:
    class _BrokenQ(_FakeEq):
        def q(self, psinorm):  # noqa: ANN001
            raise RuntimeError("boom")

    out = extract_physics_scalars(_BrokenQ())
    s = out["scalars"]
    assert out["ok"] is False  # q95 missing -> not ok
    assert s["q95"] is None and s["q0"] is None
    assert "RuntimeError" in out["errors"]["q"]
    # other fields still extracted
    assert s["ip_A"] == pytest.approx(6.15e5)
    assert s["elongation_eff"] == pytest.approx(1.62)


def test_extract_q_scalars_survive_nonfinite_tail() -> None:
    """q95/q0 are computed where the profile is defined; gaps are declared."""

    class _TailBad(_FakeEq):
        def q(self, psinorm):  # noqa: ANN001
            q = np.linspace(1.0, 2.5, len(psinorm))
            q[-5:] = np.inf  # near-separatrix divergence only
            return q

    out = extract_physics_scalars(_TailBad())
    s = out["scalars"]
    # bracket [0.94, 0.96] is untouched -> q95 still computable
    assert s["q95"] is not None
    assert s["q0"] is not None
    assert out["ok"] is True
    assert any(n.startswith("q_nonfinite_nodes:5/199") for n in out["notes"])


def test_extract_q95_none_when_local_bracket_nonfinite() -> None:
    """A hole at the 95% surface itself -> honest None, never a bridged interp."""

    class _BracketBad(_FakeEq):
        def q(self, psinorm):  # noqa: ANN001
            q = np.linspace(1.0, 2.5, len(psinorm))
            q[np.abs(psinorm - 0.95) <= 0.011] = np.nan
            return q

    out = extract_physics_scalars(_BracketBad())
    s = out["scalars"]
    assert s["q95"] is None
    assert "q95" in out["errors"]
    assert out["ok"] is False  # q95 is required for ok
    assert s["q0"] is not None  # axis node still fine
    assert s["ip_A"] == pytest.approx(6.15e5)


def test_extract_physics_scalars_is_json_serializable() -> None:
    json.dumps(extract_physics_scalars(_FakeEq()), default=str)


# ---------------------------------------------------------------------------
# ip_closure (A2)
# ---------------------------------------------------------------------------


def test_ip_closure_basic() -> None:
    out = ip_closure(eq_ip_A=6.15e5, measured_ip_A=6.1e5, t_s=0.3)
    assert out["ok"] is True
    assert out["delta_A"] == pytest.approx(5e3)
    assert out["rel_pct"] == pytest.approx(100.0 * 5e3 / 6.1e5)
    assert out["t_s"] == pytest.approx(0.3)
    assert out["notes"] == []


def test_ip_closure_missing_measured_is_unmeasured_not_zero() -> None:
    out = ip_closure(eq_ip_A=6.15e5, measured_ip_A=None, t_s=0.3)
    assert out["ok"] is False
    assert out["delta_A"] is None
    assert out["rel_pct"] is None
    assert any("never_invent" in n for n in out["notes"])


def test_ip_closure_zero_measured_has_no_relative() -> None:
    out = ip_closure(eq_ip_A=1e5, measured_ip_A=0.0)
    assert out["delta_A"] == pytest.approx(1e5)
    assert out["rel_pct"] is None
    assert any("zero" in n for n in out["notes"])


def test_ip_closure_records_source_and_declares_constraint_satisfaction() -> None:
    # Exact match (Ip imposed by the profile basis) must say so — a ~0 delta
    # here is constraint satisfaction, not an independent force-balance check.
    out = ip_closure(
        eq_ip_A=6.15e5, measured_ip_A=6.15e5, t_s=0.3, source="inputs/ip.csv"
    )
    assert out["source"] == "inputs/ip.csv"
    assert out["ok"] is True
    assert any("constraint satisfaction" in n for n in out["notes"])
    # ordinary mismatch: no note, source passthrough
    out2 = ip_closure(eq_ip_A=6.15e5, measured_ip_A=6.1e5, t_s=0.3)
    assert out2["notes"] == []
    assert out2["source"] is None


# ---------------------------------------------------------------------------
# build_scorecard wiring (A1 fills the None cells)
# ---------------------------------------------------------------------------


def _scorecard(**kwargs):
    from mast_freegsnke.shape_scorecard import build_shape_scorecard

    base = dict(
        efit_scalars={
            "q95": 2.3,
            "q_axis": 1.05,
            "beta_normal": 1.9,
            "beta_pol": 0.5,
            "beta_tor": 9.5,
            "wmhd": 2.1e5,
            "li": 0.85,
            "elongation": 1.7,
            "minor_radius": 0.36,
        },
        efit_lcfs=None,
        freegsnke_lcfs=None,
        freegsnke_shape=None,
        psi_convention="Wb_per_2pi",
        compare_mode="forward_replay",
        validation_reference="arXiv:2407.12432",
    )
    base.update(kwargs)
    return build_shape_scorecard(**base)


def _row(card, name):
    return next(r for r in card["rows"] if r["quantity"] == name)


def test_scorecard_fills_physics_rows_when_available() -> None:
    phys = {
        "scalars": {
            "q95": 2.28,
            "q0": 0.95,
            "beta_n": 1.85,
            "beta_p": 0.48,
            "beta_t": 0.09,
            "stored_energy_J": 2.0e5,
            "li": 0.8,
            "ip_A": 6.05e5,
            "elongation_eff": 1.68,
            "minor_radius_m": 0.362,
        }
    }
    closure = ip_closure(eq_ip_A=6.05e5, measured_ip_A=6.1e5, t_s=0.3)
    card = _scorecard(freegsnke_physics=phys, ip_closure=closure)

    r = _row(card, "q95")
    assert r["freegsnke"] == pytest.approx(2.28)
    assert r["delta_freegsnke_minus_efit"] == pytest.approx(2.28 - 2.3)
    assert _row(card, "beta_normal")["freegsnke"] == pytest.approx(1.85)
    assert _row(card, "li")["freegsnke"] == pytest.approx(0.8)
    assert _row(card, "elongation")["freegsnke"] == pytest.approx(1.68)
    assert _row(card, "minor_radius")["freegsnke"] == pytest.approx(0.362)
    # rows the archive never had
    assert _row(card, "q0")["freegsnke"] == pytest.approx(0.95)
    assert _row(card, "ip_A")["freegsnke"] == pytest.approx(6.05e5)
    # MHD-scalar rows: archive side from zarr aliases (q_axis) + FG extraction
    q0 = _row(card, "q0")
    assert q0["efit_archive"] == pytest.approx(1.05)  # archive q_axis
    assert q0["delta_freegsnke_minus_efit"] == pytest.approx(0.95 - 1.05)
    bp = _row(card, "beta_pol")
    assert bp["efit_archive"] == pytest.approx(0.5)
    assert bp["freegsnke"] == pytest.approx(0.48)
    bt = _row(card, "beta_tor")
    assert bt["efit_archive"] == pytest.approx(9.5)  # archive in %
    assert bt["freegsnke"] == pytest.approx(9.0)  # freegs4e fraction x100
    assert bt["unit"] == "%"
    wm = _row(card, "wmhd")
    assert wm["efit_archive"] == pytest.approx(2.1e5)
    assert wm["freegsnke"] == pytest.approx(2.0e5)
    assert wm["unit"] == "J"
    # convention honesty on derived rows
    assert "convention" in (_row(card, "elongation").get("note") or "")
    assert "convention" in (_row(card, "li").get("note") or "")
    assert "convention" in (_row(card, "beta_pol").get("note") or "")
    assert "convention" in (_row(card, "beta_tor").get("note") or "")
    assert "definitions" in (_row(card, "beta_normal").get("note") or "")
    # closure rides along as a top-level block
    assert card["ip_closure"]["ip_eq_A"] == pytest.approx(6.05e5)


def test_scorecard_without_physics_invents_nothing() -> None:
    card = _scorecard()
    for name in (
        "q95",
        "beta_normal",
        "beta_pol",
        "beta_tor",
        "wmhd",
        "li",
        "elongation",
        "minor_radius",
        "q0",
        "ip_A",
    ):
        r = _row(card, name)
        assert r["freegsnke"] is None, name
        assert r["delta_freegsnke_minus_efit"] is None, name
    assert "ip_closure" not in card or card.get("ip_closure") is None


def test_scorecard_partial_physics_fills_only_available_fields() -> None:
    card = _scorecard(freegsnke_physics={"scalars": {"q95": 2.28}})
    assert _row(card, "q95")["freegsnke"] == pytest.approx(2.28)
    assert _row(card, "li")["freegsnke"] is None


# ---------------------------------------------------------------------------
# evaluate_physics_flags (A3)
# ---------------------------------------------------------------------------


def test_flags_q95_below_2_is_yellow() -> None:
    out = evaluate_physics_flags(scalars={"q95": 1.8})
    names = [f["flag"] for f in out["flags"]]
    assert "q95_below_2_disruption_risk" in names
    fl = next(f for f in out["flags"] if f["flag"] == "q95_below_2_disruption_risk")
    assert fl["severity"] == "yellow"
    assert fl["value"] == pytest.approx(1.8)


def test_flags_q95_ok_produces_no_flag() -> None:
    out = evaluate_physics_flags(scalars={"q95": 2.4})
    assert out["flags"] == []
    assert "q95" not in " ".join(out["unmeasured"])


def test_flags_uses_archive_when_fg_absent() -> None:
    out = evaluate_physics_flags(scalars=None, archive_scalars={"q95": 1.7})
    names = [f["flag"] for f in out["flags"]]
    assert "q95_below_2_disruption_risk" in names


def test_flags_high_beta_yellow_and_q0_info() -> None:
    out = evaluate_physics_flags(scalars={"q95": 2.4, "beta_n": 3.9, "q0": 0.85})
    names = {f["flag"]: f["severity"] for f in out["flags"]}
    assert names.get("beta_n_above_3p5_conservative_troyon") == "yellow"
    assert names.get("q0_below_1_sawtooth_core") == "info"


def test_flags_beta_prefers_archive_iter_definition() -> None:
    # The FG freegs4e normalised_total_Beta (series combination of poloidal/
    # toroidal beta) can never approach the Troyon bound; the archive ITER
    # beta_N = 100*beta_tor*a*B0/Ip must drive the flag when present.
    out = evaluate_physics_flags(
        scalars={"beta_n": 0.03},
        archive_scalars={"beta_tor_normal": 3.6},
    )
    fl = next(
        (f for f in out["flags"] if f["flag"] == "beta_n_above_3p5_conservative_troyon"),
        None,
    )
    assert fl is not None
    assert fl["severity"] == "yellow"
    assert fl["value"] == pytest.approx(3.6)


def test_flags_ip_closure_rel_gt_10_yellow() -> None:
    closure = ip_closure(eq_ip_A=6.7e5, measured_ip_A=6.0e5, t_s=0.3)
    out = evaluate_physics_flags(scalars={"q95": 2.4}, ip_closure=closure)
    names = [f["flag"] for f in out["flags"]]
    assert "ip_closure_rel_gt_10pct" in names


def test_flags_missing_inputs_go_to_unmeasured() -> None:
    out = evaluate_physics_flags(scalars=None, archive_scalars=None, ip_closure=None)
    assert out["flags"] == []
    joined = " | ".join(out["unmeasured"])
    assert "q95" in joined
    assert "ip_closure" in joined
    assert "greenwald" in joined  # known gap is declared, never silently 0


def test_vertical_flag_requires_no_passives_and_elongation() -> None:
    scalars = {"elongation_eff": 1.62}
    flagged = vertical_stability_flag(scalars, passive_status="awaiting_authority")
    assert flagged is not None
    assert flagged["flag"] == "elongated_no_passives_vertical_risk"
    # passives cited -> no flag
    assert vertical_stability_flag(scalars, passive_status="cited") is None
    # round plasma -> no flag even without passives
    assert vertical_stability_flag({"elongation_eff": 1.2}, passive_status="awaiting_authority") is None
    # no elongation known -> never guess
    assert vertical_stability_flag({}, passive_status="awaiting_authority") is None


# ---------------------------------------------------------------------------
# Forward-replay integration (A1+A2 land in the report + artifact)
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


def test_forward_replay_writes_physics_scalars_and_closure(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)

    th = np.linspace(0, 2 * np.pi, 40)
    rr = 0.9 + 0.3 * np.cos(th)
    zz = 0.35 * np.sin(th)

    class _Eq(_FakeEq):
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

    def fake_gs(**kwargs):
        return {"ok": True, "converged": True, "eq": _Eq()}

    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=fake_gs,
    )
    assert fwd["ok"] is True
    phys = fwd["physics_scalars"]
    assert phys["ok"] is True
    assert phys["scalars"]["ip_A"] == pytest.approx(6.15e5)
    # closure vs measured ip.csv interpolated at t=0.3 -> 6.1e5
    clo = fwd["ip_closure"]
    assert clo["ip_measured_A"] == pytest.approx(6.1e5)
    assert clo["delta_A"] == pytest.approx(6.15e5 - 6.1e5)
    assert clo["ok"] is True

    art = run / "04_efit_compare" / "forward_replay" / "physics_scalars.json"
    assert art.is_file()
    payload = json.loads(art.read_text(encoding="utf-8"))
    assert payload["physics_scalars"]["scalars"]["q95"] == phys["scalars"]["q95"]
    meta = json.loads(
        (run / "04_efit_compare" / "forward_replay" / "FORWARD_REPLAY.json").read_text(
            encoding="utf-8"
        )
    )
    assert "physics_scalars" in meta
    assert "ip_closure" in meta


# ---------------------------------------------------------------------------
# Certify wiring (A3 reaches the reviewer gate)
# ---------------------------------------------------------------------------


def test_certify_yellow_physics_flags_become_warnings(tmp_path: Path) -> None:
    from mast_freegsnke.certify import certify_run_dir

    run = tmp_path / "run"
    run.mkdir()
    flags = {
        "flags": [
            {
                "flag": "q95_below_2_disruption_risk",
                "severity": "yellow",
                "message": "q95=1.8 < 2.0",
                "value": 1.8,
            }
        ],
        "unmeasured": [],
        "evaluated": ["q95"],
    }
    efit_dir = run / "04_efit_compare"
    efit_dir.mkdir()
    (efit_dir / "physics_flags.json").write_text(json.dumps(flags), encoding="utf-8")

    report = certify_run_dir(run, skip_replay=True, skip_reviewer_pack=True)
    assert any("physics_flag:q95_below_2_disruption_risk" in w for w in report["warnings"])


def test_certify_vertical_flag_when_passives_awaiting(tmp_path: Path) -> None:
    from mast_freegsnke.certify import certify_run_dir

    run = tmp_path / "run"
    (run / "01_summary").mkdir(parents=True)
    (run / "04_efit_compare" / "forward_replay").mkdir(parents=True)
    (run / "01_summary" / "science_audit.json").write_text(
        json.dumps({"passive_resistivity": {"status": "awaiting_authority"}}),
        encoding="utf-8",
    )
    (run / "04_efit_compare" / "forward_replay" / "physics_scalars.json").write_text(
        json.dumps({"physics_scalars": {"scalars": {"elongation_eff": 1.62}}}),
        encoding="utf-8",
    )

    report = certify_run_dir(run, skip_replay=True, skip_reviewer_pack=True)
    assert any(
        "physics_flag:elongated_no_passives_vertical_risk" in w for w in report["warnings"]
    )
    assert any("q95" in k for k in report["checks"].get("physics_scalars", {})) or report[
        "checks"
    ].get("physics_scalars") is not None
