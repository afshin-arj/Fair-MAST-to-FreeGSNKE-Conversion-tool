---
name: Evolutive FreeGSNKE rethink
overview: "Deep audit of Evolutive (nlstepper) — FreeGSNKE expectations vs our voltage/IC/Ip/passive wiring, soft-stops, plot parity after 11.24–11.30, SHOT/30201 evidence, and ranked fix tracks. Never invent ρ."
todos:
  - id: honesty-ux
    content: "Ip residual scorecard honesty under clamp_ip; early_stop frame titles; SUMMARY banners"
    status: pending
  - id: ic-consistency
    content: "Document / optional A/B: inverse_dump IC vs measured_pf for V≈IR consistency"
    status: pending
  - id: soft-stop-gate
    content: "Keep soft-stops; optional Raxis residual vs Ip; never invent passives"
    status: pending
  - id: path-b5
    content: "ADR-005 citation hunt only — populate passive_resistivity.json when cited"
    status: pending
isProject: false
---

# Evolutive FreeGSNKE — deep rethink (Forward-audit spirit)

## Verdict (one line)

Evolutive uses **real FreeGSNKE `nl_solver` / `nlstepper`**, but the shipped happy path is a **declared replay with soft-stops** (`clamp_ip`, `linear_only`, `n_passive=0`) — not example05-class full-window nonlinear dynamics. On 30201 it honestly stops at **2/18 steps** with `early_stop=axis_drift`; Ip residual ≈0 is a **clamp tautology**, not proof of circuit fidelity.

```mermaid
flowchart TB
  feel[Evolutive looks wrong]
  feel --> P[Presentation / UX]
  feel --> A[Authority / mapping]
  feel --> H[Physics honesty n_passive=0]
  feel --> E[Expectation vs Inverse/EFIT DN]
```

---

## 1) What FreeGSNKE nlstepper / Evolutive expects

### FreeGSNKE call chain (our template)

[`templates/evolutive_run.py.tpl`](templates/evolutive_run.py.tpl):

| Stage | Lines | Behavior |
|-------|-------|----------|
| Load authority | 54–74, 286–318 | Fail-closed numerics from `inputs/evolutive_authority/evolutive_authority.json` |
| Machine + passives | 457–484 | `build_machine.tokamak(...)`; count `n_passive` from pickle — **do not invent ρ** |
| IC currents | 495–521 | `measured_pf` or `inverse_dump` |
| Static GS IC | 563–590 | `NKGSsolver.solve` required before `nl_solver` (needs `core_mask`) |
| `nl_solver` | 592–637 | `full_timestep`, `plasma_resistivity`, `max_mode_frequency`, optional `min_dIy_dI`; snapshot `active_coil_resistances` |
| `initialize_from_ICs` | 637 | Seeds metal currents / plasma state |
| Loop | 689–778 | `nlstepper(active_voltage_vec=…, profiles_parameters=…, linear_only=…)` |

### Declared inputs FreeGSNKE needs (and how we supply them)

| Expectation | Our source | Citation |
|-------------|------------|----------|
| **Voltages** `active_voltage_vec` | Measured FAIR-MAST `p1/p2/p4/p5` → Solenoid/P2×2/P4/P5; P3/P6 `from_current_ohmic` V=I×R | tpl 6–10, 178–231; [`configs/voltage_map.json`](configs/voltage_map.json) 14–64 |
| **Coil R** | FreeGSNKE `evol_metal_curr.active_coil_resistances` after load (not invented) | tpl 612–635 |
| **IC currents** | Default `inverse_dump`; alt `measured_pf` | [`configs/evolutive_authority.json`](configs/evolutive_authority.json) 29; tpl 305–310, 495–520 |
| **Ip** | Clamp to `ip.csv` each step (replay law); FreeGSNKE linear stepper has `forcing[-1]=0` | tpl 739–760, 801–807; authority 31; [`evolutive_authority.py`](src/mast_freegsnke/evolutive_authority.py) 58–61 |
| **Profiles** | Inverse dump IC **or** ADR-004 `profile_trajectory` (overrides `scale_paxis_with_ip`) | tpl 272–334, 708–737; [ADR-004](docs/adr/004-profile-trajectory-and-planner.md) 36–41 |
| **Passives `n_passive`** | Empty until cited ρ — ADR-005 | tpl 468–484; [ADR-005](docs/adr/005-classic-mast-passive-resistivity.md); [`configs/passive_resistivity.json`](configs/passive_resistivity.json) `status=awaiting_authority` |
| **dt** | `full_timestep_s` (shipped 0.01 s) + `cover_window` / `n_steps` | authority 7–11; tpl 77–104 |
| **Plasma η** | Declared `plasma_resistivity_ohm_m` (authority — not vessel ρ) | authority 17; tpl 290 |

