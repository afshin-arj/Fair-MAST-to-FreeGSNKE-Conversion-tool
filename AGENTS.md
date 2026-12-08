# AGENTS.md — Fair-MAST → FreeGSNKE

## North star

**The user enters only a MAST shot number. Everything else is automatic:** download FAIR-MAST Level-2 data → extract inputs → infer window → resolve machine/coil/contracts → generate FreeGSNKE scripts → execute inverse/forward → score residuals → write provenance.

No interactive prompts for config paths, geometry paths, execute y/n, or metrics y/n in the happy path.

## Design laws (never violate)

1. **Determinism** — no hidden optimization, smoothing, or silent conventions.
2. **Explicit authority** — machine, coil map, contracts, diagnostic calibration, execution numerics are declared JSON, snapshotted, hashed.
3. **Fail fast** — missing/invalid authority is a blocking error, not a soft continue that invents metrology.
4. **Do not invent geometry** — templates must not look like real MAST probes; do not invent V→T / V→Wb calibration factors (use optional `diagnostic_calibration` authority when real factors exist).
5. **One binding mapping path** — coil_map authority drives PF mapping; heuristic `pf_map_rules` / auto-token scoring must not write production inputs silently.
6. **Manifest everything** — every stage outcome goes into `manifest.json` / provenance.

## Agent roles

| Agent | When to use |
|-------|-------------|
| `mast-freegsnke-super` | **Full loop**: audit → modify → test → run → branch → commit → land on GitHub `main` |
| `pipeline-orchestrator` | Implement or fix shot-only end-to-end automation |
| `authority-auditor` | Find philosophy violations (silent defaults, unwired authorities) |
| `freegsnke-integrator` | Wire FreeGSNKE execution, templates, introspection |
| `run-doctor` | Diagnose a failed `SHOT/<N>/` |

## ADRs (equilibrium / authority)

| ADR | Topic |
|-----|-------|
| 001 | Optional TORAX GEQDSK export |
| 002 | FAIR-MAST EFIT++ archive compare (not live EFIT++) |
| 003 | Reject Py-EFIT / efit-ai on Windows happy path |
| 004 | Profile trajectory + Phase 2b Python GSPulse-method planner (isoflux/Picard/ψ_bry; no MATLAB; passives blocked) |
| 005 | Classic-MAST passive ρ citation (Path B5 wiring; ρ awaiting — see ADR hunt: Berkery/VALEN, CREATE-L) |
| 006 | GSFit live reconstruction peer (scaffold; gated until calib + Green’s) |

## Skills

| Skill | When to use |
|-------|-------------|
| `one-shot-pipeline` | Make / run the shot-only path |
| `authority-hardening` | Close implicit authority gaps |
| `passive-resistivity-path-b5` | Cite classic-MAST vessel ρ / \(R_\mathrm{eff}\); never invent; Path B5 |
| `certify-run` | Reviewer-grade pack + replay verification |
| `ship-to-main` | Branch, commit, PR/merge onto GitHub `main` (never force-push) |

## OpenCode skills & agents

Project skill/agent sources (shipped in this repo, auto-discovered by OpenCode):

| Location | Contents |
|----------|----------|
| `opencode.jsonc` | Registers `.cursor/skills/` as a skill source so the five repo skills above load in OpenCode without duplication |
| `.opencode/skills/` (21) | **Physics:** `plasma-physicist`, `computational-physicist`, `experimental-physicist`, `numerical-analyst`, `nuclear-physicist`, `scientific-critical-thinking`. **Coding:** `code-review`, `code-audit`, `debugging-and-error-recovery`, `test-driven-development`, `test-gap-analysis`, `test-anti-patterns`, `pytest`, `documentation-and-adrs`, `git-workflow-and-versioning`, `code-simplification`, `codebase-design`, `executing-plans`, `doubt-driven-development`, `dispatching-parallel-agents`, `insecure-defaults` |
| `.opencode/agents/` | `mast-freegsnke-super` (super-agent, mode `all`, delegates), `pipeline-orchestrator`, `authority-auditor` (read-only), `freegsnke-integrator`, `run-doctor` (read-only) — ported from `.cursor/agents/` — plus read-only `physics-reviewer` |

Global installs (outside this repo, same machine): the same 21 skills in `~/.config/opencode/skills/`, plus agents `plasma-physicist`, read-only `code-reviewer`, and super-agents `dev-super` (plan → code → test → review → ship) and `science-super` (dispatches domain experts; never presents unreviewed numbers).

Refresh the catalogue snapshot any time with `python scripts/fetch_shot_catalogue.py --out configs/shot_catalogue.json` (explicit network action; runtime never fetches).

## Default implementation target

Prefer evolving toward:

```bash
mast-freegsnke run --shot <N>
# or: run_pipeline.cmd  → prompts ONLY for shot number
```

using shipped `configs/default.json` + populated `machine_authority/` + contracts/coil map resolved automatically for that shot.

## Equilibrium stack (Windows)

- **Solver:** FreeGSNKE only (shot-only happy path).
- **EFIT insight:** FAIR-MAST Level-2 `equilibrium` archive compare (ADR-002) — labeled FreeGSNKE vs archived EFIT++, not a live EFIT++ run.
- **Live EFIT-like peer (optional):** GSFit stage `08_gsfit/` (ADR-006) — authority-gated; soft-skips until diagnostic calibration + Green’s + settings are cited. Does **not** replace FreeGSNKE or the EFIT++ archive.
- **Do not** add Py-EFIT, efit-ai Fortran, or OMFIT-EFIT to the Windows happy path (ADR-003). `eqtools` is a g/a-file reader, not a reconstruction engine.

## Out of scope unless asked

- Inventing probe metrology numbers
- Inventing Green’s tables / MAST EFIT namelists to force Py-EFIT or efit-ai
- Force-push / destructive git
- Committing secrets or large cached Zarr trees
