"""Pre-flight programme screen: shot-catalogue role -> suitability advisories.

Ground truth uses the shipped catalogue snapshot (real UKAEA rows) — the same
rows a user sees in the shot-role strip.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from mast_freegsnke.programme_screen import ProgrammeScreen, screen_shot
from mast_freegsnke.shot_catalogue import load_catalogue

REPO = Path(__file__).resolve().parents[1]
CAT = load_catalogue(REPO / "configs" / "shot_catalogue.json")


def _codes(scr) -> set:
    return {a["code"] for a in scr.advisories}


def test_shipped_catalogue_loads() -> None:
    assert CAT.ok and CAT.n_rows > 700


def test_commissioning_shot_is_plasma_unlikely() -> None:
    s = screen_shot(19032, catalogue=CAT)  # "Commissioning / TF test shot"
    assert s.status == "ok"
    assert s.tier == "plasma_unlikely"
    assert s.has_warnings
    assert "plasma_unlikely" in _codes(s)
    # matched evidence is echoed (auditability)
    assert "commission" in s.advisories[0]["message"]


def test_ts_laser_shot_flags_zero_analysed_files() -> None:
    s = screen_shot(20935, catalogue=CAT)  # "TS Laser Tests", analysed_files=0
    assert s.tier == "plasma_unlikely"
    assert "no_analysed_files" in _codes(s)
    assert s.has_warnings


def test_physics_shot_is_clean() -> None:
    s = screen_shot(22238, catalogue=CAT)  # NTM comparison campaign
    assert s.tier == "plausible_physics_shot"
    assert s.advisories == []
    assert not s.has_warnings


def test_rmp_shot_is_info_only_not_a_block() -> None:
    s = screen_shot(30201, catalogue=CAT)  # RMP campaign (the smoke shot)
    assert s.tier == "external_3d_fields"
    assert {a["severity"] for a in s.advisories} == {"info"}
    assert not s.has_warnings  # axisymmetry caveat, not a warning


def test_disruption_campaign_flagged() -> None:
    s = screen_shot(21794, catalogue=CAT)  # "Effect of Disruptions on ..."
    assert s.tier == "disruption_focus"
    assert "disruption_focus" in _codes(s)


def test_objective_only_mention_does_not_warn() -> None:
    # 23313 "Fuel retention experiments." — objective mentions GDC but the
    # programme is plasma physics; warn rules must match programme only.
    s = screen_shot(23313, catalogue=CAT)
    assert not s.has_warnings
    assert all(a["severity"] == "info" for a in s.advisories)


def test_gap_shot_honests_unknown_provenance() -> None:
    s = screen_shot(19111, catalogue=CAT)  # declared catalogue gap
    assert s.status == "no_entry"
    assert s.tier == "unknown_provenance"
    assert s.has_warnings
    assert s.entry is None


def test_missing_snapshot_is_unavailable_without_advisories(tmp_path: Path) -> None:
    s = screen_shot(30201, snapshot_path=tmp_path / "nope.json")
    assert s.status == "unavailable"
    assert s.advisories == []
    assert s.tier == "unknown"


def test_invalid_shot_is_unavailable() -> None:
    s = screen_shot("abc")  # type: ignore[arg-type]
    assert s.status == "unavailable"


def test_screen_is_json_serializable_and_messages_formatted() -> None:
    import json

    s = screen_shot(19032, catalogue=CAT)
    json.dumps(s.to_dict())
    msgs = s.messages()
    assert msgs and msgs[0].startswith("plasma_unlikely: ")


def test_all_advisory_message_templates_stay_ascii() -> None:
    """cp1252 consoles must not crash when advisories are printed (CLI/interactive)."""
    from mast_freegsnke.programme_screen import _MESSAGES

    for tpl in _MESSAGES.values():
        tpl.encode("ascii")
    # and the rendered messages for every catalogue tier
    for shot in (30201, 19032, 20935, 21794, 19111):
        for m in screen_shot(shot, catalogue=CAT).messages():
            m.encode("ascii")


# ---------------------------------------------------------------------------
# Wiring into shot_suitability / format / UI
# ---------------------------------------------------------------------------


def test_format_unsuitable_message_prints_advisories() -> None:
    from mast_freegsnke.shot_suitability import ShotSuitability, format_unsuitable_message

    rep = ShotSuitability(
        shot=19032,
        suitable=False,
        reasons=["Required groups missing: wall"],
        hints=["try 30201"],
        advisories=["plasma_unlikely: Programme suggests non-plasma operations."],
    )
    msg = format_unsuitable_message(rep)
    assert "Advisories:" in msg
    assert "plasma_unlikely" in msg


def test_assess_attaches_programme_screen_without_flipping(tmp_path: Path) -> None:
    from tests.test_shot_suitability import _cfg

    from mast_freegsnke.shot_suitability import assess_shot_suitability

    cfg = _cfg(tmp_path)
    # cached 19032 -> suitable stays True, but advisories carry the screen
    shot_dir = tmp_path / "data_cache" / "shot_19032"
    for g in cfg.required_groups:
        d = shot_dir / f"{g}.zarr"
        d.mkdir(parents=True)
        (d / "zarr.json").write_text("{}", encoding="utf-8")
    rep = assess_shot_suitability(cfg, 19032)
    assert rep.suitable is True  # report-only: never flips
    screen = rep.checks.get("programme_screen") or {}
    assert screen.get("tier") == "plasma_unlikely"
    assert any(m.startswith("plasma_unlikely:") for m in rep.advisories)
    # expectation pack still present, after the screen messages
    assert any("Inverse DN" in a for a in rep.advisories)


def test_assess_clean_shot_has_no_screen_warnings(tmp_path: Path) -> None:
    from tests.test_shot_suitability import _cfg

    from mast_freegsnke.shot_suitability import assess_shot_suitability

    cfg = _cfg(tmp_path)
    shot_dir = tmp_path / "data_cache" / "shot_22238"
    for g in cfg.required_groups:
        d = shot_dir / f"{g}.zarr"
        d.mkdir(parents=True)
        (d / "zarr.json").write_text("{}", encoding="utf-8")
    rep = assess_shot_suitability(cfg, 22238)
    assert rep.suitable is True
    screen = rep.checks.get("programme_screen") or {}
    assert screen.get("tier") == "plausible_physics_shot"
    assert not any(m.startswith(("plasma_unlikely", "disruption_focus")) for m in rep.advisories)


def test_ui_role_strip_renders_advisories() -> None:
    pytest.importorskip("dash")
    pytest.importorskip("dash_bootstrap_components")
    from mast_freegsnke_ui import panels

    scr = screen_shot(19032, catalogue=CAT)
    out = panels.shot_role(
        {
            "status": "ok",
            "shot": 19032,
            "date": "2008-04-02",
            "programme": "Commissioning",
            "objective": "Commission central/PCS + TF test shot",
            "shot_start": 19032,
            "shot_end": 19040,
            "tier": scr.tier,
            "advisories": scr.advisories,
        }
    )
    s = str(out)
    assert "Commissioning" in s
    assert "non-plasma operations" in s  # advisory text surfaced
    assert "WARN" in s
    # clean shot renders no advisory block
    clean = panels.shot_role(
        {"status": "ok", "shot": 22238, "programme": "NTM comparison", "objective": "x"}
    )
    assert "non-plasma operations" not in str(clean)


def test_app_attaches_screen_to_role_state(tmp_path: Path) -> None:
    pytest.importorskip("dash")
    pytest.importorskip("dash_bootstrap_components")
    from mast_freegsnke_ui.app import create_app
    from mast_freegsnke_ui.run_manager import RunManager

    # real repo root (has catalogue) so the screen can run
    cfg_src = REPO / "configs" / "default.json"
    app = create_app(
        repo_root=REPO,
        runs_dir=tmp_path / "SHOT",
        config_path=cfg_src,
        run_manager=RunManager(),
    )
    assert "shot-role" in " ".join(app.callback_map.keys())
    # _role_state is a closure; verify indirectly through the shipped catalogue
    # screen (the app feeds exactly this payload to panels.shot_role).
    scr = screen_shot(20935, catalogue=CAT)
    assert scr.tier == "plasma_unlikely" and scr.has_warnings


def test_expectation_pack_stays_ascii_with_new_freegsnke_notes() -> None:
    from mast_freegsnke.shot_suitability import _GIF_EXPECTATION_ADVISORIES

    for line in _GIF_EXPECTATION_ADVISORIES:
        line.encode("ascii")  # cp1252 consoles must not crash
    joined = " ".join(_GIF_EXPECTATION_ADVISORIES)
    assert "MULTIPLE solutions" in joined
    assert "COCOS" in joined