### Authority snapshot (shipped defaults)

[`configs/evolutive_authority.json`](configs/evolutive_authority.json) v11.21.0:

- `linear_only: true`, `cover_window: true`, `max_steps: 200`, `dt=0.01`
- `ic_coil_currents: inverse_dump`, `clamp_ip_to_measured: true`
- Soft-stops: `abort_when_ip_below_measured_frac=0.25`, `abort_when_axis_drift_m=0.12`
- `per_step_timeout_s=180` hard-kill via `os._exit(124)` (tpl 107–128)

### ADR-005 (present)

[`docs/adr/005-classic-mast-passive-resistivity.md`](docs/adr/005-classic-mast-passive-resistivity.md): Path B5 **wiring ready; ρ awaiting**. Do not invent; do not copy MAST-U. Empty `passive_coils.pickle` until `passive_resistivity.json` has cited components.

---

## 2) How OUR pipeline feeds Evolutive — mapping & gaps

### Happy path wiring

- `configs/default.json`: `execute_evolutive: true`, authority path set.
- Pipeline snapshots authority → `inputs/evolutive_authority/` ([`pipeline.py`](src/mast_freegsnke/pipeline.py) ~761–773).
- Voltage map applied → `inputs/pf_voltages.csv` ([`voltage_map.py`](src/mast_freegsnke/voltage_map.py) `apply_voltage_map` 270–414): measured combines write V; `from_current_ohmic` **deferred** (NaN) until FreeGSNKE R available at runtime.
- Execute after successful inverse ([`pipeline.py`](src/mast_freegsnke/pipeline.py) 1490–1585); soft-timeout with partial history allowed ([`freegsnke_runner.py`](src/mast_freegsnke/freegsnke_runner.py) 275–329).
- Layout moves `evolutive/` → `03_reconstruction/evolutive/` ([`shot_layout.py`](src/mast_freegsnke/shot_layout.py) 24).

### Measured V vs `from_current_ohmic` (P3/P6)

| Circuit | Policy | Evidence |
|---------|--------|----------|
| Solenoid, P2_inner, P2_outer, P4, P5 | Measured L2 `p1/p2/p4/p5` identity | [`voltage_map.json`](configs/voltage_map.json) 14–55 |
| P2_inner + P2_outer | **Same** `p2` channel (declared same-V) | voltage_map 21–33 |
| P3, P6 | No usable public V → `from_current_ohmic` | voltage_map 35–41, 57–63; L1 inventory notes |
| Divertors | Classic machine has none | drive_policy on 30201: `n_declared_zero_V=0` |

**Correct mapping?** Yes for channels that exist. P3/P6 are **declared uncertainty**, not measured PS voltage ([`shot_summary.py`](src/mast_freegsnke/shot_summary.py) 20–21; science_audit `ohmic_drive` on 30201).

### IC / Ip / profiles / passives (defaults)

| Knob | Default | Gap |
|------|---------|-----|
| `ic_coil_currents=inverse_dump` | Prefer converged Inverse IC | **V≠IR inconsistency**: measured V applied to shape-optimised I that disagree with measured PF ([meta limitations](SHOT/30201/03_reconstruction/evolutive/evolutive_meta.json) 103) |
| `clamp_ip_to_measured=true` | Pin Ip each step | Ip residual scorecard becomes **~0 by construction** (30201 `rms_A ~ 1e-10`) |
| `profile_trajectory` | Used when present (30201: `scalar_bridge`) | α/fvac not full EFIT p′; `fvac` knobs recorded but **not** passed into `profiles_parameters` (tpl 720–722) |
| `n_passive=0` | Always until ADR-005 citation | Example05-class stability **not expected** |

### Experimental data gaps (honest, not bugs)

