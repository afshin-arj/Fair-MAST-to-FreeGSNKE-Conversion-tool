"""ADR-002: compare FreeGSNKE reconstruction to FAIR-MAST EFIT++ equilibrium archive.

Windows-friendly: reads Level-2 ``equilibrium`` Zarr (EFIT++ products), never runs efit-ai Fortran.
Honest labels only — FreeGSNKE vs FAIR-MAST EFIT++ archive.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _HAS_MPL = True
except Exception:  # pragma: no cover
    _HAS_MPL = False

try:
    import xarray as xr

    _HAS_XR = True
except Exception:  # pragma: no cover
    xr = None  # type: ignore
    _HAS_XR = False


class EfitCompareError(ValueError):
    pass


@dataclass(frozen=True)
class EfitCompareAuthority:
    authority_name: str = "efit_compare"
    authority_version: str = "1.7"
    source: str = "fairmast_level2_equilibrium"
    label: str = "FAIR-MAST EFIT++ archive (not efit-ai Fortran)"
    tokamark_reference: str = "https://github.com/UKAEA-IBM-STFC-Fusion-FMs/tokamark"
    fairmast_docs: str = "https://mastapp.site/level2-data.html"
    validation_reference: str = (
        "https://doi.org/10.1088/1402-4896/ada192 (Phys. Scr. 100 025608, 2025); "
        "preprint arXiv:2407.12432"
    )
    compare_mode: str = "both"
    enable_forward_replay: bool = True
    require_forward_replay: bool = False
    current_source: str = "measured_pf_at_compare_time"
    psi_convention: str = "Wb_per_2pi"
    equilibrium_group: str = "equilibrium"
    output_relpath: str = "04_efit_compare"
    fail_closed_if_missing: bool = False
    shape_scalars: Tuple[str, ...] = (
        "elongation",
        "elongation_axis",
        "triangularity_upper",
        "triangularity_lower",
        "minor_radius",
        "magnetic_axis_r",
        "magnetic_axis_z",
        "x_point_r",
        "x_point_z",
        "q95",
        "q_axis",
        "beta_tor",
        "beta_tor_normal",
        "beta_pol",
        "li",
        "wmhd",
        "bvac_rmag",
        # v1.7: confinement R0 = LCFS midplane centre (rpsi100_in/out)
        "rpsi100_in",
        "rpsi100_out",
    )
    lcfs_vars: Tuple[str, ...] = ("lcfs_r", "lcfs_z")
    psi_var: str = "psi"
    time_policy: str = "nearest_to_window_midpoint"
    write_side_by_side_gif: bool = True
    side_by_side_n_frames: int = 16
    side_by_side_fps: float = 2.0
    # v1.5: profile-level compare (A4)
    profile_compare_enabled: bool = True
    thomson_group: str = "thomson_scattering"
    thomson_channel_z_policy: str = "assume_midplane_z0_unverified"
    ffprime_mode: str = "shape_only"
    troyon_g: float = 3.5
    # v1.7: confinement H-factor (item 4) — tau_E + IPB98(y,2)
    confinement_enabled: bool = True
    ipb98y2_coeffs: Tuple[float, ...] = (0.0562, 0.93, 0.15, -0.69, 0.41, 1.97, 0.19)
    confinement_transient_dwdt_frac: float = 0.5
    ipb98y2_reference: str = (
        "IPB98(y,2): ITER Physics Basis, Nucl. Fusion 39 (1999) 2175, Eq. (11)"
    )
    confinement_ne_policy: str = "line_average_as_volume_average_proxy"
    confinement_w_policy: str = "thermal_primary_diamagnetic_reported"
    confinement_r0_policy: str = "lcfs_midplane_mean"
    notes: str = (
        "ADR-002/v1.2. Prefer forward_replay scorecard when profile_trajectory is ok: "
        "measured PF + EFIT-fitted profiles → FreeGSNKE forward vs archive shapes. "
        "Falls back to reconstruction_vs_archive. Optional side-by-side GIF. "
        "v1.4: extract q_axis (archive q0) and beta_tor_normal (ITER beta_N = "
        "100*beta_tor*a*B0/Ip); beta_normal was a name mismatch — the zarr never "
        "carries it (declared in missing_vars). "
        "v1.5: profile-level compare (q/p/p'/FF' FG vs archive at t_efit), Thomson "
        "p_e pressure-source audit, li-beta_N diagram. q is EFM_Q(R) on the z=0 "
        "chord (mapped to psiN via psi(R,0) between psi=psi_b crossings, both "
        "branches kept); pprime/ffprime are psiN-native. FF' shape-only (archive "
        "units attr truncated). Thomson channel Z not published — Z=0 assumed "
        "(unverified). Archive carries no sigma arrays — deltas have no error bars. "
        "Troyon g=3.5 declared, not fitted. "
        "v1.6: bvac_rmag (archive EFM_BVAC_RMAG) added to shape_scalars as the "
        "Troyon beta_N limit source B0 — it existed in the zarr but was never "
        "declared, so the limit came out null. "
        "v1.7: confinement H-factor (item 4). tau_E = W/(P_ohm+P_nbi-dW/dt) on "
        "the analysis window; H98y2 from the published IPB98(y,2) scaling with "
        "declared coefficients (ipb98y2_coeffs) and citation (ipb98y2_reference). "
        "P_nbi = summary/power_nbi (UDA ANB_TOT_SUM_POWER); shots without it get "
        "a structured blocked_missing_aux_power null — P_aux is never invented. "
        "ne policy: line-average as volume-average proxy; R0 = "
        "(rpsi100_in+rpsi100_out)/2 (rpsi100_* added to shape_scalars); W "
        "convention: thermal sum(p*dV) primary, archive wmhd (diamagnetic, "
        "includes fast ions) reported alongside."
    )

    def validate(self) -> None:
        if self.source != "fairmast_level2_equilibrium":
            raise EfitCompareError(
                f"unsupported source {self.source!r} "
                "(v1 only fairmast_level2_equilibrium; efit-ai Fortran is out of scope)"
            )
        if self.equilibrium_group != "equilibrium":
            raise EfitCompareError(
                f"equilibrium_group must be 'equilibrium' (got {self.equilibrium_group!r})"
            )
        if self.time_policy != "nearest_to_window_midpoint":
            raise EfitCompareError(
                f"unsupported time_policy {self.time_policy!r} "
                "(v1: nearest_to_window_midpoint)"
            )
        allowed = {
            "reconstruction_vs_archive",
            "forward_replay",
            "both",
        }
        if self.compare_mode not in allowed:
            raise EfitCompareError(
                f"unsupported compare_mode {self.compare_mode!r} "
                f"(allowed: {sorted(allowed)})"
            )
        if self.current_source != "measured_pf_at_compare_time":
            raise EfitCompareError(
                f"unsupported current_source {self.current_source!r} "
                "(v1.2: measured_pf_at_compare_time — FAIR-MAST pf_active via coil_map)"
            )
        if self.psi_convention != "Wb_per_2pi":
            raise EfitCompareError(
                f"unsupported psi_convention {self.psi_convention!r} "
                "(declare Wb_per_2pi per FreeGSNKE/EFIT++ / arXiv:2407.12432)"
            )
        if not str(self.output_relpath).strip():
            raise EfitCompareError("output_relpath required")
        if not self.shape_scalars:
            raise EfitCompareError("shape_scalars must be non-empty (declare which EFIT fields to export)")
        if not str(self.validation_reference).strip():
            raise EfitCompareError(
                "validation_reference required (cite Phys. Scr. 100 025608, 2025 / arXiv:2407.12432 or successor)"
            )
        # v1.5 profile compare
        if not str(self.thomson_group).strip():
            raise EfitCompareError("thomson_group required when profile compare is enabled")
        allowed_z = {"assume_midplane_z0_unverified"}
        if self.thomson_channel_z_policy not in allowed_z:
            raise EfitCompareError(
                f"unsupported thomson_channel_z_policy {self.thomson_channel_z_policy!r} "
                f"(allowed: {sorted(allowed_z)} — Level-2 publishes channel R only)"
            )
        if self.ffprime_mode != "shape_only":
            raise EfitCompareError(
                f"unsupported ffprime_mode {self.ffprime_mode!r} "
                "(v1.5: shape_only — archive units attr 'rad * T' is truncated metadata)"
            )
        if not (math.isfinite(self.troyon_g) and self.troyon_g > 0.0):
            raise EfitCompareError("troyon_g must be a positive finite declared constant")
        # v1.6: Troyon limit source B0 must be declared for the profile compare
        if self.profile_compare_enabled and "bvac_rmag" not in self.shape_scalars:
            raise EfitCompareError(
                "shape_scalars must declare 'bvac_rmag' (archive EFM_BVAC_RMAG) "
                "when profile compare is enabled — Troyon beta_N limit source B0"
            )
        # v1.7: confinement H-factor inputs must be declared
        if self.confinement_enabled:
            need = (
                "wmhd",
                "bvac_rmag",
                "minor_radius",
                "magnetic_axis_r",
                "magnetic_axis_z",
                "x_point_r",
                "x_point_z",
            )
            missing = [v for v in need if v not in self.shape_scalars]
            if missing:
                raise EfitCompareError(
                    f"shape_scalars missing confinement inputs: {missing} (v1.7)"
                )
            if self.confinement_r0_policy == "lcfs_midplane_mean" and not (
                "rpsi100_in" in self.shape_scalars
                and "rpsi100_out" in self.shape_scalars
            ):
                raise EfitCompareError(
                    "shape_scalars must declare 'rpsi100_in' and 'rpsi100_out' "
                    "for confinement_r0_policy=lcfs_midplane_mean (v1.7)"
                )
        if len(self.ipb98y2_coeffs) != 7 or not all(
            math.isfinite(float(c)) for c in self.ipb98y2_coeffs
        ):
            raise EfitCompareError(
                "ipb98y2_coeffs must be 7 finite numbers (C, Ip, Bt, P, ne, R, eps)"
            )
        if not (math.isfinite(float(self.ipb98y2_coeffs[0])) and self.ipb98y2_coeffs[0] > 0):
            raise EfitCompareError("ipb98y2_coeffs[0] (C) must be positive")
        if not (
            math.isfinite(self.confinement_transient_dwdt_frac)
            and self.confinement_transient_dwdt_frac > 0.0
        ):
            raise EfitCompareError(
                "confinement_transient_dwdt_frac must be a positive finite fraction"
            )
        if not str(self.ipb98y2_reference).strip():
            raise EfitCompareError(
                "ipb98y2_reference required (cite the published scaling)"
            )
        allowed_ne = {"line_average_as_volume_average_proxy"}
        if self.confinement_ne_policy not in allowed_ne:
            raise EfitCompareError(
                f"unsupported confinement_ne_policy {self.confinement_ne_policy!r} "
                f"(allowed: {sorted(allowed_ne)})"
            )
        allowed_w = {"thermal_primary_diamagnetic_reported"}
        if self.confinement_w_policy not in allowed_w:
            raise EfitCompareError(
                f"unsupported confinement_w_policy {self.confinement_w_policy!r} "
                f"(allowed: {sorted(allowed_w)})"
            )
        allowed_r0 = {"lcfs_midplane_mean", "magnetic_axis_r"}
        if self.confinement_r0_policy not in allowed_r0:
            raise EfitCompareError(
                f"unsupported confinement_r0_policy {self.confinement_r0_policy!r} "
                f"(allowed: {sorted(allowed_r0)})"
            )

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["shape_scalars"] = list(self.shape_scalars)
        d["lcfs_vars"] = list(self.lcfs_vars)
        return d


def load_efit_compare_authority(path: Path) -> EfitCompareAuthority:
    if not path.exists():
        raise EfitCompareError(f"missing efit compare authority: {path}")
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise EfitCompareError("authority root must be an object")
    auth = EfitCompareAuthority(
        authority_name=str(obj.get("authority_name", "efit_compare")),
        authority_version=str(obj.get("authority_version", "1.1")),
        source=str(obj.get("source", "fairmast_level2_equilibrium")),
        label=str(obj.get("label", "FAIR-MAST EFIT++ archive (not efit-ai Fortran)")),
        tokamark_reference=str(
            obj.get(
                "tokamark_reference",
                "https://github.com/UKAEA-IBM-STFC-Fusion-FMs/tokamark",
            )
        ),
        fairmast_docs=str(obj.get("fairmast_docs", "https://mastapp.site/level2-data.html")),
        validation_reference=str(
            obj.get(
                "validation_reference",
                "https://doi.org/10.1088/1402-4896/ada192 (Phys. Scr. 100 025608, 2025); "
                "preprint arXiv:2407.12432",
            )
        ),
        compare_mode=str(obj.get("compare_mode", "both")),
        enable_forward_replay=bool(obj.get("enable_forward_replay", True)),
        require_forward_replay=bool(obj.get("require_forward_replay", False)),
        current_source=str(obj.get("current_source", "measured_pf_at_compare_time")),
        psi_convention=str(obj.get("psi_convention", "Wb_per_2pi")),
        equilibrium_group=str(obj.get("equilibrium_group", "equilibrium")),
        output_relpath=str(obj.get("output_relpath", "04_efit_compare")),
        fail_closed_if_missing=bool(obj.get("fail_closed_if_missing", False)),
        shape_scalars=tuple(obj.get("shape_scalars") or EfitCompareAuthority().shape_scalars),
        lcfs_vars=tuple(obj.get("lcfs_vars") or ("lcfs_r", "lcfs_z")),
        psi_var=str(obj.get("psi_var", "psi")),
        time_policy=str(obj.get("time_policy", "nearest_to_window_midpoint")),
        write_side_by_side_gif=bool(obj.get("write_side_by_side_gif", True)),
        side_by_side_n_frames=int(obj.get("side_by_side_n_frames", 16) or 16),
        side_by_side_fps=float(obj.get("side_by_side_fps", 2.0) or 2.0),
        profile_compare_enabled=bool(obj.get("profile_compare_enabled", True)),
        thomson_group=str(obj.get("thomson_group", "thomson_scattering")),
        thomson_channel_z_policy=str(
            obj.get("thomson_channel_z_policy", "assume_midplane_z0_unverified")
        ),
        ffprime_mode=str(obj.get("ffprime_mode", "shape_only")),
        troyon_g=float(obj.get("troyon_g", 3.5) or 3.5),
        confinement_enabled=bool(obj.get("confinement_enabled", True)),
        confinement_transient_dwdt_frac=float(
            obj.get("confinement_transient_dwdt_frac", 0.5) or 0.5
        ),
        ipb98y2_coeffs=tuple(
            float(c)
            for c in (
                obj.get("ipb98y2_coeffs")
                or EfitCompareAuthority().ipb98y2_coeffs
            )
        ),
        ipb98y2_reference=str(
            obj.get(
                "ipb98y2_reference",
                EfitCompareAuthority().ipb98y2_reference,
            )
        ),
        confinement_ne_policy=str(
            obj.get(
                "confinement_ne_policy",
                EfitCompareAuthority().confinement_ne_policy,
            )
        ),
        confinement_w_policy=str(
            obj.get(
                "confinement_w_policy",
                EfitCompareAuthority().confinement_w_policy,
            )
        ),
        confinement_r0_policy=str(
            obj.get(
                "confinement_r0_policy",
                EfitCompareAuthority().confinement_r0_policy,
            )
        ),
        notes=str(obj.get("notes", EfitCompareAuthority().notes)),
    )
    auth.validate()
    return auth


def write_efit_compare_authority(inputs_dir: Path, auth: EfitCompareAuthority) -> Path:
    auth.validate()
    out_dir = Path(inputs_dir) / "efit_compare_authority"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "efit_compare_authority.json"
    path.write_text(json.dumps(auth.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


@dataclass
class EfitCompareReport:
    ok: bool = False
    output_dir: str = ""
    label: str = ""
    compare_mode: str = "reconstruction_vs_archive"
    psi_convention: str = "Wb_per_2pi"
    equilibrium_path: str = ""
    t_query: Optional[float] = None
    t_efit: Optional[float] = None
    t_freegsnke: Optional[float] = None
    time_align_note: str = ""
    files_written: List[str] = field(default_factory=list)
    plots_written: List[str] = field(default_factory=list)
    available_vars: List[str] = field(default_factory=list)
    missing_vars: List[str] = field(default_factory=list)
    freegsnke_boundary_available: bool = False
    forward_replay: Optional[Dict[str, Any]] = None
    scorecard_source: str = "reconstruction"
    shape_scorecard: Optional[Dict[str, Any]] = None
    physics_flags: Optional[Dict[str, Any]] = None
    profile_compare: Optional[Dict[str, Any]] = None
    stall_attribution: Optional[Dict[str, Any]] = None
    confinement: Optional[Dict[str, Any]] = None
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    fix_hint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _rel(root: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except Exception:
        return str(path).replace("\\", "/")


def _load_window_mid(run_dir: Path) -> Optional[float]:
    for rel in ("inputs/window.json", "01_summary/SUMMARY.json"):
        p = Path(run_dir) / rel
        if not p.exists():
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if "t_start" in obj and "t_end" in obj:
            return 0.5 * (float(obj["t_start"]) + float(obj["t_end"]))
        w = obj.get("window") or {}
        if "t_start" in w and "t_end" in w:
            return 0.5 * (float(w["t_start"]) + float(w["t_end"]))
    return None


def _load_window_bounds(run_dir: Path) -> Optional[Tuple[float, float]]:
    """``(t_start, t_end)`` of the analysis window, or ``None`` (v1.7: confinement)."""
    for rel in ("inputs/window.json", "01_summary/SUMMARY.json"):
        p = Path(run_dir) / rel
        if not p.exists():
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for cand in (obj, obj.get("window") or {}):
            if isinstance(cand, dict) and "t_start" in cand and "t_end" in cand:
                return (float(cand["t_start"]), float(cand["t_end"]))
    return None


def load_greenwald_fraction(
    cache_dir: Path, t_s: Optional[float], *, summary_group: str = "summary"
) -> Optional[Dict[str, Any]]:
    """Line-average / Greenwald density from FAIR-MAST L2 ``summary`` (ESM pair).

    ``fraction = line_average_n_e / greenwald_density`` — both UKAEA-published
    channels (units m^-3), so no chord geometry or Ip model is invented here.

    Returns ``None`` when the group, the channels, or a finite positive pair
    are absent — the caller then declares the Greenwald fraction UNMEASURED
    (never a silent 0). Nearest-valid-sample policy matches the scorecard
    ``nearest_to_window_midpoint`` time alignment.
    """
    if not _HAS_XR:
        return None
    zpath = Path(cache_dir) / f"{summary_group}.zarr"
    if not zpath.is_dir():
        return None
    try:
        ds = xr.open_zarr(zpath, consolidated=False)
    except Exception:
        return None
    try:
        if "line_average_n_e" not in ds or "greenwald_density" not in ds:
            return None
        t: Optional[np.ndarray] = None
        if "time" in ds.coords:
            t = np.asarray(ds.coords["time"].values, dtype=float)
        else:
            for d in ds["line_average_n_e"].dims:
                if "time" in str(d).lower():
                    t = np.arange(int(ds.sizes[d]), dtype=float)
                    break
        if t is None:
            return None
        ne = np.asarray(ds["line_average_n_e"].values, dtype=float).ravel()
        ng = np.asarray(ds["greenwald_density"].values, dtype=float).ravel()
        n = min(t.size, ne.size, ng.size)
        t, ne, ng = t[:n], ne[:n], ng[:n]
        valid = np.isfinite(ne) & np.isfinite(ng) & (ng > 0.0)
        if not np.any(valid):
            return None
        if t_s is None:
            idx = int(np.argmax(valid))
        else:
            cand = np.where(valid)[0]
            idx = int(cand[int(np.argmin(np.abs(t[cand] - float(t_s))))])
        ne_v, ng_v = float(ne[idx]), float(ng[idx])
        return {
            "ok": True,
            "fraction": ne_v / ng_v,
            "line_average_n_e": ne_v,
            "greenwald_density": ng_v,
            "t_s": float(t[idx]),
            "channel": f"{summary_group}.line_average_n_e / {summary_group}.greenwald_density",
            "source": "FAIR-MAST Level-2 summary (ESM_NE_BAR / ESM_N_GREENWALD)",
        }
    except Exception:
        return None
    finally:
        try:
            ds.close()
        except Exception:
            pass


def _open_equilibrium(cache_dir: Path, group: str = "equilibrium") -> Any:
    if not _HAS_XR:
        raise EfitCompareError(
            "xarray/zarr required to read FAIR-MAST equilibrium "
            "(pip install 'mast-freegsnke-pipeline[zarr]' or see requirements.txt)"
        )
    zpath = Path(cache_dir) / f"{group}.zarr"
    if not zpath.is_dir():
        raise FileNotFoundError(
            f"missing {zpath}: download optional group '{group}' "
            "(configs/default.json optional_groups / compare_efit_archive)"
        )
    return xr.open_zarr(zpath, consolidated=False)


def _time_coord(ds: Any) -> np.ndarray:
    for name in ("time", "time_equilibrium", "t"):
        if name in ds.coords or name in ds.dims:
            return np.asarray(ds[name].values, dtype=float)
    raise EfitCompareError("equilibrium dataset has no recognizable time coordinate")


def _nearest_index(times: np.ndarray, t_query: float) -> int:
    finite = np.isfinite(times)
    if not finite.any():
        raise EfitCompareError("equilibrium time coordinate has no finite samples")
    t = times.copy()
    t[~finite] = np.nan
    return int(np.nanargmin(np.abs(t - float(t_query))))


def _series_1d(ds: Any, name: str) -> Optional[np.ndarray]:
    if name not in ds:
        return None
    da = ds[name]
    vals = np.asarray(da.values)
    # Prefer (time,) or squeeze leading dims leaving time last
    if vals.ndim == 1:
        return vals.astype(float)
    if vals.ndim >= 2 and "time" in getattr(da, "dims", ()):
        # take first index of non-time dims for overview timeseries
        idx = []
        for d in da.dims:
            if d == "time":
                idx.append(slice(None))
            else:
                idx.append(0)
        return np.asarray(da.values[tuple(idx)], dtype=float).reshape(-1)
    return vals.reshape(vals.shape[0], -1)[:, 0].astype(float)


def _extract_lcfs_at(ds: Any, idx: int, r_name: str, z_name: str) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    if r_name not in ds or z_name not in ds:
        return None
    da_r = ds[r_name]
    da_z = ds[z_name]
    r = np.asarray(da_r.values)
    z = np.asarray(da_z.values)
    dims = list(getattr(da_r, "dims", ()))
    # Prefer explicit time axis when present
    if r.ndim == 2 and "time" in dims:
        t_axis = dims.index("time")
        rr = np.take(r, idx, axis=t_axis)
        zz = np.take(z, idx, axis=t_axis)
    elif r.ndim == 2:
        # Default: axis 0 is time when it matches a plausible time length
        n0, n1 = int(r.shape[0]), int(r.shape[1])
        if n0 >= 2 and n0 <= max(64, n1):
            rr, zz = r[idx], z[idx]
        else:
            rr, zz = r[:, idx], z[:, idx]
    elif r.ndim == 1:
        rr, zz = r, z
    else:
        rr = r.reshape(r.shape[0], -1)[idx]
        zz = z.reshape(z.shape[0], -1)[idx]
    rr = np.asarray(rr, dtype=float).ravel()
    zz = np.asarray(zz, dtype=float).ravel()
    m = np.isfinite(rr) & np.isfinite(zz)
    if m.sum() < 3:
        return None
    return rr[m], zz[m]


def _extract_psi_at(ds: Any, idx: int, psi_name: str) -> Optional[Dict[str, Any]]:
    if psi_name not in ds:
        return None
    da = ds[psi_name]
    vals = np.asarray(da.values)
    dims = list(getattr(da, "dims", []))
    # Expect something like (time, R, Z) or (time, i, j)
    if vals.ndim < 2:
        return None
    if "time" in dims:
        t_axis = dims.index("time")
        psi2d = np.take(vals, idx, axis=t_axis)
        other = [d for d in dims if d != "time"]
    else:
        psi2d = vals[idx] if vals.shape[0] > idx else vals[0]
        other = [f"dim{i}" for i in range(psi2d.ndim)]
    psi2d = np.asarray(psi2d, dtype=float)
    if psi2d.ndim != 2:
        return None
    r_coord = z_coord = None
    for cand in ("major_radius", "R", "r", "dim_R"):
        if cand in ds.coords or cand in ds:
            r_coord = np.asarray(ds[cand].values, dtype=float).ravel()
            break
    for cand in ("height", "Z", "z", "dim_Z"):
        if cand in ds.coords or cand in ds:
            z_coord = np.asarray(ds[cand].values, dtype=float).ravel()
            break
    return {
        "psi": psi2d,
        "r": r_coord,
        "z": z_coord,
        "dims": other,
    }


def _try_freegsnke_products(
    run_dir: Path,
    *,
    t_compare: Optional[float] = None,
) -> Tuple[
    Optional[Tuple[np.ndarray, np.ndarray]],
    Optional[Dict[str, Any]],
    Optional[float],
    List[str],
]:
    """Best-effort LCFS + shape targets from FreeGSNKE dumps / CSVs — never invent.

    Prefer multi-time LCFS nearest to ``t_compare`` when a timeseries exists.
    Returns ``(boundary, shape, t_freegsnke, notes)``.
    """
    from .freegsnke_lcfs import (
        freegsnke_lcfs_csv_candidates,
        freegsnke_t0_from_run,
        lcfs_at_time_from_timeseries,
        lcfs_from_dump_dict,
        load_inverse_dump,
        read_lcfs_csv,
    )
    from .shape_scorecard import extract_freegsnke_shape_targets, shape_from_lcfs_polyline

    boundary: Optional[Tuple[np.ndarray, np.ndarray]] = None
    shape: Optional[Dict[str, Any]] = None
    t_fg: Optional[float] = None
    notes: List[str] = []

    if t_compare is not None:
        ts = lcfs_at_time_from_timeseries(Path(run_dir), float(t_compare))
        if ts is not None:
            boundary, t_fg, src = ts
            notes.append(f"freegsnke_lcfs_timeseries_nearest_to_t_compare:{src}")

    if boundary is None:
        for p in freegsnke_lcfs_csv_candidates(Path(run_dir)):
            if not p.is_file():
                continue
            got = read_lcfs_csv(p)
            if got is not None:
                boundary = got
                notes.append(f"freegsnke_lcfs_csv:{p.as_posix()}")
                break

    dump = load_inverse_dump(Path(run_dir))
    if boundary is None and dump is not None:
        boundary = lcfs_from_dump_dict(dump)
        if boundary is not None:
            notes.append("freegsnke_lcfs_from_inverse_dump")

    if t_fg is None:
        t_fg = freegsnke_t0_from_run(Path(run_dir))

    for dump_name in ("inverse_dump.pkl", "forward_dump.pkl"):
        dump_path = Path(run_dir) / dump_name
        if not dump_path.exists():
            continue
        try:
            import pickle

            obj = pickle.loads(dump_path.read_bytes())
        except Exception:
            continue
        eq = None
        if isinstance(obj, dict):
            if boundary is None:
                boundary = lcfs_from_dump_dict(obj)
            eq = obj.get("eq") or obj.get("equilibrium") or obj.get("tokamak")
            if eq is None and "equilibria" in obj and isinstance(obj["equilibria"], list) and obj["equilibria"]:
                eq = obj["equilibria"][0]
            if shape is None:
                ax_r = obj.get("magnetic_axis_r")
                ax_z = obj.get("magnetic_axis_z")
                if ax_r is not None or ax_z is not None:
                    shape = {
                        "magnetic_axis_r": float(ax_r) if ax_r is not None else None,
                        "magnetic_axis_z": float(ax_z) if ax_z is not None else None,
                        "x_point_r": obj.get("x_point_r"),
                        "x_point_z": obj.get("x_point_z"),
                        "R_in_m": obj.get("R_in_m"),
                        "R_out_m": obj.get("R_out_m"),
                        "notes": ["shape_from_inverse_dump_scalars"],
                    }
        else:
            eq = getattr(obj, "eq", None) or obj
        if eq is None:
            if shape is not None:
                break
            continue
        try:
            shape = extract_freegsnke_shape_targets(eq)
            notes.append(f"freegsnke_shape_from_eq:{dump_name}")
        except Exception:
            pass
        if boundary is None:
            r = getattr(eq, "rboundary", None) or getattr(eq, "Rbound", None)
            z = getattr(eq, "zboundary", None) or getattr(eq, "Zbound", None)
            if r is not None and z is not None:
                rr = np.asarray(r, dtype=float).ravel()
                zz = np.asarray(z, dtype=float).ravel()
                m = np.isfinite(rr) & np.isfinite(zz)
                if int(m.sum()) >= 3:
                    boundary = (rr[m], zz[m])
        if boundary is not None or shape is not None:
            break

    if boundary is not None and (shape is None or shape.get("R_in_m") is None):
        z_ref = None
        if shape and shape.get("magnetic_axis_z") is not None:
            z_ref = shape.get("magnetic_axis_z")
        filled = shape_from_lcfs_polyline(boundary[0], boundary[1], z_ref=z_ref)
        if shape is None:
            shape = filled
        else:
            if shape.get("R_in_m") is None:
                shape["R_in_m"] = filled.get("R_in_m")
            if shape.get("R_out_m") is None:
                shape["R_out_m"] = filled.get("R_out_m")
            notes2 = list(shape.get("notes") or [])
            notes2.extend(filled.get("notes") or [])
            shape["notes"] = notes2
        notes.append("freegsnke_midplane_from_lcfs_polyline")

    return boundary, shape, t_fg, notes


def run_efit_compare(
    run_dir: Path,
    *,
    shot: int,
    cache_dir: Path,
    auth: EfitCompareAuthority,
    freegsnke_python: Optional[str] = None,
    machine_dir: Optional[Path] = None,
    repo_root: Optional[Path] = None,
) -> EfitCompareReport:
    """Extract EFIT++ archive products and compare to FreeGSNKE when possible."""
    run_dir = Path(run_dir)
    out = run_dir / auth.output_relpath
    out.mkdir(parents=True, exist_ok=True)
    report = EfitCompareReport(
        output_dir=_rel(run_dir, out),
        label=auth.label,
        compare_mode=auth.compare_mode,
        psi_convention=auth.psi_convention,
    )

    readme = "\n".join(
        [
            f"Shot {shot} — FreeGSNKE vs FAIR-MAST EFIT++ archive",
            "=" * 56,
            "",
            "This folder does NOT run efit-ai / Py-EFIT.",
            "Source: FAIR-MAST Level-2 group `equilibrium` (EFIT++ derived).",
            f"Compare mode: {auth.compare_mode}",
            f"ψ convention: {auth.psi_convention} (Wb/2π)",
            f"Metrics family: {auth.validation_reference}",
            f"TokaMark reference: {auth.tokamark_reference}",
            f"Docs: {auth.fairmast_docs}",
            "",
            "Start with COMPARE.md, shape_scorecard.csv, and plots/.",
            "",
        ]
    )
    (out / "README.txt").write_text(readme, encoding="utf-8")
    report.files_written.append(_rel(run_dir, out / "README.txt"))

    t_query = _load_window_mid(run_dir)
    report.t_query = t_query
    if t_query is None:
        report.warnings.append("window_midpoint_unavailable: using first finite EFIT time")

    try:
        ds = _open_equilibrium(cache_dir, auth.equilibrium_group)
    except FileNotFoundError as e:
        report.errors.append(str(e))
        report.fix_hint = (
            "Ensure optional_groups includes 'equilibrium' and re-run download, "
            "or disable compare_efit_archive."
        )
        (out / "COMPARE.json").write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
        report.files_written.append(_rel(run_dir, out / "COMPARE.json"))
        return report
    except EfitCompareError as e:
        report.errors.append(str(e))
        report.fix_hint = str(e)
        (out / "COMPARE.json").write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
        report.files_written.append(_rel(run_dir, out / "COMPARE.json"))
        return report

    report.equilibrium_path = str(Path(cache_dir) / f"{auth.equilibrium_group}.zarr")
    report.available_vars = sorted(str(v) for v in ds.data_vars)

    try:
        times = _time_coord(ds)
    except EfitCompareError as e:
        report.errors.append(str(e))
        ds.close()
        (out / "COMPARE.json").write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
        return report

    if t_query is None:
        finite = np.where(np.isfinite(times))[0]
        idx = int(finite[0]) if len(finite) else 0
        t_query = float(times[idx]) if len(times) else 0.0
        report.t_query = t_query
    else:
        idx = _nearest_index(times, t_query)
    report.t_efit = float(times[idx]) if idx < len(times) else None

    # Align scorecard time: window-mid EFIT vs FreeGSNKE inverse t0 was a major
    # false-divergence source. Prefer FG timeseries @ window mid; else snap EFIT
    # to FreeGSNKE t0 when only a single-time LCFS exists.
    from .freegsnke_lcfs import freegsnke_lcfs_timeseries_candidates, freegsnke_t0_from_run

    t_fg_probe = freegsnke_t0_from_run(run_dir)
    has_fg_timeseries = any(p.is_file() for p in freegsnke_lcfs_timeseries_candidates(run_dir))
    if has_fg_timeseries:
        report.time_align_note = (
            "efit_at_window_midpoint_freegsnke_lcfs_timeseries_nearest"
        )
    elif t_fg_probe is not None and report.t_efit is not None:
        idx = _nearest_index(times, float(t_fg_probe))
        report.t_efit = float(times[idx]) if idx < len(times) else report.t_efit
        report.time_align_note = (
            "scorecard_efit_nearest_to_freegsnke_t0_not_window_mid"
        )
        report.warnings.append(report.time_align_note)
        report.warnings.append(
            f"freegsnke_t0={float(t_fg_probe):.6f}s window_mid_query={float(t_query):.6f}s"
        )
    else:
        report.time_align_note = "efit_at_window_midpoint_freegsnke_time_unknown"

    # Shape scalar timeseries CSV
    scalar_cols: Dict[str, np.ndarray] = {"time": times}
    for name in auth.shape_scalars:
        s = _series_1d(ds, name)
        if s is None:
            report.missing_vars.append(name)
            continue
        if len(s) != len(times):
            report.warnings.append(f"length_mismatch:{name}:{len(s)}!={len(times)}")
            # pad / trim carefully
            n = min(len(s), len(times))
            s2 = np.full(len(times), np.nan, dtype=float)
            s2[:n] = s[:n]
            scalar_cols[name] = s2
        else:
            scalar_cols[name] = s
    scalars_path = out / "efit_shape_timeseries.csv"
    pd.DataFrame(scalar_cols).to_csv(scalars_path, index=False)
    report.files_written.append(_rel(run_dir, scalars_path))

    # Snapshot at nearest time
    snap: Dict[str, Any] = {
        "shot": int(shot),
        "t_query_s": report.t_query,
        "t_efit_s": report.t_efit,
        "time_index": idx,
        "label": auth.label,
        "scalars": {},
    }
    for name in auth.shape_scalars:
        if name in scalar_cols and name != "time":
            v = float(scalar_cols[name][idx]) if idx < len(scalar_cols[name]) else float("nan")
            snap["scalars"][name] = v if math.isfinite(v) else None
    snap_path = out / "efit_snapshot.json"
    snap_path.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")
    report.files_written.append(_rel(run_dir, snap_path))

    # LCFS
    lcfs = None
    if len(auth.lcfs_vars) >= 2:
        lcfs = _extract_lcfs_at(ds, idx, auth.lcfs_vars[0], auth.lcfs_vars[1])
    if lcfs is None:
        report.missing_vars.append("lcfs_r/lcfs_z")
        report.warnings.append("efit_lcfs_unavailable_at_selected_time")
    else:
        rr, zz = lcfs
        lcfs_csv = out / "efit_lcfs.csv"
        pd.DataFrame({"R": rr, "Z": zz}).to_csv(lcfs_csv, index=False)
        report.files_written.append(_rel(run_dir, lcfs_csv))

    # Psi map (optional)
    psi_pack = _extract_psi_at(ds, idx, auth.psi_var)
    if psi_pack is None:
        report.missing_vars.append(auth.psi_var)
    else:
        npz_path = out / "efit_psi.npz"
        save_kw: Dict[str, Any] = {"psi": psi_pack["psi"]}
        if psi_pack.get("r") is not None:
            save_kw["R"] = psi_pack["r"]
        if psi_pack.get("z") is not None:
            save_kw["Z"] = psi_pack["z"]
        np.savez_compressed(npz_path, **save_kw)
        report.files_written.append(_rel(run_dir, npz_path))

    # FreeGSNKE boundary + shape targets (time-aligned reconstruction products)
    t_cmp = report.t_efit if report.t_efit is not None else t_query
    fg_recon, fg_shape_recon, t_fg, fg_notes = _try_freegsnke_products(
        run_dir, t_compare=t_cmp
    )
    if fg_recon is None:
        try:
            from .freegsnke_lcfs import recover_lcfs_via_freegsnke_venv

            ma = Path(machine_dir) if machine_dir is not None else None
            if ma is None:
                for cand in (
                    Path(run_dir) / "inputs" / "machine_authority",
                    Path(run_dir).resolve().parents[1] / "machine_authority",
                    Path(__file__).resolve().parents[2] / "machine_authority",
                ):
                    if (cand / "active_coils.pickle").is_file():
                        ma = cand
                        break
            if ma is not None:
                rec = recover_lcfs_via_freegsnke_venv(
                    run_dir,
                    machine_dir=ma,
                    freegsnke_python=freegsnke_python,
                    repo_root=repo_root,
                )
                if rec.get("ok"):
                    report.warnings.append("freegsnke_lcfs_recovered_from_inverse_dump")
                    fg_recon, fg_shape_recon, t_fg, fg_notes = _try_freegsnke_products(
                        run_dir, t_compare=t_cmp
                    )
                else:
                    report.warnings.append(
                        "freegsnke_lcfs_recover_failed:"
                        + ",".join(str(x) for x in (rec.get("errors") or [])[:2])
                    )
        except Exception as e:
            report.warnings.append(f"freegsnke_lcfs_recover_exception:{type(e).__name__}:{e}")
    for n in fg_notes:
        report.warnings.append(n)

    # ADR-002 v1.2: preferred scorecard = forward_replay (measured PF + EFIT profiles)
    fg = fg_recon
    fg_shape = fg_shape_recon
    scorecard_mode = "reconstruction_vs_archive"
    report.scorecard_source = "reconstruction"
    fwd_phys: Optional[Dict[str, Any]] = None
    fwd_closure: Optional[Dict[str, Any]] = None
    fwd_drive_mode: Optional[str] = None
    fwd_bundle: Optional[Dict[str, Any]] = None

    # A4: Thomson channel R for the profile bundle's midplane mapping (Z=0
    # assumed — declared in profile_compare notes and the authority).
    from .profile_compare import load_thomson_at_time

    thom = load_thomson_at_time(cache_dir, t_cmp)
    if not thom.get("ok"):
        report.warnings.append(
            "thomson_unavailable:"
            + ",".join(f"{k}={v}" for k, v in (thom.get("errors") or {}).items())[:200]
        )

    want_fwd = bool(getattr(auth, "enable_forward_replay", True)) and auth.compare_mode in (
        "forward_replay",
        "both",
    )
    if want_fwd:
        try:
            from .efit_forward_replay import run_efit_forward_replay

            ma = Path(machine_dir) if machine_dir is not None else None
            if ma is None:
                for cand in (
                    Path(run_dir) / "inputs" / "machine_authority",
                    Path(run_dir).resolve().parents[1] / "machine_authority",
                    Path(__file__).resolve().parents[2] / "machine_authority",
                ):
                    if (cand / "active_coils.pickle").is_file():
                        ma = cand
                        break
            if ma is None:
                fwd = {
                    "ok": False,
                    "status": "skipped_missing_machine_dir",
                    "errors": ["machine_dir required for forward_replay"],
                }
            else:
                fwd = run_efit_forward_replay(
                    run_dir=run_dir,
                    t_s=float(t_cmp) if t_cmp is not None else float(t_fg or 0.0),
                    machine_dir=ma,
                    freegsnke_python=freegsnke_python,
                    repo_root=repo_root,
                    out_dir=out / "forward_replay",
                    profile_samples_R=(thom.get("R_m") if thom.get("ok") else None),
                )
            report.forward_replay = {
                k: v
                for k, v in fwd.items()
                if k not in ("lcfs", "freegsnke_shape", "profile_bundle")
            }
            if isinstance(fwd.get("profile_bundle"), dict):
                fwd_bundle = fwd["profile_bundle"]
            if isinstance(fwd.get("physics_scalars"), dict):
                fwd_phys = fwd["physics_scalars"]
            if isinstance(fwd.get("ip_closure"), dict):
                fwd_closure = fwd["ip_closure"]
            if fwd.get("drive_mode"):
                fwd_drive_mode = str(fwd["drive_mode"])
            for frel in fwd.get("files") or []:
                try:
                    report.files_written.append(_rel(run_dir, Path(frel)))
                except Exception:
                    report.files_written.append(str(frel))
            if fwd.get("ok") and fwd.get("lcfs") is not None:
                fg = fwd["lcfs"]
                fg_shape = fwd.get("freegsnke_shape") or fg_shape
                t_fg = float(fwd.get("t_s")) if fwd.get("t_s") is not None else t_fg
                scorecard_mode = "forward_replay"
                report.scorecard_source = "forward_replay"
                report.warnings.append("scorecard_source=forward_replay")
            else:
                report.warnings.append(
                    "forward_replay_soft_skip:"
                    + str(fwd.get("status") or "failed")
                    + ":"
                    + ",".join(str(x) for x in (fwd.get("errors") or [])[:2])
                )
                if auth.compare_mode == "forward_replay" and bool(
                    getattr(auth, "require_forward_replay", False)
                ):
                    report.errors.append(
                        "forward_replay_required_but_unavailable:"
                        + str(fwd.get("status"))
                    )
                elif auth.compare_mode == "forward_replay":
                    report.warnings.append(
                        "forward_replay_unavailable_falling_back_disabled_by_mode"
                    )
        except Exception as e:
            report.warnings.append(f"forward_replay_exception:{type(e).__name__}:{e}")
            report.forward_replay = {"ok": False, "errors": [str(e)]}

    report.t_freegsnke = t_fg
    report.freegsnke_boundary_available = fg is not None
    report.compare_mode = auth.compare_mode
    report.psi_convention = auth.psi_convention
    snap["t_freegsnke_s"] = t_fg
    snap["time_align_note"] = report.time_align_note
    snap["scorecard_source"] = report.scorecard_source
    snap_path.write_text(json.dumps(snap, indent=2) + "\n", encoding="utf-8")

    from .shape_scorecard import build_shape_scorecard

    scorecard = build_shape_scorecard(
        efit_scalars=snap.get("scalars") or {},
        efit_lcfs=lcfs,
        freegsnke_lcfs=fg,
        freegsnke_shape=fg_shape,
        psi_convention=auth.psi_convention,
        compare_mode=scorecard_mode,
        validation_reference=auth.validation_reference,
        t_efit=report.t_efit,
        t_freegsnke=t_fg,
        time_align_note=report.time_align_note,
        freegsnke_physics=fwd_phys,
        ip_closure=fwd_closure,
        drive_mode=fwd_drive_mode,
    )
    report.shape_scorecard = scorecard
    score_path = out / "shape_scorecard.json"
    score_path.write_text(json.dumps(scorecard, indent=2) + "\n", encoding="utf-8")
    report.files_written.append(_rel(run_dir, score_path))
    # CSV rows for experts
    score_csv = out / "shape_scorecard.csv"
    pd.DataFrame(scorecard.get("rows") or []).to_csv(score_csv, index=False)
    report.files_written.append(_rel(run_dir, score_csv))

    # A3: report-only physics audit flags (never adjust the solve)
    from .physics_flags import evaluate_physics_flags

    density: Optional[Dict[str, Any]] = None
    try:
        density = load_greenwald_fraction(cache_dir, t_query)
    except Exception as e:  # pragma: no cover - defensive: reader is total
        report.warnings.append(f"greenwald_load_failed:{type(e).__name__}:{e}")

    report.physics_flags = evaluate_physics_flags(
        scalars=(fwd_phys or {}).get("scalars"),
        archive_scalars=snap.get("scalars") or {},
        ip_closure=fwd_closure,
        passive_status=None,  # resolved at certify where science_audit is read
        density=density,
    )
    flags_path = out / "physics_flags.json"
    flags_path.write_text(json.dumps(report.physics_flags, indent=2) + "\n", encoding="utf-8")
    report.files_written.append(_rel(run_dir, flags_path))

    # A4: profile-level compare + Thomson pressure-source audit + li-beta_N.
    pc_full_report: Optional[Dict[str, Any]] = None
    # plots dir must exist before the profile-compare block (it writes plots)
    plots_dir = out / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)
    try:
        from .profile_compare import (
            build_profile_compare,
            extract_archive_profiles,
            load_summary_ip,
            write_profile_compare,
            write_profile_plots,
        )

        if bool(getattr(auth, "profile_compare_enabled", True)):
            arch_scalars = dict(snap.get("scalars") or {})
            ip_sum = load_summary_ip(cache_dir, report.t_efit)
            if ip_sum is not None:
                arch_scalars["ip_summary_A"] = ip_sum
            thomson_pc: Optional[Dict[str, Any]] = dict(thom) if thom.get("ok") else None
            arch_prof = extract_archive_profiles(
                ds,
                idx,
                lcfs=lcfs,
                scalars=arch_scalars,
                midplane_R=(thom.get("R_m") if thom.get("ok") else None),
            )
            if thomson_pc is not None and arch_prof.get("midplane_psin") is not None:
                thomson_pc["psin"] = arch_prof["midplane_psin"]
            pc = build_profile_compare(
                shot=shot,
                t_efit=report.t_efit,
                archive=arch_prof,
                bundle=fwd_bundle,
                thomson=thomson_pc,
                fg_scalars=fwd_phys,
                archive_scalars=arch_scalars,
            )
            pc_full_report = pc
            for pf in write_profile_compare(out, pc, shot=shot):
                report.files_written.append(_rel(run_dir, Path(pf)))
            for pf in write_profile_plots(
                plots_dir,
                pc,
                shot=shot,
                arch=arch_prof,
                bundle=fwd_bundle,
                thomson=thomson_pc,
            ):
                report.plots_written.append(_rel(run_dir, Path(pf)))
            report.profile_compare = {
                "ok": pc.get("ok"),
                "rows": [
                    {
                        "profile": r.get("profile"),
                        "mode": r.get("mode"),
                        "archive": r.get("archive"),
                        "freegsnke": r.get("freegsnke"),
                        "rel_l1": (r.get("metrics") or {}).get("rel_l1_integral"),
                        "pearson_r": (r.get("metrics") or {}).get("pearson_r"),
                    }
                    for r in pc.get("rows") or []
                ],
                "pressure_audit_ok": (pc.get("pressure_audit") or {}).get("ok"),
                "li_beta_n_ok": (pc.get("li_beta_n") or {}).get("ok"),
                "archive_validation": pc.get("archive_validation"),
                "files": ["profile_compare.json", "profile_compare.csv"],
            }
            if not pc.get("ok"):
                report.warnings.append(
                    "profile_compare_partial:"
                    + ";".join(str(x) for x in (pc.get("errors") or []))[:300]
                )
    except Exception as e:
        report.warnings.append(f"profile_compare_failed:{type(e).__name__}:{e}")

    # --- stall attribution (item 3): which observable term disagrees most
    # when the forward GS solve stops above the declared tolerance --------
    try:
        from .stall_attribution import build_stall_attribution

        sa = build_stall_attribution(
            forward_replay=report.forward_replay,
            shape_scorecard=report.shape_scorecard,
            archive_scalars=dict(snap.get("scalars") or {}),
        )
        if sa is not None:
            report.stall_attribution = sa
            sa_path = out / "stall_attribution.json"
            sa_path.write_text(json.dumps(sa, indent=2) + "\n", encoding="utf-8")
            report.files_written.append(_rel(run_dir, sa_path))
    except Exception as e:  # noqa: BLE001 — report-only, never fail the stage
        report.warnings.append(f"stall_attribution_failed:{type(e).__name__}:{e}")

    # --- confinement H-factor (item 4): tau_E + IPB98(y,2) H98y2 -----------
    # Report-only. Shots whose Level-2 summary has no power_nbi get a
    # structured blocked_missing_aux_power null (P_aux is never invented).
    try:
        from .confinement import (
            build_confinement,
            compute_window_w_thermal,
            load_summary_confinement,
            write_confinement,
            write_confinement_plots,
        )

        if bool(getattr(auth, "confinement_enabled", True)):
            w_bounds = _load_window_bounds(run_dir)
            summary_c = load_summary_confinement(cache_dir)
            w_th = None
            if w_bounds is not None and summary_c.get("ok"):
                w_th = compute_window_w_thermal(
                    ds=ds,
                    times=times,
                    scalar_cols=scalar_cols,
                    window=w_bounds,
                    lcfs_vars=auth.lcfs_vars,
                )
            conf = build_confinement(
                shot=int(shot),
                times=times,
                scalar_cols=scalar_cols,
                summary=summary_c,
                window=w_bounds,
                auth=auth,
                w_thermal_J=w_th,
            )
            report.confinement = conf
            for cpath in write_confinement(out, conf, shot=int(shot)):
                report.files_written.append(_rel(run_dir, Path(cpath)))
            if _HAS_MPL:
                for ppath in write_confinement_plots(plots_dir, conf, shot=int(shot)):
                    report.plots_written.append(_rel(run_dir, Path(ppath)))
            if not conf.get("ok"):
                report.warnings.append(
                    f"confinement_status:{conf.get('status')}"
                )
    except Exception as e:  # noqa: BLE001 — report-only, never fail the stage
        report.warnings.append(f"confinement_failed:{type(e).__name__}:{e}")

    if _HAS_MPL:
        # Shape timeseries (first few available)
        plot_vars = [c for c in scalar_cols if c != "time" and np.isfinite(scalar_cols[c]).sum() >= 2][:6]
        if plot_vars:
            fig, axes = plt.subplots(len(plot_vars), 1, figsize=(9, 2.2 * len(plot_vars)), sharex=True)
            if len(plot_vars) == 1:
                axes = [axes]
            for ax, name in zip(axes, plot_vars):
                ax.plot(times, scalar_cols[name], lw=1.2, label="EFIT++ archive")
                if report.t_efit is not None:
                    ax.axvline(report.t_efit, color="0.4", ls="--", lw=0.9, label="compare time")
                ax.set_ylabel(name)
                ax.grid(True, alpha=0.35)
                ax.legend(loc="best", fontsize=7, frameon=False)
            axes[-1].set_xlabel("time (s)")
            fig.suptitle(f"Shot {shot}: FAIR-MAST EFIT++ shape scalars")
            fig.tight_layout()
            p = plots_dir / "efit_shape_timeseries.png"
            fig.savefig(p, dpi=140, bbox_inches="tight")
            plt.close(fig)
            report.plots_written.append(_rel(run_dir, p))

        if lcfs is not None:
            fig, ax = plt.subplots(figsize=(6.2, 7.0))
            rr, zz = lcfs
            ax.plot(rr, zz, "k-", lw=1.5, label="EFIT++ LCFS (archive)")
            if fg is not None:
                ax.plot(fg[0], fg[1], "r--", lw=1.3, label="FreeGSNKE boundary")
            from mast_freegsnke.equilibrium_presentation import apply_equal_aspect_rz

            apply_equal_aspect_rz(ax)
            ax.set_xlabel("R (m)")
            ax.set_ylabel("Z (m)")
            _title = f"Shot {shot}: LCFS compare"
            if report.t_efit is not None:
                _title += f" · EFIT t≈{report.t_efit:.4f}s"
            if report.t_freegsnke is not None:
                _title += f" · FG t≈{report.t_freegsnke:.4f}s"
            if report.time_align_note:
                _title += f"\n({report.time_align_note})"
            ax.set_title(_title, fontsize=10)
            ax.grid(True, alpha=0.35)
            ax.legend(loc="best", fontsize=8, frameon=False)
            fig.tight_layout()
            p = plots_dir / "lcfs_compare.png"
            fig.savefig(p, dpi=140, bbox_inches="tight")
            plt.close(fig)
            report.plots_written.append(_rel(run_dir, p))

        if psi_pack is not None:
            fig, ax = plt.subplots(figsize=(6.5, 6.5))
            psi = psi_pack["psi"]
            extent = None
            r_c, z_c = psi_pack.get("r"), psi_pack.get("z")
            if r_c is not None and z_c is not None and len(r_c) > 1 and len(z_c) > 1:
                # Heuristic: if psi shape matches (nZ, nR) or (nR, nZ)
                if psi.shape == (len(z_c), len(r_c)):
                    extent = [float(r_c.min()), float(r_c.max()), float(z_c.min()), float(z_c.max())]
                    im = ax.imshow(psi, origin="lower", extent=extent, aspect="equal")
                elif psi.shape == (len(r_c), len(z_c)):
                    extent = [float(r_c.min()), float(r_c.max()), float(z_c.min()), float(z_c.max())]
                    im = ax.imshow(psi.T, origin="lower", extent=extent, aspect="equal")
                else:
                    im = ax.imshow(psi, origin="lower", aspect="auto")
            else:
                im = ax.imshow(psi, origin="lower", aspect="auto")
            fig.colorbar(
                im,
                ax=ax,
                fraction=0.046,
                pad=0.04,
                label="ψ (EFIT++ archive, Wb/2π)",
            )
            if lcfs is not None:
                ax.plot(lcfs[0], lcfs[1], "w-", lw=1.2, label="EFIT++ LCFS")
            if fg is not None:
                ax.plot(fg[0], fg[1], "r--", lw=1.2, label="FreeGSNKE")
            ax.set_xlabel("R (m)" if extent else "i")
            ax.set_ylabel("Z (m)" if extent else "j")
            ax.set_title(f"Shot {shot}: EFIT++ ψ map (archive, Wb/2π)")
            ax.legend(loc="best", fontsize=7, frameon=False)
            fig.tight_layout()
            p = plots_dir / "efit_psi.png"
            fig.savefig(p, dpi=140, bbox_inches="tight")
            plt.close(fig)
            report.plots_written.append(_rel(run_dir, p))

    # Classic MAST FreeGSNKE | EFIT++ side-by-side animation (FreeGSNKE README-style)
    try:
        from .efit_side_by_side import write_freegsnke_efit_side_by_side_gif

        n_sbs = int(getattr(auth, "side_by_side_n_frames", 16) or 16)
        fps_sbs = float(getattr(auth, "side_by_side_fps", 2.0) or 2.0)
        if bool(getattr(auth, "write_side_by_side_gif", True)) and _HAS_MPL:
            sbs = write_freegsnke_efit_side_by_side_gif(
                run_dir=run_dir,
                shot=int(shot),
                ds=ds,
                times=times,
                lcfs_r_name=auth.lcfs_vars[0] if auth.lcfs_vars else "lcfs_r",
                lcfs_z_name=auth.lcfs_vars[1] if len(auth.lcfs_vars) > 1 else "lcfs_z",
                psi_var=auth.psi_var,
                out_dir=plots_dir,
                n_frames=n_sbs,
                fps=fps_sbs,
            )
            report.warnings.extend([f"side_by_side:{n}" for n in (sbs.get("notes") or [])])
            if sbs.get("gif_rel"):
                report.plots_written.append(str(sbs["gif_rel"]))
            if sbs.get("meta_rel"):
                report.files_written.append(str(sbs["meta_rel"]))
            for fr in sbs.get("frame_rels") or []:
                report.files_written.append(str(fr))
            if not sbs.get("ok"):
                for e in sbs.get("errors") or []:
                    report.warnings.append(f"side_by_side_gif:{e}")
    except Exception as e:
        report.warnings.append(f"side_by_side_gif_failed:{e}")

    # COMPARE.md
    md_lines = [
        f"# Shot {shot}: FreeGSNKE vs FAIR-MAST EFIT++",
        "",
        f"- **Archive label:** {auth.label}",
        f"- **Compare mode (authority):** `{auth.compare_mode}`",
        f"- **Scorecard source:** `{report.scorecard_source}`",
        f"- **ψ convention:** `{auth.psi_convention}` (FreeGSNKE & EFIT++: Wb/2π)",
        f"- **Validation metrics reference:** {auth.validation_reference}",
        f"- **t_query (window mid):** `{report.t_query}`",
        f"- **t_efit (nearest):** `{report.t_efit}`",
        f"- **t_freegsnke:** `{report.t_freegsnke}`",
        f"- **time align:** `{report.time_align_note}`",
        f"- **FreeGSNKE boundary available:** `{report.freegsnke_boundary_available}`",
        f"- **forward_replay ok:** `{(report.forward_replay or {}).get('ok')}`",
        f"- **Forward drive:** `{(report.forward_replay or {}).get('drive_mode') or '—'}`",
        "",
        "## Mode honesty",
        "",
        scorecard.get("compare_mode_note", ""),
        "",
        scorecard.get("psi_convention_note", ""),
        "",
        "## Shape scorecard (Pentland et al. metric family)",
        "",
        "| Quantity | EFIT++ archive | FreeGSNKE | Δ (FG−EFIT) | Unit |",
        "|----------|----------------|-----------|-------------|------|",
    ]
    for row in scorecard.get("rows") or []:
        md_lines.append(
            "| `{q}` | {e} | {f} | {d} | {u} |".format(
                q=row.get("quantity"),
                e=row.get("efit_archive") if row.get("efit_archive") is not None else "—",
                f=row.get("freegsnke") if row.get("freegsnke") is not None else "—",
                d=row.get("delta_freegsnke_minus_efit")
                if row.get("delta_freegsnke_minus_efit") is not None
                else "—",
                u=row.get("unit") or "",
            )
        )
    md_lines += [
        "",
        f"_Rows with both sides populated: {scorecard.get('n_rows_with_both', 0)}_",
        "",
        "## Snapshot scalars (EFIT++ archive)",
        "",
        "| Quantity | Value |",
        "|----------|-------|",
    ]
    for k, v in (snap.get("scalars") or {}).items():
        md_lines.append(f"| `{k}` | {v if v is not None else '—'} |")
    md_lines += ["", "## Profile-level compare (A4)", ""]
    pc_rep = report.profile_compare or {}
    if pc_rep:
        md_lines.append(f"- profile_compare ok: `{pc_rep.get('ok')}`")
        _av = pc_rep.get("archive_validation") or {}
        if _av.get("q95_rel_err") is not None:
            md_lines.append(
                "- archive q-profile validation: "
                f"q(ψN=0.95)={_av.get('q95_from_profile')} vs q95 scalar "
                f"{_av.get('q95_scalar')} (rel {_av.get('q95_rel_err'):.3%})"
            )
        if _av.get("volume_grid_vs_published_ratio") is not None:
            md_lines.append(
                f"- grid V(psiN<=1)/published volume: "
                f"{_av.get('volume_grid_vs_published_ratio'):.3f}"
            )
        md_lines += [
            "",
            "| Profile | Mode | Archive | FreeGSNKE | rel L1 (band) | Pearson r |",
            "|---------|------|---------|-----------|---------------|-----------|",
        ]
        for r in pc_rep.get("rows") or []:
            md_lines.append(
                "| `{p}` | {m} | {a} | {f} | {rl} | {pr} |".format(
                    p=r.get("profile"),
                    m=r.get("mode"),
                    a=r.get("archive"),
                    f=r.get("freegsnke"),
                    rl=r.get("rel_l1") if r.get("rel_l1") is not None else "—",
                    pr=r.get("pearson_r") if r.get("pearson_r") is not None else "—",
                )
            )
        md_lines += [
            "",
            "_FF' is shape-only (archive units attr truncated); p/p'/q absolute; "
            "archive carries no sigma arrays — deltas are reported without error bars._",
            "",
            "### Pressure-source audit",
            "",
        ]
        pa = (pc_full_report or {}).get("pressure_audit") or {}
        if pa:
            for k in (
                "W_dia_archive_J",
                "W_thermal_archive_J",
                "W_dia_minus_thermal_J",
                "W_fg_J",
                "W_fg_vs_thermal_archive_rel",
                "W_electron_thomson_J",
                "W_thermal_archive_same_range_J",
                "W_electron_vs_archive_thermal_rel",
                "thomson_psiN_covered",
            ):
                if pa.get(k) is not None:
                    md_lines.append(f"- `{k}`: {pa[k]}")
            for n in pa.get("notes") or []:
                md_lines.append(f"- _{n}_")
        md_lines += ["", "### li–βN operational point", ""]
        lb = (pc_full_report or {}).get("li_beta_n") or {}
        if lb:
            for pt in lb.get("points") or []:
                md_lines.append(
                    f"- {pt.get('side')}: li={pt.get('li')}, βN={pt.get('beta_n')}"
                )
            if lb.get("troyon_limit_beta_n") is not None:
                md_lines.append(
                    f"- Troyon limit βN,max = {lb.get('troyon_limit_beta_n')} "
                    f"(g={lb.get('troyon_g')}, declared)"
                )
    else:
        md_lines.append("_unavailable (profile compare failed to build)_")
    md_lines += ["", "## Stall attribution (forward GS)", ""]
    sa_md = report.stall_attribution
    if sa_md:
        terms = sa_md.get("terms") or {}
        md_lines.append(
            f"- stalled: `{sa_md.get('stalled')}` — rel_change="
            f"{sa_md.get('rel_change')} vs declared tol="
            f"{sa_md.get('declared_tol')} (max_solving_iterations="
            f"{sa_md.get('max_solving_iterations')})"
        )
        md_lines.append(
            f"- dominant term: `{sa_md.get('dominant_term')}` "
            f"(material threshold {sa_md.get('material_rel')})"
        )
        for k in (
            "boundary_rel",
            "q95_rel_delta",
            "li_rel_delta",
            "beta_n_rel_delta",
            "ip_closure_rel_pct",
        ):
            if terms.get(k) is not None:
                md_lines.append(f"- `{k}`: {terms[k]}")
        if terms.get("ip_closure_note"):
            md_lines.append(f"- _{terms['ip_closure_note']}_")
        if sa_md.get("method_note"):
            md_lines.append(f"- _{sa_md['method_note']}_")
        md_lines.append("- file: `stall_attribution.json`")
    else:
        md_lines.append("_unavailable (no forward replay)_")
    md_lines += ["", "## Confinement (τ_E, IPB98(y,2))", ""]
    cf_md = report.confinement
    if cf_md:
        status = cf_md.get("status")
        reason = cf_md.get("reason")
        md_lines.append(
            f"- status: `{status}`" + (f" — {reason}" if reason else "")
        )
        if cf_md.get("ok"):
            win = cf_md.get("window") or {}
            md_lines.append(
                f"- window: {win.get('t_start_s')}–{win.get('t_end_s')} s "
                f"({win.get('n_window_samples')} samples, "
                f"{win.get('n_valid_primary')} valid)"
            )
            pw = cf_md.get("power_medians_W") or {}
            def _mw(v):
                return "n/a" if v is None else f"{v / 1e6:.3f}"
            md_lines.append(
                f"- P_ohm / P_NBI / P_heat (median): {_mw(pw.get('p_ohm'))} / "
                f"{_mw(pw.get('p_nbi'))} / {_mw(pw.get('p_heat'))} MW"
            )
            te = cf_md.get("tau_e_s") or {}
            def _ms(v):
                return "n/a" if v is None else f"{v * 1e3:.2f}"
            md_lines.append(
                f"- τ_E (median): thermal {_ms(te.get('thermal_median'))} ms; "
                f"diamagnetic {_ms(te.get('diamagnetic_median'))} ms "
                f"(primary: {cf_md.get('w_convention_primary')})"
            )
            if cf_md.get("regime_flag") not in (None, "ok"):
                md_lines.append(
                    f"- ⚠ regime: `{cf_md.get('regime_flag')}` — see notes "
                    "(stationary-scaling regime does not apply)"
                )
            ipb = cf_md.get("ipb98y2") or {}

            def _h(v):
                return "n/a" if v is None else f"{v:.3f}"
            md_lines.append(
                f"- IPB98(y,2) τ_E98 (median): {_ms(ipb.get('tau_e98_median_s'))} ms "
                f"→ **H98y2 = {_h(ipb.get('h98y2'))}**"
                + (
                    f" (diamagnetic basis: {_h(ipb.get('h98y2_diamagnetic'))})"
                    if ipb.get("h98y2_diamagnetic") is not None
                    else ""
                )
            )
            inp = cf_md.get("inputs_medians") or {}

            def _f(v, nd=4):
                return "n/a" if v is None else f"{v:.{nd}f}"
            md_lines.append(
                "− scaling inputs (window medians): "
                f"Ip={_f(inp.get('ip_MA'), 3)} MA, Bt={_f(inp.get('bt_T'), 3)} T, "
                f"ne={_f(inp.get('ne_1e19_m3'), 3)}×10^19 m^-3, "
                f"R0={_f(inp.get('R0_m'), 3)} m, a={_f(inp.get('a_m'), 3)} m, "
                f"ε={_f(inp.get('eps'), 4)}"
            )
        pol = cf_md.get("policies") or {}
        md_lines.append(
            f"- policies: ne={pol.get('ne')}; R0={pol.get('r0_actual') or pol.get('r0')}; "
            f"W={pol.get('w')}; aggregation={pol.get('aggregation')}"
        )
        for n in cf_md.get("notes") or []:
            md_lines.append(f"- _{n}_")
        md_lines.append("- file: `confinement.json` / `confinement.csv`")
    else:
        md_lines.append("_unavailable (confinement block not built)_")
    md_lines += [
        "",
        "## Files",
        "",
        "- `shape_scorecard.json` / `shape_scorecard.csv`",
        "- `efit_shape_timeseries.csv`",
        "- `efit_snapshot.json`",
        "- `efit_lcfs.csv` (when available)",
        "- `efit_psi.npz` (when available)",
        "- `profile_compare.json` / `profile_compare.csv` (A4, when built)",
        "- `stall_attribution.json` (when a forward replay exists)",
        "- `confinement.json` / `confinement.csv` (H-factor, when built)",
        "- `plots/` (incl. `profiles_compare.png`, `pressure_audit.png`, "
        "`li_beta_n.png`, `tau_e_trace.png`, "
        "`freegsnke_efit_side_by_side.gif` when written)",
        "",
        "## Honesty",
        "",
        "These products are **archived EFIT++** from FAIR-MAST Level-2, not a fresh efit-ai / Py-EFIT solve.",
        "TokaMark uses the same derived equilibrium signals as ML targets.",
        "When `scorecard_source=forward_replay`, FreeGSNKE is driven at the compare time by measured PF",
        "currents (`pf_active` via coil_map) + ADR-004 `profile_trajectory` (EFIT++ archive fit) —",
        "the Pentland-style matched-drive setup. When `drive_mode=measured_pf_plus_static_conductors`,",
        "the static Level-2 `pf_passive` conductor currents are also driven (ADR-005 static path,",
        "no ρ — NaN marker; dynamic stages unaffected). Remaining residual is then solver/grid/basis/geometry.",
        "If forward_replay soft-skips, the scorecard falls back to reconstruction_vs_archive (loud note).",
        "The side-by-side GIF mirrors FreeGSNKE's public MAST-U demo layout for **classic MAST**",
        "using FAIR-MAST archive reconstructions (not a live EFIT++ run).",
        "",
    ]
    if report.warnings:
        md_lines.append("## Warnings")
        md_lines.append("")
        md_lines.extend(f"- {w}" for w in report.warnings)
        md_lines.append("")
    (out / "COMPARE.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    report.files_written.append(_rel(run_dir, out / "COMPARE.md"))

    report.ok = len(report.errors) == 0 and (
        "efit_shape_timeseries.csv" in " ".join(report.files_written)
    )
    try:
        ds.close()
    except Exception:
        pass

    (out / "COMPARE.json").write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    report.files_written.append(_rel(run_dir, out / "COMPARE.json"))
    return report
