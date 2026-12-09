"""Static conductor drive (ADR-005 static path): build, resolve, replay wiring.

Covers the honesty rules: NaN resistivity marker (never a plausible ρ),
static_only quarantine under inputs/conductor_drive/, stems without current
channels skipped (never zero-filled), no extrapolation, declared-but-broken
fails fast, and the replay reports the drive_mode it actually used.
"""

from __future__ import annotations

import inspect
import json
import math
import pickle
from pathlib import Path

import numpy as np
import pytest

from mast_freegsnke.conductor_drive import (
    ConductorDrive,
    ConductorDriveError,
    load_conductor_drive_policy,
    resolve_conductor_drive,
    run_conductor_drive_stage,
)

REPO = Path(__file__).resolve().parents[1]
SHIPPED = REPO / "configs" / "conductor_drive_authority.json"


# --------------------------------------------------------------------------
# Authority
# --------------------------------------------------------------------------


def test_shipped_authority_validates_static_only() -> None:
    pol = load_conductor_drive_policy(SHIPPED)
    # Shipped DISABLED: the v11.41.0 A/B showed the hybrid drive worsens
    # agreement (measured-active + archive-conductors = inconsistent reference
    # frame); the machinery ships ready, the drive ships off.
    assert pol.enabled is False
    assert pol.require is False
    assert pol.authority_version == "1.0.0"
    assert pol.source == "fairmast_level2_pf_passive"
    assert pol.stems == ()
    assert "MEASURED A/B" in pol.notes
    # The shipped authority itself must never declare a resistivity
    raw = json.loads(SHIPPED.read_text(encoding="utf-8"))
    assert not any("resist" in str(k).lower() for k in raw)
    # the stage itself stays on so the declared-off state is snapshotted per run
    cfg = json.loads((REPO / "configs" / "default.json").read_text(encoding="utf-8"))
    assert cfg["build_conductor_drive"] is True


def test_authority_with_resistivity_key_fails_fast(tmp_path: Path) -> None:
    bad = tmp_path / "a.json"
    obj = json.loads(SHIPPED.read_text(encoding="utf-8"))
    obj["resistivity_ohm_m"] = 1.7e-8
    bad.write_text(json.dumps(obj), encoding="utf-8")
    with pytest.raises(ConductorDriveError, match="must not declare"):
        load_conductor_drive_policy(bad)


def test_config_gating_requires_path(tmp_path: Path) -> None:
    from mast_freegsnke.config import AppConfig

    base = json.loads((REPO / "configs" / "default.json").read_text(encoding="utf-8"))
    assert base["build_conductor_drive"] is True
    assert base["conductor_drive_authority_path"]
    assert "pf_passive" in base["optional_groups"]

    cfg = AppConfig.load(REPO / "configs" / "default.json")
    assert cfg.build_conductor_drive is True
    assert cfg.conductor_drive_authority_path == "configs/conductor_drive_authority.json"

    base["conductor_drive_authority_path"] = None
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(base), encoding="utf-8")
    with pytest.raises(ValueError, match="conductor_drive_authority_path"):
        AppConfig.load(p)


# --------------------------------------------------------------------------
# Stage build
# --------------------------------------------------------------------------