1. No P3/P6 measured V in public L1/L2 — I×R is the cited substitute.
2. No classic-MAST passive ρ — passives empty (ADR-005).
3. Inverse IC currents ≠ measured PF → voltage-driven evolution starts off the V≈IR manifold unless `measured_pf` is chosen.
4. `clamp_ip` hides free-Ip circuit dynamics (declared replay, not pure FreeGSNKE Ip evolution).
5. `linear_only=true` skips nonlinear nlstepper branch.

---

## 3) How solve works — normal FreeGSNKE or compromised?

### Normal FreeGSNKE core

```text
inverse_dump → (optional plasma_psi) → static GS IC → nl_solver → initialize_from_ICs
  → for step: build V(t) → (optional profiles_parameters / Ip clamp) → nlstepper → record
```

This **is** FreeGSNKE’s evolutive API (`nonlinear_solve.nl_solver` / `nlstepper`), not a reimplementation.

### Declared compromises (honest, authority-gated)

| Compromise | Why | Effect |
|------------|-----|--------|
| `linear_only=true` | Runtime / stability on Windows | Not full nonlinear example05 |
| `clamp_ip_to_measured` | FreeGSNKE linear stepper has no Ip voltage drive | Ip matches measured; shape/axis still free |
| Soft-stops `axis_drift` / `ip_below_measured_frac` | Avoid 180s native hang (30201 history) | Short trajectories; exit 0 with meta |
| `n_passive=0` | No cited ρ | Alfvén-unstable; axis drifts |
| Watchdog `os._exit(124)` | Native hang escape | Hard kill; partial history soft-OK |
| IC tol floor `max(forward_tol, 1e-4)` | measured_pf IC Jacobian hangs | tpl 567–571 |

**Conclusion:** Solve is **normal FreeGSNKE under declared replay laws**, not a forged GS stop. It is **not** “full physics evolutive” until passives + consistent V/I + (optional) free Ip / nonlinear are enabled with cited authorities.

---

## 4) Plotting after 11.24–11.30 — Evolutive parity?

| Feature | Inverse | Forward | Evolutive | Status |
|---------|---------|---------|-----------|--------|
| Live LCFS (not Inverse dump) | dump OK | 11.24 | 11.26 tpl 872–898 | **Parity** |
| No Inverse null targets | — | yes | `use_inverse_targets=False` | **Parity** |
| `sanitize_lcfs_polyline` | via extract | yes | via `lcfs_arrays_from_eq` | **Parity** (11.29) |
| Structure-masked open-field | shared curated | shared | shared `save_equilibrium_png` | **Parity** (11.30) |
| Equal aspect `adjustable=box` | shared | shared | shared | **Parity** (11.26) |
| Honest early_stop / n_passive titles | — | measured-PF banner | title + meta limitations | **Mostly** |
| `history_overview.png` | — | — | crude 2×2 matplotlib | **Not** curated parity |
| Frame title after soft-stop | — | — | Soft-stop runs **after** snapshot → last frame may lack `[early_stop=…]` | Minor UX bug |

Shipped template call (parity with Forward):

```885:898:templates/evolutive_run.py.tpl
                save_equilibrium_png(
                    ...
                    dump_lcfs=_live_lcfs,
                    use_inverse_dump_lcfs=False,
                    use_inverse_targets=False,
                    lcfs_label="LCFS (Evolutive)",
                )
```

### Remaining plot / presentation bugs

1. **Last-frame early_stop label race** — soft-stop after PNG write (tpl 852–968).
2. **Ip residual looks “perfect”** under clamp — misleads reviewers ([`science_audit.py`](src/mast_freegsnke/science_audit.py) `score_evolutive_ip`).
3. **Short GIF (2 frames)** reads as “failed reconstruction” without reading advisories.
4. **history_overview.png** not on curated/open-field path.
5. Optional: regenerate frames after soft-stop with banner (replot last step).

11.26 plan items for Evolutive Inverse-LCFS bleed-through are **done** in template; do not re-open as presentation bugs.

---

## 5) SHOT/30201 evidence (present)

**Path:** `SHOT/30201/03_reconstruction/evolutive/evolutive_meta.json` (+ junction `evolutive/`).

