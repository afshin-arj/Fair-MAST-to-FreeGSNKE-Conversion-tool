"""Cohort validation study (Tier-2 #6): measured FreeGSNKE-vs-EFIT++ disagreement.

Discovers local run directories that carry ``04_efit_compare`` products,
aggregates per-quantity disagreement statistics (LCFS nearest-neighbour
distance, midplane radii, q95, ...) across the cohort, and emits a
provenance-stamped report. ``--emit-thresholds`` converts a sufficiently
large cohort into a declared ``cohort_thresholds`` authority the preflight
screen can cite - the evidence-based replacement for keyword-only
suitability guesses.

Philosophy
----------
- **Aggregates only measured products already on disk**; never re-solves,
  never invents rows (law 4). Per-KPI ``n`` is honest: a missing row is
  missing, not zero.
- **Evidence-based thresholds are PROPOSED** in the report and activated only
  by an explicit ``--emit-thresholds`` action that records the source report
  sha256 and cohort size (laws 2 and 6). The screen advisory never flips a
  shot unsuitable - report-only, with the cohort citation in the message.
- **Deterministic**: no timestamps in the report; same inputs => same bytes
  (law 1). ASCII-only output (Windows cp1252 consoles).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

COHORT_VERSION = "cohort_validation/1"

# Default activation floor for --emit-thresholds (declared in the emitted
# file; a method choice for statistical power, overridable only explicitly
# with the override recorded).
MIN_SHOTS_FOR_ACTIVATION = 10

# Headline metric first in reports/tables.
LCFS_KPI = "lcfs_mean_nn_m"
# Pentland et al. boundary metrics (arXiv:2407.12432 eq. 5.1/5.2) — FreeGSNKE-only
# values (reference-threshold metrics, no EFIT delta), aggregated like LCFS_KPI.
ZETA_KPI = "lcfs_zeta_max_m"
ETA_KPI = "lcfs_eta_domain_mismatch"
PENTLAND_KPIS = (ZETA_KPI, ETA_KPI)


class CohortError(ValueError):
    pass


def _finite_number(v: Any) -> Optional[float]:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        if np.isfinite(f):
            return f
    return None


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def discover_cohort_runs(runs_dir: Path) -> List[Dict[str, Any]]:
    """Numeric shot dirs under ``runs_dir`` that carry a shape scorecard."""
    runs_dir = Path(runs_dir)
    out: List[Dict[str, Any]] = []
    if not runs_dir.is_dir():
        return out
    for child in runs_dir.iterdir():
        if not child.is_dir() or not child.name.isdigit():
            continue
        sc = child / "04_efit_compare" / "shape_scorecard.json"
        if sc.is_file():
            out.append({"shot": int(child.name), "run_dir": child, "scorecard": sc})
    out.sort(key=lambda e: int(e["shot"]))
    return out


def _stats(values: List[float]) -> Dict[str, Any]:
    a = np.asarray(values, dtype=float)
    return {
        "n": int(a.size),
        "mean": float(np.mean(a)),
        "median": float(np.median(a)),
        "rmse": float(np.sqrt(np.mean(np.square(a)))),
        "max_abs": float(np.max(np.abs(a))),
        "p95_abs": float(np.percentile(np.abs(a), 95)),
    }


def load_shot_metrics(run_dir: Path, *, shot: int) -> Dict[str, Any]:
    """One run's measured disagreement products (raises CohortError if unreadable)."""
    run_dir = Path(run_dir)
    sc_path = run_dir / "04_efit_compare" / "shape_scorecard.json"
    try:
        obj = json.loads(sc_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise CohortError(f"shot {shot}: unreadable scorecard: {type(e).__name__}: {e}") from e
    if not isinstance(obj, dict):
        raise CohortError(f"shot {shot}: scorecard root must be an object")

    deltas: Dict[str, float] = {}
    units: Dict[str, str] = {}
    for row in obj.get("rows") or []:
        if not isinstance(row, dict):
            continue
        q = str(row.get("quantity") or "")
        if not q:
            continue
        d = _finite_number(row.get("delta_freegsnke_minus_efit"))
        if d is not None:
            deltas[q] = d
        u = row.get("unit")
        if isinstance(u, str) and u:
            units.setdefault(q, u)

    lcfs = _finite_number((obj.get("lcfs_distance") or {}).get("mean_nn_symmetric_m"))
    if lcfs is not None:
        units.setdefault(LCFS_KPI, "m")
    for kpi, val, unit in _pentland_measured(obj):
        if val is not None:
            units.setdefault(kpi, unit)

    t_s: Optional[float] = None
    fr_status: Optional[str] = None
    sources: List[Dict[str, str]] = [
        {
            "path": str(sc_path.relative_to(run_dir)).replace("\\", "/"),
            "sha256": _sha256(sc_path),
        }
    ]
    fr_path = run_dir / "04_efit_compare" / "forward_replay" / "FORWARD_REPLAY.json"
    if fr_path.is_file():
        try:
            fr = json.loads(fr_path.read_text(encoding="utf-8"))
            if isinstance(fr, dict):
                t_s = _finite_number(fr.get("t_s"))
                st = fr.get("status")
                fr_status = str(st) if st is not None else None
                sources.append(
                    {
                        "path": str(fr_path.relative_to(run_dir)).replace("\\", "/"),
                        "sha256": _sha256(fr_path),
                    }
                )
        except Exception:  # noqa: BLE001
            pass

    return {
        "shot": int(shot),
        "t_s": t_s,
        "forward_replay_status": fr_status,
        "deltas": deltas,
        LCFS_KPI: lcfs,
        **{kpi: val for kpi, val, _ in _pentland_measured(obj)},
        "units": units,
        "sources": sources,
    }


def _pentland_measured(obj: Dict[str, Any]) -> List[Tuple[str, Optional[float], str]]:
    """[(kpi, value, unit)] for the Pentland boundary metrics of one scorecard.

    Prefers the ``pentland_zeta_eta`` block (computed by the shipped metric);
    falls back to the ``lcfs_zeta_max`` / ``lcfs_eta_domain_mismatch`` rows.
    Missing values are None — never zero-filled (law 4).
    """
    out: List[Tuple[str, Optional[float], str]] = []
    block = obj.get("pentland_zeta_eta") if isinstance(obj.get("pentland_zeta_eta"), dict) else {}
    zeta = _finite_number(block.get("zeta_max_m"))
    eta = _finite_number(block.get("eta_domain_mismatch"))
    rows = {
        str(r.get("quantity")): r
        for r in (obj.get("rows") or [])
        if isinstance(r, dict) and r.get("quantity")
    }
    if zeta is None:
        zeta = _finite_number((rows.get("lcfs_zeta_max") or {}).get("freegsnke"))
    if eta is None:
        eta = _finite_number((rows.get("lcfs_eta_domain_mismatch") or {}).get("freegsnke"))
    out.append((ZETA_KPI, zeta, "m"))
    out.append((ETA_KPI, eta, ""))
    return out


def build_cohort_report(
    metrics: List[Dict[str, Any]],
    *,
    runs_dir: Path,
    skipped: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Aggregate per-quantity disagreement statistics across the cohort."""
    quantities = sorted({q for m in metrics for q in (m.get("deltas") or {})})
    per_quantity: Dict[str, Any] = {}
    for q in quantities:
        pairs = [
            (m["shot"], m["deltas"][q]) for m in metrics if q in (m.get("deltas") or {})
        ]
        block = _stats([v for _, v in pairs])
        block["unit"] = (metrics[0].get("units") or {}).get(q, "")
        block["values_by_shot"] = {str(s): v for s, v in pairs}
        per_quantity[q] = block

    lcfs_pairs = [
        (m["shot"], m[LCFS_KPI])
        for m in metrics
        if m.get(LCFS_KPI) is not None
    ]
    if lcfs_pairs:
        lcfs_block = _stats([v for _, v in lcfs_pairs])
        lcfs_block["unit"] = "m"
        lcfs_block["values_by_shot"] = {str(s): v for s, v in lcfs_pairs}
    else:
        lcfs_block = {"n": 0, "unit": "m", "values_by_shot": {}}

    pentland_blocks: Dict[str, Dict[str, Any]] = {}
    for kpi in PENTLAND_KPIS:
        pairs = [(m["shot"], m[kpi]) for m in metrics if m.get(kpi) is not None]
        block: Dict[str, Any]
        if pairs:
            block = _stats([v for _, v in pairs])
            block["unit"] = "m" if kpi == ZETA_KPI else ""
            block["values_by_shot"] = {str(s): v for s, v in pairs}
        else:
            block = {"n": 0, "unit": "m" if kpi == ZETA_KPI else "", "values_by_shot": {}}
        pentland_blocks[kpi] = block

    thresholds: Dict[str, float] = {
        q: b["p95_abs"] for q, b in per_quantity.items() if b["n"] > 0
    }
    if lcfs_block.get("n"):
        thresholds[LCFS_KPI] = lcfs_block["p95_abs"]
    for kpi, block in pentland_blocks.items():
        if block.get("n"):
            thresholds[kpi] = block["p95_abs"]

    sources: List[Dict[str, Any]] = []
    for m in metrics:
        for s in m.get("sources") or []:
            sources.append({"shot": m["shot"], **s})

    report: Dict[str, Any] = {
        "cohort_version": COHORT_VERSION,
        "runs_dir": str(runs_dir).replace("\\", "/"),
        "n_shots": len(metrics),
        "shots": [int(m["shot"]) for m in metrics],
        LCFS_KPI: lcfs_block,
        **pentland_blocks,
        "per_quantity": per_quantity,
        "proposed_suitability_thresholds": {
            "status": "proposed_not_activated",
            "derivation": (
                "cohort p95 of |FreeGSNKE - EFIT++| per quantity over the "
                "listed shots"
            ),
            "min_shots_for_activation": MIN_SHOTS_FOR_ACTIVATION,
            "thresholds": thresholds,
            "basis": (
                "measured disagreement from local runs; a declared method "
                "parameter - review before activation (never auto-applied)"
            ),
        },
        "sources": sources,
        "notes": [
            "Aggregated from existing04_efit_compare products only; no re-solve, "
            "no invented rows. Per-quantity n counts shots where BOTH values "
            "exist (delta present), never zeros for missing data.",
            "Thresholds above are PROPOSED. Activate explicitly with: "
            "mast-freegsnke cohort --emit-thresholds configs/cohort_thresholds.json",
        ],
    }
    if skipped:
        report["skipped"] = list(skipped)
        report["notes"].append(
            "Skipped runs are listed under 'skipped' with the exact read error."
        )
    return report


def format_cohort_report(report: Dict[str, Any]) -> str:
    """ASCII-only human-readable table (Windows cp1252 consoles)."""
    lines: List[str] = [
        f"Cohort validation: k={report.get('n_shots', 0)} runs "
        "(FreeGSNKE vs archived EFIT++)",
        f"  Runs dir: {report.get('runs_dir')}",
        "",
        f"  {'Quantity':<24} {'n':>3} {'median':>12} {'rmse':>12} "
        f"{'max_abs':>12} {'p95_abs':>12}",
        f"  {'-' * 24} {'-' * 3} {'-' * 12} {'-' * 12} {'-' * 12} {'-' * 12}",
    ]

    def _row(name: str, b: Dict[str, Any]) -> str:
        if not b.get("n"):
            return f"  {name:<24} {0:>3} {'(no data)':>12}"
        return (
            f"  {name:<24} {b['n']:>3} {b['median']:>12.6g} {b['rmse']:>12.6g} "
            f"{b['max_abs']:>12.6g} {b['p95_abs']:>12.6g}"
        )

    lcfs = report.get(LCFS_KPI) or {}
    lines.append(_row(LCFS_KPI, lcfs))
    for kpi in PENTLAND_KPIS:
        lines.append(_row(kpi, report.get(kpi) or {}))
    for q in sorted(report.get("per_quantity") or {}):
        lines.append(_row(q, report["per_quantity"][q]))

    prop = report.get("proposed_suitability_thresholds") or {}
    lines.extend(
        [
            "",
            f"  Proposed thresholds: {prop.get('status')} "
            f"(activation floor: min_shots={prop.get('min_shots_for_activation')})",
            "  Activation: mast-freegsnke cohort --emit-thresholds <file>",
        ]
    )
    for sk in report.get("skipped") or []:
        lines.append(f"  [SKIP] shot {sk.get('shot')}: {sk.get('reason')}")
    return "\n".join(lines)


def write_cohort_report(report: Dict[str, Any], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return out_path


def emit_cohort_thresholds(
    report: Dict[str, Any],
    out_path: Path,
    *,
    source_report: Optional[Path] = None,
    min_shots: int = MIN_SHOTS_FOR_ACTIVATION,
    allow_small_cohort: bool = False,
) -> Path:
    """Activate the report's proposed thresholds as a declared authority file."""
    n = int(report.get("n_shots") or 0)
    floor = int(min_shots)
    override: Optional[Dict[str, Any]] = None
    if n < floor and not allow_small_cohort:
        raise CohortError(
            f"cohort size k={n} is below the activation floor min_shots={floor}: "
            "run more cohort shots first, or pass --allow-small-cohort "
            "(the override is recorded in the emitted file)"
        )
    if n < floor:
        override = {
            "reason": "allow_small_cohort_flag",
            "n_shots": n,
            "min_shots": floor,
        }
    prop = report.get("proposed_suitability_thresholds") or {}
    thresholds = prop.get("thresholds") or {}
    if not thresholds:
        raise CohortError("report has no proposed thresholds to activate")
    clean: Dict[str, float] = {}
    for k, v in thresholds.items():
        fv = _finite_number(v)
        if fv is None or fv <= 0.0:
            raise CohortError(f"proposed threshold {k!r} is not a positive number")
        clean[str(k)] = float(fv)

    payload: Dict[str, Any] = {
        "authority_name": "cohort_thresholds",
        "authority_version": "1.0.0",
        "status": "active",
        "n_shots": n,
        "shots": list(report.get("shots") or []),
        "thresholds": clean,
        "derivation": prop.get("derivation"),
        "basis": prop.get("basis"),
        "activation_override": override,
    }
    if source_report is not None:
        sr = Path(source_report)
        if sr.is_file():
            payload["source_report"] = str(sr).replace("\\", "/")
            payload["source_sha256"] = _sha256(sr)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return out_path


def load_cohort_thresholds(path: Path) -> Dict[str, Any]:
    """Load + validate the activated thresholds authority (fail fast)."""
    p = Path(path)
    if not p.is_file():
        raise CohortError(f"cohort_thresholds not found: {p}")
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise CohortError(f"invalid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise CohortError("root must be an object")
    if str(obj.get("status")) != "active":
        raise CohortError(f"status must be 'active', got {obj.get('status')!r}")
    th = obj.get("thresholds")
    if not isinstance(th, dict) or not th:
        raise CohortError("thresholds must be a non-empty object")
    for k, v in th.items():
        fv = _finite_number(v)
        if fv is None or fv <= 0.0:
            raise CohortError(f"thresholds.{k} must be a positive number")
    if obj.get("source_sha256") is not None and not isinstance(obj.get("source_sha256"), str):
        raise CohortError("source_sha256 must be a string when present")
    return obj


def assess_cohort_for_shot(
    cfg: Any,
    shot: int,
    *,
    repo_root: Optional[Path] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Screen-side cohort check: declared thresholds vs measured disagreement.

    Report-only by construction: returns ``(check, advisories)`` and never
    flips suitability. Absence of an activated thresholds file is an honest
    ``not_activated`` - the screen never invents evidence.
    """
    from .config import run_dir_for_shot

    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    tp = root / "configs" / "cohort_thresholds.json"
    if not tp.is_file():
        return (
            {
                "status": "not_activated",
                "note": (
                    "no declared cohort thresholds (run: mast-freegsnke cohort "
                    "--emit-thresholds configs/cohort_thresholds.json)"
                ),
            },
            [],
        )
    try:
        th = load_cohort_thresholds(tp)
    except CohortError as e:
        return ({"status": "invalid", "error": str(e)}, [])

    base: Dict[str, Any] = {
        "thresholds_source": str(tp).replace("\\", "/"),
        "thresholds_source_sha256": th.get("source_sha256"),
        "cohort_n_shots": th.get("n_shots"),
    }
    run_dir = run_dir_for_shot(cfg, int(shot))
    sc_path = run_dir / "04_efit_compare" / "shape_scorecard.json"
    if not sc_path.is_file():
        return (
            {
                **base,
                "status": "activated_no_measured_data",
                "note": (
                    "thresholds active but this shot has no efit_compare result "
                    "yet - disagreement UNMEASURED"
                ),
            },
            [],
        )
    try:
        obj = json.loads(sc_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return (
            {**base, "status": "invalid_scorecard", "error": f"{type(e).__name__}: {e}"},
            [],
        )
    if not isinstance(obj, dict):
        return ({**base, "status": "invalid_scorecard", "error": "root must be an object"}, [])

    measured: Dict[str, float] = {}
    for row in obj.get("rows") or []:
        if not isinstance(row, dict):
            continue
        d = _finite_number(row.get("delta_freegsnke_minus_efit"))
        if d is not None:
            measured[str(row.get("quantity") or "")] = d
    lcfs = _finite_number((obj.get("lcfs_distance") or {}).get("mean_nn_symmetric_m"))
    if lcfs is not None:
        measured[LCFS_KPI] = lcfs
    for kpi, val, _unit in _pentland_measured(obj):
        if val is not None:
            measured[kpi] = val

    thresholds: Dict[str, Any] = th.get("thresholds") or {}
    exceeds: List[Dict[str, Any]] = []
    for k in sorted(thresholds):
        v = measured.get(k)
        if v is None:
            continue
        t = float(thresholds[k])
        if abs(float(v)) > t:
            exceeds.append({"quantity": k, "measured": float(v), "threshold": t})

    check: Dict[str, Any] = {
        **base,
        "status": "measured",
        "measured": {k: measured[k] for k in sorted(thresholds) if k in measured},
        "unmeasured": sorted(k for k in thresholds if k not in measured),
        "exceeds": exceeds,
    }
    advisories: List[Dict[str, Any]] = []
    if exceeds:
        sha8 = str(th.get("source_sha256") or "")[:8]
        n = th.get("n_shots")
        for ex in exceeds:
            advisories.append(
                {
                    "severity": "warn",
                    "code": "cohort_disagreement_exceeds",
                    "message": (
                        f"measured FreeGSNKE-vs-EFIT++ {ex['quantity']} = "
                        f"{ex['measured']:.6g} exceeds cohort threshold "
                        f"{ex['threshold']:.6g} (cohort report {sha8}, k={n} shots)"
                    ),
                }
            )
    return check, advisories