def _write_pf_passive_cache(cache: Path) -> None:
    xr = pytest.importorskip("xarray")
    t = np.linspace(-0.1, 0.5, 7)
    ds = xr.Dataset(
        {
            # 2-segment stem with currents (per-stem dims: segment counts differ)
            "alpha_r": ("aseg", [0.5, 0.7]),
            "alpha_z": ("aseg", [1.0, -1.0]),
            "alpha_width": ("aseg", [0.1, 0.1]),
            "alpha_height": ("aseg", [0.2, 0.2]),
            "alpha_shapeAngle1": ("aseg", [0.0, 0.0]),
            "alpha_shapeAngle2": ("aseg", [90.0, 90.0]),
            "alpha_current": (
                ("aseg", "time"),
                np.vstack(
                    [
                        np.linspace(100.0, 160.0, 7),
                        np.linspace(-20.0, 40.0, 7),
                    ]
                ),
            ),
            # 1-segment stem with currents
            "beta_r": ("bseg", [0.3]),
            "beta_z": ("bseg", [0.4]),
            "beta_width": ("bseg", [0.05]),
            "beta_height": ("bseg", [0.05]),
            "beta_current": (("bseg", "time"), np.linspace(0.0, 60.0, 7).reshape(1, 7)),
            # segment whose published shapeAngles are parallel (0/0, like the
            # real Level-2 archive) — degenerate unless the converter guards it
            "gamma_r": ("gseg2", [0.6]),
            "gamma_z": ("gseg2", [0.5]),
            "gamma_width": ("gseg2", [0.08]),
            "gamma_height": ("gseg2", [0.06]),
            "gamma_shapeAngle1": ("gseg2", [0.0]),
            "gamma_shapeAngle2": ("gseg2", [0.0]),
            "gamma_current": (("gseg2", "time"), np.linspace(70.0, 130.0, 7).reshape(1, 7)),
            # geometry WITHOUT a current channel (e.g. coil_cases) — must be skipped
            "ghost_r": ("gseg", [0.9]),
            "ghost_z": ("gseg", [0.0]),
            "ghost_width": ("gseg", [0.1]),
            "ghost_height": ("gseg", [0.1]),
        },
        coords={"time": t},
    )
    cache.mkdir(parents=True, exist_ok=True)
    ds.to_zarr(cache / "pf_passive.zarr", mode="w")


def _build(tmp_path: Path, *, enabled: bool = True, require: bool = False, **policy_over):
    inputs = tmp_path / "inputs"
    inputs.mkdir(exist_ok=True)
    cache = tmp_path / "cache"
    _write_pf_passive_cache(cache)
    obj = json.loads(SHIPPED.read_text(encoding="utf-8"))
    obj["enabled"] = enabled
    obj["require"] = require
    obj.update(policy_over)
    policy_path = tmp_path / "conductor_drive_authority.json"
    policy_path.write_text(json.dumps(obj), encoding="utf-8")
    rep = run_conductor_drive_stage(
        inputs_dir=inputs, cache_dir=cache, policy_path=policy_path, shot=30201
    )
    return inputs, rep


def test_build_stage_writes_nan_marked_pickles_and_csv(tmp_path: Path) -> None:
    inputs, rep = _build(tmp_path)
    assert rep["ok"] is True and rep["status"] == "ok"
    assert rep["n_elements"] == 4
    assert "ghost" in rep["stems_skipped_no_current_channel"]
    assert sorted(rep["stems_used"]) == ["alpha", "beta", "gamma"]
    assert rep["static_only"] is True
    # the 0/0 shapeAngle segment (gamma) triggered the documented fallback
    assert rep["n_right_angle_substitutions"] == 1
    assert rep["right_angle_substituted_segments"] == ["gamma_1"]
    assert "parallel shapeAngles" in rep["note"]
    # authority snapshot written next to the artifacts
    assert (inputs / "conductor_drive" / "conductor_drive_authority.json").is_file()

    coils = pickle.loads((inputs / "conductor_drive" / "conductor_coils.pickle").read_bytes())
    assert len(coils) == 4
    names = [c["name"] for c in coils]
    assert names == ["alpha_1", "alpha_2", "beta_1", "gamma_1"]
    for c in coils:
        assert len(c["R"]) == 4 and len(c["Z"]) == 4  # parallelogram vertices
        # degenerate (parallel-angle) input must not yield a zero-area polygon
        x = np.asarray(c["R"])
        y = np.asarray(c["Z"])
        area = 0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))
        assert area > 0.0, f"{c['name']} is degenerate"
        assert c["static_only"] is True
        # THE honesty marker: NaN, never a plausible resistivity
        assert isinstance(c["resistivity"], float) and math.isnan(c["resistivity"])
        assert c["source"] == "fairmast_level2_pf_passive_geometry"
        assert c["current_source"].startswith("fairmast_level2_pf_passive:")

    header = (inputs / "conductor_drive" / "conductor_currents.csv").read_text(
        encoding="utf-8"
    ).splitlines()[0]
    assert header.split(",") == ["time", "alpha_1", "alpha_2", "beta_1", "gamma_1"]


