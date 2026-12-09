"""Offline execution preview: stage forecast (RUN/OFF/SOFT_SKIP/BLOCKED) before any run.

Everything here must work with **no network and no solver** — the preview reads
only declared authorities, the local cache, and the shipped catalogue snapshot.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

from mast_freegsnke.config import AppConfig
from mast_freegsnke.execution_preview import (
    VALID_STATUSES,
    build_execution_preview,
    format_execution_preview,
)

REPO = Path(__file__).resolve().parents[1]

VALID = set(VALID_STATUSES)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch) -> None:
    """Preview tests are env-independent by construction.

    Host tooling (s5cmd, .venv-freegsnke) must not change stage forecasts —
    the env-failure -> BLOCKED path is exercised explicitly in
    ``test_preview_preflight_blocks_on_env_failures`` below.
    """
    monkeypatch.setattr(
        "mast_freegsnke.execution_preview.collect_happy_path_failures",
        lambda cfg, cwd=None: [],
    )


def _cfg(tmp_path: Path, **over: Any) -> AppConfig:
    base = json.loads((REPO / "configs" / "default.json").read_text(encoding="utf-8"))
    base.update(over)
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(base), encoding="utf-8")
    return AppConfig.load(p)


def _stage(plan: Dict[str, Any], name: str) -> Dict[str, Any]:
    for s in plan["stages"]:
        if s["stage"] == name:
            return s
    raise AssertionError(f"stage {name!r} missing from preview: {[s['stage'] for s in plan['stages']]}")


def test_preview_shipped_default_is_offline_and_ordered() -> None:
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO)

    names = [s["stage"] for s in plan["stages"]]
    assert names[0] == "preflight"
    for required in ("download", "freegsnke_solve", "efit_compare", "planner", "certify"):
        assert required in names
    assert names[-1] == "certify"
    assert all(s["status"] in VALID for s in plan["stages"])

    # Authority-gated forecasts from the shipped (env-independent) authorities:
    assert _stage(plan, "gsfit")["status"] == "SOFT_SKIP"      # ADR-006 awaiting_authority
    assert _stage(plan, "uncertainty_budget")["status"] == "OFF"  # awaiting + enabled=false
    assert _stage(plan, "planner")["status"] == "RUN"          # coil_limits + circuit_dynamics cited
    assert "cited" in _stage(plan, "planner")["reason"]

    # programme screen rides along (offline catalogue lookup)
    scr = plan["programme_screen"]
    assert scr["status"] == "ok"
    assert scr["tier"] == "external_3d_fields"  # 30201 is the RMP campaign


def test_preview_reports_programme_advisories_for_commissioning_shot() -> None:
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 19032, cwd=REPO)
    scr = plan["programme_screen"]
    assert scr["tier"] == "plasma_unlikely"
    assert any(a["severity"] == "warn" for a in scr["advisories"])
    assert _stage(plan, "preflight")["status"] in VALID


def test_preview_planner_blocks_when_coil_limits_not_cited(tmp_path: Path) -> None:
    cl = tmp_path / "coil_limits.json"
    cl.write_text(
        json.dumps({"authority_name": "coil_limits", "status": "awaiting_authority"}),
        encoding="utf-8",
    )
    cfg = _cfg(tmp_path, execute_planner=True, coil_limits_authority_path=str(cl))
    plan = build_execution_preview(cfg, 30201, cwd=REPO)
    st = _stage(plan, "planner")
    assert st["status"] == "BLOCKED"
    assert "coil_limits" in st["reason"]


def test_preview_uncertainty_blocks_when_authority_enabled_without_citation(tmp_path: Path) -> None:
    # status != ready (awaiting) with enabled=true is a fail-closed contradiction
    u = tmp_path / "uncertainty.json"
    u.write_text(
        json.dumps(
            {"authority_name": "uncertainty_propagation", "status": "awaiting_authority", "enabled": True}
        ),
        encoding="utf-8",
    )
    cfg = _cfg(tmp_path)
    plan = build_execution_preview(cfg, 30201, cwd=REPO, uncertainty_authority_path=u)
    st = _stage(plan, "uncertainty_budget")
    assert st["status"] == "BLOCKED"
    assert "awaiting_authority" in st["reason"]


def test_preview_disabled_flags_are_off(tmp_path: Path) -> None:
    cfg = _cfg(
        tmp_path,
        execute_planner=False,
        execute_evolutive_from_plan=False,
        compare_efit_archive=False,
        execute_gsfit=False,
        execute_freegsnke=True,
    )
    plan = build_execution_preview(cfg, 30201, cwd=REPO)
    assert _stage(plan, "planner")["status"] == "OFF"
    assert _stage(plan, "efit_compare")["status"] == "OFF"
    assert _stage(plan, "gsfit")["status"] == "OFF"
    assert _stage(plan, "freegsnke_solve")["status"] == "RUN"


def test_preview_is_json_serializable() -> None:
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO)
    json.dumps(plan)


def test_preview_preflight_blocks_on_env_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail-fast forecast: host preflight failures block preflight AND the solve."""
    monkeypatch.setattr(
        "mast_freegsnke.execution_preview.collect_happy_path_failures",
        lambda cfg, cwd=None: ["s5cmd not found", "freegsnke_python not found"],
    )
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO)
    assert plan["env_failures"] == ["s5cmd not found", "freegsnke_python not found"]
    assert _stage(plan, "preflight")["status"] == "BLOCKED"
    assert "s5cmd not found" in _stage(plan, "preflight")["reason"]
    assert _stage(plan, "freegsnke_solve")["status"] == "BLOCKED"


