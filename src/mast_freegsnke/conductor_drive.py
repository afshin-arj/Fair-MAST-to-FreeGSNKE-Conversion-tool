"""Static conductor drive from FAIR-MAST Level-2 ``pf_passive`` (ADR-005 static path).

Pentland et al. (arXiv:2407.12432) drive the forward benchmark with the
conductor currents alongside the active coils and call the structures
"essential". FAIR-MAST Level-2 ``pf_passive`` publishes parallelogram geometry
AND per-segment ``<stem>_current`` time series (EFIT-fitted conductor
currents). A **static** field source needs no resistivity — ADR-005's ρ gate is
about *dynamic* eddy evolution.

Honesty rules (law 3 / ADR-005):

- The FreeGSNKE passive pickle schema requires a ``resistivity`` key per
  structure. This artifact writes ``float('nan')`` plus ``static_only: True``:
  NaN is a fail-loud marker, never a plausible invented ρ — any dynamic
  (evolutive) use goes non-finite immediately instead of pretending a physics.
- The artifact lives under ``inputs/conductor_drive/`` — never under
  ``machine_authority/`` — so Inverse / Evolutive / Planner (which load
  ``machine_authority/passive_coils.pickle``) cannot pick it up.
- Stems without a ``*_current`` channel (e.g. ``coil_cases`` — its currents ARE
  the active-coil case currents, already driven) are skipped and recorded —
  never zero-filled.
- Currents are interpolated from the published time series; a query outside the
  published range, or a non-finite sample at the query time, is a blocking
  error — never extrapolated, never silently zeroed.
"""

from __future__ import annotations

import json
import math
import pickle
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from .classic_mast_machine import (
    _array,
    _has,
    _open_zarr_group,
    parallelogram_vertices,
    parallel_edge_angles,
)
from .util import sha256_file


class ConductorDriveError(RuntimeError):
    """Blocking failure: malformed authority/artifacts or out-of-range query."""


@dataclass(frozen=True)
class ConductorDrivePolicy:
    """Config-side policy for building/resolving the static conductor drive."""

    authority_name: str = "conductor_drive"
    authority_version: str = "1.0.0"
    enabled: bool = True
    require: bool = False
    source: str = "fairmast_level2_pf_passive"
    stems: Tuple[str, ...] = ()  # empty = every stem that publishes *_current
    interpolate: str = "linear"
    notes: str = ""

    def validate(self) -> None:
        if not isinstance(self.authority_name, str) or not self.authority_name.strip():
            raise ConductorDriveError("authority_name required")
        if not isinstance(self.authority_version, str) or not self.authority_version.strip():
            raise ConductorDriveError("authority_version required")
        if not isinstance(self.enabled, bool):
            raise ConductorDriveError("enabled must be bool")
        if not isinstance(self.require, bool):
            raise ConductorDriveError("require must be bool")
        if self.source != "fairmast_level2_pf_passive":
            raise ConductorDriveError(
                "source must be fairmast_level2_pf_passive (ADR-005 static path)"
            )
        if self.interpolate != "linear":
            raise ConductorDriveError("interpolate must be linear")
        if self.stems and not all(isinstance(s, str) and s.strip() for s in self.stems):
            raise ConductorDriveError("stems must be non-empty strings when set")
        if not isinstance(self.notes, str):
            raise ConductorDriveError("notes must be str")

    def to_json_dict(self) -> Dict[str, Any]:
        return {
            "authority_name": self.authority_name,
            "authority_version": self.authority_version,
            "enabled": self.enabled,
            "require": self.require,
            "source": self.source,
            "stems": list(self.stems),
            "interpolate": self.interpolate,
            "notes": self.notes,
        }


