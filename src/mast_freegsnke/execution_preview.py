"""Offline execution preview: which stages will RUN / SOFT_SKIP / BLOCKED / OFF?

Answers "what would a run actually do?" *before* any network or solver work by
reading only declared authorities, the local cache, and the shipped catalogue
snapshot. No downloads, no solves, no invented statuses.

Philosophy
----------
- **Fail-fast forecast.** Authority contradictions (e.g. ``execute_planner=true``
  with ``enabled=false``, or A5 enabled while still ``awaiting_authority``) are
  reported as ``BLOCKED`` exactly as the pipeline would fail - the preview
  predicts the gate, it does not soften it (law 3).
- **Soft-skips are named, not hidden.** ADR-006 GSFit, A5 uncertainty, and the
  evolutive passives soft-stop surface as ``SOFT_SKIP``/``OFF`` with the
  authority that causes them (law 6).
- **Offline by construction.** Data availability beyond the local cache is
  stated as a download requirement, never probed on the network.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import AppConfig, cache_dir_for_shot
from .download import group_cache_hit
from .preflight import collect_happy_path_failures
from .programme_screen import screen_shot

STATUS_RUN = "RUN"
STATUS_OFF = "OFF"
STATUS_SOFT_SKIP = "SOFT_SKIP"
STATUS_BLOCKED = "BLOCKED"
STATUS_AFTER_DOWNLOAD = "AFTER_DOWNLOAD"

VALID_STATUSES: tuple = (
    STATUS_RUN,
    STATUS_OFF,
    STATUS_SOFT_SKIP,
    STATUS_BLOCKED,
    STATUS_AFTER_DOWNLOAD,
)

PREVIEW_VERSION = "execution_preview/1"

# Repo-root fallback for authorities that are not on AppConfig (A5).
def _repo_configs_uncertainty() -> Optional[Path]:
    cand = Path(__file__).resolve().parents[2] / "configs" / "uncertainty_authority.json"
    return cand if cand.is_file() else None


# Repo-root fallback for the uniqueness-sweep authority (Tier-2 #5).
def _repo_configs_uniqueness() -> Optional[Path]:
    cand = Path(__file__).resolve().parents[2] / "configs" / "uniqueness_authority.json"
    return cand if cand.is_file() else None


@dataclass
class StagePlan:
    stage: str
    status: str
    reason: str
    authority: Optional[str] = None


def _load_json(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None or not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def _resolve(path_str: Optional[str], cwd: Path) -> Optional[Path]:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_absolute():
        p = cwd / p
    return p


def _authority_note(obj: Optional[Dict[str, Any]], missing: str) -> str:
    if obj is None:
        return missing
    return str(obj.get("status") or ("enabled" if obj.get("enabled") else "disabled"))


def build_execution_preview(
    cfg: AppConfig,
    shot: int,
    *,
    cwd: Optional[Path] = None,
    uncertainty_authority_path: Optional[Path] = None,
    uniqueness_authority_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Forecast stage outcomes for ``shot`` from declared authorities (offline)."""
    cwd = Path.cwd() if cwd is None else Path(cwd)
    env_failures = list(collect_happy_path_failures(cfg, cwd=cwd))
    screen = screen_shot(int(shot))
    stages: List[StagePlan] = []

    warn_msgs = [a["message"] for a in screen.advisories if a.get("severity") == "warn"]
    if env_failures:
        stages.append(
            StagePlan("preflight", STATUS_BLOCKED, "; ".join(env_failures[:3]), "preflight")
        )
    elif warn_msgs:
        stages.append(
            StagePlan(
                "preflight",
                STATUS_RUN,
                f"environment OK; programme advisories: {warn_msgs[0]}",
                "shot_catalogue",
            )
        )
    else:
        stages.append(StagePlan("preflight", STATUS_RUN, "environment OK; programme screen clean"))

    # --- download (local cache knowledge only; network never probed) ---
    required = list(cfg.required_groups or [])
    cache = cache_dir_for_shot(cfg, int(shot))
    hits = {g: bool(group_cache_hit(cache, g)) for g in required}
    n_hit = sum(1 for v in hits.values() if v)
    if required and n_hit == len(required):
        dl_reason = f"all {n_hit}/{len(required)} required groups cached (offline fast path)"
    else:
        dl_reason = f"{n_hit}/{len(required)} required groups cached - download fetches the rest"
    stages.append(StagePlan("download", STATUS_RUN, dl_reason))

    stages.append(
        StagePlan(
            "window_extract",
            STATUS_AFTER_DOWNLOAD,
            "formed-plasma window inferred from downloaded signals",
        )
    )

    # --- FreeGSNKE inverse/forward solve ---
    if not bool(getattr(cfg, "execute_freegsnke", False)):
        stages.append(StagePlan("freegsnke_solve", STATUS_OFF, "execute_freegsnke=false"))
    elif env_failures:
        stages.append(
            StagePlan(
                "freegsnke_solve",
                STATUS_BLOCKED,
                "preflight environment failures (see preflight row)",
                "preflight",
            )
        )
    else:
        stages.append(
            StagePlan(
                "freegsnke_solve",
                STATUS_RUN,
                "inverse + forward FreeGSNKE on measured PF/Ip drive",
                "execution_authority",
            )
        )

    # --- ADR-002 EFIT++ archive compare ---
    if not bool(getattr(cfg, "compare_efit_archive", False)):
        stages.append(StagePlan("efit_compare", STATUS_OFF, "compare_efit_archive=false"))
    else:
        eq_cached = bool(group_cache_hit(cache, "equilibrium"))
        note = "equilibrium cached" if eq_cached else "requires equilibrium group download"
        stages.append(
            StagePlan(
                "efit_compare",
                STATUS_RUN,
                f"FreeGSNKE vs archived EFIT++ ({note})",
                "efit_compare_authority",
            )
        )

    # --- ADR-004 planner (hard gates: enabled + cited coil limits + R/L) ---
    if not bool(getattr(cfg, "execute_planner", False)):
        stages.append(StagePlan("planner", STATUS_OFF, "execute_planner=false"))
    else:
        pl_path = _resolve(cfg.planner_authority_path, cwd)
        pl = _load_json(pl_path)
        if pl is None:
            stages.append(
                StagePlan("planner", STATUS_BLOCKED, "planner_authority not found", "planner_authority")
            )
        elif not bool(pl.get("enabled")):
            stages.append(
                StagePlan(
                    "planner",
                    STATUS_BLOCKED,
                    "planner_authority.enabled=false with execute_planner=true (ADR-004 fail-closed)",
                    "planner_authority",
                )
            )
        else:
            cl = _load_json(_resolve(cfg.coil_limits_authority_path, cwd))
            cd = _load_json(_resolve(cfg.circuit_dynamics_authority_path, cwd))
            cl_status = _authority_note(cl, "missing")
            cd_status = _authority_note(cd, "missing")
            if cl is None or str(cl.get("status")) != "cited":
                stages.append(
                    StagePlan(
                        "planner",
                        STATUS_BLOCKED,
                        f"coil_limits_authority status={cl_status} - hard gate needs cited I/V limits",
                        "coil_limits_authority",
                    )
                )
            elif cd is None or str(cd.get("status")) != "cited":
                stages.append(
                    StagePlan(
                        "planner",
                        STATUS_BLOCKED,
                        f"circuit_dynamics_authority status={cd_status} - R/L required for L dI/dt + R I",
                        "circuit_dynamics_authority",
                    )
                )
            else:
                stages.append(
                    StagePlan(
                        "planner",
                        STATUS_RUN,
                        "trajectory QP over window (coil_limits cited, circuit_dynamics cited)",
                        "planner_authority",
                    )
                )

    # --- evolutive (soft-stops without cited passives, ADR-004/005) ---
    evol = bool(getattr(cfg, "execute_evolutive", False)) or bool(
        getattr(cfg, "execute_evolutive_from_plan", False)
    )
    if not evol:
        stages.append(StagePlan("evolutive", STATUS_OFF, "execute_evolutive(_from_plan)=false"))
    else:
        pr = _load_json(_resolve(cfg.passive_resistivity_path, cwd))
        pr_status = _authority_note(pr, "missing")
        if pr is None or str(pr.get("status")) != "cited":
            stages.append(
                StagePlan(
                    "evolutive",
                    STATUS_SOFT_SKIP,
                    f"passive_resistivity status={pr_status} - evolutive soft-stops without passives (ADR-005)",
                    "passive_resistivity",
                )
            )
        else:
            stages.append(StagePlan("evolutive", STATUS_RUN, "passives cited", "passive_resistivity"))

    # --- ADR-006 GSFit peer ---
    if not bool(getattr(cfg, "execute_gsfit", False)):
        stages.append(StagePlan("gsfit", STATUS_OFF, "execute_gsfit=false (ADR-006 disabled)"))
    else:
        gs = _load_json(_resolve(cfg.gsfit_authority_path, cwd))
        gs_status = _authority_note(gs, "missing")
        if gs is None or str(gs.get("status")) != "cited":
            stages.append(
                StagePlan(
                    "gsfit",
                    STATUS_SOFT_SKIP,
                    f"gsfit_authority status={gs_status} - ADR-006 gate (needs calibration + Green's)",
                    "gsfit_authority",
                )
            )
        else:
            stages.append(StagePlan("gsfit", STATUS_RUN, "gsfit_authority cited", "gsfit_authority"))

    # --- A5 uncertainty budget ---
    u_path = uncertainty_authority_path or _repo_configs_uncertainty()
    u = _load_json(u_path)
    if u is None:
        stages.append(
            StagePlan("uncertainty_budget", STATUS_OFF, "uncertainty_authority not found")
        )
    else:
        u_status = str(u.get("status") or "unknown")
        u_enabled = bool(u.get("enabled"))
        if u_status != "ready" and u_enabled:
            stages.append(
                StagePlan(
                    "uncertainty_budget",
                    STATUS_BLOCKED,
                    f"uncertainty_authority status={u_status} but enabled=true (fail-closed contradiction)",
                    "uncertainty_authority",
                )
            )
        elif u_status != "ready" or not u_enabled:
            stages.append(
                StagePlan(
                    "uncertainty_budget",
                    STATUS_OFF,
                    f"uncertainty_authority status={u_status} enabled={str(u_enabled).lower()} - zero extra solves",
                    "uncertainty_authority",
                )
            )
        else:
            stages.append(
                StagePlan(
                    "uncertainty_budget",
                    STATUS_RUN,
                    f"seeded sampling n_samples={u.get('n_samples')}",
                    "uncertainty_authority",
                )
            )

    # --- #5 forward-solve uniqueness basin sweep (runs inside forward replay) ---
    if not bool(getattr(cfg, "compare_efit_archive", False)):
        stages.append(
            StagePlan(
                "uniqueness_sweep",
                STATUS_OFF,
                "compare_efit_archive=false (sweep runs inside forward replay)",
            )
        )
    else:
        us_path = uniqueness_authority_path or _repo_configs_uniqueness()
        if us_path is None:
            stages.append(
                StagePlan("uniqueness_sweep", STATUS_OFF, "uniqueness_authority not found")
            )
        else:
            try:
                from .uniqueness_sweep import (
                    UniquenessAuthorityError,
                    load_uniqueness_authority,
                )

                uauth = load_uniqueness_authority(us_path)
            except UniquenessAuthorityError as e:
                stages.append(
                    StagePlan(
                        "uniqueness_sweep",
                        STATUS_BLOCKED,
                        f"uniqueness_authority invalid (fail fast): {e}",
                        "uniqueness_authority",
                    )
                )
            except Exception as e:  # noqa: BLE001
                stages.append(
                    StagePlan(
                        "uniqueness_sweep",
                        STATUS_BLOCKED,
                        f"uniqueness_authority unreadable: {type(e).__name__}: {e}",
                        "uniqueness_authority",
                    )
                )
            else:
                if uauth.enabled and uauth.status != "ready":
                    stages.append(
                        StagePlan(
                            "uniqueness_sweep",
                            STATUS_BLOCKED,
                            f"uniqueness_authority status={uauth.status} but enabled=true "
                            "(fail-closed contradiction)",
                            "uniqueness_authority",
                        )
                    )
                elif not uauth.active:
                    reason = (
                        "enabled=false" if not uauth.enabled else f"status={uauth.status}"
                    )
                    stages.append(
                        StagePlan(
                            "uniqueness_sweep",
                            STATUS_OFF,
                            f"uniqueness_authority {reason} - zero extra solves",
                            "uniqueness_authority",
                        )
                    )
                else:
                    stages.append(
                        StagePlan(
                            "uniqueness_sweep",
                            STATUS_RUN,
                            f"perturbed-restart basin sweep n={len(uauth.perturbations)} "
                            "(extra solves after forward replay)",
                            "uniqueness_authority",
                        )
                    )

    # --- certify always runs at the end ---
    stages.append(
        StagePlan("certify", STATUS_RUN, "reviewer-pack + replay after the pipeline completes")
    )

    return {
        "preview_version": PREVIEW_VERSION,
        "shot": int(shot),
        "stages": [asdict(s) for s in stages],
        "programme_screen": screen.to_dict(),
        "env_failures": env_failures,
        "cache_dir": str(cache).replace("\\", "/"),
        "cache_hits": hits,
    }