def test_parallel_edge_angles_guard() -> None:
    from mast_freegsnke.classic_mast_machine import (
        parallelogram_vertices,
        parallel_edge_angles,
    )

    # exactly parallel (the shipped Level-2 0/0 pattern) and near-parallel
    assert parallel_edge_angles(0.0, 0.0) is True
    assert parallel_edge_angles(0.0, 180.0) is True
    assert parallel_edge_angles(45.0, 45.0) is True
    assert parallel_edge_angles(0.0, 0.5) is True  # within the 1 degree tolerance
    # healthy angle pairs untouched
    assert parallel_edge_angles(0.0, 90.0) is False
    assert parallel_edge_angles(0.0, 45.0) is False

    # 0/0 falls back to exactly this converter's documented 0/90 rectangle
    Rg, Zg = parallelogram_vertices(1.0, 0.0, 0.2, 0.4, 0.0, 0.0)
    Rd, Zd = parallelogram_vertices(1.0, 0.0, 0.2, 0.4, 0.0, 90.0)
    assert Rg == pytest.approx(Rd)
    assert Zg == pytest.approx(Zd)
    # a healthy slanted parallelogram is NOT modified
    Rs, Zs = parallelogram_vertices(1.0, 0.0, 0.2, 0.4, 0.0, 45.0)
    assert Rs != pytest.approx(Rd)


