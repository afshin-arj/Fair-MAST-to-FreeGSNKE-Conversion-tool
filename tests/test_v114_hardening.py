"""Honest limits, fingerprints, machine sync, passive resistivity, certify."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mast_freegsnke.certify import certify_run_dir
from mast_freegsnke.config import AppConfig
from mast_freegsnke.contracts_status import status_lines_for_run
from mast_freegsnke.honest_limits import (
    DEFAULT_HONEST_LIMITS,
    honest_limits_status_lines,
    machine_needs_rebuild,
    shot_cache_machine_fingerprints,
)
from mast_freegsnke.machine_sync import maybe_rebuild_classic_machine
from mast_freegsnke.passive_resistivity import (
    load_passive_resistivity,
    passive_resistivity_status_line,
)

REPO = Path(__file__).resolve().parents[1]
SHOT_CACHE = REPO / "data_cache" / "shot_30201"


def test_default_honest_limits_banner() -> None:
    lines = honest_limits_status_lines(None)
    assert lines[0].startswith("[INFO] Honest limits")
    assert any("CAD" in x for x in lines)
    assert any("P3/P6" in x for x in lines)
    assert len(DEFAULT_HONEST_LIMITS) >= 4


def test_passive_resistivity_cited() -> None:
    """ADR-005 Phase 2: shipped authority is cited with all pf_passive stems covered."""
    auth = load_passive_resistivity(REPO / "configs" / "passive_resistivity.json")
    assert auth.status == "cited"
    assert not auth.awaiting
    # All FAIR-MAST pf_passive stems covered explicitly — no silent default/*,
    # so any future new stem is skipped visibly (geometry_components_skipped_no_rho).
    expected = {
        "botcol", "coil_cases", "endcrown_l", "endcrown_u", "incon", "lhorw",
        "mid", "p2larm", "p2ldivpl", "p2uarm", "p2udivpl", "ring", "rodgr",
        "topcol", "uhorw", "vertw",
    }
    assert set(auth.components) == expected
    for name, entry in auth.components.items():
        assert float(entry["resistivity_ohm_m"]) > 0, name
        assert str(entry["source"]).strip(), name
        assert entry.get("material") in {"stainless_steel_304", "inconel_718"}, name
        assert entry.get("assignment") in {"cited", "interpreted"}, name
    # Cited rho values (NBS 9869 steel @20 C; Special Metals Inconel 718 @70 F).
    assert auth.components["vertw"]["resistivity_ohm_m"] == pytest.approx(7.17e-7)
    assert auth.components["incon"]["resistivity_ohm_m"] == pytest.approx(1.25e-6)
    # Both rho(T) tables + temperature policy ship with the authority.
    assert len(auth.raw["materials"]["stainless_steel_304"]["rho_T_table"]) >= 8
    assert len(auth.raw["materials"]["inconel_718"]["rho_T_table"]) >= 5
    assert auth.raw["temperature_policy"]["applied_is_in_cited_range"] is True
    line = passive_resistivity_status_line(path="configs/passive_resistivity.json", auth=auth)
    assert line.startswith("[OK] passive_resistivity: 16 component(s)")


@pytest.mark.skipif(
    not (SHOT_CACHE / "pf_passive.zarr").exists(),
    reason="shot_30201 cache incomplete",
)
def test_passive_build_covers_all_pf_passive_stems() -> None:
    """Cited authority drives every pf_passive geometry segment (126/126, none skipped)."""
    from mast_freegsnke.classic_mast_machine import build_passive_coils_from_pf_passive

    auth = load_passive_resistivity(REPO / "configs" / "passive_resistivity.json")
    passives, note = build_passive_coils_from_pf_passive(
        SHOT_CACHE, components=auth.components
    )
    assert len(passives) == 126
    assert note["geometry_components_skipped_no_rho"] == []
    assert set(note["geometry_components_used"]) == set(auth.components)
    assert all(float(p["resistivity"]) > 0 for p in passives)
    assert all(str(p.get("source", "")).strip() for p in passives)
    n_incon = sum(1 for p in passives if p["resistivity"] == pytest.approx(1.25e-6))
    assert n_incon == 10


def test_status_lines_for_run_include_limits() -> None:
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    lines = status_lines_for_run(cfg, cwd=REPO)
    blob = "\n".join(lines)
    assert "Honest limits" in blob
    assert "passive" in blob.lower()


def test_certify_missing_run(tmp_path: Path) -> None:
    rep = certify_run_dir(tmp_path / "nope", skip_replay=True, skip_reviewer_pack=True)
    assert rep["ok"] is False
    assert rep["tier"] == "RED"


def test_certify_yellow_on_incomplete_success(tmp_path: Path) -> None:
    run = tmp_path / "30201"
    run.mkdir()
    (run / "manifest.json").write_text(
        json.dumps({"status": "success", "blocking_errors": []}),
        encoding="utf-8",
    )
    rep = certify_run_dir(run, skip_replay=True, skip_reviewer_pack=True)
    assert rep["ok"] is True
    assert rep["tier"] in {"GREEN", "YELLOW"}
    assert (run / "CERTIFY_REPORT.json").exists()


@pytest.mark.skipif(
    not (SHOT_CACHE / "wall.zarr").exists() or not (SHOT_CACHE / "pf_active.zarr").exists(),
    reason="shot_30201 cache incomplete",
)
def test_fingerprints_and_rebuild_idempotent(tmp_path: Path) -> None:
    fps = shot_cache_machine_fingerprints(SHOT_CACHE)
    assert fps["wall"]["sha256"]
    assert fps["pf_active"]["sha256"]
    out = tmp_path / "machine"
    rep1 = maybe_rebuild_classic_machine(SHOT_CACHE, out, shot=30201, force=True)
    assert rep1["ok"] and rep1["rebuilt"]
    needs, check = machine_needs_rebuild(SHOT_CACHE, out)
    assert needs is False, check
    rep2 = maybe_rebuild_classic_machine(SHOT_CACHE, out, shot=30201, force=False)
    assert rep2["ok"] and rep2["rebuilt"] is False


def test_default_config_optional_and_rebuild() -> None:
    cfg = AppConfig.load(REPO / "configs" / "default.json")
    assert "wall" in cfg.required_groups
    assert "pf_passive" in cfg.optional_groups
    assert cfg.rebuild_machine_authority is True
    assert cfg.passive_resistivity_path