def format_execution_preview(plan: Dict[str, Any]) -> str:
    """Human-readable table (ASCII-only: Windows consoles are often cp1252)."""
    stages = plan.get("stages") or []
    name_w = max([len(str(s.get("stage") or "")) for s in stages] + [5])
    stat_w = max([len(str(s.get("status") or "")) for s in stages] + [6])
    lines: List[str] = [
        f"Execution preview for shot {plan.get('shot')} (offline: no network, no solve)",
        "",
        f"  {'Stage':<{name_w}}  {'Status':<{stat_w}}  Reason",
        f"  {'-' * name_w}  {'-' * stat_w}  {'-' * 46}",
    ]
    for s in stages:
        lines.append(
            f"  {str(s.get('stage')):<{name_w}}  {str(s.get('status')):<{stat_w}}  {s.get('reason')}"
        )

    scr = plan.get("programme_screen") or {}
    if scr.get("status") == "ok":
        entry = scr.get("entry") or {}
        prog = str(entry.get("programme") or "")[:70]
        lines.extend(
            [
                "",
                f"  Programme: {prog}",
                f"  Screen tier: {scr.get('tier')}",
            ]
        )
        for a in scr.get("advisories") or []:
            sev = str(a.get("severity") or "info").upper()
            lines.append(f"    [{sev}] {a.get('code')}: {a.get('message')}")
    elif scr.get("status") == "no_entry":
        lines.extend(["", "  Programme: no catalogue entry (unknown provenance)"])

    fails = plan.get("env_failures") or []
    if fails:
        lines.extend(["", "  Environment failures (block the run):"] + [f"    - {f}" for f in fails])
    return "\n".join(lines)
