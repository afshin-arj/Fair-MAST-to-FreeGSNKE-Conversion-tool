"""Forward-solve uniqueness basin sweep (Tier-2 #5).

Re-runs the forward GS solve from declared perturbed initial guesses and
compares the converged roots against the baseline root. Divergent roots
(beyond declared tolerances) surface as certify warning
``forward_solution_nonunique``; perturbed starts that fail to converge
surface as ``forward_solution_uniqueness_inconclusive``. This operationalizes
multi-root testing (the Nuclear Fusion 2025 multiple-solutions paper cited by
the programme-screen advisory) instead of warning blind.

Philosophy
----------
- **Declared execution numerics** (perturbation patterns, root-discrimination
  tolerances) live in ``configs/uniqueness_authority.json`` (law 2). The
  tolerances are solver-method choices for deciding whether two converged
  roots are the SAME equilibrium - not machine metrology, and labelled so.
- **Fail fast** on malformed declared authority (law 3); an inactive
  authority soft-skips with an honest ``not_run`` report and zero extra
  solves.
- **Deterministic**: explicit perturbation list, no RNG (law 1). Same
  authority + same inputs => identical sweep report.
- **Never invents**: a KPI missing from any root is reported under
  ``unmeasured`` and excluded from the verdict (law 4).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

# mu0 / (2*pi) = 2e-7 H/m. Poloidal-flux scale for a current Ip is
# mu0*Ip/(2*pi) [Wb/rad]; the declared perturbation amplitude is a fraction
# of that scale (method parameter, declared in the authority).
MU0_OVER_2PI = 2.0e-7

# KPI keys the sweep compares (lcfs handled separately via polyline distance).
SCALAR_KPIS: Tuple[str, ...] = (
    "q95",
    "q0",
    "beta_n",
    "li",
    "ip_A",
    "elongation_eff",
    "minor_radius_m",
)
LCFS_KPI = "lcfs_mean_nn_m"


class UniquenessAuthorityError(ValueError):
    pass


@dataclass(frozen=True)
class UniquenessAuthority:
    authority_name: str
    authority_version: str
    status: str
    enabled: bool
    rel_amplitude: float
    perturbations: Tuple[Dict[str, Any], ...]
    tolerances: Dict[str, float]
    basis: str = ""
    source_path: Optional[Path] = None

    @property
    def active(self) -> bool:
        return (
            self.status == "ready"
            and bool(self.enabled)
            and len(self.perturbations) > 0
        )


def load_uniqueness_authority(path: Path) -> UniquenessAuthority:
    """Load + validate the declared authority (fail fast on bad structure)."""
    p = Path(path)
    if not p.is_file():
        raise UniquenessAuthorityError(f"uniqueness_authority not found: {p}")
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise UniquenessAuthorityError(f"invalid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise UniquenessAuthorityError("root must be an object")
    status = obj.get("status")
    if not isinstance(status, str) or not status:
        raise UniquenessAuthorityError("status must be a non-empty string")
    enabled = obj.get("enabled")
    if not isinstance(enabled, bool):
        raise UniquenessAuthorityError("enabled must be a boolean")
    rel = obj.get("rel_amplitude")
    if not isinstance(rel, (int, float)) or isinstance(rel, bool) or float(rel) <= 0.0:
        raise UniquenessAuthorityError("rel_amplitude must be a positive number")
    perts = obj.get("perturbations")
    if not isinstance(perts, list):
        raise UniquenessAuthorityError("perturbations must be a list")
    clean_perts: List[Dict[str, Any]] = []
    for i, spec in enumerate(perts):
        if not isinstance(spec, dict) or not spec:
            raise UniquenessAuthorityError(
                f"perturbations[{i}] must be a non-empty object"
            )
        if set(spec) - {"mode_m", "mode_n", "sign"}:
            raise UniquenessAuthorityError(
                f"perturbations[{i}] allows only keys mode_m/mode_n/sign, "
                f"got {sorted(spec)}"
            )
        m = spec.get("mode_m")
        n = spec.get("mode_n")
        s = spec.get("sign", 1)
        if not isinstance(m, int) or isinstance(m, bool) or m < 1:
            raise UniquenessAuthorityError(f"perturbations[{i}].mode_m must be an int >= 1")
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise UniquenessAuthorityError(f"perturbations[{i}].mode_n must be an int >= 1")
        if s not in (1, -1):
            raise UniquenessAuthorityError(f"perturbations[{i}].sign must be 1 or -1")
        clean_perts.append({"mode_m": int(m), "mode_n": int(n), "sign": int(s)})
    if enabled and status == "ready" and not clean_perts:
        raise UniquenessAuthorityError(
            "enabled=true + status=ready but perturbations is empty "
            "(fail-fast contradiction)"
        )
    tols = obj.get("tolerances")
    if not isinstance(tols, dict) or not tols:
        raise UniquenessAuthorityError("tolerances must be a non-empty object")
    clean_tols: Dict[str, float] = {}
    for k, v in tols.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool) or float(v) <= 0.0:
            raise UniquenessAuthorityError(
                f"tolerances.{k} must be a positive number"
            )
        clean_tols[str(k)] = float(v)
    return UniquenessAuthority(
        authority_name=str(obj.get("authority_name", "forward_solution_uniqueness")),
        authority_version=str(obj.get("authority_version", "1.0.0")),
        status=status,
        enabled=enabled,
        rel_amplitude=float(rel),
        perturbations=tuple(clean_perts),
        tolerances=clean_tols,
        basis=str(obj.get("basis", "")),
        source_path=p,
    )


def resolve_uniqueness_authority_path(
    inputs_dir: Path, repo_root: Optional[Path] = None
) -> Optional[Path]:
    """Prefer the run-snapshotted copy, else the repo-declared configs copy."""
    for cand in (
        Path(inputs_dir) / "uniqueness_authority.json",
        Path(repo_root) / "configs" / "uniqueness_authority.json"
        if repo_root
        else None,
        Path(__file__).resolve().parents[2]
        / "configs"
        / "uniqueness_authority.json",
    ):
        if cand is not None and cand.is_file():
            return cand
    return None


def snapshot_uniqueness_authority(
    authority: UniquenessAuthority, path: Path, source: Path
) -> Path:
    """Write the loaded authority + sha256 of its source file (snapshot law)."""
    digest = hashlib.sha256(Path(source).read_bytes()).hexdigest()
    payload = {
        "authority": {
            "authority_name": authority.authority_name,
            "authority_version": authority.authority_version,
            "status": authority.status,
            "enabled": authority.enabled,
            "rel_amplitude": authority.rel_amplitude,
            "perturbations": [dict(p) for p in authority.perturbations],
            "tolerances": dict(authority.tolerances),
        },
        "source_path": str(source),
        "source_sha256": digest,
    }
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


def perturbation_amplitude_wb_per_rad(rel_amplitude: float, ip_A: float) -> float:
    """Declared amplitude = rel_amplitude * (mu0/2pi) * |Ip| [Wb/rad]."""
    return float(rel_amplitude) * MU0_OVER_2PI * abs(float(ip_A))


def perturbation_pattern(
    R: np.ndarray,
    Z: np.ndarray,
    *,
    Rmin: float,
    Rmax: float,
    Zmin: float,
    Zmax: float,
    mode_m: int,
    mode_n: int,
) -> np.ndarray:
    """Smooth deterministic basin-probe pattern sin(m*pi*rbar)*cos(n*pi*zbar)."""
    rbar = (np.asarray(R, dtype=float) - float(Rmin)) / (float(Rmax) - float(Rmin))
    zbar = (np.asarray(Z, dtype=float) - float(Zmin)) / (float(Zmax) - float(Zmin))
    return np.sin(int(mode_m) * np.pi * rbar) * np.cos(int(mode_n) * np.pi * zbar)


def apply_psi_perturbation(
    eq: Any, spec: Dict[str, Any], ip_A: float
) -> Dict[str, Any]:
    """Perturb ``eq``'s initial plasma-psi guess in place (deterministic).

    Rebuilds ``eq.psi_func_interp`` so FreeGSNKE's constructor-time spline
    cache matches the perturbed array, and clears ``eq.solved``.
    Returns the applied spec details for provenance.
    """
    from scipy import interpolate  # scipy is a declared repo dependency

    R = np.asarray(eq.R, dtype=float)
    Z = np.asarray(eq.Z, dtype=float)
    sign = int(spec.get("sign", 1))
    amp = sign * perturbation_amplitude_wb_per_rad(
        float(spec["rel_amplitude"]), float(ip_A)
    )
    pattern = perturbation_pattern(
        R,
        Z,
        Rmin=float(eq.Rmin),
        Rmax=float(eq.Rmax),
        Zmin=float(eq.Zmin),
        Zmax=float(eq.Zmax),
        mode_m=int(spec["mode_m"]),
        mode_n=int(spec["mode_n"]),
    )
    eq.plasma_psi = np.asarray(eq.plasma_psi, dtype=float) + amp * pattern
    eq.psi_func_interp = interpolate.RectBivariateSpline(
        R[:, 0], Z[0, :], eq.plasma_psi
    )
    eq.solved = False
    return {
        "mode_m": int(spec["mode_m"]),
        "mode_n": int(spec["mode_n"]),
        "sign": sign,
        "rel_amplitude": float(spec["rel_amplitude"]),
        "amplitude_wb_per_rad": amp,
    }


def normalize_root(
    gs: Any,
    *,
    extract_scalars: Callable[[Any], Dict[str, Any]],
    extract_lcfs: Callable[[Any], Optional[Tuple[np.ndarray, np.ndarray]]],
) -> Dict[str, Any]:
    """Uniform per-root record from an in-process or venv-solve result."""
    kpis: Dict[str, float] = {}
    lcfs_R: Optional[np.ndarray] = None
    lcfs_Z: Optional[np.ndarray] = None
    converged = False
    rel_change: Optional[float] = None
    error: Optional[str] = None
    if not isinstance(gs, dict):
        return {
            "converged": False,
            "rel_change": None,
            "kpis": {},
            "lcfs_R": None,
            "lcfs_Z": None,
            "error": f"unexpected_root_result:{type(gs).__name__}",
        }
    converged = bool(gs.get("converged", False))
    rc = gs.get("rel_change")
    if isinstance(rc, (int, float)) and np.isfinite(float(rc)):
        rel_change = float(rc)
    scal: Dict[str, Any] = {}
    if gs.get("eq") is not None:
        try:
            p = extract_scalars(gs["eq"]) or {}
            if isinstance(p, dict):
                scal = p.get("scalars") or {}
        except Exception as e:  # noqa: BLE001
            error = f"scalars_extract_failed:{type(e).__name__}:{e}"
        try:
            lc = extract_lcfs(gs["eq"])
            if lc is not None:
                lcfs_R = np.asarray(lc[0], dtype=float)
                lcfs_Z = np.asarray(lc[1], dtype=float)
        except Exception as e:  # noqa: BLE001
            error = error or f"lcfs_extract_failed:{type(e).__name__}:{e}"
    p2 = gs.get("physics_scalars")
    if isinstance(p2, dict) and isinstance(p2.get("scalars"), dict):
        scal = {**p2["scalars"], **scal}
    for k in SCALAR_KPIS:
        v = scal.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(float(v)):
            kpis[k] = float(v)
    if lcfs_R is None and gs.get("lcfs_R") is not None:
        try:
            lcfs_R = np.asarray(gs["lcfs_R"], dtype=float)
            lcfs_Z = np.asarray(gs["lcfs_Z"], dtype=float)
        except Exception:  # noqa: BLE001
            lcfs_R = None
            lcfs_Z = None
    return {
        "converged": converged,
        "rel_change": rel_change,
        "kpis": kpis,
        "lcfs_R": lcfs_R,
        "lcfs_Z": lcfs_Z,
        "error": error,
    }


def _compare_kpis(
    baseline: Dict[str, Any],
    roots: List[Dict[str, Any]],
    tolerances: Dict[str, float],
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    from .shape_scorecard import polyline_mean_nearest_distance_m

    assessed: Dict[str, Dict[str, Any]] = {}
    unmeasured: List[str] = []

    tol_lcfs = tolerances.get(LCFS_KPI)
    if tol_lcfs is not None:
        b_R, b_Z = baseline.get("lcfs_R"), baseline.get("lcfs_Z")
        per_root = []
        ok = b_R is not None and b_Z is not None
        if ok:
            for r in roots:
                if r.get("lcfs_R") is None or r.get("lcfs_Z") is None:
                    ok = False
                    break
                met = polyline_mean_nearest_distance_m(
                    np.asarray(b_R, dtype=float),
                    np.asarray(b_Z, dtype=float),
                    np.asarray(r["lcfs_R"], dtype=float),
                    np.asarray(r["lcfs_Z"], dtype=float),
                )
                d = met.get("mean_nn_symmetric_m")
                if d is None or not np.isfinite(float(d)):
                    ok = False
                    break
                per_root.append(float(d))
        if ok and per_root:
            dev = float(np.max(per_root))
            assessed[LCFS_KPI] = {
                "max_abs_dev": dev,
                "tolerance": float(tol_lcfs),
                "within": dev <= float(tol_lcfs),
            }
        else:
            unmeasured.append(LCFS_KPI)

    for kpi, tol in tolerances.items():
        if kpi == LCFS_KPI:
            continue
        vals = [baseline.get("kpis", {}).get(kpi)]
        vals.extend(r.get("kpis", {}).get(kpi) for r in roots)
        if any(v is None for v in vals):
            unmeasured.append(kpi)
            continue
        fv = [float(v) for v in vals]
        dev = float(np.max(np.abs(np.asarray(fv[1:]) - fv[0])))
        assessed[kpi] = {
            "max_abs_dev": dev,
            "tolerance": float(tol),
            "within": dev <= float(tol),
        }
    return assessed, unmeasured


def run_uniqueness_sweep(
    *,
    authority: UniquenessAuthority,
    baseline: Optional[Dict[str, Any]],
    solve_root: Callable[[Dict[str, Any]], Dict[str, Any]],
    ip_A: float,
) -> Dict[str, Any]:
    """Perturbed-restart basin sweep; report-only (never raises on root failure).

    ``solve_root`` receives a perturbation spec (rel_amplitude/mode_m/mode_n/
    sign) and returns a ``normalize_root``-shaped record. Statuses:
    ``not_run`` (inactive authority, zero solves), ``ok`` (all roots converged,
    verdict issued), ``inconclusive`` (a root failed or no KPI assessable).
    """
    base_report: Dict[str, Any] = {
        "declared_status": authority.status,
        "enabled": authority.enabled,
        "n_perturbations": len(authority.perturbations),
        "rel_amplitude": authority.rel_amplitude,
        "amplitude_formula": (
            "sign * rel_amplitude * (mu0/2pi) * |Ip_A| * "
            "sin(mode_m*pi*rbar)*cos(mode_n*pi*zbar)"
        ),
        "ip_A_scale": float(ip_A),
        "notes": [],
    }
    if not authority.active:
        reason = (
            "enabled=false"
            if not authority.enabled
            else f"status={authority.status}"
        )
        if authority.status == "ready" and authority.enabled and not authority.perturbations:
            reason = "perturbations empty"
        return {
            **base_report,
            "status": "not_run",
            "unique": None,
            "reason": reason,
            "roots": [],
            "assessed": {},
            "unmeasured": [],
        }
    baseline_usable = isinstance(baseline, dict) and bool(
        baseline.get("kpis") or baseline.get("lcfs_R") is not None
    )
    if not baseline_usable:
        return {
            **base_report,
            "status": "inconclusive",
            "unique": None,
            "reason": "baseline_root_unavailable",
            "roots": [],
            "assessed": {},
            "unmeasured": [],
            "notes": ["baseline root missing or unusable (no KPIs, no LCFS) - cannot compare roots"],
        }

    roots: List[Dict[str, Any]] = []
    failed: List[str] = []
    for i, pert in enumerate(authority.perturbations):
        spec = {
            "index": i,
            "mode_m": int(pert["mode_m"]),
            "mode_n": int(pert["mode_n"]),
            "sign": int(pert["sign"]),
            "rel_amplitude": authority.rel_amplitude,
            "amplitude_wb_per_rad": perturbation_amplitude_wb_per_rad(
                authority.rel_amplitude, ip_A
            )
            * int(pert["sign"]),
        }
        try:
            rec = solve_root(spec)
        except Exception as e:  # noqa: BLE001
            rec = {
                "converged": False,
                "rel_change": None,
                "kpis": {},
                "lcfs_R": None,
                "lcfs_Z": None,
                "error": f"{type(e).__name__}: {e}",
            }
        if not isinstance(rec, dict):
            rec = {"converged": False, "kpis": {}, "error": "bad_root_record"}
        rec = {
            **rec,
            "spec": spec,
            "converged": bool(rec.get("converged", False)),
            "kpis": dict(rec.get("kpis") or {}),
        }
        roots.append(rec)
        if not rec["converged"]:
            failed.append(f"root[{i}]")

    # LCFS arrays participate in the comparison but are stripped from the
    # JSON report (arrays would bloat it; the deviation is reported instead).
    def _report_roots(rs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [
            {k: v for k, v in r.items() if k not in ("lcfs_R", "lcfs_Z")}
            for r in rs
        ]

    if failed:
        return {
            **base_report,
            "status": "inconclusive",
            "unique": None,
            "reason": "root_not_converged",
            "roots": _report_roots(roots),
            "assessed": {},
            "unmeasured": [],
            "notes": [
                "perturbed restart did not converge: "
                + ", ".join(failed)
                + " (uniqueness not established - amplitude may exceed the "
                "basin, or the solver stalled)"
            ],
        }

    assessed, unmeasured = _compare_kpis(baseline, roots, authority.tolerances)
    if not assessed:
        return {
            **base_report,
            "status": "inconclusive",
            "unique": None,
            "reason": "no_assessable_kpi",
            "roots": _report_roots(roots),
            "assessed": {},
            "unmeasured": unmeasured,
            "notes": ["no declared-tolerance KPI available in every root"],
        }

    unique = all(a["within"] for a in assessed.values())
    diverged = sorted(k for k, a in assessed.items() if not a["within"])
    return {
        **base_report,
        "status": "ok",
        "unique": bool(unique),
        "reason": "all_roots_same_within_tolerance" if unique else "roots_diverged",
        "roots": _report_roots(roots),
        "assessed": assessed,
        "unmeasured": unmeasured,
        "diverged_kpis": diverged,
        "notes": (
            []
            if unique
            else [
                "roots diverged beyond declared tolerances on: "
                + ", ".join(diverged)
            ]
        ),
    }