| Field | Value |
|-------|-------|
| Window | `t_start=0.2012`, `t_end=0.3778`, `t_drive0=0.2164` |
| Step plan | `cover_window`, `n_steps_requested=18`, `dt=0.01` |
| Recorded | **`n_steps_recorded=2`** |
| `early_stop` | **`axis_drift`** |
| Drift detail | R 0.899→1.093, drift **0.194 m** > 0.12 m at step 1, `t=0.2264` |
| `n_passive` | **0** |
| `ic_coil_currents` | `inverse_dump` |
| `clamp_ip_to_measured` | true |
| Profiles | `profile_trajectory` / `scalar_bridge` |
| Drive | 5 measured V + P3/P6 ohmic |
| Ip residual | n=2, **rms_A ≈ 0** (clamp) — `ip_residual.csv` |
| history Raxis | 0.904 → 1.093 in one step |
| Advisories | Inverse shape_unverified; measured-PF Forward ≠ DN; scalar_bridge; axis_drift honesty |

CHANGELOG corroboration: 11.14.x Ip collapse hang → soft Ip abort; 11.15+ axis drift after clamp; current meta matches **axis_drift soft-stop**, not Ip collapse.

---

## 6) Ranked causes of “evolutive looks wrong” + fix tracks

**Never invent ρ / P3–P6 V / calibration.**

| Rank | Cause | Bucket | Fix track |
|------|-------|--------|-----------|
| **1** | `n_passive=0` → axis drifts → soft-stop after ~2 steps; short GIF | **Physics honesty** | ADR-005 citation hunt only; keep soft-stop until cited; loud SUMMARY (already) |
| **2** | Expectation that Evolutive GIF ≈ Inverse DN / EFIT DN | **Expectation** | Keep `presentation_advisories`; frame banners; do not hard-fail shots |
| **3** | `ic_coil_currents=inverse_dump` + measured V → V≠IR; shape/axis wander under voltage drive | **Authority / physics** | Document A/B; optional `measured_pf` for voltage-science demos (already supported); loud labels |
| **4** | `clamp_ip` → Ip residual ≈0 while Raxis wrong → “Ip OK, plasma wrong” confusion | **Presentation / scorecard** | Score **Raxis/Zaxis vs Inverse/EFIT** when clamp on; label Ip residual `clamp_tautology` |
| **5** | `linear_only` + coarse `dt` + ohmic P3/P6 uncertainty | **Authority honesty** | Declared; optional nonlinear A/B only with timeout/budget authority |
| **6** | Profile `scalar_bridge` (paxis∝wmhd, α held) | **Physics honesty** | Prefer `archive_profiles` when EFIT p′ exists (11.27 policy); never invent α |
| **7** | Last-frame missing `early_stop=` title; crude history_overview | **Presentation** | Re-title last PNG; optional curated history strip |
| **8** | Aspect / open-field / Inverse LCFS bleed | **Presentation** | **Mostly shipped 11.26–11.30** — verify on replot, don’t reopen |

### Recommended implementation tracks (order)

**Track A — Honesty UX (safe, no metrology)**  
- Annotate `evolutive_ip` when `clamp_ip_to_measured`: residual is not free-evolution fidelity.  
- Persist `Raxis` residual vs IC / Inverse in meta or science_audit.  
- Fix last-frame early_stop title; strengthen SUMMARY when `n_steps_recorded << n_steps_requested`.

**Track B — Declared IC consistency (authority choice)**  
- Keep default `inverse_dump` (shape IC).  
- Ship documented A/B: `measured_pf` + clamp for V≈IR science; label GIFs.  
- Do not silently switch.

**Track C — Soft-stop / dynamics (no invent ρ)**  
- Keep `abort_when_axis_drift_m`; treat early_stop as success-with-limits.  
- Optional: write `axis_residual.csv` analogous to Ip.  
- Path B5 only after ADR-005 citation lands in `passive_resistivity.json`.

**Track D — Do not do**  
- Invent vessel ρ / copy MAST-U passives.  
- Invent P3/P6 voltages from uncalibrated L1.  
- Paint Inverse dump LCFS on Evolutive frames.  
- Claim full-window evolutive without passives.  
- Treat clamp Ip RMS≈0 as circuit validation.

---

## Hard constraints (lock)

- Determinism + explicit authority + fail-fast (AGENTS.md).
- Never invent geometry, ρ, V→T/Wb, or Green’s.
- Evolutive soft-stop until cited passives (ADR-005).
- Presentation parity with Forward for LCFS/open-field must stay.
