"""Authority-gated input-uncertainty propagation -> KPI error budget (A5).

GUM-style Type-B thinking: declared input uncertainties are sampled
deterministically (seeded Gaussian draws), each draw re-solves the forward GS
problem, and the spread of *derived physics KPIs* is reported as an error
budget.

Philosophy
----------
- No uncertainty is ever assumed. The shipped authority is
  ``status=awaiting_authority`` with an empty ``uncertainties`` map — the
  stage then soft-skips with an honest ``awaiting_authority`` report
  (UNMEASURED, never a fabricated budget).
- Fail-fast on malformed authority or on declared fields that are not present
  in the base inputs (a declared-but-unusable field is a blocking defect).
- Deterministic: fixed seed + same inputs => identical budget (design law 1).
- The loaded authority is snapshotted with its sha256 next to the budget.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

import numpy as np


class UncertaintyAuthorityError(ValueError):
    """Malformed / unusable uncertainty authority — blocking."""


@dataclass(frozen=True)
class UncertaintyAuthority:
    authority_name: str = "uncertainty_propagation"
    authority_version: str = "1.0.0"
    status: str = "awaiting_authority"
    enabled: bool = False
    n_samples: int = 8
    seed: int = 0
    uncertainties: Dict[str, Dict[str, float]] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return (
            self.status == "ready"
            and bool(self.enabled)
            and bool(self.uncertainties)
            and int(self.n_samples) > 0
        )


def load_uncertainty_authority(path: Path) -> UncertaintyAuthority:
    """Load + validate the declared authority (fail fast on bad structure)."""
    p = Path(path)
    if not p.is_file():
        raise UncertaintyAuthorityError(f"uncertainty_authority not found: {p}")
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise UncertaintyAuthorityError(f"invalid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise UncertaintyAuthorityError("root must be an object")
    status = obj.get("status", "awaiting_authority")
    if status not in ("ready", "awaiting_authority"):
        raise UncertaintyAuthorityError(f"unsupported status {status!r}")
    enabled = obj.get("enabled", False)
    if not isinstance(enabled, bool):
        raise UncertaintyAuthorityError("enabled must be a boolean")
    n_samples = obj.get("n_samples", 8)
    if not isinstance(n_samples, int) or n_samples < 0 or n_samples > 1000:
        raise UncertaintyAuthorityError("n_samples must be an int in [0, 1000]")
    seed = obj.get("seed", 0)
    if not isinstance(seed, int):
        raise UncertaintyAuthorityError("seed must be an int")
    unc = obj.get("uncertainties", {})
    if not isinstance(unc, dict):
        raise UncertaintyAuthorityError("uncertainties must be an object")
    clean: Dict[str, Dict[str, float]] = {}
    for name, spec in unc.items():
        if not isinstance(spec, dict) or not spec:
            raise UncertaintyAuthorityError(f"uncertainty {name!r} must be a non-empty object")
        if set(spec) - {"rel", "abs"}:
            raise UncertaintyAuthorityError(
                f"uncertainty {name!r} allows only keys rel/abs, got {sorted(spec)}"
            )
        for k in spec:
            v = spec[k]
            if not isinstance(v, (int, float)) or isinstance(v, bool) or float(v) <= 0.0:
                raise UncertaintyAuthorityError(
                    f"uncertainty {name!r}.{k} must be a positive number"
                )
        clean[str(name)] = {k: float(v) for k, v in spec.items()}
    return UncertaintyAuthority(
        authority_name=str(obj.get("authority_name", "uncertainty_propagation")),
        authority_version=str(obj.get("authority_version", "1.0.0")),
        status=status,
        enabled=enabled,
        n_samples=n_samples,
        seed=seed,
        uncertainties=clean,
    )


def snapshot_authority(authority: UncertaintyAuthority, path: Path, source: Path) -> Path:
    """Write the loaded authority + sha256 of its source file (snapshot/hashing law)."""
    digest = hashlib.sha256(Path(source).read_bytes()).hexdigest()
    payload = {
        "authority": {
            "authority_name": authority.authority_name,
            "authority_version": authority.authority_version,
            "status": authority.status,
            "enabled": authority.enabled,
            "n_samples": authority.n_samples,
            "seed": authority.seed,
            "uncertainties": authority.uncertainties,
        },
        "source_path": str(source),
        "source_sha256": digest,
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def sample_inputs(
    base_inputs: Mapping[str, float],
    authority: UncertaintyAuthority,
    rng: np.random.Generator,
) -> Dict[str, float]:
    """Draw one sampled input set: value*(1+rel*z) or value+abs*z, z ~ N(0,1)."""
    out = {k: float(v) for k, v in base_inputs.items()}
    for name, spec in authority.uncertainties.items():
        v = out[name]
        z = float(rng.standard_normal())
        if "rel" in spec:
            out[name] = float(v * (1.0 + spec["rel"] * z))
        else:
            out[name] = float(v + spec["abs"] * z)
    return out


def _budget(values: List[float]) -> Dict[str, float]:
    arr = np.asarray(values, dtype=float)
    return {
        "mean": float(np.mean(arr)),
        "std": float(np.std(arr, ddof=0)),
        "min": float(np.min(arr)),
        "max": float(np.max(arr)),
        "spread": float(np.max(arr) - np.min(arr)),
    }


def propagate(
    *,
    base_inputs: Mapping[str, float],
    authority: UncertaintyAuthority,
    solve_once: Callable[[Dict[str, float]], Optional[Mapping[str, float]]],
) -> Dict[str, Any]:
    """Run the seeded perturbation loop and build the KPI error budget.

    ``solve_once(sampled_inputs)`` must return a flat KPI mapping (or None when
    a draw failed). Returns a JSON-serializable report; never raises on a
    failed draw — failed draws are counted, all failed => honest empty budget.
    """
    if not authority.active:
        return {
            "status": "awaiting_authority",
            "enabled": bool(authority.enabled),
            "declared_status": authority.status,
            "n_samples": 0,
            "kpi_budget": {},
            "failed_draws": 0,
            "unmeasured": [
                "kpi_error_budget UNMEASURED: uncertainty_authority is "
                f"{authority.status!r} with "
                f"{len(authority.uncertainties)} declared uncertainty field(s)"
            ],
        }
    missing = sorted(set(authority.uncertainties) - set(base_inputs))
    if missing:
        raise UncertaintyAuthorityError(
            f"declared uncertainty fields not present in base inputs: {missing}"
        )

    rng = np.random.default_rng(authority.seed)
    kpi_samples: Dict[str, List[float]] = {}
    failed = 0
    for _ in range(int(authority.n_samples)):
        sampled = sample_inputs(base_inputs, authority, rng)
        try:
            kpis = solve_once(sampled)
        except Exception:  # noqa: BLE001 — a failed draw is counted, not hidden
            kpis = None
        if not kpis:
            failed += 1
            continue
        for k, v in kpis.items():
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if fv != fv:  # NaN
                continue
            kpi_samples.setdefault(str(k), []).append(fv)

    budget = {k: _budget(vs) for k, vs in sorted(kpi_samples.items()) if vs}
    status = "ok" if budget else "all_draws_failed"
    report: Dict[str, Any] = {
        "status": status,
        "declared_status": authority.status,
        "n_samples": int(authority.n_samples),
        "seed": int(authority.seed),
        "failed_draws": failed,
        "kpi_budget": budget,
        "uncertainties": authority.uncertainties,
    }
    if not budget:
        report["unmeasured"] = [
            "kpi_error_budget UNMEASURED: every sampled draw failed to produce KPIs"
        ]
    return report


def resolve_authority_path(
    inputs_dir: Path, repo_root: Optional[Path] = None
) -> Optional[Path]:
    """Prefer the run-snapshotted copy, else the repo-declared configs copy."""
    for cand in (
        Path(inputs_dir) / "uncertainty_authority.json",
        Path(repo_root) / "configs" / "uncertainty_authority.json" if repo_root else None,
        Path(__file__).resolve().parents[2] / "configs" / "uncertainty_authority.json",
    ):
        if cand is not None and cand.is_file():
            return cand
    return None
