---
name: Forward solve physics
overview: "After 11.24.0 plot honesty, harden the static Forward FreeGSNKE solve: seed t0 from Inverse dump ψ, prefer cited profile_trajectory when ok for measured-PF window samples, and report honest GS convergence (no soft max-iter as full success)."
todos:
  - id: fwd-ic-psi
    content: Add solver.forward_ic_psi (default inverse_dump) and restore dump plasma_psi at t0
    status: completed
  - id: fwd-profile-if-ok
    content: Extend forward_profile_source with profile_trajectory_if_ok as shipped default
    status: completed
  - id: fwd-conv-gate
    content: Honest Forward convergence counters in forward_times + forward_gate/SUMMARY
    status: completed
  - id: fwd-shape-label
    content: Per-time Forward shape audit labels (n_xpt vs Inverse targets; no stop forge)
    status: completed
  - id: fwd-solve-ship-1125
    content: Tests + local verify; bump 11.25.0 (commit/ship when asked)
    status: completed
isProject: false
---

# Forward FreeGSNKE solve (v11.25.0)

## What 11.24.0 already fixed (do not redo)

- Live Forward LCFS only; no Inverse dump LCFS / Inverse null-target bleed-through
- Declared `solver.forward_profile_source` (`inverse_dump_frozen` | `profile_trajectory`)
- `science_audit.forward_gate` + SUMMARY note: measured-PF Forward ≠ Inverse DN

Plots can still look “wrong vs Inverse DN” under measured PF + frozen profiles — that is now an honest physics gap, not a drawing bug.

## Remaining solve gaps (evidence)

```mermaid
flowchart TD
  dump[inverse_dump.pkl]
  t0[t0 Forward GS]
  win[window measured PF plus Ip]
  dump -->|"coil_currents + profiles"| t0
  dump -.->|"plasma_psi NOT restored today"| t0
  t0 -->|"psi continuation"| win
  traj{profile source}
  traj -->|default frozen today| win
  traj -->|30201 has ok trajectory unused| win
```

1. **t0 cold-starts ψ** — [`templates/forward_run.py.tpl`](templates/forward_run.py.tpl) builds a fresh `Equilibrium` and does **not** restore `dump["plasma_psi"]` (Evolutive already does). Dump-current Forward can drift from Inverse IC.
2. **Window freezes Inverse paxis/α by default** — even when [`inputs/profile_trajectory_authority/`](SHOT/30201/inputs/profile_trajectory_authority) is `ok` (30201). EFIT `forward_replay` already *requires* trajectory; static Forward does not use it unless authority is flipped.
3. **Soft GS rolled into `n_ok`** — child marks `ok=True` for `completed_max_iter` (30201 last sample `rel_change≈0.044` vs `1e-6`).
4. **No Forward shape scorecard** — SN↔DN under measured PF is expected; not scored/labeled per time beyond a static note.

## Hard constraints

- Do not invent ρ, LCFS, calibration, or denser grids
- Do not forge FreeGSNKE stop conditions
- Do not paint Inverse dump LCFS as Forward plasma (keep 11.24.0)
- Do not treat Forward SN as Inverse DN failure
- Prefer declared authorities over heuristics

## Track 1 — Declared t0 ψ IC (shipped default: restore dump)

**Files:** [`execution_authority.py`](src/mast_freegsnke/execution_authority.py), [`forward_run.py.tpl`](templates/forward_run.py.tpl)

Add:

```text
solver.forward_ic_psi: "inverse_dump" | "default"
```

Shipped default: **`inverse_dump`**.

- Before t0 `solver.solve`, if dump has finite `plasma_psi` matching grid → set `eq.plasma_psi` and `eq.solved=False`, then GS with dump currents/profiles.
- If missing/mismatched shape → loud `[WARN]` + `default` adaptive centre (never invent ψ values).
- Persist `ic_psi_used` on t0 meta / `forward_times.json` root.

## Track 2 — Measured-PF profile drive (shipped default: trajectory if ok)

**Files:** authority + [`forward_run.py.tpl`](templates/forward_run.py.tpl) `_resolve_forward_profile_kwargs`

Extend `forward_profile_source` to:

```text
inverse_dump_frozen | profile_trajectory | profile_trajectory_if_ok
```

Shipped default: **`profile_trajectory_if_ok`**.

| Value | Behavior |
|-------|----------|
| `inverse_dump_frozen` | Always dump paxis/α (11.24 behavior) |
| `profile_trajectory` | Require ok trajectory (or policy `require`); else blocking / loud fallback per existing rules |
| `profile_trajectory_if_ok` | Use `interpolate_profile_at` when trajectory `status=ok`; else freeze dump (no block) |

Always record `profile_source_requested` / `profile_source_used`. Document that current EFIT-built trajectory is often **paxis∝wmhd** with held α/fvac — shape exponents still not invented.

## Track 3 — Honest Forward convergence gate

**Files:** [`forward_run.py.tpl`](templates/forward_run.py.tpl), [`science_audit.py`](src/mast_freegsnke/science_audit.py), [`shot_summary.py`](src/mast_freegsnke/shot_summary.py)

- Split counts: `n_converged` / `n_completed_max_iter` / `n_timeout` / `n_error`
- SUMMARY leads with `n_converged`; keep producing frames for max-iter ψ (real solution exists) but do not call it full success
- `forward_gate` surfaces soft max-iter times (e.g. 30201 t_end)

## Track 4 — Forward shape audit (label only)

**Files:** reuse [`inverse_shape_honesty.py`](src/mast_freegsnke/inverse_shape_honesty.py) critical-point helpers lightly; Forward template + `forward_times.json`

Per successful sample (best-effort):

- `n_xpt` / `n_opt` from total ψ
- Optional distances to Inverse dump null targets **labeled** `vs_inverse_targets` (not acceptance gate)
- Topology hint `single_null` / `double_null` / `unknown` from X count

No FreeGSNKE stop change; no blocking by default.

## Track 5 — Validate + ship

- Unit: IC restore path; `profile_trajectory_if_ok` fallback; convergence counters; legacy authority load without new keys
- Smoke: re-run Forward on **30201** (and spot **30203**) — expect `ic_psi_used=inverse_dump`, `profile_source_used=profile_trajectory` when ok, Primary X on live LCFS, honest last-sample status
- Version **11.25.0**

## Out of scope

- Inventing passives / richer α without EFIT archive support
- Unifying template Forward with `planner_picard` in this ship (optional follow-up)
- Changing Inverse shape acceptance / FreeGSNKE GS stop
- Claiming measured-PF Forward must match archive DN LCFS
