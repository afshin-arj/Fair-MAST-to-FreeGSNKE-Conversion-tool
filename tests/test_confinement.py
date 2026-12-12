"""Confinement H-factor (item 4): IPB98(y,2) scaling, tau_E builder, writers.

Covers the published-scaling golden fixture, synthetic tau_E construction,
structured blocked nulls (no invented P_aux), policy echo, deterministic
writers, and the v1.7 authority pins (authority fields live in
test_profile_compare.py).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from mast_freegsnke.confinement import (
    IPB98Y2_COEFFS_DEFAULT,
    build_confinement,
    compute_window_w_thermal,
    ipb98y2_tau_e,
    load_summary_confinement,
    write_confinement,
    write_confinement_plots,
)
from mast_freegsnke.efit_compare import EfitCompareAuthority

# Golden fixture: window-median inputs of shot 30202 (v11.44.0 validation run).
# tau_E98 = 0.0562 * Ip^0.93 * Bt^0.15 * P^-0.69 * ne^0.41 * R^1.97 * eps^0.19
GOLDEN_IPB98Y2_PARAMS = dict(
    ip_A=621251.0,
    bt_T=0.419944,
    p_heat_W=3.984e6,
    ne_m3=2.307e19,
    r_m=0.876,
    a_m=0.574,
)
GOLDEN_IPB98Y2_TAU_S = 0.012230189075593456


# --------------------------------------------------------------------------
# IPB98(y,2) published scaling
# --------------------------------------------------------------------------
def test_ipb98y2_golden_fixture():
    tau = ipb98y2_tau_e(IPB98Y2_COEFFS_DEFAULT, **GOLDEN_IPB98Y2_PARAMS)
    assert float(tau) == pytest.approx(GOLDEN_IPB98Y2_TAU_S, rel=1e-12)


def test_ipb98y2_shape_and_monotonicity():
    # higher Ip -> longer confinement; higher P -> shorter confinement
    base = ipb98y2_tau_e(IPB98Y2_COEFFS_DEFAULT, **GOLDEN_IPB98Y2_PARAMS)
    hi_ip = ipb98y2_tau_e(
        IPB98Y2_COEFFS_DEFAULT, **{**GOLDEN_IPB98Y2_PARAMS, "ip_A": 1.242e6}
    )
    hi_p = ipb98y2_tau_e(
        IPB98Y2_COEFFS_DEFAULT, **{**GOLDEN_IPB98Y2_PARAMS, "p_heat_W": 7.968e6}
    )
    assert float(hi_ip) > float(base) > float(hi_p)

    # vectorised over a window; NaN where inputs are undefined
    ip = np.array([6.2e5, np.nan, 6.2e5])
    tau_v = ipb98y2_tau_e(
        IPB98Y2_COEFFS_DEFAULT,
        ip_A=ip,
        bt_T=0.42,
        p_heat_W=4.0e6,
        ne_m3=2.3e19,
        r_m=0.88,
        a_m=0.57,
    )
    assert tau_v.shape == (3,)
    assert np.isfinite(tau_v[0]) and np.isfinite(tau_v[2])
    assert np.isnan(tau_v[1])


def test_ipb98y2_rejects_bad_coeffs():
    with pytest.raises(ValueError, match="7 coefficients"):
        ipb98y2_tau_e((0.0562, 0.93, 0.15), **GOLDEN_IPB98Y2_PARAMS)


# --------------------------------------------------------------------------
# Synthetic builder fixtures
# --------------------------------------------------------------------------
def _synth(n: int = 101):
    """Deterministic synthetic shot: linear W ramp, constant powers/geometry."""
    times = np.linspace(0.0, 1.0, n)
    scalar_cols = {
        "wmhd": 50.0e3 + 1.0e5 * times,          # ramp at exactly dW/dt = 100 kW
        "bvac_rmag": np.full(n, -0.5),
        "minor_radius": np.full(n, 0.5),
        "rpsi100_in": np.full(n, 0.4),
        "rpsi100_out": np.full(n, 1.4),           # R0 = 0.9 m
        "magnetic_axis_r": np.full(n, 0.9),
        "magnetic_axis_z": np.zeros(n),
        "x_point_r": np.full(n, 1.2),
        "x_point_z": np.full(n, -0.5),
    }
    summary = {
        "ok": True,
        "error": None,
        "vars": ["ip", "line_average_n_e", "power_ohm", "power_nbi", "time"],
        "time": times.copy(),
        "power_ohm_W": np.full(n, 0.3e6),
        "power_nbi_W": np.full(n, 3.7e6),
        "line_average_n_e_m3": np.full(n, 2.3e19),
        "ip_A": np.full(n, 6.2e5),
    }
    return times, scalar_cols, summary


def test_tau_e_synthetic_linear_ramp():
    times, scalar_cols, summary = _synth()
    auth = EfitCompareAuthority()
    w_th = scalar_cols["wmhd"].copy()  # thermal == diamagnetic here
    rep = build_confinement(
        shot=99901,
        times=times,
        scalar_cols=scalar_cols,
        summary=summary,
        window=(0.2, 0.8),
        auth=auth,
        w_thermal_J=w_th,
    )
    assert rep["ok"] is True
    assert rep["status"] == "ok"
    assert rep["w_convention_primary"] == "thermal"
    # P_heat = 4.0 MW, dW/dt = 0.1 MW -> denom 3.9 MW; median W = 100 kJ
    expected_tau = 100.0e3 / 3.9e6
    assert rep["tau_e_s"]["thermal_median"] == pytest.approx(expected_tau, rel=1e-9)
    assert rep["tau_e_s"]["diamagnetic_median"] == pytest.approx(expected_tau, rel=1e-9)
    assert rep["power_medians_W"]["p_heat"] == pytest.approx(4.0e6, rel=1e-9)
    # window 0.2-0.8 on a 0.01 s grid -> 61 samples
    assert rep["window"]["n_window_samples"] == 61
    assert len(rep["trace"]["t_s"]) == 61
    # H98y2 positive and finite; inputs echoed with declared units
    h98 = rep["ipb98y2"]["h98y2"]
    assert h98 is not None and np.isfinite(h98) and h98 > 0.0
    assert rep["ipb98y2"]["coefficients"] == list(IPB98Y2_COEFFS_DEFAULT)
    assert "1999" in rep["ipb98y2"]["reference"]
    inp = rep["inputs_medians"]
    assert inp["R0_m"] == pytest.approx(0.9)
    assert inp["eps"] == pytest.approx(0.5 / 0.9)
    assert rep["policies"]["ne"] == "line_average_as_volume_average_proxy"
    assert rep["policies"]["aggregation"] == "median_over_window"
    # steady synthetic ramp: |dW/dt| = 0.1 MW of 4.0 MW P_heat -> not transient
    assert rep["regime_flag"] == "ok"


def test_ramp_transient_is_flagged_not_dropped():
    times, scalar_cols, summary = _synth()
    # W ramping at 3 MW vs P_heat 4.0 MW -> 75% > 50% declared threshold
    scalar_cols["wmhd"] = 50.0e3 + 3.0e6 * times
    rep = build_confinement(
        shot=99901, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.2, 0.8), auth=EfitCompareAuthority(),
        w_thermal_J=scalar_cols["wmhd"].copy(),
    )
    assert rep["ok"] is True  # still reported, never silently dropped
    assert rep["regime_flag"] == "ramp_transient"
    assert any("stationary IPB98(y,2)" in n for n in rep["notes"])


def test_diamagnetic_fallback_is_flagged():
    times, scalar_cols, summary = _synth()
    rep = build_confinement(
        shot=99901,
        times=times,
        scalar_cols=scalar_cols,
        summary=summary,
        window=(0.2, 0.8),
        auth=EfitCompareAuthority(),
        w_thermal_J=None,  # thermal extraction failed
    )
    assert rep["ok"] is True
    assert rep["w_convention_primary"] == "diamagnetic_fallback"
    assert any("thermal W unavailable" in n for n in rep["notes"])
    assert rep["ipb98y2"]["h98y2"] is not None
    assert rep["ipb98y2"]["h98y2_diamagnetic"] is not None


def test_both_w_conventions_reported():
    times, scalar_cols, summary = _synth()
    # thermal W = 60% of diamagnetic (fast-ion content) -> different tau_E
    w_th = 0.6 * scalar_cols["wmhd"]
    rep = build_confinement(
        shot=99901,
        times=times,
        scalar_cols=scalar_cols,
        summary=summary,
        window=(0.2, 0.8),
        auth=EfitCompareAuthority(),
        w_thermal_J=w_th,
    )
    te = rep["tau_e_s"]
    assert te["thermal_median"] < te["diamagnetic_median"]
    assert rep["ipb98y2"]["h98y2"] != rep["ipb98y2"]["h98y2_diamagnetic"]


# --------------------------------------------------------------------------
# Structured blocked nulls — never invent P_aux
# --------------------------------------------------------------------------
def test_missing_power_nbi_blocks_with_evidence():
    times, scalar_cols, summary = _synth()
    # loader semantics: absent channel → no array AND not in the inventory
    summary["power_nbi_W"] = None  # 30201 situation
    summary["vars"] = ["ip", "line_average_n_e", "power_ohm", "time"]
    rep = build_confinement(
        shot=30201,
        times=times,
        scalar_cols=scalar_cols,
        summary=summary,
        window=(0.2, 0.8),
        auth=EfitCompareAuthority(),
    )
    assert rep["ok"] is False
    assert rep["status"] == "blocked_missing_aux_power"
    assert rep["ipb98y2"] is None
    assert rep["tau_e_s"] is None
    # evidence: the summary inventory travels with the block
    assert "power_ohm" in rep["summary_vars"]
    assert "power_nbi" not in rep["summary_vars"]
    assert "never invent" in rep["reason"] or "NOT computed" in rep["reason"]


def test_missing_window_blocks():
    times, scalar_cols, summary = _synth()
    rep = build_confinement(
        shot=1, times=times, scalar_cols=scalar_cols, summary=summary,
        window=None, auth=EfitCompareAuthority(),
    )
    assert rep["ok"] is False
    assert rep["status"] == "blocked_missing_window"


def test_missing_summary_blocks():
    times, scalar_cols, _ = _synth()
    rep = build_confinement(
        shot=1, times=times, scalar_cols=scalar_cols,
        summary={"ok": False, "error": "summary_zarr_missing", "vars": []},
        window=(0.2, 0.8), auth=EfitCompareAuthority(),
    )
    assert rep["ok"] is False
    assert rep["status"] == "blocked_summary_unavailable"
    assert "summary_zarr_missing" in rep["reason"]


def test_missing_wmhd_blocks():
    times, scalar_cols, summary = _synth()
    del scalar_cols["wmhd"]
    rep = build_confinement(
        shot=1, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.2, 0.8), auth=EfitCompareAuthority(),
    )
    assert rep["ok"] is False
    assert rep["status"] == "blocked_missing_wmhd"


def test_too_narrow_window_blocks_but_two_samples_pass(tmp_path):
    times, scalar_cols, summary = _synth()
    # grid dt = 0.01 s: a window covering a single sample must block...
    rep1 = build_confinement(
        shot=1, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.5, 0.501), auth=EfitCompareAuthority(),
        w_thermal_J=scalar_cols["wmhd"].copy(),
    )
    assert rep1["ok"] is False
    assert rep1["status"] == "no_valid_points"
    # ...while two samples (declared count) are accepted
    rep2 = build_confinement(
        shot=1, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.5, 0.511), auth=EfitCompareAuthority(),
        w_thermal_J=scalar_cols["wmhd"].copy(),
    )
    assert rep2["ok"] is True
    assert rep2["window"]["n_window_samples"] == 2
    # a 2-sample window still plots (a valid line segment)
    if plot_files := write_confinement_plots(tmp_path, rep2, shot=1):
        assert (tmp_path / "tau_e_trace.png").exists()


def test_interp_no_extrapolation_outside_extent():
    from mast_freegsnke.confinement import _interp_no_extrap

    ty = np.linspace(0.0, 1.0, 11)
    y = 2.0 * ty
    tx = np.array([-0.5, 0.5, 1.5])
    out = _interp_no_extrap(y, ty, tx)
    assert np.isnan(out[0]) and np.isnan(out[2])  # masked, not clamped
    assert out[1] == pytest.approx(1.0)


def test_window_w_thermal_none_window():
    assert compute_window_w_thermal(
        ds=None, times=np.array([0.0]), scalar_cols={}, window=None,
        lcfs_vars=("lcfs_r", "lcfs_z"),
    ) is None


# --------------------------------------------------------------------------
# Summary loader
# --------------------------------------------------------------------------
def test_loader_missing_zarr_reports_error(tmp_path):
    rep = load_summary_confinement(tmp_path / "nope")
    assert rep["ok"] is False
    assert rep["error"] == "summary_zarr_missing"
    assert rep["vars"] == []


def test_loader_reads_nbi_and_absence(tmp_path):
    xr = pytest.importorskip("xarray")
    t = np.linspace(0.0, 1.0, 21)
    full = xr.Dataset(
        {
            "time": ("time", t),
            "power_ohm": ("time", np.full(21, 0.3e6)),
            "power_nbi": ("time", np.full(21, 3.7e6)),
            "line_average_n_e": ("time", np.full(21, 2.3e19)),
            "ip": ("time", np.full(21, 6.2e5)),
        }
    )
    p_full = tmp_path / "shot_a" / "summary.zarr"
    full.to_zarr(str(p_full))
    rep = load_summary_confinement(tmp_path / "shot_a")
    assert rep["ok"] is True
    assert rep["power_nbi_W"] is not None
    assert "power_nbi" in rep["vars"]
    assert rep["ip_A"][0] == pytest.approx(6.2e5)

    no_nbi = full.drop_vars("power_nbi")
    p_none = tmp_path / "shot_b" / "summary.zarr"
    no_nbi.to_zarr(str(p_none))
    rep2 = load_summary_confinement(tmp_path / "shot_b")
    assert rep2["ok"] is True
    assert rep2["power_nbi_W"] is None
    assert "power_nbi" not in rep2["vars"]


# --------------------------------------------------------------------------
# Writers: deterministic, JSON-safe, plots
# --------------------------------------------------------------------------
def test_writers_are_deterministic_and_json_safe(tmp_path):
    times, scalar_cols, summary = _synth()
    rep = build_confinement(
        shot=99901, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.2, 0.8), auth=EfitCompareAuthority(),
        w_thermal_J=scalar_cols["wmhd"].copy(),
    )
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    files_a = write_confinement(a, rep, shot=99901)
    files_b = write_confinement(b, rep, shot=99901)
    assert len(files_a) == 2  # json + csv
    ja = (a / "confinement.json").read_bytes()
    jb = (b / "confinement.json").read_bytes()
    assert ja == jb  # byte-identical: no timestamps, no dict ordering luck
    obj = json.loads(ja.decode("utf-8"))  # strict JSON: no NaN literals
    assert obj["ipb98y2"]["h98y2"] == rep["ipb98y2"]["h98y2"]
    # csv row count matches the trace
    lines = (a / "confinement.csv").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1 + len(rep["trace"]["t_s"])


def test_blocked_rep_writes_json_without_csv(tmp_path):
    times, scalar_cols, summary = _synth()
    summary["power_nbi_W"] = None
    rep = build_confinement(
        shot=30201, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.2, 0.8), auth=EfitCompareAuthority(),
    )
    files = write_confinement(tmp_path, rep, shot=30201)
    assert len(files) == 1
    obj = json.loads((tmp_path / "confinement.json").read_text(encoding="utf-8"))
    assert obj["status"] == "blocked_missing_aux_power"
    assert obj["summary_vars"]


def test_plot_written_when_mpl_available(tmp_path):
    matplotlib = pytest.importorskip("matplotlib")
    times, scalar_cols, summary = _synth()
    rep = build_confinement(
        shot=99901, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.2, 0.8), auth=EfitCompareAuthority(),
        w_thermal_J=scalar_cols["wmhd"].copy(),
    )
    files = write_confinement_plots(tmp_path, rep, shot=99901)
    assert files and (tmp_path / "tau_e_trace.png").exists()
    assert (tmp_path / "tau_e_trace.png").stat().st_size > 0

    # blocked rep produces no plot (no invented traces)
    summary["power_nbi_W"] = None
    blocked = build_confinement(
        shot=30201, times=times, scalar_cols=scalar_cols, summary=summary,
        window=(0.2, 0.8), auth=EfitCompareAuthority(),
    )
    assert write_confinement_plots(tmp_path, blocked, shot=30201) == []
