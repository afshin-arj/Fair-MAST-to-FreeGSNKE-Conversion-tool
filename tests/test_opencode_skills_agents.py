"""Guards for the shipped OpenCode skill/agent sources.

Keeps `.opencode/skills/` discoverable (every skill has a SKILL.md with a
description) and `.opencode/agents/*.md` loadable (valid frontmatter, unique
IDs, read-only agents really deny edit/shell).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / ".opencode" / "agents"
SKILL_DIR = ROOT / ".opencode" / "skills"

yaml = pytest.importorskip("yaml")


def _frontmatter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert m, f"{path}: missing frontmatter"
    data = yaml.safe_load(m.group(1))
    assert isinstance(data, dict), f"{path}: frontmatter is not a mapping"
    return data, m.group(2)


def test_project_agents_are_valid() -> None:
    files = sorted(AGENT_DIR.glob("*.md"))
    assert files, "no project agents found"
    names: set[str] = set()
    for p in files:
        fm, body = _frontmatter(p)
        assert body.strip(), f"{p.name}: empty system prompt"
        name = fm.get("name")
        assert isinstance(name, str) and name, f"{p.name}: frontmatter name missing"
        assert name == p.stem, f"{p.name}: name {name!r} != file stem"
        assert name not in names, f"duplicate agent id {name}"
        names.add(name)
        assert isinstance(fm.get("description"), str) and fm["description"].strip(), (
            f"{p.name}: description missing (needed for subagent discovery)"
        )
        assert fm.get("mode") in {"primary", "subagent", "all"}, f"{p.name}: bad mode"
    assert names == {
        "mast-freegsnke-super",
        "pipeline-orchestrator",
        "authority-auditor",
        "freegsnke-integrator",
        "run-doctor",
        "physics-reviewer",
    }


def test_readonly_agents_deny_edit_and_shell() -> None:
    """authority-auditor / run-doctor / physics-reviewer must be read-only."""
    for stem in ("authority-auditor", "run-doctor", "physics-reviewer"):
        fm, _ = _frontmatter(AGENT_DIR / f"{stem}.md")
        perms = fm.get("permissions") or []
        denied = {(p.get("action"), p.get("effect")) for p in perms}
        assert ("edit", "deny") in denied, f"{stem}: edit not denied"
        assert ("shell", "deny") in denied, f"{stem}: shell not denied"


def test_super_agent_can_delegate() -> None:
    fm, _ = _frontmatter(AGENT_DIR / "mast-freegsnke-super.md")
    assert fm.get("mode") in {"all", "primary"}
    perms = fm.get("permissions") or []
    assert any(
        p.get("action") == "subagent" and p.get("effect") == "allow" for p in perms
    ), "super agent cannot launch subagents"


def test_project_skills_are_discoverable() -> None:
    skill_dirs = [d for d in SKILL_DIR.iterdir() if d.is_dir()]
    assert len(skill_dirs) == 21, f"expected 21 installed skills, got {len(skill_dirs)}"
    for d in sorted(skill_dirs):
        md = d / "SKILL.md"
        assert md.is_file(), f"{d.name}: SKILL.md missing"
        fm, _ = _frontmatter(md)
        desc = fm.get("description")
        assert isinstance(desc, str) and desc.strip(), (
            f"{d.name}: description missing (skill would be invisible to the model)"
        )
        assert "disable-model-invocation" not in md.read_text(encoding="utf-8"), (
            f"{d.name}: skill is disabled for model invocation"
        )


def test_repo_cursor_skills_registered_in_opencode_config() -> None:
    cfg = (ROOT / "opencode.jsonc").read_text(encoding="utf-8")
    assert '"./.cursor/skills"' in cfg, "repo skills not registered as a source"
    for name in (
        "one-shot-pipeline",
        "authority-hardening",
        "certify-run",
        "ship-to-main",
        "passive-resistivity-path-b5",
    ):
        assert (ROOT / ".cursor" / "skills" / name / "SKILL.md").is_file(), name
