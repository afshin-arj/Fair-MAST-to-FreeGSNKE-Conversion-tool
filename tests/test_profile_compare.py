"""A4 profile-level compare tests: metrics, archive extraction on a synthetic
equilibrium, honesty statuses, authority v1.7 validation, bundle extraction."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from mast_freegsnke.efit_compare import (
    EfitCompareAuthority,
    EfitCompareError,
    load_efit_compare_authority,
)
from mast_freegsnke.physics_scalars import Q_PSIN_NODES, extract_profile_bundle
from mast_freegsnke.profile_compare import (
    PSIN_STATIONS,
    TROYON_G,
    beta_n_from,
    build_profile_compare,
    extract_archive_profiles,
    load_summary_ip,
    load_thomson_at_time,
    profile_match_metrics,
    troyon_beta_n_limit,
    write_profile_compare,
)


# --------------------------------------------------------------------------
# metrics (pure)
# --------------------------------------------------------------------------
def test_metrics_identical_profiles():
    g = np.linspace(0.01, 0.99, 99)
    y = 1.0 + 3.0 * g
    m = profile_match_metrics(g, y, y)
    assert m["ok"]
    assert m["rel_l1_integral"] == pytest.approx(0.0, abs=1e-12)
    assert m["pearson_r"] == pytest.approx(1.0, abs=1e-12)
    assert set(m["stations"]) == {f"{s:.2f}" for s in PSIN_STATIONS}


def test_metrics_known_scale_factor():
    g = np.linspace(0.01, 0.99, 99)
    a = 1.0 + 2.0 * g
    m = profile_match_metrics(g, a, 2.0 * a)
    assert m["ok"]
    # |a - 2a| / |2a| = 0.5 everywhere
    assert m["rel_l1_integral"] == pytest.approx(0.5, rel=1e-10)


def test_metrics_insufficient_overlap_is_honest():
    g = np.linspace(0.01, 0.99, 99)
    a = np.full(99, np.nan)
    m = profile_match_metrics(g, a, a)
    assert not m["ok"]
    assert m["error"] == "insufficient_overlapping_finite_samples"


# --------------------------------------------------------------------------
# synthetic equilibrium for extract_archive_profiles
# --------------------------------------------------------------------------
class _Var:
    def __init__(self, values, dims):
        self.values = np.asarray(values, dtype=float)
        self.dims = tuple(dims)


class _FakeDS:
    def __init__(self, variables):
        self._v = variables

    def __contains__(self, key):
        return key in self._v

    def __getitem__(self, key):
        return self._v[key]


def _synthetic_equilibrium(*, n_r: int = 41, n_z: int = 41, n_t: int = 3,
                           r0: float = 0.9, a: float = 0.5, b: float = 0.8,
                           psi_a: float = 0.1, psi_b: float = -0.1,
                           pprime_c: float = 5000.0):
    """Ellipsoidal flux bowl psi = psi_a + (psi_b - psi_a) * rho^2.

    Everything is analytic: psi=psi_b at rho=1, q(chord) = 1 + 4*psiN,
    p(psiN) = |dpsi| * pprime_c * (1 - psiN).
    """
    r_grid = np.linspace(r0 - 1.0, r0 + 1.0, n_r)
    z_grid = np.linspace(-b - 0.4, b + 0.4, n_z)
    # axis0 = z to match the published dims ('z', 'major_radius', 'time')
    rr, zz = np.meshgrid(r_grid, z_grid)  # indexing='xy' -> [z, R]
    rho2 = ((rr - r0) / a) ** 2 + (zz / b) ** 2
    psi2d = psi_a + (psi_b - psi_a) * rho2  # [Z, R]

    n_ps = 65
    psin = np.linspace(0.0, 1.0, n_ps)
    t = np.array([0.1, 0.2, 0.3])
    # psi dims must be (z, major_radius, time) like the published store
    psi_t = np.repeat(psi2d[:, :, None], n_t, axis=2)
    # q on the z=0 chord: index i <-> chord R = (r0-a) + pr*2a, q = 1 + 4*rho^2
    pr = np.linspace(0.0, 1.0, n_ps)
    r_chord = (r0 - a) + pr * 2.0 * a
    q_1d = 1.0 + 4.0 * ((r_chord - r0) / a) ** 2
    q_t = np.repeat(q_1d[:, None], n_t, axis=1)
    pp_t = np.repeat(np.full(n_ps, pprime_c)[:, None], n_t, axis=1)
    ff_t = np.repeat((1.0 - psin)[:, None], n_t, axis=1)
    # X-points on the rho=1 ellipse at (r0, +/- b)
    xpr = np.repeat(np.array([[r0], [r0]]), n_t, axis=1)
    xpz = np.repeat(np.array([[b], [-b]]), n_t, axis=1)

    variables = {
        "major_radius": _Var(r_grid, ("major_radius",)),
        "z": _Var(z_grid, ("z",)),
        "psi": _Var(psi_t, ("z", "major_radius", "time")),
        "psi_norm": _Var(psin, ("psi_norm",)),
        "q": _Var(q_t, ("profile_r", "time")),
        "dpressure_dpsi": _Var(pp_t, ("psi_norm", "time")),
        "f_df_dpsi": _Var(ff_t, ("psi_norm", "time")),
        "x_point_r": _Var(xpr, ("x_point", "time")),
        "x_point_z": _Var(xpz, ("x_point", "time")),
        "time": _Var(t, ("time",)),
    }
    scalars = {
        "magnetic_axis_r": r0,
        "magnetic_axis_z": 0.0,
        "q95": 1.0 + 4.0 * 0.95,
        "q_axis": 1.0,
        "volume": 8.0,
    }
    # LCFS polyline: the rho=1 ellipse
    th = np.linspace(0.0, 2.0 * np.pi, 90)
    lcfs = (r0 + a * np.cos(th), b * np.sin(th))
    return _FakeDS(variables), scalars, lcfs, dict(
        psi_a=psi_a, psi_b=psi_b, pprime_c=pprime_c, r0=r0, a=a
    )


def test_extract_archive_profiles_synthetic():
    ds, scalars, lcfs, meta = _synthetic_equilibrium()
    out = extract_archive_profiles(ds, 1, lcfs=lcfs, scalars=scalars)
    assert out["ok"], out["errors"]
    psin = np.asarray(out["psin"], dtype=float)

    # psi reference from axis / X-point: analytic bowl (X-points sit between
    # z-nodes, so linear interpolation error ~3e-4 is expected)
    assert out["psi_axis_Wb_per_rad"] == pytest.approx(meta["psi_a"], abs=1e-6)
    assert out["psi_bndry_Wb_per_rad"] == pytest.approx(meta["psi_b"], abs=1e-3)

    # pprime constant; p(psiN) = |dpsi| * c * (1 - psiN), p(1) = 0
    # (use the archive's own measured dpsi, which carries the interp error)
    dpsi = out["dpsi_Wb_per_rad"]
    p = np.asarray(out["p_Pa"], dtype=float)
    assert p[-1] == pytest.approx(0.0, abs=1e-9)
    expected = -dpsi * meta["pprime_c"] * (1.0 - psin)
    assert np.allclose(p, expected, rtol=1e-6)
    assert np.all(p >= 0.0)

    # q chord mapping reproduces 1 + 4*psiN on both branches.
    # Tolerance: the psi=psi_b chord crossings are linearized between grid
    # nodes (quadratic bowl), so ~1e-3 relative error is discretization, not logic.
    q = np.asarray(out["q_psin"], dtype=float)
    assert np.allclose(q, 1.0 + 4.0 * psin, atol=2e-2)
    assert np.max(np.asarray(out["q_branch_spread"], dtype=float)) < 2e-2
    # validation vs the declared q95/q_axis scalars
    v = out["validation"]
    assert v["q95_rel_err"] < 1e-2
    assert v["q_axis_from_profile"] == pytest.approx(1.0, abs=1e-6)

    # polygon-masked volume is sane and reported against the published scalar
    vcum = np.asarray(out["volume_cum_m3"], dtype=float)
    assert np.all(np.diff(vcum) >= -1e-9)
    ratio = out["validation"]["volume_grid_vs_published_ratio"]
    assert math.isfinite(ratio) and ratio > 0.5

    # midplane mapping: psiN = ((R - r0)/a)^2 at Z=0
    r_s = np.array([meta["r0"], meta["r0"] + 0.5 * meta["a"], meta["r0"] + 2.0 * meta["a"]])
    out2 = extract_archive_profiles(
        ds, 1, lcfs=lcfs, scalars=scalars, midplane_R=r_s
    )
    got = np.asarray(out2["midplane_psin"], dtype=float)
    # exact plumbing check: nodes are on-grid so itp is exact; use the archive's
    # own dpsi (X-point interp) in the expected value
    bowl = meta["psi_a"] + (meta["psi_b"] - meta["psi_a"]) * (
        (r_s - meta["r0"]) / meta["a"]
    ) ** 2
    expected_psin = (bowl - meta["psi_a"]) / out2["dpsi_Wb_per_rad"]
    assert np.allclose(got, expected_psin, atol=1e-9)


def test_extract_archive_profiles_missing_xpoint_fails_fast():
    ds, scalars, lcfs, _ = _synthetic_equilibrium()
    del ds._v["x_point_r"]
    out = extract_archive_profiles(ds, 1, lcfs=lcfs, scalars=scalars)
    assert not out["ok"]
    assert "x_point" in out["errors"]


# --------------------------------------------------------------------------
# build_profile_compare honesty + rows
# --------------------------------------------------------------------------
def _bundle_from_synthetic(meta, psin_nodes=Q_PSIN_NODES):
    psin = np.asarray(psin_nodes, dtype=float)
    dpsi = meta["psi_b"] - meta["psi_a"]
    return {
        "ok": True,
        "psin": [float(x) for x in psin],
        "q": [float(x) for x in (1.0 + 4.0 * psin)],
        "p_Pa": [float(x) for x in (-dpsi * meta["pprime_c"] * (1.0 - psin))],
        "pprime_Pa_per_Wb2pi": [float(meta["pprime_c"])] * len(psin),
        "ffprime": [float(x) for x in (1.0 - psin)],
        "psi_axis_Wb_per_rad": meta["psi_a"],
        "psi_bndry_Wb_per_rad": meta["psi_b"],
        "fvac_Tm": 3.0,
        "r_axis_m": meta["r0"],
        "midplane": None,
        "errors": {},
        "notes": [],
        "method_table": {},
    }


def test_build_profile_compare_full_paths():
    ds, scalars, lcfs, meta = _synthetic_equilibrium()
    scalars = dict(scalars)
    scalars.update(
        li=0.8,
        beta_tor_normal=2.0,
        minor_radius=meta["a"],
        bvac_rmag=1.0,
        ip_summary_A=0.5e6,
        wmhd=1000.0,
    )
    arch = extract_archive_profiles(ds, 1, lcfs=lcfs, scalars=scalars)
    bundle = _bundle_from_synthetic(meta)
    fg_scalars = {
        "scalars": {
            "li": 0.75,
            "beta_t": 0.02,
            "minor_radius_m": meta["a"],
            "ip_A": 0.5e6,
            "stored_energy_J": 950.0,
            "r_axis_m": meta["r0"],
        }
    }
    rep = build_profile_compare(
        shot=1,
        t_efit=0.2,
        archive=arch,
        bundle=bundle,
        thomson=None,
        fg_scalars=fg_scalars,
        archive_scalars=scalars,
    )
    assert rep["ok"], rep["errors"]
    # four rows, all with both sides and metrics
    assert [r["profile"] for r in rep["rows"]] == ["q", "p", "pprime", "ffprime"]
    for row in rep["rows"]:
        assert row["archive"] == "ok" and row["freegsnke"] == "ok"
        assert row["metrics"]["ok"]
        # identical analytic functions -> small integral error; residual is the
        # chord-crossing linearization of the synthetic fixture (~1e-3)
        assert row["metrics"]["rel_l1_integral"] < 1e-2
    # ffprime row is shape-only by authority rule
    assert rep["rows"][3]["mode"] == "shape_only"
    assert "shape_only" in rep["rows"][3]["note"]
    # pressure audit: W decomposition present, W_dia note honest
    audit = rep["pressure_audit"]
    assert audit["W_dia_archive_J"] == 1000.0
    assert audit["W_fg_J"] == 950.0
    assert "diamagnetic" in audit["W_dia_note"].lower()
    # li-beta_N: both points + declared Troyon limit
    lb = rep["li_beta_n"]
    assert lb["ok"]
    assert len(lb["points"]) == 2
    assert lb["troyon_g"] == TROYON_G
    assert lb["troyon_limit_beta_n"] == pytest.approx(TROYON_G)
    assert "not fitted" in lb["troyon_note"]


def test_troyon_limit_uses_abs_of_signed_archive_b0():
    """Archive EFM_BVAC_RMAG is signed (field direction, -0.437 T on 30201);
    the Troyon limit uses the field magnitude and must not come out null."""
    ds, scalars, lcfs, meta = _synthetic_equilibrium()
    scalars = dict(scalars)
    scalars.update(
        li=0.8,
        beta_tor_normal=2.0,
        minor_radius=meta["a"],
        bvac_rmag=-0.437,  # real archive convention (signed)
        ip_summary_A=0.5e6,
        wmhd=1000.0,
    )
    arch = extract_archive_profiles(ds, 1, lcfs=lcfs, scalars=scalars)
    rep = build_profile_compare(
        shot=1,
        t_efit=0.2,
        archive=arch,
        bundle=None,
        thomson=None,
        fg_scalars=None,
        archive_scalars=scalars,
    )
    lb = rep["li_beta_n"]
    assert lb["troyon_limit_beta_n"] == pytest.approx(TROYON_G)
    assert "|B0|" in lb["troyon_note"]


def test_build_profile_compare_without_bundle_is_honest():
    rep = build_profile_compare(
        shot=1,
        t_efit=None,
        archive={},
        bundle=None,
        thomson=None,
        fg_scalars=None,
        archive_scalars={},
    )
    assert not rep["ok"]
    assert any("fg_profile_bundle_unavailable" in e for e in rep["errors"])


# --------------------------------------------------------------------------
# thomson / summary readers honesty
# --------------------------------------------------------------------------
def test_load_thomson_missing_group(tmp_path):
    out = load_thomson_at_time(tmp_path, 0.2)
    assert not out["ok"]
    assert "group" in out["errors"]
    assert out["channel_z_policy"] == "assume_midplane_z0_unverified"


def test_load_summary_ip_missing(tmp_path):
    assert load_summary_ip(tmp_path, 0.2) is None


# --------------------------------------------------------------------------
# beta_N / Troyon helpers
# --------------------------------------------------------------------------
def test_beta_n_definition_matches_archive_formula():
    # beta_N = 100 * beta_t * a * B0 / Ip[MA]  (archive EFM_BETAN description);
    # beta_n_from takes Ip in A and converts explicitly.
    bn = beta_n_from(0.02, 0.5, 1.0, 0.5e6)
    assert bn == pytest.approx(100.0 * 0.02 * 0.5 * 1.0 / 0.5)  # Ip = 0.5 MA
    assert beta_n_from(None, 0.5, 1.0, 0.5e6) is None
    assert beta_n_from(0.02, 0.0, 1.0, 0.5e6) is None


def test_troyon_limit_is_declared_g():
    assert troyon_beta_n_limit(ip_A=0.5e6, a_m=0.5, b0_t=1.0) == TROYON_G
    assert troyon_beta_n_limit(ip_A=float("nan"), a_m=0.5, b0_t=1.0) is None


# --------------------------------------------------------------------------
# authority v1.7 (confinement H-factor)
# --------------------------------------------------------------------------
def test_authority_v17_fields_and_validation(tmp_path):
    import dataclasses

    base = EfitCompareAuthority()
    assert base.authority_version == "1.7"
    assert base.profile_compare_enabled is True
    assert base.thomson_channel_z_policy == "assume_midplane_z0_unverified"
    assert base.ffprime_mode == "shape_only"
    assert base.troyon_g == 3.5
    assert "bvac_rmag" in base.shape_scalars  # Troyon limit source B0
    # v1.7: confinement inputs declared
    assert base.confinement_enabled is True
    assert base.ipb98y2_coeffs == (0.0562, 0.93, 0.15, -0.69, 0.41, 1.97, 0.19)
    assert "1999" in base.ipb98y2_reference  # published scaling must be cited
    assert base.confinement_ne_policy == "line_average_as_volume_average_proxy"
    assert base.confinement_r0_policy == "lcfs_midplane_mean"
    assert "rpsi100_in" in base.shape_scalars  # confinement R0 source
    assert "rpsi100_out" in base.shape_scalars
    base.validate()

    with pytest.raises(EfitCompareError, match="thomson_channel_z_policy"):
        dataclasses.replace(base, thomson_channel_z_policy="assume_z_from_r2").validate()
    with pytest.raises(EfitCompareError, match="ffprime_mode"):
        dataclasses.replace(base, ffprime_mode="absolute").validate()
    with pytest.raises(EfitCompareError, match="troyon_g"):
        dataclasses.replace(base, troyon_g=0.0).validate()
    # v1.6: profile compare requires the declared archive B0
    no_b0 = tuple(x for x in base.shape_scalars if x != "bvac_rmag")
    with pytest.raises(EfitCompareError, match="bvac_rmag"):
        dataclasses.replace(base, shape_scalars=no_b0).validate()
    # v1.7: confinement requires its declared inputs
    no_rpsi = tuple(x for x in base.shape_scalars if x not in ("rpsi100_in", "rpsi100_out"))
    with pytest.raises(EfitCompareError, match="rpsi100"):
        dataclasses.replace(base, shape_scalars=no_rpsi).validate()
    no_wmhd = tuple(x for x in base.shape_scalars if x != "wmhd")
    with pytest.raises(EfitCompareError, match="confinement inputs"):
        dataclasses.replace(base, shape_scalars=no_wmhd).validate()
    with pytest.raises(EfitCompareError, match="confinement_transient_dwdt_frac"):
        dataclasses.replace(base, confinement_transient_dwdt_frac=0.0).validate()
    with pytest.raises(EfitCompareError, match="ipb98y2_coeffs"):
        dataclasses.replace(base, ipb98y2_coeffs=(0.0562, 0.93)).validate()
    with pytest.raises(EfitCompareError, match="ipb98y2_reference"):
        dataclasses.replace(base, ipb98y2_reference="  ").validate()
    with pytest.raises(EfitCompareError, match="confinement_ne_policy"):
        dataclasses.replace(base, confinement_ne_policy="central_density").validate()
    with pytest.raises(EfitCompareError, match="confinement_r0_policy"):
        dataclasses.replace(base, confinement_r0_policy="major_radius_grid").validate()


def test_shipped_authority_json_is_v17():
    path = Path(__file__).resolve().parents[1] / "configs" / "efit_compare_authority.json"
    auth = load_efit_compare_authority(path)
    assert auth.authority_version == "1.7"
    obj = json.loads(path.read_text(encoding="utf-8"))
    assert obj["thomson_channel_z_policy"] == "assume_midplane_z0_unverified"
    assert obj["ffprime_mode"] == "shape_only"
    assert obj["troyon_g"] == 3.5
    assert "bvac_rmag" in obj["shape_scalars"]
    assert obj["confinement_enabled"] is True
    assert obj["ipb98y2_coeffs"] == [0.0562, 0.93, 0.15, -0.69, 0.41, 1.97, 0.19]
    assert "rpsi100_in" in obj["shape_scalars"]


# --------------------------------------------------------------------------
# extract_profile_bundle (venv-side surface, pattern-faked eq)
# --------------------------------------------------------------------------
class _FakeEq:
    def q(self, psin):
        return 1.0 + 4.0 * np.asarray(psin, dtype=float)

    def pressure(self, psin):
        return 100.0 * (1.0 - np.clip(np.asarray(psin, dtype=float), 0.0, 1.0))

    def pprime(self, psin):
        return np.full_like(np.asarray(psin, dtype=float), 2000.0)

    def ffprime(self, psin):
        return np.full_like(np.asarray(psin, dtype=float), 0.5)

    psi_axis = 0.1
    psi_bndry = -0.1

    def fvac(self):
        return 3.0

    def Rmagnetic(self):
        return 0.9

    def psiNRZ(self, R, Z):
        R = np.asarray(R, dtype=float)
        return ((R - 0.9) / 0.5) ** 2


def test_extract_profile_bundle_surfaces():
    b = extract_profile_bundle(_FakeEq(), midplane_R=[0.9, 1.15, 1.9])
    assert b["ok"]
    assert len(b["q"]) == len(Q_PSIN_NODES)
    assert b["psi_axis_Wb_per_rad"] == 0.1
    assert b["psi_bndry_Wb_per_rad"] == -0.1
    assert b["fvac_Tm"] == 3.0
    assert b["r_axis_m"] == 0.9
    assert b["method_table"]["bvac_at_raxis"] == "eq.fvac() / eq.Rmagnetic()"
    mp = b["midplane"]
    assert mp is not None
    assert mp["inside_lcfs"] == [True, True, False]
    assert any("Z=0" in n for n in b["notes"])


def test_extract_profile_bundle_none_eq_is_honest():
    b = extract_profile_bundle(None)
    assert not b["ok"]
    assert "no_equilibrium_object" in b["notes"]


def test_extract_profile_bundle_partial_failure_keeps_fields():
    class Broken:
        def q(self, psin):
            raise RuntimeError("boom")

        def pressure(self, psin):
            return np.ones_like(np.asarray(psin, dtype=float))

        def pprime(self, psin):
            return np.ones_like(np.asarray(psin, dtype=float))

        psi_axis = 0.1
        psi_bndry = -0.1

    b = extract_profile_bundle(Broken())
    assert not b["ok"]
    assert "boom" in b["errors"]["q"]
    assert b["p_Pa"] is not None  # other surfaces survive


# --------------------------------------------------------------------------
# writer
# --------------------------------------------------------------------------
def test_write_profile_compare_files(tmp_path):
    ds, scalars, lcfs, meta = _synthetic_equilibrium()
    arch = extract_archive_profiles(ds, 1, lcfs=lcfs, scalars=scalars)
    rep = build_profile_compare(
        shot=7,
        t_efit=0.2,
        archive=arch,
        bundle=_bundle_from_synthetic(meta),
        thomson=None,
        fg_scalars=None,
        archive_scalars=scalars,
    )
    files = write_profile_compare(tmp_path, rep, shot=7)
    assert (tmp_path / "profile_compare.json").is_file()
    assert (tmp_path / "profile_compare.csv").is_file()
    back = json.loads((tmp_path / "profile_compare.json").read_text(encoding="utf-8"))
    assert back["shot"] == 7
    assert len(back["rows"]) == 4
    assert len(files) == 2