def load_conductor_drive_policy(path: Path) -> ConductorDrivePolicy:
    """Load + validate the conductor-drive authority (fail fast on resistivity!)."""
    path = Path(path)
    if not path.exists():
        raise ConductorDriveError(f"conductor_drive authority not found: {path}")
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ConductorDriveError(f"conductor_drive authority not valid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise ConductorDriveError("conductor_drive authority must be a JSON object")
    for key in obj:
        if "resist" in str(key).lower() or "rho" == str(key).lower():
            raise ConductorDriveError(
                f"conductor_drive authority must not declare {key!r} — ADR-005: "
                "the static path never cites or invents a resistivity"
            )
    policy = ConductorDrivePolicy(
        authority_name=str(obj.get("authority_name", "conductor_drive")),
        authority_version=str(obj.get("authority_version", "1.0.0")),
        enabled=bool(obj.get("enabled", True)),
        require=bool(obj.get("require", False)),
        source=str(obj.get("source", "fairmast_level2_pf_passive")),
        stems=tuple(str(s) for s in (obj.get("stems") or ())),
        interpolate=str(obj.get("interpolate", "linear")),
        notes=str(obj.get("notes", "")),
    )
    policy.validate()
    return policy


def write_conductor_drive_policy(inputs_dir: Path, policy: ConductorDrivePolicy) -> Path:
    inputs_dir = Path(inputs_dir)
    root = inputs_dir / "conductor_drive"
    root.mkdir(parents=True, exist_ok=True)
    policy.validate()
    path = root / "conductor_drive_authority.json"
    path.write_text(json.dumps(policy.to_json_dict(), indent=2) + "\n", encoding="utf-8")
    return path


@dataclass
class ConductorDrive:
    """Resolved static-conductor bundle for a forward solve."""

    coils_pickle: Path
    currents_csv: Path
    elements: Tuple[str, ...]
    t_min_s: float
    t_max_s: float
    policy_sha256: str
    coils_sha256: str
    _df_cache: Any = field(default=None, compare=False, repr=False)

    def summary(self) -> Dict[str, Any]:
        return {
            "enabled": True,
            "mode": "static_conductor_drive",
            "source": "fairmast_level2_pf_passive",
            "n_elements": len(self.elements),
            "elements_head": list(self.elements[:8]),
            "coils_pickle": str(self.coils_pickle),
            "currents_csv": str(self.currents_csv),
            "t_min_s": self.t_min_s,
            "t_max_s": self.t_max_s,
            "coils_sha256": self.coils_sha256,
            "policy_sha256": self.policy_sha256,
            "static_only": True,
            "resistivity_marker": "NaN (schema key; dynamic use must fail loudly — ADR-005)",
            "note": (
                "Static drive: Level-2 pf_passive conductor currents set as vacuum "
                "field sources alongside measured active PF; no ρ cited or invented. "
                "Inverse/Evolutive/Planner keep machine_authority passives (empty "
                "until ADR-005 ρ)."
            ),
        }

    def _frame(self) -> Any:
        if self._df_cache is None:
            import pandas as pd

            self._df_cache = pd.read_csv(self.currents_csv)
        return self._df_cache

    def currents_at(self, t_s: float) -> Dict[str, float]:
        """Linear-interpolated conductor currents at ``t_s`` [A] per element."""
        t = float(t_s)
        if not (math.isfinite(t)):
            raise ConductorDriveError(f"conductor current query t must be finite (got {t_s!r})")
        if not (self.t_min_s - 1e-9 <= t <= self.t_max_s + 1e-9):
            raise ConductorDriveError(
                f"t={t:.6f}s outside published pf_passive current range "
                f"[{self.t_min_s}, {self.t_max_s}] — refusing to extrapolate"
            )
        df = self._frame()
        tt = df["time"].to_numpy(dtype=float)
        out: Dict[str, float] = {}
        for name in self.elements:
            y = df[name].to_numpy(dtype=float)
            val = float(np.interp(t, tt, y))
            if not math.isfinite(val):
                raise ConductorDriveError(
                    f"non-finite conductor current for {name!r} at t={t:.6f}s — "
                    "refusing to drive with an unpublished value"
                )
            out[name] = val
        return out

    def solve_payload(self, t_s: float) -> Dict[str, Any]:
        """JSON-safe payload for solve plumbing (path + currents at t)."""
        return {
            "passive_coils_path": str(self.coils_pickle),
            "currents": self.currents_at(t_s),
            "t_s": float(t_s),
            "static_only": True,
        }


def _time_array(store: Any) -> np.ndarray:
    if not _has(store, "time"):
        raise ConductorDriveError("pf_passive.zarr missing 'time'")
    t = np.asarray(_array(store, "time"), dtype=float).reshape(-1)
    if t.size < 2 or not np.all(np.isfinite(t)):
        raise ConductorDriveError("pf_passive time must be finite with >= 2 samples")
    if not np.all(np.diff(t) > 0):
        raise ConductorDriveError("pf_passive time must be strictly increasing")
    return t


def _current_matrix(store: Any, stem: str, n_seg: int) -> np.ndarray:
    """Return currents as (n_seg, n_t); fail fast on shape mismatch."""
    key = f"{stem}_current"
    if not _has(store, key):
        raise ConductorDriveError(f"pf_passive {stem}: missing {key}")
    raw = store[key]
    try:
        vals = np.asarray(raw[:], dtype=float)
    except Exception as e:
        raise ConductorDriveError(f"pf_passive {key}: unreadable ({e})") from e
    if vals.ndim == 1:
        if n_seg != 1:
            raise ConductorDriveError(
                f"pf_passive {key}: 1-D current but geometry has {n_seg} segments"
            )
        vals = vals.reshape(1, -1)
    elif vals.ndim == 2:
        if vals.shape[0] != n_seg:
            raise ConductorDriveError(
                f"pf_passive {key}: current rows {vals.shape[0]} != geometry "
                f"segments {n_seg} — refusing to guess the mapping"
            )
    else:
        raise ConductorDriveError(f"pf_passive {key}: unsupported ndim {vals.ndim}")
    return vals


def run_conductor_drive_stage(
    *,
    inputs_dir: Path,
    cache_dir: Path,
    policy_path: Path,
    shot: Optional[int] = None,
    policy: Optional[ConductorDrivePolicy] = None,
) -> Dict[str, Any]:
    """Build inputs/conductor_drive/{conductor_coils.pickle, conductor_currents.csv}."""
    inputs_dir = Path(inputs_dir)
    cache_dir = Path(cache_dir)
    pol = policy if policy is not None else load_conductor_drive_policy(policy_path)
    write_conductor_drive_policy(inputs_dir, pol)

    if not pol.enabled:
        return {
            "ok": True,
            "status": "disabled",
            "enabled": False,
            "n_elements": 0,
            "note": "conductor_drive.enabled=false (static conductor drive off)",
        }

    pp = cache_dir / "pf_passive.zarr"
    if not pp.exists():
        if pol.require:
            raise ConductorDriveError(
                "conductor_drive require=true but pf_passive.zarr missing under "
                f"{cache_dir} — download optional group pf_passive first"
            )
        return {
            "ok": True,
            "status": "skipped_missing_pf_passive",
            "enabled": True,
            "n_elements": 0,
            "note": "pf_passive.zarr not cached — static conductor drive soft-skipped",
        }

    store = _open_zarr_group(pp)
    try:
        keys = list(store.keys())
    except Exception:
        keys = list(store)
    stems_all = sorted({str(k)[:-2] for k in keys if str(k).endswith("_r")})
    requested = [s for s in stems_all if (not pol.stems or s in pol.stems)]
    if pol.stems:
        missing = [s for s in pol.stems if s not in stems_all]
        if missing:
            raise ConductorDriveError(
                f"conductor_drive stems not present in pf_passive: {missing}"
            )

    t = _time_array(store)
    elements: List[str] = []
    coils: List[Dict[str, Any]] = []
    current_cols: Dict[str, np.ndarray] = {"time": t}
    skipped_no_current: List[str] = []
    geometry_used: List[str] = []
    n_right_angle_sub = 0
    right_angle_segments: List[str] = []

    for stem in requested:
        if not _has(store, f"{stem}_current"):
            skipped_no_current.append(stem)
            continue
        r = np.asarray(_array(store, f"{stem}_r"), dtype=float).reshape(-1)
        z = np.asarray(_array(store, f"{stem}_z"), dtype=float).reshape(-1)
        w = np.asarray(_array(store, f"{stem}_width"), dtype=float).reshape(-1)
        h = np.asarray(_array(store, f"{stem}_height"), dtype=float).reshape(-1)
        if r.size == 0 or z.size != r.size or w.size != r.size or h.size != r.size:
            raise ConductorDriveError(
                f"pf_passive {stem}: r/z/width/height shape mismatch — refusing"
            )
        a1 = np.zeros(r.size, dtype=float)
        a2 = np.full(r.size, 90.0, dtype=float)
        if _has(store, f"{stem}_shapeAngle1"):
            a1 = np.asarray(_array(store, f"{stem}_shapeAngle1"), dtype=float).reshape(-1)
            if a1.size == 1 and r.size > 1:
                a1 = np.full(r.size, float(a1[0]))
            elif a1.size != r.size:
                raise ConductorDriveError(f"pf_passive {stem}: shapeAngle1 length mismatch")
        if _has(store, f"{stem}_shapeAngle2"):
            a2 = np.asarray(_array(store, f"{stem}_shapeAngle2"), dtype=float).reshape(-1)
            if a2.size == 1 and r.size > 1:
                a2 = np.full(r.size, float(a2[0]))
            elif a2.size != r.size:
                raise ConductorDriveError(f"pf_passive {stem}: shapeAngle2 length mismatch")
        cur = _current_matrix(store, stem, int(r.size))  # fail fast on mismatch
        n_t = cur.shape[1]
        if n_t != t.size:
            raise ConductorDriveError(
                f"pf_passive {stem}_current: {n_t} time samples != time[{t.size}]"
            )
        geometry_used.append(stem)
        used_seg = 0
        for i in range(r.size):
            if not (
                np.isfinite(r[i]) and np.isfinite(z[i]) and np.isfinite(w[i]) and np.isfinite(h[i])
            ):
                continue
            a1_i = float(a1[i]) if np.isfinite(a1[i]) else 0.0
            a2_i = float(a2[i]) if np.isfinite(a2[i]) else 90.0
            if parallel_edge_angles(a1_i, a2_i):
                n_right_angle_sub += 1
                right_angle_segments.append(f"{stem}_{i + 1}")
            R4, Z4 = parallelogram_vertices(
                float(r[i]),
                float(z[i]),
                float(w[i]),
                float(h[i]),
                a1_i,
                a2_i,
            )
            name = f"{stem}_{i + 1}"
            coils.append(
                {
                    "R": R4,
                    "Z": Z4,
                    "name": name,
                    "element": stem,
                    "segment": int(i + 1),
                    "source": "fairmast_level2_pf_passive_geometry",
                    "current_source": f"fairmast_level2_pf_passive:{stem}_current",
                    # ADR-005 static path: schema-required key, NaN = fail-loud
                    # marker. Never a physical ρ; dynamic use must die loudly.
                    "resistivity": float("nan"),
                    "static_only": True,
                }
            )
            current_cols[name] = cur[i]
            elements.append(name)
            used_seg += 1
        if used_seg == 0:
            raise ConductorDriveError(f"pf_passive {stem}: no finite geometry segments")

    if not coils:
        if pol.require:
            raise ConductorDriveError(
                f"conductor_drive require=true but no current-carrying geometry "
                f"(stems={stems_all}, skipped_no_current={skipped_no_current})"
            )
        return {
            "ok": True,
            "status": "skipped_no_current_channels",
            "enabled": True,
            "n_elements": 0,
            "skipped_no_current_channel": skipped_no_current,
            "note": "pf_passive has no *_current channels — nothing to drive",
        }

    out_dir = inputs_dir / "conductor_drive"
    out_dir.mkdir(parents=True, exist_ok=True)
    coils_path = out_dir / "conductor_coils.pickle"
    coils_path.write_bytes(pickle.dumps(coils, protocol=4))

    csv_path = out_dir / "conductor_currents.csv"
    header = ["time"] + elements
    mat = np.column_stack([current_cols["time"]] + [current_cols[n] for n in elements])
    lines = [",".join(header)]
    lines.extend(",".join(f"{v:.9g}" for v in row) for row in mat)
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    pol_sha = sha256_file(out_dir / "conductor_drive_authority.json") or ""
    coils_sha = sha256_file(coils_path) or ""
    return {
        "ok": True,
        "status": "ok",
        "enabled": True,
        "shot": shot,
        "n_elements": len(elements),
        "n_stems_used": len(geometry_used),
        "stems_used": geometry_used,
        "stems_skipped_no_current_channel": skipped_no_current,
        "n_right_angle_substitutions": n_right_angle_sub,
        "right_angle_substituted_segments": right_angle_segments[:16],
        "path": str(coils_path),
        "currents_csv": str(csv_path),
        "t_min_s": float(t[0]),
        "t_max_s": float(t[-1]),
        "policy_sha256": pol_sha,
        "coils_sha256": coils_sha,
        "source": str(pp),
        "static_only": True,
        "note": (
            "Static conductor drive from FAIR-MAST pf_passive (geometry + "
            "EFIT-fitted currents). No ρ cited — pickle carries a NaN fail-loud "
            "marker; inputs/conductor_drive/ is never loaded by dynamic stages "
            "(ADR-005 static path). "
            + (
                f"{n_right_angle_sub}/{len(coils)} segment(s) publish parallel "
                "shapeAngles (degenerate zero-area polygons); the documented "
                "converter fallback (height perpendicular to width, this "
                "converter's 0°/90° default) was applied to them and recorded."
                if n_right_angle_sub
                else "All published shapeAngle pairs were non-parallel."
            )
        ),
    }


def resolve_conductor_drive(inputs_dir: Path) -> Tuple[Optional[ConductorDrive], str]:
    """Return (drive, status) for the forward replay; raises when declared but broken."""
    inputs_dir = Path(inputs_dir)
    root = inputs_dir / "conductor_drive"
    auth = root / "conductor_drive_authority.json"
    if not root.is_dir() or not auth.is_file():
        return None, "absent"
    policy = load_conductor_drive_policy(auth)  # malformed → raises (law 3)
    if not policy.enabled:
        return None, "disabled"
    coils_path = root / "conductor_coils.pickle"
    csv_path = root / "conductor_currents.csv"
    missing = [p.name for p in (coils_path, csv_path) if not p.is_file()]
    if missing:
        raise ConductorDriveError(
            f"conductor_drive authority is enabled but artifacts missing: {missing} "
            "— rebuild the conductor_drive stage (declared-but-incomplete fails fast)"
        )
    try:
        coils = pickle.loads(coils_path.read_bytes())
    except Exception as e:
        raise ConductorDriveError(f"conductor_coils.pickle unreadable: {e}") from e
    if not isinstance(coils, list) or not coils:
        raise ConductorDriveError("conductor_coils.pickle must be a non-empty list")
    elements: List[str] = []
    for entry in coils:
        if not isinstance(entry, dict):
            raise ConductorDriveError("conductor coil entries must be dicts")
        if not entry.get("static_only"):
            raise ConductorDriveError(
                f"conductor entry {entry.get('name')!r} missing static_only marker — "
                "refusing a pickle that could be mistaken for a dynamic machine part"
            )
        rho = entry.get("resistivity")
        if rho is None or not (isinstance(rho, float) and math.isnan(rho)):
            raise ConductorDriveError(
                f"conductor entry {entry.get('name')!r}: resistivity must be the NaN "
                f"fail-loud marker (got {rho!r}) — ADR-005 forbids a real ρ here"
            )
        elements.append(str(entry.get("name") or ""))
    if any(not e for e in elements):
        raise ConductorDriveError("conductor coil entries must all carry a name")
    import pandas as pd

    try:
        df = pd.read_csv(csv_path, nrows=1)
    except Exception as e:
        raise ConductorDriveError(f"conductor_currents.csv unreadable: {e}") from e
    cols = [str(c) for c in df.columns]
    if cols[:1] != ["time"] or cols[1:] != elements:
        raise ConductorDriveError(
            "conductor_currents.csv columns do not match conductor_coils.pickle "
            "element order — refusing an ambiguous mapping"
        )
    try:
        full = pd.read_csv(csv_path, usecols=["time"])
        t = full["time"].to_numpy(dtype=float)
    except Exception as e:
        raise ConductorDriveError(f"conductor_currents.csv time unreadable: {e}") from e
    if t.size < 2 or not np.all(np.isfinite(t)) or not np.all(np.diff(t) > 0):
        raise ConductorDriveError("conductor_currents.csv time must be finite and increasing")
    return (
        ConductorDrive(
            coils_pickle=coils_path,
            currents_csv=csv_path,
            elements=tuple(elements),
            t_min_s=float(t[0]),
            t_max_s=float(t[-1]),
            policy_sha256=sha256_file(auth) or "",
            coils_sha256=sha256_file(coils_path) or "",
        ),
        "ok",
    )