# Installed skills (OpenCode)

Skills installed into this project (and mirrored in `~/.config/opencode/skills/`
on the dev machine). OpenCode auto-discovers this directory; the repo's own
skills in `.cursor/skills/` are registered separately via `opencode.jsonc`.

## Provenance

| Group | Skills | Source | License |
|-------|--------|--------|---------|
| Physics profiles | `plasma-physicist`, `computational-physicist`, `experimental-physicist`, `numerical-analyst`, `nuclear-physicist` | [K-Dense-AI/scientific-agents](https://github.com/K-Dense-AI/scientific-agents) via [skillquarium](https://github.com/stanfish06/skillquarium) — `source-repo` / `source-commit` recorded in each file's frontmatter | MIT |
| Evidence appraisal | `scientific-critical-thinking` | skillquarium (frontmatter declares MIT) | MIT |
| Test craft | `test-anti-patterns`, `test-gap-analysis` | skillquarium (frontmatter declares MIT) | MIT |
| Code craft | `code-review`, `code-audit`, `code-simplification`, `codebase-design`, `debugging-and-error-recovery`, `documentation-and-adrs`, `git-workflow-and-versioning`, `doubt-driven-development`, `executing-plans`, `dispatching-parallel-agents`, `insecure-defaults`, `test-driven-development`, `pytest` | skillquarium vault — aggregates many upstreams; the root repo declares no license, so **check each skill's own frontmatter/upstream** before redistributing | mixed / per-upstream |

Files are installed verbatim from the upstream `skills/<name>/` directories
(SKILL.md plus any `references/`, `assets/`, or helper files), with no content
edits. `agents/openai.yaml` sidecars (Codex toggle state) are kept as downloaded.

## Refreshing / extending

- Re-run a skillquarium sync upstream and re-copy the directories you want.
- Add project-specific skills as `.opencode/skills/<id>/SKILL.md` with a
  `description` (that field is what makes the skill discoverable to the model).
- The five repo-owned skills live in `.cursor/skills/` — do not duplicate them
  here; `opencode.jsonc` points OpenCode at them.
