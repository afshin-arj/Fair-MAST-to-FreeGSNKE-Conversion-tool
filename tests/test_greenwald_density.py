"""Greenwald density fraction wiring: FAIR-MAST summary line-average / n_G.

Honesty rules under test:
- measured channel comes from the declared L2 `summary` group
  (``line_average_n_e`` / ``greenwald_density`` — UKAEA ESM products);
- missing channel/group/invalid values -> UNMEASURED (never a silent 0);
- thresholds are declared report-only constants.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import numpy as np
import pytest

from mast_freegsnke.physics_flags import evaluate_physics_flags

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# evaluate_physics_flags: density argument
# ---------------------------------------------------------------------------


def test_density_low_fraction_is_evaluated_without_flag() -> None:
    out = evaluate_physics_flags(
        scalars={"q95": 2.4},
        density={"ok": True, "fraction": 0.6, "channel": "summary test"},
    )
    assert out["flags"] == []
    assert "greenwald_fraction" in out["evaluated"]


def test_density_info_at_1_and_yellow_above_1p5() -> None:
    out1 = evaluate_physics_flags(
        scalars={"q95": 2.4}, density={"ok": True, "fraction": 1.2, "channel": "summary test"}
    )
    names1 = {f["flag"]: f["severity"] for f in out1["flags"]}
    assert names1.get("greenwald_fraction_at_or_above_1") == "info"

    out2 = evaluate_physics_flags(
        scalars={"q95": 2.4}, density={"ok": True, "fraction": 1.7, "channel": "summary test"}
    )
    names2 = {f["flag"]: f["severity"] for f in out2["flags"]}
    assert names2.get("greenwald_fraction_above_1p5_density_limit_risk") == "yellow"
    fl = next(f for f in out2["flags"] if f["flag"] == "greenwald_fraction_above_1p5_density_limit_risk")
    assert fl["value"] == pytest.approx(1.7)
    assert "summary test" in fl["message"]  # channel echoed for auditability


def test_density_none_stays_unmeasured() -> None:
    out = evaluate_physics_flags(scalars={"q95": 2.4}, density=None)
    joined = " | ".join(out["unmeasured"])
    assert "greenwald" in joined
    assert "greenwald_fraction" not in out["evaluated"]


def test_density_not_ok_echoes_reason_in_unmeasured() -> None:
    out = evaluate_physics_flags(
        scalars={"q95": 2.4}, density={"ok": False, "reason": "summary.zarr missing"}
    )
    joined = " | ".join(out["unmeasured"])
    assert "greenwald" in joined
    assert "summary.zarr missing" in joined


def test_density_block_is_persisted_in_report() -> None:
    dens = {"ok": True, "fraction": 0.8, "channel": "summary test"}
    out = evaluate_physics_flags(scalars={"q95": 2.4}, density=dens)
    assert out["density"] == dens


# ---------------------------------------------------------------------------
# load_greenwald_fraction: L2 summary reader
# ---------------------------------------------------------------------------


def _write_summary(path: Path, t, ne, ng) -> None:
    xr = pytest.importorskip("xarray")
    pytest.importorskip("zarr")
    ds = xr.Dataset(
        {
            "line_average_n_e": ("time", np.asarray(ne, dtype=float)),
            "greenwald_density": ("time", np.asarray(ng, dtype=float)),
        },
        coords={"time": np.asarray(t, dtype=float)},
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.to_zarr(path, mode="w")


def test_load_greenwald_nearest_time_and_ratio(tmp_path: Path) -> None:
    _write_summary(
        tmp_path / "summary.zarr",
        t=[0.1, 0.2, 0.3],
        ne=[1.0e19, 2.0e19, 3.0e19],
        ng=[2.0e19, 2.0e19, 2.0e19],
    )
    g = load(tmp_path, 0.21)
    assert g is not None and g["ok"] is True
    assert g["t_s"] == pytest.approx(0.2)
    assert g["fraction"] == pytest.approx(1.0)
    assert g["line_average_n_e"] == pytest.approx(2.0e19)
    assert g["greenwald_density"] == pytest.approx(2.0e19)
    assert "line_average_n_e" in g["channel"]
    assert "summary" in g["channel"]


def test_load_greenwald_missing_group_returns_none(tmp_path: Path) -> None:
    assert load(tmp_path, 0.2) is None


def test_load_greenwald_missing_channel_returns_none(tmp_path: Path) -> None:
    xr = pytest.importorskip("xarray")
    pytest.importorskip("zarr")
    ds = xr.Dataset({"ip": ("time", np.ones(3))}, coords={"time": [0.1, 0.2, 0.3]})
    ds.to_zarr(tmp_path / "summary.zarr", mode="w")
    assert load(tmp_path, 0.2) is None


def test_load_greenwald_skips_nonpositive_or_nan(tmp_path: Path) -> None:
    # nearest sample has n_G = 0 (invalid) -> must fall back to a valid pair
    _write_summary(
        tmp_path / "summary.zarr",
        t=[0.1, 0.2, 0.3],
        ne=[1.0e19, 2.0e19, 3.0e19],
        ng=[2.0e19, 0.0, 2.0e19],
    )
    g = load(tmp_path, 0.2)
    assert g is not None and g["ok"]
    assert g["t_s"] in (0.1, 0.3)
    # all invalid -> None (UNMEASURED upstream, never a 0 fraction)
    _write_summary(
        tmp_path / "summary.zarr",
        t=[0.1, 0.2],
        ne=[1.0e19, 2.0e19],
        ng=[0.0, 0.0],
    )
    assert load(tmp_path, 0.2) is None


def load(cache_dir: Path, t_s: Optional[float]):
    from mast_freegsnke.efit_compare import load_greenwald_fraction

    return load_greenwald_fraction(cache_dir, t_s)


# ---------------------------------------------------------------------------
# end-to-end wiring through run_efit_compare -> physics_flags.json
# ---------------------------------------------------------------------------


def _mini_equilibrium(path: Path) -> None:
    xr = pytest.importorskip("xarray")
    pytest.importorskip("zarr")
    t = np.linspace(0.0, 1.0, 5)
    th = np.linspace(0, 2 * np.pi, 20)
    lcfs_r = np.tile(0.9 + 0.3 * np.cos(th), (5, 1))
    lcfs_z = np.tile(0.35 * np.sin(th), (5, 1))
    ds = xr.Dataset(
        {
            "elongation": ("time", np.linspace(1.5, 1.8, 5)),
            "q95": ("time", np.linspace(4.0, 5.0, 5)),
            "magnetic_axis_r": ("time", np.full(5, 0.9)),
            "magnetic_axis_z": ("time", np.zeros(5)),
            "x_point_r": ("time", np.full(5, 0.7)),
            "x_point_z": ("time", np.full(5, -0.8)),
            "minor_radius": ("time", np.full(5, 0.55)),
            "lcfs_r": (("time", "n"), lcfs_r),
            "lcfs_z": (("time", "n"), lcfs_z),
            "psi": (("time", "i", "j"), np.random.default_rng(0).normal(size=(5, 8, 8))),
        },
        coords={"time": t, "major_radius": np.linspace(0.2, 1.5, 8), "height": np.linspace(-1, 1, 8)},
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.to_zarr(path, mode="w")


def test_efit_compare_wires_greenwald_into_flags(tmp_path: Path) -> None:
    from mast_freegsnke.efit_compare import load_efit_compare_authority, run_efit_compare

    cache = tmp_path / "cache"
    _mini_equilibrium(cache / "equilibrium.zarr")
    # window mid = 0.4 -> summary sample at 0.4 gives fraction 1.5e19/2.0e19 = 0.75
    _write_summary(
        cache / "summary.zarr",
        t=[0.1, 0.2, 0.3, 0.4, 0.5],
        ne=[1.0e19, 1.2e19, 1.3e19, 1.5e19, 1.6e19],
        ng=[2.0e19, 2.0e19, 2.0e19, 2.0e19, 2.0e19],
    )
    run_dir = tmp_path / "run"
    (run_dir / "inputs").mkdir(parents=True)
    (run_dir / "inputs" / "window.json").write_text(
        json.dumps({"t_start": 0.2, "t_end": 0.6}), encoding="utf-8"
    )
    pd = pytest.importorskip("pandas")
    (run_dir / "presentation").mkdir(parents=True, exist_ok=True)
    theta = np.linspace(0, 2 * np.pi, 40)
    pd.DataFrame({"R": 0.85 + 0.35 * np.cos(theta), "Z": 0.4 * np.sin(theta)}).to_csv(
        run_dir / "presentation" / "freegsnke_lcfs.csv", index=False
    )
    auth = load_efit_compare_authority(REPO / "configs" / "efit_compare_authority.json")
    run_efit_compare(run_dir, shot=1, cache_dir=cache, auth=auth)

    flags = json.loads((run_dir / "04_efit_compare" / "physics_flags.json").read_text(encoding="utf-8"))
    dens = flags.get("density") or {}
    assert dens.get("ok") is True
    assert dens.get("fraction") == pytest.approx(0.75)
    assert dens.get("t_s") == pytest.approx(0.4)
    assert "greenwald_fraction" in flags.get("evaluated", [])


def test_efit_compare_without_summary_declares_unmeasured(tmp_path: Path) -> None:
    from mast_freegsnke.efit_compare import load_efit_compare_authority, run_efit_compare

    cache = tmp_path / "cache"
    _mini_equilibrium(cache / "equilibrium.zarr")  # no summary.zarr
    run_dir = tmp_path / "run"
    (run_dir / "inputs").mkdir(parents=True)
    (run_dir / "inputs" / "window.json").write_text(
        json.dumps({"t_start": 0.2, "t_end": 0.6}), encoding="utf-8"
    )
    auth = load_efit_compare_authority(REPO / "configs" / "efit_compare_authority.json")
    run_efit_compare(run_dir, shot=1, cache_dir=cache, auth=auth)

    flags = json.loads((run_dir / "04_efit_compare" / "physics_flags.json").read_text(encoding="utf-8"))
    assert (flags.get("density") or {}).get("ok") is not True
    assert any("greenwald" in u for u in flags.get("unmeasured", []))
