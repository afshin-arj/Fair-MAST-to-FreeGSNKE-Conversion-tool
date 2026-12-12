"""ADR-005 decision 11 (v11.45.0): static solves exclude cited passives; evolutive keeps them.

The cited-rho machine_authority/passive_coils.pickle (126 elements) is a
DYNAMIC authority: only the evolutive builds with it. Static solvers (inverse,
forward replay +/- conductor drive, planner isoflux/Picard, circuit-dynamics
extract, LCFS re-solve) build without passive structures because zero-current
passives add no field to a static solve — they only cost a 133-coil R/M build
plus ~19x the vacuum-field work per GS residual. Static passive currents stay
exactly one binding path: the conductor_drive artifact.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any, Dict

import numpy as np

REPO = Path(__file__).resolve().parents[1]

_CLASSIC_ORDER = ["Solenoid", "P2_inner", "P2_outer", "P3", "P4", "P5", "P6"]


def _install_fake_freegsnke(monkeypatch, capture: Dict[str, Any]) -> None:
    """Install a fake freegsnke package so static builders run without the env."""
    fake_build = types.ModuleType("freegsnke.build_machine")

    def tokamak(**kwargs: Any) -> Any:
        capture.update(kwargs)
        return types.SimpleNamespace(
            coil_resist=np.full(7, 0.01),
            coil_self_ind=np.eye(7) * 1e-3,
            coils=[(n, types.SimpleNamespace(control=True)) for n in _CLASSIC_ORDER],
        )

    fake_build.tokamak = tokamak
    fake_machine_config = types.ModuleType("freegsnke.machine_config")
    fake_machine_config.build_tokamak_R_and_M = lambda tok: None  # type: ignore[attr-defined]
    fake_pkg = types.ModuleType("freegsnke")
    fake_pkg.build_machine = fake_build  # type: ignore[attr-defined]
    fake_pkg.machine_config = fake_machine_config  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "freegsnke", fake_pkg)
    monkeypatch.setitem(sys.modules, "freegsnke.build_machine", fake_build)
    monkeypatch.setitem(sys.modules, "freegsnke.machine_config", fake_machine_config)


def test_tokamak_from_machine_excludes_passives_by_default(tmp_path: Path, monkeypatch) -> None:
    capture: Dict[str, Any] = {}
    _install_fake_freegsnke(monkeypatch, capture)
    from mast_freegsnke.planner_isoflux import _tokamak_from_machine

    _tokamak_from_machine(tmp_path)
    assert capture["passive_coils_path"] is None, "static default must not load machine passives"

    # The conductor-drive override stays the only static path to passive currents.
    cd = tmp_path / "conductor_coils.pickle"
    cd.write_bytes(b"placeholder")
    _tokamak_from_machine(tmp_path, passive_coils_path=cd)
    assert capture["passive_coils_path"] == str(cd)


def test_circuit_dynamics_extract_active_only(tmp_path: Path, monkeypatch) -> None:
    capture: Dict[str, Any] = {}
    _install_fake_freegsnke(monkeypatch, capture)
    from mast_freegsnke.planner import extract_circuit_dynamics_from_freegsnke_machine

    dyn = extract_circuit_dynamics_from_freegsnke_machine(
        machine_dir=tmp_path, circuit_order=_CLASSIC_ORDER
    )
    assert capture["passive_coils_path"] is None, "R/L extract is active-block only"
    dyn.validate()
    assert dyn.R_ohm.shape == (7,)
    assert dyn.L_henry.shape == (7, 7)
    # Stale "awaiting_authority" wording must not survive the v1.3 citation.
    assert "awaiting_authority" not in dyn.notes
    assert "evolutive" in dyn.notes


def test_static_sources_exclude_machine_passives_evolutive_keeps() -> None:
    def rd(rel: str) -> str:
        return (REPO / rel).read_text(encoding="utf-8")

    # Dynamic consumer: the evolutive still loads the cited passives + counts them.
    evo = rd("templates/evolutive_run.py.tpl")
    assert 'passive_coils_path=str(MACHINE / "passive_coils.pickle")' in evo
    assert '"n_passive": int(n_passive)' in evo

    # Static consumers: machine passive pickle is never loaded implicitly.
    fwd = rd("templates/forward_run.py.tpl")
    assert 'else str(MACHINE / "passive_coils.pickle")' not in fwd
    inv = rd("templates/inverse_run.py.tpl")
    assert 'passive_coils_path=str(MACHINE / "passive_coils.pickle")' not in inv
    iso = rd("src/mast_freegsnke/planner_isoflux.py")
    assert 'else machine_dir / "passive_coils.pickle"' not in iso
    replay = rd("src/mast_freegsnke/efit_forward_replay.py")
    assert 'if cd else str(md / "passive_coils.pickle")' not in replay
    lcfs = rd("src/mast_freegsnke/freegsnke_lcfs.py")
    assert 'passive_coils_path=str(MACHINE / "passive_coils.pickle")' not in lcfs
    planner = rd("src/mast_freegsnke/planner.py")
    assert 'passive_coils_path=str(machine_dir / "passive_coils.pickle")' not in planner

    # The static conductor drive is still wired as the explicit opt-in.
    assert 'cd["passive_coils_path"] if cd else None' in replay
    assert "conductor_drive.coils_pickle" in fwd