def test_stage_missing_archive_soft_skips_then_blocks_on_require(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    inputs.mkdir(exist_ok=True)
    cache = tmp_path / "empty_cache"
    cache.mkdir()
    policy_path = tmp_path / "a.json"
    # this test probes the archive-missing behavior: enable explicitly (the
    # shipped authority is disabled by the measured A/B)
    obj = json.loads(SHIPPED.read_text(encoding="utf-8"))
    obj["enabled"] = True
    policy_path.write_text(json.dumps(obj), encoding="utf-8")
    rep = run_conductor_drive_stage(
        inputs_dir=inputs, cache_dir=cache, policy_path=policy_path, shot=1
    )
    assert rep["ok"] is True
    assert rep["status"] == "skipped_missing_pf_passive"

    obj["require"] = True
    policy_path.write_text(json.dumps(obj), encoding="utf-8")
    with pytest.raises(ConductorDriveError, match="pf_passive"):
        run_conductor_drive_stage(
            inputs_dir=inputs, cache_dir=cache, policy_path=policy_path, shot=1
        )


def test_stage_disabled_writes_no_artifacts(tmp_path: Path) -> None:
    inputs, rep = _build(tmp_path, enabled=False)
    assert rep["status"] == "disabled"
    assert not (inputs / "conductor_drive" / "conductor_coils.pickle").exists()


def test_stage_current_row_mismatch_fails_fast(tmp_path: Path) -> None:
    xr = pytest.importorskip("xarray")
    inputs = tmp_path / "inputs"
    inputs.mkdir(exist_ok=True)
    cache = tmp_path / "cache"
    _write_pf_passive_cache(cache)
    # corrupt: alpha currents now have 3 rows but geometry has 2 segments
    ds = xr.open_zarr(cache / "pf_passive.zarr", consolidated=False)
    bad = xr.Dataset({k: ds[k] for k in ds.data_vars}, coords=ds.coords)
    cur = np.asarray(bad["alpha_current"].values)
    bad["alpha_current"] = (("seg", "time"), np.vstack([cur, cur[:1]]))
    bad.to_zarr(cache / "bad.zarr", mode="w")
    import shutil

    shutil.rmtree(cache / "pf_passive.zarr")
    shutil.move(str(cache / "bad.zarr"), str(cache / "pf_passive.zarr"))

    policy_path = tmp_path / "a.json"
    obj = json.loads(SHIPPED.read_text(encoding="utf-8"))
    obj["enabled"] = True
    policy_path.write_text(json.dumps(obj), encoding="utf-8")
    with pytest.raises(ConductorDriveError, match="geometry segments"):
        run_conductor_drive_stage(
            inputs_dir=inputs, cache_dir=cache, policy_path=policy_path, shot=1
        )


# --------------------------------------------------------------------------
# Resolve + interpolation
# --------------------------------------------------------------------------


def test_resolve_roundtrip_and_interpolation(tmp_path: Path) -> None:
    inputs, rep = _build(tmp_path)
    drive, status = resolve_conductor_drive(inputs)
    assert status == "ok" and isinstance(drive, ConductorDrive)
    assert drive.elements == ("alpha_1", "alpha_2", "beta_1", "gamma_1")
    assert drive.t_min_s == pytest.approx(-0.1)
    assert drive.t_max_s == pytest.approx(0.5)

    # t grid is -0.1, 0.0, ..., 0.5 (step 0.1); ramps: alpha_1 100..160 (one per
    # step), alpha_2 -20..40, beta 0..60. Interpolating at 0.15 lands midway
    # between the t=0.1 and t=0.2 samples.
    cur = drive.currents_at(0.15)
    assert cur["alpha_1"] == pytest.approx(125.0)
    assert cur["alpha_2"] == pytest.approx(5.0)
    assert cur["beta_1"] == pytest.approx(25.0)
    assert cur["gamma_1"] == pytest.approx(95.0)  # 70..130 ramp, midway 0.1/0.2

    payload = drive.solve_payload(0.15)
    assert payload["static_only"] is True
    assert payload["passive_coils_path"].endswith("conductor_coils.pickle")
    assert len(payload["currents"]) == 4

    # Never extrapolate
    with pytest.raises(ConductorDriveError, match="outside published"):
        drive.currents_at(0.9)
    with pytest.raises(ConductorDriveError, match="outside published"):
        drive.currents_at(-0.5)

    summary = drive.summary()
    assert summary["enabled"] is True
    assert "NaN" in summary["resistivity_marker"]


def test_resolve_absent_and_disabled(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    drive, status = resolve_conductor_drive(empty)
    assert drive is None and status == "absent"

    inputs, _ = _build(tmp_path, enabled=False)
    drive, status = resolve_conductor_drive(inputs)
    assert drive is None and status == "disabled"


def test_resolve_declared_but_incomplete_blocks(tmp_path: Path) -> None:
    inputs, _ = _build(tmp_path)
    (inputs / "conductor_drive" / "conductor_coils.pickle").unlink()
    with pytest.raises(ConductorDriveError, match="artifacts missing"):
        resolve_conductor_drive(inputs)


def test_resolve_tamper_guards(tmp_path: Path) -> None:
    inputs, _ = _build(tmp_path)
    coils_path = inputs / "conductor_drive" / "conductor_coils.pickle"
    coils = pickle.loads(coils_path.read_bytes())

    # (a) plausible-looking resistivity must be rejected
    tampered = [dict(c) for c in coils]
    tampered[0]["resistivity"] = 1.7e-8
    coils_path.write_bytes(pickle.dumps(tampered))
    with pytest.raises(ConductorDriveError, match="NaN"):
        resolve_conductor_drive(inputs)

    # (b) missing static_only marker must be rejected
    tampered = [dict(c) for c in coils]
    tampered[0].pop("static_only")
    coils_path.write_bytes(pickle.dumps(tampered))
    with pytest.raises(ConductorDriveError, match="static_only"):
        resolve_conductor_drive(inputs)

    # (c) CSV column order must match pickle element order
    coils_path.write_bytes(pickle.dumps(coils))
    csv_path = inputs / "conductor_drive" / "conductor_currents.csv"
    lines = csv_path.read_text(encoding="utf-8").splitlines()
    lines[0] = "time,beta_1,alpha_1,alpha_2"
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ConductorDriveError, match="do not match"):
        resolve_conductor_drive(inputs)


# --------------------------------------------------------------------------
# Forward-replay wiring
# --------------------------------------------------------------------------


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
    # park an inactive uniqueness authority so the fake solve is the only call
    (inputs / "uniqueness_authority.json").write_text(
        json.dumps(
            {
                "authority_name": "forward_solution_uniqueness",
                "authority_version": "1.0.0",
                "status": "ready",
                "enabled": False,
                "rel_amplitude": 0.02,
                "perturbations": [{"mode_m": 1, "mode_n": 1, "sign": 1}],
                "tolerances": {"lcfs_mean_nn_m": 0.01},
            }
        ),
        encoding="utf-8",
    )


def _fake_solver(captured: list):
    th = np.linspace(0, 2 * np.pi, 40)
    rr = 0.9 + 0.3 * np.cos(th)
    zz = 0.35 * np.sin(th)

    def fake_gs(**kwargs):
        captured.append(kwargs.get("conductor_drive"))
        return {"ok": True, "converged": True, "lcfs_R": rr, "lcfs_Z": zz}

    return fake_gs


def test_replay_applies_declared_conductor_drive(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    _, rep = _build(tmp_path)
    # stage built into tmp inputs; mirror artifacts into the run inputs
    import shutil

    shutil.copytree(
        tmp_path / "inputs" / "conductor_drive",
        run / "inputs" / "conductor_drive",
        dirs_exist_ok=True,
    )

    captured: list = []
    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=_fake_solver(captured),
    )
    assert fwd["ok"] is True
    assert fwd["drive_mode"] == "measured_pf_plus_static_conductors"
    assert fwd["conductor_drive"]["enabled"] is True
    assert fwd["conductor_drive"]["n_elements"] == 4
    assert len(captured) == 1
    cd = captured[0]
    assert cd is not None
    assert cd["passive_coils_path"].endswith("conductor_coils.pickle")
    # t=0.3 is an exact sample: alpha_1 ramp 100..160 over steps of 10 -> 140 A
    assert cd["currents"]["alpha_1"] == pytest.approx(140.0)
    assert len(cd["currents"]) == 4
    meta = json.loads(
        (run / "04_efit_compare" / "forward_replay" / "FORWARD_REPLAY.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta["drive_mode"] == "measured_pf_plus_static_conductors"
    assert meta["conductor_drive"]["static_only"] is True


def test_replay_active_only_when_drive_absent(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    captured: list = []
    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=_fake_solver(captured),
    )
    assert fwd["ok"] is True
    assert fwd["drive_mode"] == "measured_pf_active_only"
    assert fwd["conductor_drive"] == {"enabled": False, "status": "absent"}
    assert captured[0] is None


def test_replay_declared_but_broken_blocks(tmp_path: Path) -> None:
    from mast_freegsnke.efit_forward_replay import run_efit_forward_replay

    run = tmp_path / "run"
    _write_replay_fixture(run)
    _build(tmp_path)
    import shutil

    shutil.copytree(
        tmp_path / "inputs" / "conductor_drive",
        run / "inputs" / "conductor_drive",
        dirs_exist_ok=True,
    )
    (run / "inputs" / "conductor_drive" / "conductor_coils.pickle").unlink()

    captured: list = []
    fwd = run_efit_forward_replay(
        run_dir=run,
        t_s=0.3,
        machine_dir=run / "machine",
        solve_gs_fn=_fake_solver(captured),
    )
    assert fwd["ok"] is False
    assert fwd["status"] == "failed"
    assert any("conductor_drive" in e for e in fwd["errors"])
    assert captured == []  # never solved with a half-declared drive


# --------------------------------------------------------------------------
# Wiring / isolation
# --------------------------------------------------------------------------


def test_solve_signature_and_venv_script_carry_the_drive() -> None:
    from mast_freegsnke.planner_picard import solve_forward_gs_at_currents

    sig = inspect.signature(solve_forward_gs_at_currents)
    assert "conductor_drive" in sig.parameters
    assert sig.parameters["conductor_drive"].default is None  # planner stays active-only

    src = (REPO / "src" / "mast_freegsnke" / "efit_forward_replay.py").read_text(
        encoding="utf-8"
    )
    assert '"conductor_drive": dict(conductor_drive) if conductor_drive else None' in src
    assert "conductor currents not applied" in src


def test_templates_wire_and_isolate_the_drive() -> None:
    fwd = (REPO / "templates" / "forward_run.py.tpl").read_text(encoding="utf-8")
    assert "_resolve_conductor_drive" in fwd
    assert "conductor_currents" in fwd
    assert "conductor_drive.summary()" in fwd
    assert "conductor currents not applied" in fwd

    evo = (REPO / "templates" / "evolutive_run.py.tpl").read_text(encoding="utf-8")
    assert "conductor_drive" not in evo  # dynamic stage never loads the static artifact


def test_science_audit_surfaces_conductor_drive(tmp_path: Path) -> None:
    from mast_freegsnke.science_audit import conductor_drive_audit

    run = tmp_path / "SHOT"
    out = conductor_drive_audit(run)
    assert out["available"] is False
    assert out["applied_in_forward_replay"] is None

    _build(tmp_path)
    import shutil

    shutil.copytree(
        tmp_path / "inputs" / "conductor_drive",
        run / "inputs" / "conductor_drive",
        dirs_exist_ok=True,
    )
    out = conductor_drive_audit(run)
    assert out["available"] is True
    assert out["enabled"] is True
    assert out["built"] is True
    assert out["n_elements"] == 4
    assert out["applied_in_forward_replay"] is None  # replay not run — honest None
    assert "ADR-005 static path" in out["note"]