def test_format_preview_is_ascii_and_names_statuses() -> None:
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO)
    text = format_execution_preview(plan)
    text.encode("ascii")  # cp1252 consoles must not crash
    assert "Execution preview" in text
    assert "SOFT_SKIP" in text
    assert "30201" in text
    assert "RMPs" in text or "RMP" in text  # programme surfaced


def test_cli_preview_prints_and_returns_zero(capsys: Any) -> None:
    from mast_freegsnke.cli import main

    rc = main(
        [
            "preview",
            "--shot",
            "30201",
            "--config",
            str(REPO / "configs" / "default.json"),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "Execution preview" in out
    assert "gsfit" in out


# --- #5 forward-solve uniqueness basin sweep stage ---


def test_preview_uniqueness_runs_from_shipped_authority() -> None:
    # shipped default.json has compare_efit_archive=true and the shipped
    # uniqueness authority is active -> the sweep is forecast as RUN
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO)
    st = _stage(plan, "uniqueness_sweep")
    assert st["status"] == "RUN"
    assert "basin sweep n=2" in st["reason"]


def test_preview_uniqueness_off_when_compare_disabled(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path, compare_efit_archive=False)
    plan = build_execution_preview(cfg, 30201, cwd=REPO)
    st = _stage(plan, "uniqueness_sweep")
    assert st["status"] == "OFF"
    assert "compare_efit_archive=false" in st["reason"]


def test_preview_uniqueness_off_when_authority_disabled(tmp_path: Path) -> None:
    u = tmp_path / "uniqueness.json"
    u.write_text(
        json.dumps(
            {
                "authority_name": "forward_solution_uniqueness",
                "status": "ready",
                "enabled": False,
                "rel_amplitude": 0.02,
                "perturbations": [{"mode_m": 1, "mode_n": 1, "sign": 1}],
                "tolerances": {"q95": 0.05},
            }
        ),
        encoding="utf-8",
    )
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO, uniqueness_authority_path=u)
    st = _stage(plan, "uniqueness_sweep")
    assert st["status"] == "OFF"
    assert "enabled=false" in st["reason"]
    assert "zero extra solves" in st["reason"]


def test_preview_uniqueness_blocks_on_malformed_authority(tmp_path: Path) -> None:
    u = tmp_path / "uniqueness.json"
    u.write_text("{not json", encoding="utf-8")
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO, uniqueness_authority_path=u)
    st = _stage(plan, "uniqueness_sweep")
    assert st["status"] == "BLOCKED"
    assert "fail fast" in st["reason"]


def test_preview_uniqueness_blocks_on_enabled_without_ready(tmp_path: Path) -> None:
    # fail-closed contradiction: enabled=true while status != ready
    u = tmp_path / "uniqueness.json"
    u.write_text(
        json.dumps(
            {
                "authority_name": "forward_solution_uniqueness",
                "status": "awaiting_authority",
                "enabled": True,
                "rel_amplitude": 0.02,
                "perturbations": [{"mode_m": 1, "mode_n": 1, "sign": 1}],
                "tolerances": {"q95": 0.05},
            }
        ),
        encoding="utf-8",
    )
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    plan = build_execution_preview(cfg, 30201, cwd=REPO, uniqueness_authority_path=u)
    st = _stage(plan, "uniqueness_sweep")
    assert st["status"] == "BLOCKED"
    assert "enabled=true" in st["reason"]
