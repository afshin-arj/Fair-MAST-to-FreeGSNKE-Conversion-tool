## 11.45.0 - ADR-005 Phase 2 shipped: cited passive resistivity (authority v1.3, 126 passives) + static-solve scope

### The upgrade: Path B5 closes with form-1 citations (no invented ρ)
`configs/passive_resistivity.json` **v1.2 awaiting_authority -> v1.3 cited**:
all **16 `pf_passive` stems / 126 segments** covered explicitly (no `default`/`*`
key — a future new stem is skipped visibly into
`geometry_components_skipped_no_rho`, never silently driven). Every component
carries `resistivity_ohm_m` > 0, a `source` citation, `material`,
`structure`, `assignment` (`cited` | `interpreted`) and `rho_T_ref_C`.

**ρ(T) citations (form 1, bulk material ρ):**
- **Steel (15 stems, 116 segments):** D. R. Flynn, *NBS Report 9869* (1968),
  AISI Type 304, ρ(20 °C) = **7.17e-7 Ω·m** (±0.5 %); full −20…+150 °C table
  ships in `materials.stainless_steel_304.rho_T_table`.
- **Inconel (centre tube, 10 segments):** Special Metals *INCONEL Alloy 718*
  datasheet Table 5: 753 Ω·circ mil/ft at 70 °F = **1.25e-6 Ω·m** (×1.6624e-9
  conversion recorded); 70…1200 °F table ships.

**Material crosswalk (documented, cited — never a silent name match):**
- Cited from Edlington, Martin & Pinfold, *Rev. Sci. Instrum.* **72, 421
  (2001)**, DOI 10.1063/1.1309009: vessel cylinder ("4.4-m-high stainless
  steel cylinder", matches r=2.010 m geometry), end plates, PF coil cans
  ("stainless steel cans"), P2 support plates, and the **Inconel centre tube**.
- Interpreted from Berkery et al., *PPFC* **63, 055014 (2021)**, DOI
  10.1088/1361-6587/abf230 — "Only stainless steel and Inconel components are
  shown" — for `endcrown_l/u`, `mid`, `ring`, `rodgr`, `botcol`, `topcol`,
  `p2larm/p2uarm` (not the centre tube ⇒ steel); the **1.74× residual
  uncertainty** (were it Inconel) is declared per stem, never applied.
- Grade caveats declared: MAST centre-tube grade unpublished (718 with
  sensitivity: aged −3.8 %, 625 +3 %, 600 −20 %); machine steel grade
  unpublished (NBS measured AISI 304 — declared substitution).

**Temperature policy (in-range, no extrapolation):** applied ρ at 20 °C
(steel) / 21 °C (Inconel); the machine design point **200 °C** (RSI 2001:
"bakable to 200 °C … continuous operation at this temperature") is cited but
**not applied** — per-shot wall temperature is unpublished and the NBS table
ends at 150 °C. Sensitivity declared: steel **+14.2 %** at 150 °C, Inconel
**+2.5 %** at 204 °C; both ρ(T) tables ship so a future authority version can
apply a cited operating temperature without new literature.

**Cross-check vs the published geometric model:** ρ=1.25e-6 on the FAIR-MAST
centre-tube wall (7 mm @ r=0.1735 m) gives R = 1.95e-4 Ω per 1.0 m poloidal
section vs Berkery's published geometric-model R(VS1U, centre-stack casing)
= **1.90e-4 Ω (2.5 %)**; implied section height 1.02 m. Section boundaries
are unpublished, so this validates magnitude, not digits (ρ/geometry are
degenerate without them). Model-form limit declared: bulk ρ + geometry
excludes inter-structure joint/contact resistance (Berkery: connections
"modelled, but not precisely known").

### Machine rebuild + evolutive unblocked
- **CLI gap fixed:** `machine-rebuild` now loads the authority and passes
  `passive_resistivity_components` exactly like the pipeline stage (it
  previously rebuilt without wiring cited ρ).
- Rebuild reason `passive_resistivity_cited_but_passive_coils_empty` fired;
  `machine_authority/passive_coils.pickle` now holds **126 elements** (ρ
  histogram: 116 steel + 10 Inconel; 0 skipped; provenance records both
  lists). FreeGSNKE `build_machine.tokamak` builds the 133-coil machine with
  R/M matrices (13.7 s build).
- **Phase 2 exit criteria all MET** (roadmap `phase: 3`,
  `blocked_until: null`): components keyed + status cited + non-empty pickle
  + evolutive `n_passive` = 126 (> 0). Phase 3 (A/B evolutive with vs
  without passives) is the next science step — deliberately not a ship gate.

### ADR-005 decision 11: static-solve scope (root cause found by the smoke test)
The planner isoflux/Picard bridge test timed out (600 s) after the rebuild:
the production machine pickle is now loaded by **every** tokamak build, and
126 zero-current passives cost a full 133-coil R/M build (~14 s, twice) plus
~19× the vacuum-field work per GS residual — for **identical physics**
(zero-current conductors contribute no field). Resolution, documented in
ADR-005 decision 11:
- **Dynamic (keeps cited passives):** `evolutive_run.py.tpl` — the only
  consumer the ρ authority exists for; reports `n_passive`.
- **Static (builds `passive_coils_path=None`):** inverse solve, forward
  replay ± conductor drive, planner isoflux/Picard, circuit-dynamics extract,
  LCFS static re-solve. Static passive currents remain exactly one binding
  path: the `conductor_drive` artifact (decisions 7–9). Static scorecards stay
  byte-comparable to the validated pre-citation baselines.
- The stale `CircuitDynamics` note ("passives excluded while
  passive_resistivity awaiting_authority") is replaced by the active-block
  rationale.

### ADR-005 + docs
- Status/citation-hunt table updated (three WON rows: RSI 2001 crosswalk,
  NBS 9869 steel ρ, Special Metals 718 ρ); full crosswalk table + findings
  2026-12-12 section; roadmap: Phase 2 **shipped**, Phase 3 available;
  decision 11 added; decision 10 reworded as historical.

### Validate
- `tests/test_v114_hardening.py`: `test_passive_resistivity_awaiting` →
  `test_passive_resistivity_cited` (status, 16-stem exact coverage, ρ values,
  ρ(T) tables, temperature policy, status line) + new
  `test_passive_build_covers_all_pf_passive_stems` (real shot cache: 126/126
  built, 0 skipped, all sourced, 10 Inconel).
- New `tests/test_passive_scope_1145.py` (3): fake-freegsnke builder default
  = no passives + conductor-drive override honored; active-block extract
  (None build, no stale awaiting note); static sources exclude the machine
  pickle while the evolutive keeps it.
- Full suite: **708 passed, 1 skipped**. Version **11.45.0**.

## 11.44.0 - Confinement H-factor: tau_E + IPB98(y,2) H98y2 (authority v1.7)

### FAIR-MAST search: the 11.43.0 block is lifted
The 11.43.0 blocker (no public auxiliary-heating power) was re-investigated
across every FAIR-MAST surface; **Level-2 `summary/power_nbi` exists for
30202-30205** (UDA `ANB_TOT_SUM_POWER`, W) and is absent only for 30201:

| source | 30201 | 30202-30205 |
|---|---|---|
| level-2 `shots/<N>.zarr` `summary/power_nbi` | absent | **present** (medians 3.56-3.67 MW, n=592-788, finite) |
| level-2 metadata (15 groups / 496 nodes) | no power group | `summary.power_nbi` node |
| level-1 (34 groups / 1177 arrays) | no `anb` group; `esm/p_aux` = fill sentinel -1e7 | `esm` present (MAST's own confinement analysis) |
| level-1 `esm` (cross-check) | all fill sentinels | `p_aux` 3.60e6 W vs level-2 3.67e6 W (30202, 0.2-0.4 s) |
| `tokamark/v1/<N>/summary` | 6 arrays, no power | not used (level-2 is the authority) |

30201 keeps a **structured `blocked_missing_aux_power` null** with the summary
variable inventory as evidence (its neutron rate 1.10e14 rivals the NBI shots,
so NBI may have fired — but no public source records its power, and
P_ohm-only tau_E would understate P_heat). P_aux is never invented.

### `confinement.py` (new module)
- `tau_E(t) = W/(P_ohm + P_nbi - dW/dt)`; `dW/dt` via `np.gradient` on the
  **full** equilibrium time series (no smoothing, no fits), windowed after.
- **Dual-W convention** (authority `confinement_w_policy`): thermal
  `sum(p*dV)` = primary for H98y2 (matches IPB98y2 W_MHD + the MAST ESM);
  archive `wmhd` (EFM_WPLASMD, includes fast ions) reported alongside; the
  primary is always named in `w_convention_primary`, and `h98y2` /
  `h98y2_diamagnetic` are both emitted. When thermal extraction fails the
  result falls back to the diamagnetic basis and says so in `notes`.
- IPB98(y,2) `tau_E98 = 0.0562 Ip^0.93 Bt^0.15 P^-0.69 ne^0.41 R^1.97 eps^0.19`
  with coefficients + citation (`ipb98y2_reference`: ITER Physics Basis,
  Nucl. Fusion 39 (1999) 2175 Eq. 11) **declared in authority v1.7**, never
  hardcoded; golden-fixture tested (0.012230189075593456 s).
- Declared policies, echoed in output: ne = `line_average_n_e` as
  volume-average proxy (same ne_bar the MAST ESM uses); R0 =
  `(rpsi100_in + rpsi100_out)/2` (flagged `magnetic_axis_r` fallback;
  `major_radius` is the R **grid coord**, not a time series — verified);
  aggregation = median over the window; summary interp = linear, **no
  extrapolation** outside the summary time extent.
- **Regime advisory** (report-only, authority `confinement_transient_dwdt_frac`
  = 0.5): `|dW/dt| > 50%` of P_heat -> `regime_flag: ramp_transient` with a
  note that the stationary IPB98(y,2) H-mode regime does not apply — the
  number is still reported, never silently dropped. Windows with <5 samples
  get a declared thin-window note; the sample count is always in the output.
- Deterministic writers: `confinement.json` + `confinement.csv` (byte-stable,
  no timestamps, strict JSON) + `plots/tau_e_trace.png` (powers and tau_E vs
  tau_E98, both conventions). Blocked runs write the JSON evidence only.

### Wiring (`efit_compare.py`, authority **v1.6 -> v1.7**)
- New authority fields: `confinement_enabled`, `ipb98y2_coeffs`,
  `ipb98y2_reference`, `confinement_ne_policy`, `confinement_w_policy`,
  `confinement_r0_policy`, `confinement_transient_dwdt_frac` — all validated
  fail-fast (7 finite coeffs, positive C, positive frac, allowed policy
  enums); `rpsi100_in`/`rpsi100_out` added to `shape_scalars` with a
  validate() requirement.
- Report gains `confinement`; stage wiring after stall attribution (lazy
  import, report-only on failure); COMPARE.md section
  "Confinement (tau_E, IPB98(y,2))" with regime flag and files list.

### Validation (n=5, full stage re-run, shipped v1.7 config)
| shot | status | conv | window | P_heat MW | tau_E ms | tau_E98 ms | H98y2 |
|---|---|---|---|---|---|---|---|
| 30201 | `blocked_missing_aux_power` | - | - | - | - | - | - |
| 30202 | ok (2 smp, `ramp_transient`) | diamagnetic | 0.1008-0.1136 | 2.633 | 61.4 (dia) | 8.41 | 7.274 (flagged: formation transient) |
| 30203 | ok | thermal | 0.205-0.4142 | 3.974 | 22.7 | 17.79 | **1.353** (dia 3.163) |
| 30204 | ok | thermal | 0.1938-0.3976 | 4.156 | 20.5 | 16.81 | **1.237** (dia 3.072) |
| 30205 | ok | thermal | 0.1664-0.3804 | 4.338 | 7.8 (th) / 52.4 (dia) | 11.54 | **0.723** (dia 3.667) |

- **ESM cross-check** (level-1 `esm`, 30202, 0.2-0.4 s): `tau_e_guess`
  20.4 ms, `iter98pby2` 18.0 ms, `h_iter98pby2` 1.107 — our 30203/30204
  thermal tau_E 20-23 ms and tau_E98 17-18 ms agree at the same scale.
- Thermal-W construction reproduces the 11.43.0 pressure audit exactly at
  t_efit (30205: 47.0 kJ both) — the W_th/W_dia gap is the archive property
  the audit documents, reported via the dual convention.
- 30202's window (12.8 ms, 2 grid samples, chosen by the windowing
  consensus — pre-existing pipeline behavior) sits on the formation ramp:
  flagged `ramp_transient` + thin-window note, H98y2=7.274 is reported with
  the regime caveat rather than dropped.

### Tests
- `tests/test_confinement.py` (19): published-scaling golden fixture +
  monotonicity + vectorisation + bad-coeff rejection, synthetic linear-ramp
  tau_E (exact 100/3.9 kJ/MW median), both-W-conventions, ramp-transient
  flag, structured blocked nulls (power_nbi / window / summary / wmhd),
  no-extrapolation interp, summary loader (absent vs present `power_nbi`),
  byte-deterministic writers, 2-sample plot path.
- `tests/test_profile_compare.py`: authority pins v1.6 -> v1.7 incl.
  confinement-field validation failures.

## 11.43.0 - Profile-level compare (A4), pressure-source audit, stall attribution, edge-q normalization fix

### Profile-level compare (`profile_compare.py`, authority v1.6)
- Four profiles, both sides at t_efit: `q`, `p`, `pprime` compared **absolute**
  and `ffprime` **shape-only** (archive `f_df_dpsi` units attribute truncated)
  on the archive's 65-node psiN grid — rel L1 + Pearson per row.
- Archive q-profile validation: chord-based `EFM_Q(R)` mapped to psiN between
  psi_bndry crossings (both branches kept; spread = resolution quality).
- `pressure_audit`: decomposes the W-gap honestly — `W_dia` (EFM_WPLASMD,
  includes fast-ion content) vs `W_thermal` = sum(p*dV) over polygon-masked
  cells (V ratio vs published volume reported) vs `W_fg` vs `W_electron` from
  Thomson p_e (Pa; channel Z not published -> `assume_midplane_z0_unverified`
  declared). No sigma arrays exist in the archive: deltas are reported
  without error bars (declared).
- li-betaN diagram with Troyon beta_N,max = g = 3.5 (declared, not fitted);
  B0 = **|EFM_BVAC_RMAG|** — the archive value is signed (field direction,
  -0.437 T on 30201) and the positivity guard had silently null'd the limit
  before this release.
- Authority `efit_compare_authority.json` **v1.4 -> v1.6**:
  v1.5 `profile_compare_enabled`, `thomson_group`,
  `thomson_channel_z_policy`, `ffprime_mode`, `troyon_g`; v1.6 `bvac_rmag`
  added to `shape_scalars` with a validate() fail-fast (it existed in the
  zarr all along but was never declared, so the Troyon limit was always null).

### Edge-q normalization fix (`physics_scalars.q_profile`)
- Root cause (rebuild probe, shot 30202): the forward solve is a **limiter
  configuration** (psi_bndry = saved LCFS, 0.0114) but freegs4e
  `find_safety` re-normalizes psiN against `find_critical`'s first X-point —
  for this shot an external coil-field saddle at R=1.73, psi=-0.102. The true
  LCFS therefore lands at psiN=0.317, q goes nonfinite from psiN~=0.42
  (exactly the recorded 116/199 nodes) and the q95 band sits in open field.
- `q_profile()` passes the solve's own `psi_axis`/`psi_bndry` explicitly (a
  real X-point position is kept only when its psi matches `psi_bndry`, else a
  synthetic marker — the psi value is what normalizes), falls back to `eq.q()`
  on any failure, and declares the override in notes
  (`q_normalized_by_solve_psi_bndry`).
- Evidence: 30202 q95 None -> 7.03 with 199/199 finite nodes; diverted 30201
  control bit-identical (LCFS at psiN=1.0000). Wired into extract_physics_scalars,
  the profile bundle, and the torax GEQDSK qpsi line.

### Stall attribution (`stall_attribution.py`)
- 3/5 forward solves stalled against the declared tolerance 1e-6
  (30201: 5.09e-3, 30203: 9.02e-5, 30204: 1.34e-3; 30202/30205 converged);
  the declared `execution_authority.solver.forward_target_relative_tolerance`
  and `max_solving_iterations` are now surfaced in FORWARD_REPLAY.json.
- The Newton-Kantorovich residual is a single scalar, not term-decomposable
  post hoc — attribution ranks observable post-solve disagreement instead:
  boundary (mean NN / minor radius), q95, li, beta_N relative deltas;
  `ip_closure` is reported but **never dominant** (Ip is imposed by the
  profile basis — delta ~0 by construction, constraint satisfaction not an
  independent check). Dominant = max relative disagreement > 0.05, else
  `none_material`. Writes `stall_attribution.json` + a COMPARE.md section.

### Confinement H-factor: blocked with evidence (ships without tau_E)
- Public Level-2 carries no auxiliary heating power: no NBI/ICRH group in
  `shots/<N>.zarr`, `controllers` = shot_id/time/zip_proxy only, `summary` =
  power_ohm/power_radiated only, `bolometer` = radiated only. tau_E from
  P_heat is therefore **not computable without inventing input** — the
  inventory is recorded as the block evidence and the li-betaN diagram ships
  as the confinement diagnostic instead.

### n=5 evidence (30201-30205, full default rerun, all exits 0, `profile_compare ok` on all 5)

| check | result |
|---|---|
| q95 FG vs archive | median **+17.2%** (n=5: +7.2, +17.2, +19.8, +9.8, +37.1) — 30202 now populates (was `nonfinite`, edge-q fix) and 30205 improved from +65.8% (v11.42.0) to +37.1% under the corrected normalization |
| profile rel L1 (range over 5 shots) | q 9.4-22.3%, p 0.9-16.3%, p' 0.7-6.5%, FF' 0.02-5.5% (shape-only) |
| W_fg vs archive thermal | median **+0.5%** (range -40.0 ... +10.7%; 30202/30205 are the low-pressure limiter-side shots, reported with the audit decomposition) |
| Troyon limit | 5/5 populated = 3.5 |
| forward solves | 3 stalled (30201: 5.09e-3, 30203: 9.02e-5, 30204: 1.33e-3) vs declared 1e-6; 2 converged (30202: 5.26e-7, 30205: 6.93e-7) |
| dominant stall term | `beta_n_rel_delta` on all 5 shots — the systematic under-beta_N disagreement, consistent with the v11.42.0 under-pressing interpretation |
| pressure-audit plots | 6/6 on 30201/30203/30204; 5/6 on 30202/30205 (`pressure_audit.png` honestly skipped — no Thomson stations on those shots) |

Tests 685 passed, 1 skipped.

## 11.42.0 - MHD-scalar scorecard: q95/q0/li/beta_p/beta_t/W_mhd FreeGSNKE vs archived EFIT++

### New scorecard rows (MHD scalars, both sides at t_efit)
- `beta_pol`, `beta_tor`, `wmhd` rows added to the shape scorecard with explicit
  convention notes; existing `q95`/`q0`/`li`/`beta_normal`/`ip_closure` rows
  gained archive-side values and notes. Authority `efit_compare_authority.json`
  bumped to **v1.4** (`shape_scalars` extraction).

### FreeGSNKE extraction (`physics_scalars.py`)
- `beta_p`/`beta_t` from freegs4e `poloidalBeta1`/`toroidalBeta1` (same
  definitions as its public `betas()`).
- `stored_energy_J` = masked integral of p over the 2D (R,Z) grid
  (meshgrid indexing="ij", `limiter_core_mask` — identical mask to freegs4e's
  own betas); freegs4e exposes no stored-energy method.
- `q95` policy: q evaluated over finite nodes only; the 0.95 value requires a
  **local bracket at psiN in [0.94, 0.96]** — if the bracket is nonfinite the
  row fails with `q95_local_bracket_psin_0.94_0.96_nonfinite` (honest None, no
  invented value).
- `ip_closure` carries a `source` field: when Ip is imposed by the profile
  basis the delta ~0 is **constraint satisfaction, not an independent check**
  (note attached to the row).

### Archive-side extraction (`efit_compare.py`, authority v1.4)
- Adds `q_axis` (EFM_Q_AXIS) -> `q0` row, `beta_tor_normal` (ITER beta_N)
  -> `beta_normal` row, and the `shape_scalars` block; the old `beta_normal`
  authority key was a zarr name mismatch (`beta_tor_normal` was in
  `missing_vars` on all 5 shots).
- `ip_rating` is a rating, never a current — not used as Ip anywhere.

### Physics flags (`physics_flags.py`)
- Troyon beta_N flag prefers the **archive ITER beta_N** when present: FG
  `normalised_total_Beta` = (1/beta_p + 1/beta_t)^-1 is bounded well below 3.5
  by construction and could never trip the flag.

### n=5 evidence (30201-30205, full default rerun, all exits 0, all products present)
Cohort median deltas (FreeGSNKE vs archived EFIT++ at t_efit):

| metric | median delta | per-shot values |
|---|---|---|
| q95 (n=4) | +14.8% | +7.2, +19.8, +9.8, +65.8 |
| q0 | +14.5% | +9.9 … +18.2 |
| li | -25.6% | -9.8 … -29.6 |
| beta_p | -30.5% | -21.9 … -32.9 |
| beta_t | -72.1% | -66.2 … -78.7 |
| W_mhd | -58.1% | -52.8 … -89.0 |

Interpretation: the sparse-profile-basis equilibrium reproduces q0 within
~15% and li within ~30% but under-presses the core (W_mhd and beta_t low by
factors ~2-4) — consistent with pressure profiles built from limited channels
(no kinetic p_e). Shot 30202's q95 stays None (local bracket nonfinite at the
edge); all other rows populate on both sides for all 5 shots. Tests 650
passed, 1 skipped.

## 11.41.1 - Fix zeta window coverage (atan2 branch), cohort aggregates zeta/eta, n=5 generalization evidence

### Bug fix: zeta pairing could silently clamp half the circle
- **Root cause (found via the n=5 cohort)**: `pentland_zeta_eta`'s ±2π window
  extension assumed each polyline's unwrapped angle window sat near [−360°, +360°].
  The window start is the **atan2 branch of the polyline's first point** — shot
  30204's archived EFIT boundary starts at −179.76° (one tiny negative-Z offset
  vs 30201's +179.7°) and runs clockwise, putting its window at [−540°, −180°];
  the extension then only reached +180°, so every θ ∈ (180°, 360°) clamped to the
  inboard point: 164/360 angles garbage, ζ_max inflated **1.216 m against a
  3 cm boundary** (median paired distance 0.126 m while mean NN was 0.031 m).
- **Fix**: rotate each window's labels by **whole turns** so it starts in [0, 2π)
  (a full-turn label shift pairs the same geometric ray — pairing truth is
  preserved), then extend by ±2π/+4π, which provably covers [0, 2π) for any
  start point and traversal direction. Regression test reproduces 30204's exact
  stored order (clockwise from atan2 ≈ −179.76°): ζ_max = radius difference again.
- Shot 30204 corrected: ζ_max **1.216 → 0.211 m**, median **0.0146 m**; shots
  30201/30202/30203/30205 unchanged (their windows were already covered — the
  fix is exact-preserving there).

### Cohort study now aggregates the paper's boundary metrics
- `cohort_validation` gains the Pentland KPIs `lcfs_zeta_max_m` and
  `lcfs_eta_domain_mismatch` (extracted from the `pentland_zeta_eta` block with
  row fallback for older scorecards; FreeGSNKE-only reference-threshold metrics
  like `lcfs_mean_nn_m`, not delta rows): per-quantity stats + `values_by_shot`,
  proposed p95 thresholds, the ASCII table, and the report-only screen check
  can now measure/exceed them once explicitly activated.

### n=5 generalization evidence (campaign: shipped pipeline, cached shots, compare-only config)
Five cached shots (30201-30205) re-run end-to-end on the shipped v11.41.0
pipeline (temp campaign config derived from `configs/default.json` with
FreeGSNKE execution/evolutive/planner/GIF stages off — every knob declared;
not shipped). All five: `archive_lao_np1` fit ok (41 knots), drive
`measured_pf_active_only`, all exits 0:

| shot | GS converged | rel_change | ζ_max [m] | η | mean NN [m] |
|---|---|---|---|---|---|
| 30201 | no (stalled) | 5.1e-3 | 0.127 | 0.046 | 0.035 |
| 30202 | **yes** | 5.3e-7 | 0.083 | 0.079 | 0.050 |
| 30203 | no (near) | 9.0e-5 | **0.041** | **0.019** | **0.019** |
| 30204 | no (stalled) | 1.3e-3 | 0.211 | 0.039 | 0.031 |
| 30205 | **yes** | 6.9e-7 | 0.227 | 0.086 | 0.061 |

- **Cohort (k=5)**: ζ_max median **0.127** (min 0.041, max 0.227), η median
  **0.046**, mean-NN median **0.035** — versus the pre-Lao single-shot 30201
  (ζ 0.375 / η 0.219), i.e. typical agreement ~3-5× better and it **holds across
  shots** (n=1 → n=5). **30203 is near paper-grade** (ζ 4.1 cm vs paper <3.5 cm,
  η 0.019 vs ≤0.01): the basis can reach the paper's regime; the remaining
  spread is shot-dependent (2/5 solves converge to the declared 1e-6; the rest
  stall above it — recorded honestly per shot).
- Thresholds stay `proposed_not_activated` (activation floor min_shots=10);
  `SHOT/cohort_validation_report.json` written by the shipped CLI.

### Validate
- `tests/test_lao_np1_basis.py` +1 (clockwise/below-minus-π reference regression);
  `tests/test_cohort_validation.py` +3 (zeta/eta aggregation, row fallback,
  screen-side measurement) with a `pentland` fixture option; the planner-bridge
  isoflux smoke test's skip guard now checks every local input it reads (partial
  local state — e.g. a compare-only campaign run — skips honestly instead of
  failing; CI clean-runner behavior unchanged).
- Full suite (dev): **646 passed, 1 skipped**. Cohort run artifacts are local
  (`SHOT/` gitignored); the campaign config was temp-only. Version **11.41.1**.

## 11.41.0 - Static conductor drive (ADR-005 B5-static): Level-2 pf_passive currents in the forward replay

### The upgrade
Pentland et al. (arXiv:2407.12432) drive their forward benchmark with the
**conductor currents** alongside the active coils and call the structures "essential"
— while our replay was active-only. The ADR-005 ρ gate is about *dynamic* eddy
evolution; a static field source needs no resistivity, and FAIR-MAST Level-2
`pf_passive` publishes exactly those currents: 15 structures / 126 segments of
EFIT-fitted `*_current` time series next to the parallelogram geometry (shot 30201).

- **New** `conductor_drive` authority (`configs/conductor_drive_authority.json`,
  ships **`enabled: false`** per the measured A/B below; `build_conductor_drive: true`
  in the default config so each run snapshots the declared-off state; `pf_passive`
  auto-added to `optional_groups`) + stage writing `inputs/conductor_drive/`:
  `conductor_coils.pickle` (78 polygon elements; `coil_cases` skipped — it has no
  current channel because its currents ARE the active-coil case currents, recorded,
  never zero-filled) + `conductor_currents.csv` (full published series).
- **No ρ, ever**: the FreeGSNKE schema's required `resistivity` key carries **NaN**
  plus `static_only: true` — a fail-loud marker, never a plausible invented ρ. The
  authority loader rejects any authority declaring a resistivity key; resolve-time
  integrity checks reject a pickle without the NaN/`static_only` markers or a CSV
  whose columns do not match the pickle element order.
- **Quarantine by path**: the artifact lives only under `inputs/conductor_drive/`;
  inverse/evolutive/planner keep loading `machine_authority/passive_coils.pickle`
  (empty until ADR-005 ρ). The evolutive template never mentions it.
- **Wiring**: `solve_forward_gs_at_currents(conductor_drive=...)` builds the tokamak
  with the conductor pickle and fails loudly if a named current does not apply; the
  forward replay resolves the drive once and threads the payload through the
  in-process solve, the uniqueness-sweep roots, the A5 budget, and the venv
  subprocess (build + apply + missing-name check); `forward_run.py.tpl` applies the
  currents at t0 and per window sample (worker payload) and records the drive in
  `forward_times.json`. Currents outside the published time range or non-finite at
  the query time are blocking errors — never extrapolated.
- **Honest labeling**: `FORWARD_REPLAY.json` gains `drive_mode`
  (`measured_pf_plus_static_conductors` / `measured_pf_active_only`) and a
  `conductor_drive` block; the shape scorecard carries `drive_mode` + a
  compare-mode note; COMPARE.md shows the drive; `science_audit.conductor_drive`
  surfaces built/applied status; SUMMARY gains the key-path row and an updated
  passives limitation line.

### Geometry honesty fix (shared converter)
- FAIR-MAST publishes `shapeAngle1 == shapeAngle2 == 0` for **70/78** segments —
  parallel edges ⇒ zero-area parallelograms, which made FreeGSNKE's Monte-Carlo
  `find_area` escalate to 1e9 samples (OOM) the first time a passive pickle was
  ever built from this data. `parallelogram_vertices` now guards parallel edge
  directions (`parallel_edge_angles`, 1° tolerance) with the documented fallback:
  height perpendicular to width — exactly this converter's declared 0°/90° default,
  so the shipped 0/0 values reproduce the default rectangle. Every substitution is
  **counted and recorded** in the conductor stage report and the ADR-005 ρ-path
  note; the 8/78 segments with genuinely distinct published angles are untouched.
  This also unblocks the future ρ-cited machine rebuild, which shares the converter.
- Verified: FreeGSNKE `build_machine.tokamak` builds the 78-element machine in
  4.6 s (`n_passive=78`, R/M matrices built).

### A/B validation (shot 30201, copy of inputs; originals untouched)
Identical declared numerics both sides (Lao85_np1 trajectory, declared iteration
budget, uniqueness parked); drive toggled only via the authority `enabled` flag.

| metric (paper def.) | OFF (active only) | ON (+conductors) | verdict |
|---|---|---|---|
| ζ_max [m] | 0.1602 | 0.1477 | ON slightly (top improved) |
| ζ_p95 [m] | 0.1073 | 0.1393 | OFF |
| ζ_median [m] | 0.0311 | **0.0723** | OFF (2.3× better) |
| η | 0.0495 | **0.0867** | OFF (1.7× better) |
| mean NN [m] | 0.0375 | **0.0657** | OFF (1.7× better) |
| max NN [m] | 0.1589 | 0.1503 | tie |
| GS rel_change | 4.74e-3 | 6.85e-3 | OFF (both stalled vs declared 1e-6) |

**Measured conclusion: the hybrid drive is worse and ships disabled.** The as-published
conductors (33.6 kA total at t=0.29, dominated by `vertw` 1.5–2.6 kA at R=2.01 m) push
the boundary **outboard** (Rcen +7.0 cm, Rmax +11.7 cm vs the OFF run; only the top
improves, Zmax error −15.2 → −7.9 cm), degrading every typical metric. The consistent
explanation is a **reference-frame mismatch**: Level-2 conductor currents were fitted
*by* EFIT++ jointly with EFIT's own (asymmetric) active-coil currents, which Level-2
does **not** publish — pairing them with plant-measured active PF is not the paper's
configuration (their setup is EFIT-fitted active + EFIT-fitted conductors together).
Therefore `conductor_drive_authority.json` ships **`enabled: false`**: the machinery
(build, resolve, wiring, tamper guards, reporting) ships ready and tested for a future
consistent-drive experiment, but the shipped pipeline stays measured-active-only —
exactly the state the evidence supports. Never silently on, never silently absent.

### Validate
- New `tests/test_conductor_drive.py` (18): authority validates + rejects
  resistivity keys, config gating, stage build (NaN markers, `static_only`,
  skip-without-current, right-angle substitution count, CSV header), row-mismatch
  fail-fast, resolve round-trip + interpolation + no-extrapolation, tamper guards
  (plausible ρ, missing marker, CSV order), replay wiring (drive applied /
  active-only / declared-but-broken blocks before any solve), signature + template
  wiring, evolutive isolation, science-audit surfacing, `parallel_edge_angles`
  guard semantics. Conductor tests 18/18 green.
- ADR-005 gains the B5-static decision (items 7–10) + roadmap row 1b; USER_MANUAL
  §7 authority row + §11 B5-static section. Version **11.41.0**.

## 11.40.0 - Lao85_np1 profile basis (EFIT++'s own np=nF=1), ζ/η scorecard metrics, honest EFIT-mode label

### Physics fix: the profile basis (root cause of the partial EFIT++ shape agreement)
- **New** `profile_basis.py`: one explicit construction path for every solve — `make_profiles(eq, Ip, knobs)` + `profile_knobs_for_solve(knobs)`. The basis is a declared tag (`ConstrainPaxisIp` | `Lao85_np1`); an unknown basis or missing/invalid Lao coefficients raises instead of ever substituting another basis (law 3).
- **New fit mode `archive_lao_np1`** (policy **v1.2.0**): per-knot deterministic least-squares fit of the **Lao (1985) np=nF=1 polynomial** to the cited archive `dpressure_dpsi` / `f_df_dpsi` on `psi_norm` — exactly what magnetics-only EFIT++ uses (Pentland et al. arXiv:2407.12432, Sec. 4) and exactly what the paper passes into FreeGSNKE's `Lao85` class (`alpha_logic=True` appends the −Σα term so p′(1)=FF′(1)=0). `paxis_Pa` = |∫p′ dψ̃| × the archive's own Δψ (ψ bilinearly sampled at `magnetic_axis_r/z` vs `x_point_r/z` in the `psi` field) — no invented numbers; provenance records the model, source, and Δψ per knot.
- **Wiring bug fixed**: the authority's variable lists never contained the FAIR-MAST names (`dpressure_dpsi`, `f_df_dpsi`, `psi_norm`), so `auto` could never leave `scalar_bridge` on real data. v1.2.0 ships them; `auto` now selects in capability order (declared Lao basis → `archive_lao_np1` when both profiles exist; `ConstrainPaxisIp` → `archive_profiles` when p′ exists; else `scalar_bridge`). A declared `Lao85_np1` basis with an insufficient archive soft-skips/blocks — never silently downgrades — and a fit-mode × basis mismatch is a blocking `ProfileFitError`.
- **Every trajectory consumer now routes through `make_profiles` / `profile_knobs_for_solve`**: `planner_picard.resolve_profile_knobs` + `solve_forward_gs_at_currents` (Picard, forward replay in-process), `efit_forward_replay` (report, solve calls, uniqueness-sweep roots, uncertainty budget, venv payload + subprocess script), and `templates/forward_run.py.tpl` (t0 seed, sample worker, per-time audit). `interpolate_profile_at` returns the basis tag plus component-wise interpolated `lao_alpha`/`lao_beta`. The inverse-IC dump seed stays explicitly `ConstrainPaxisIp`.
- **Approximations are recorded and disclosed, never silent**: every Lao85 knot also carries the best-fit monotone `(αm, αn)` (with rms in `residual`) for ConstrainPaxisIp-only consumers. The evolutive nlstepper is ConstrainPaxisIp-only (α_m/α_n linearization), so it consumes that approximation with a `[NOTICE]` at load, `evolutive_meta.json.profile_policy.profile_trajectory_basis_used_by_nlsteepper = ConstrainPaxisIp_monotone_approximation`, and a `limitations` entry. The A5 uncertainty budget **skips** Lao trajectories (`uncertainty_budget_skipped:basis_not_ConstrainPaxisIp`) rather than re-solving under a substituted basis. `science_audit.profile_trajectory_audit` surfaces `basis_type` + an `archive_lao_np1` note.
- **Latent serializer bug fixed**: knot `residual` mixes provenance strings (`alphas_source`) with float metrics, but write/load cast every value to `float` — previously unreachable only because FAIR-MAST `auto` never left `scalar_bridge`. Strings now round-trip; floats stay floats.

### Scorecard: the paper's own boundary metrics
- `shape_scorecard.pentland_zeta_eta` computes **ζ** (eq. 5.1: max / p95 / median distance between the two LCFS resampled at 360 equal geometric poloidal angles about the magnetic axis, with periodic ±2π angle extension so both curves are evaluated on the same absolute rays — a naive single-window interp silently clamps half the circle and pairs opposite sides of the boundary, which the test suite now pins) and **η** (eq. 5.2: non-overlapping area / **sum** of the two domain areas, on a deterministic grid). Reported as `pentland_zeta_eta` plus rows `lcfs_zeta_max` (reference < 0.035 m) and `lcfs_eta_domain_mismatch` (reference ≤ 0.01). Missing/unusable axis → ζ null with a reason; identical boundaries → exactly 0. matplotlib imported function-locally.
- `efit_forward_replay` now records `rel_change` in `FORWARD_REPLAY.json` and adds the note `gs_stalled_above_declared_tol` when the solve does not reach the declared tolerance — the fixed point is reported, never rounded up to "converged".

### Honesty fix: SUMMARY EFIT-mode label
- `shot_summary` no longer hardcodes `Mode: **reconstruction_vs_archive** (not Pentland forward-replay)`. It reads `04_efit_compare/shape_scorecard.json.compare_mode` (fallback `efit_snapshot.json.scorecard_source`) and renders the forward_replay / reconstruction / not-yet-run wording truthfully.

### Validation on shot 30201 (measured, before vs after, identical method)
Rebuilt the trajectory as `archive_lao_np1` and re-ran the forward replay (measured PF + EFIT profiles at t=0.29 s, machine_authority, declared numerics) in a copy of the run inputs — original `SHOT/30201` untouched. Lao fit rms **1.95e-08** (p′) / **1.09e-08** (FF′) — the archive *is* np=1 — versus monotone-family rms 0.336; paxis 20.9 kPa (archive ∫p′dψ over Δψ=0.0883) vs the old scalar-bridge 8.8 kPa.

| metric (paper def.) | before (scalar_bridge) | after (Lao85_np1) | paper |
|---|---|---|---|
| ζ_max [m] | 0.375 | **0.160** | < 0.035 |
| ζ_p95 [m] | 0.330 | **0.107** | — |
| ζ_median [m] | 0.222 | **0.031** | < 0.01 |
| η | 0.219 | **0.049** | ≤ 0.01 |
| mean NN [m] | 0.153 | **0.038** | — |
| max NN [m] | 0.319 | **0.159** | — |

Honest residuals: the GS solve **stalls** at `rel_change=4.7e-3` against the declared 1e-6 (`converged=false`, recorded with the `gs_stalled_above_declared_tol` note; the boundary is identical at 50 vs 200 iterations, i.e. a fixed point, and the uniqueness sweep is honestly `inconclusive` at 50 iterations); the remaining 4–5× gap to paper-grade ζ/η is consistent with the known structural limits (n_passive=0, machine/current assignment vs the paper's full MAST-U + EFIT-fitted asymmetric drive).

### Validate
- New `tests/test_lao_np1_basis.py` (17): exact recovery of injected Lao coefficients + paxis integral on a synthetic FAIR-MAST-style archive (incl. the real `(z, major_radius, time)` ψ-dim order), auto-mode selection by basis, `ffprime`-missing soft-skip, basis × fit-mode mismatch fail-fast, `make_profiles` fail-fast (stub freegsnke modules), ζ/η vs analytic concentric circles and identical polylines, scorecard row wiring, the three label outcomes, template routing, and science-audit surfacing.
- Updated: policy version assertions → **v1.2.0** (`test_forward_modes_1127`); scalar/archive/stage tests pin their basis explicitly. Full suite (dev): **624 passed, 1 skipped**. Environment note: the dev venv had drifted from `pyproject.toml` (missing declared `scipy`) — restored; no production code depends on the drift. Version **11.40.0**.

## 11.39.0 - Tier-2 science hardening: forward-solve uniqueness basin sweep (#5) + cohort validation study (#6)

### #5 — Forward-solve uniqueness basin sweep (measured root discrimination)
- **New** `mast_freegsnke/uniqueness_sweep.py`: re-runs the forward solve from each **declared perturbed initial guess** (`configs/uniqueness_authority.json`, shipped **active**: 2 probes at 2% of the `mu0*|Ip|/(2*pi)` flux scale, signs `+1`/`-1` on modes (1,1)/(2,1)). Divergent converged roots beyond the declared root-discrimination tolerances → certify warning `forward_solution_nonunique`; a perturbed start that fails to converge → `forward_solution_uniqueness_inconclusive` (sweep `inconclusive`). Reuses A5's polyline machinery (`polyline_mean_nearest_distance_m`) for LCFS comparison; KPI deltas compare Ip/q95/beta_N/R_out/Z_out/X_out when present.
- **Authority, not convention**: perturbation pattern, relative amplitude and tolerances are JSON (`uniqueness_authority.json`, resolve order `inputs/` → repo `configs/` → package `configs/`), snapshotted with sha256 next to `uniqueness_sweep.json`. Tolerances are **root-discrimination method parameters** (execution numerics), explicitly not metrology. Malformed authority → blocking error (law 3); `enabled: false` → zero extra solves and preview `OFF`; compare-off runs never pay the cost (preview gates the stage on `compare_efit_archive`).
- **Wired through**: `planner_picard.solve_forward_gs_at_currents(psi_perturbation=...)` (perturbs the equilibrium after construction, before Picard), `efit_forward_replay` venv payload + script (sweep runs after the A5 block), `certify` warnings + `checks.forward_solution_uniqueness`, `execution_preview` stage `uniqueness_sweep` (RUN/OFF/BLOCKED). LCFS arrays are compared but stripped from the JSON report (shapes are evidence, not payloads).
- A5 counter tests stay exact via opt-out: replay fixtures write `inputs/uniqueness_authority.json` with `enabled=false`.

### #6 — Cohort validation study: evidence-based suitability thresholds
- **New** `mast_freegsnke/cohort_validation.py` + CLI `mast-freegsnke cohort`: aggregates the **measured** FreeGSNKE-vs-archived-EFIT++ disagreement already on disk (`04_efit_compare/shape_scorecard.json` per shot — nothing re-solved) into `cohort_validation_report.json`: per-quantity `n` / mean / median / rmse / max_abs / p95_abs of |delta| plus the LCFS nearest-neighbour distance, `values_by_shot`, source sha256 per file, skipped runs with reasons. Missing rows are missing (honest `n`), never zero; report is byte-deterministic (no timestamps, sorted keys) and the ASCII table is cp1252-safe.
- **Activation is explicit**: the report only *proposes* thresholds (`proposed_not_activated`, cohort p95). `cohort --emit-thresholds PATH` activates them, refusing cohorts below `--min-shots` (default 10) unless `--allow-small-cohort` — and the override is recorded in the emitted `cohort_thresholds.json` along with the source-report sha256. No `configs/cohort_thresholds.json` is shipped.
- **Screen check is report-only**: `assess_shot_suitability` gains `checks.cohort_validation` (`not_activated` / `invalid` / `activated_no_measured_data` / `measured`) and `cohort_disagreement_exceeds` advisories citing the cohort sha and `k` — it **never flips a shot unsuitable**. Malformed declared thresholds → honest `invalid` + fail-fast at load time in the CLI/emit path.

### Validate
- New tests: `tests/test_uniqueness_sweep.py` (36), `tests/test_cohort_validation.py` (24), 5 preview-stage tests in `tests/test_execution_preview.py`, A5 fixture opt-out, suitability integration (report-only, never-gate).
- Full suite (dev, Py3.14): **607 passed, 1 skipped**. Fresh clone (Py3.11, CI replica): **602 passed, 6 skipped** (the 6 honest local-data guards). Version **11.39.0**.

## 11.38.1 - CI green: hermetic launcher/preview tests (no host-tooling dependency)

### Why
- The first CI run (ci#1, `84fc0a6`) failed: **12 tests** passed on the dev machine but failed on a clean runner, because the interactive-launcher flow tests and one preview test let the *host environment* (s5cmd, `.venv-freegsnke`, resolvable calibration paths) decide their outcome instead of the behavior under test.

### Fix (tests only — no production code changed)
- `tests/test_interactive_launcher.py`, `tests/test_p1_p2_hardening.py`, `tests/test_shot_suitability.py`: new autouse `_hermetic_preflight` fixture patches `interactive_run._preflight_shot_only` to report a clean environment. The real fail-fast preflight stays covered directly in `test_preflight.py`; these tests verify the prompt → assess → dispatch flow only.
- `tests/test_execution_preview.py`: autouse `_clean_env` fixture pins `collect_happy_path_failures` to `[]` so stage forecasts are deterministic on any checkout; the env-failure path is now covered **explicitly** by the new `test_preview_preflight_blocks_on_env_failures` (s5cmd/venv missing → preflight `BLOCKED`, `freegsnke_solve` `BLOCKED`, `env_failures` echoed).
- Verified by running the full suite in a **fresh `git clone`** of the shipped tree (no `data_cache/`, no `SHOT/`, no `.venv-freegsnke`, no `tools/`) — the exact clean-runner state CI sees.

### Validate
- Fresh clone: **537 passed, 6 skipped** (the 6 skips are the honest `skipif` guards on local-only data). Dev machine: **542 passed, 1 skipped**. Version **11.38.1**.

## 11.38.0 - Tier-1 hardening: CI gate, offline execution preview, Greenwald density, published validation reference

### CI gate (new)
- `.github/workflows/ci.yml`: the full suite runs on **every push/PR to main** (windows-latest, Python 3.11, `pip install -e ".[dev,ui,zarr]"`) — the ship gate becomes automatic instead of a local habit. Data-cache-dependent tests carry `skipif` guards and skip honestly on clean runners.

### Offline execution preview (`mast-freegsnke preview --shot N`)
- **New** `mast_freegsnke/execution_preview.py` + CLI `preview`: forecasts every stage as `RUN` / `AFTER_DOWNLOAD` / `SOFT_SKIP` / `BLOCKED` / `OFF` from declared authorities + local cache + shipped catalogue — **no network, no solve**.
- Fail-fast forecast (law 3): authority contradictions surface exactly as the pipeline would fail — `execute_planner=true` with `enabled=false`, or A5 `enabled=true` while `status=awaiting_authority` → `BLOCKED`. Soft-skips are named with their authority: ADR-006 GSFit (`awaiting_authority`), A5 uncertainty (`awaiting + enabled=false` → zero extra solves), evolutive passives (ADR-005 `awaiting_authority` → soft-stop).
- Programme-screen advisories ride along (commissioning/0-file/RMP rows visible before download); table is ASCII-only for cp1252 consoles.

### Greenwald density: last always-UNMEASURED flag now measured
- **New** `efit_compare.load_greenwald_fraction()`: reads the UKAEA-published FAIR-MAST L2 `summary` pair `line_average_n_e / greenwald_density` (both m^-3; `ESM_NE_BAR` / `ESM_N_GREENWALD`) at the nearest **valid** sample to the window midpoint (n_G must be finite and > 0; NaN/zero samples skipped). No chord geometry, no Ip model invented — pure declared channels; missing group/channel/pair → `None` → declared UNMEASURED (never a silent 0).
- `evaluate_physics_flags(density=...)`: n_e/n_G >= 1.0 → `info` (at/above nominal Greenwald), > 1.5 → `yellow` (density-limit risk region); the channel is echoed in every message for auditability and the `density` block persists in `physics_flags.json`.

### Validation reference -> published paper
- `efit_compare` authority **1.3**: `validation_reference` now cites the published **Phys. Scr. 100 025608 (2025), doi:10.1088/1402-4896/ada192** with the `arXiv:2407.12432` preprint retained — dataclass default, `from_dict` fallback, shipped config, and the validate() message updated together.

### cp1252 honesty fix (latent from 11.37.0)
- Programme-screen advisory message templates contained em-dashes that would crash Windows cp1252 consoles when CLI/interactive print advisories — all templates are now ASCII, guarded by a new test (alongside the existing `_GIF_EXPECTATION_ADVISORIES` guard).

### Validate
- New tests: `tests/test_execution_preview.py` (8), `tests/test_greenwald_density.py` (11), validation-reference test in `test_efit_compare_layout.py`, ASCII template guard in `test_programme_screen.py`.
- Full suite: **541 passed, 1 skipped** (`python -m pytest -q`). Version **11.38.0**.

## 11.37.0 - Physics program (profile scalars, Ip closure, flags, golden shot, uncertainty) + pre-flight programme screen

### A1 — FreeGSNKE-side physics scalars (profile-level validation)
- **New** `mast_freegsnke/physics_scalars.py`: `extract_physics_scalars(eq)` derives q0/q95 (`eq.q(psin)` on interior nodes only — psin=0/1 avoided per freegs4e's own warning), beta_N (`normalised_total_Beta`), **all five** freegs4e li definitions (primary `li3`, R_geom-based; convention caveat recorded since the archive's li convention is not cited), Ip (`plasmaCurrent`), effective/geometric elongation, minor radius, aspect ratio, plasma volume, axis position. Every method failure → `None` + `errors` entry (never crashes, never invents); `method_table` traces each number to its formula.
- **Scorecard fills the old None cells:** `build_shape_scorecard` gained `freegsnke_physics` / `ip_closure` params — `q95`, `elongation`, `minor_radius` rows now carry a FreeGSNKE column; new rows `q0`, `beta_normal`, `li`, `ip_A`. Convention-sensitive rows carry explicit notes; without a payload every FreeGSNKE cell stays null (law 4).

### A2 — Ip force-balance closure
- `ip_closure(eq_ip_A, measured_ip_A, t_s)`: equilibrium vs measured Ip with delta/rel_pct; missing measured channel → `ok=false` + `measured_ip_unavailable_never_invent` (UNMEASURED, never a silent 0). Forward replay computes it from `eq.plasmaCurrent()` vs `inputs/ip.csv` and persists `04_efit_compare/forward_replay/physics_scalars.json` (also in `FORWARD_REPLAY.json`); the venv-solve subprocess path extracts scalars in-process there too.

### A3 — report-only physics audit flags
- **New** `mast_freegsnke/physics_flags.py`: declared thresholds (q95<2.0 disruption risk, beta_N>3.5 conservative Troyon, q0<1 sawtooth context, |Ip closure|>10%, elongation>1.4 while passives await ADR-005 → vertical-stability note) — annotations only; they never adjust a solve. Missing inputs land in `unmeasured`, including the always-declared Greenwald gap (no n_e channel wired — UNMEASURED, not 0).
- Wiring: `run_efit_compare` writes `04_efit_compare/physics_flags.json`; `certify_run_dir` turns yellow flags into `physics_flag:*` warnings, evaluates the vertical flag with science_audit's passive status, and exposes a `checks.physics_scalars` summary (q95/q0/beta_n/li/Ip + closure).

### A4 — golden-shot physics regression
- **New** `tests/fixtures/golden_shot_30201_scorecard.json` (builder: `scripts/build_golden_fixture.py`): real FAIR-MAST EFIT++ archive inputs + scorecard rows from the local `SHOT/30201` run (run artifacts themselves are not committed). `tests/test_golden_shot_30201.py` (4 tests): schema/provenance, deterministic recompute (rel 1e-9), no-invention check, physics-fill check. Tolerance policy recorded honestly: recompute determinism only — published arXiv:2407.12432 tolerances deliberately **not** transcribed (inventing them would violate law 4); the golden run's achieved deltas (e.g. lcfs_mean_nn 0.153 m) are recorded as facts, not endorsements.

### A5 — authority-gated uncertainty propagation (GUM-style error budget)
- **New** `mast_freegsnke/uncertainty_propagation.py` + shipped `configs/uncertainty_authority.json` (`status=awaiting_authority`, empty — **no uncertainty is ever assumed**): seeded Gaussian input sampling (`rel`/`abs` per declared field) over the forward-replay drive (knobs, coil currents, Ip) → re-solve → KPI error budget (mean/std/min/max/spread) over the A1 physics scalars. Fail-fast on malformed authority or a declared field missing from the base inputs; failed draws are counted, never hidden; the loaded authority is snapshotted with its source sha256 next to the budget. Default state runs **zero** extra solves and reports an honest `awaiting_authority`.

### B1 — ADR-005 citation hunt: partial numbers found (full text read)
- Berkery et al. 2021 (PPFC 63 055014, DOI 10.1088/1361-6587/abf230) publishes three **classic-MAST** segment effective resistances (VALEN ↔ loop-voltage calibrated, discharge 23588): VS1U `1.86e-4 Ω` (geometric `1.90e-4`), VS3U `4.17e-5 Ω` (geometric `2.30e-5`), 7U `1.875e-5 Ω`; materials stated as only stainless steel + Inconel. **Path B5 stays blocked** on (i) the other ~15 of 18 segments (EFIT++ namelist / UKAEA memo), (ii) the EFIT-segment-name → FAIR-MAST `pf_passive`-stem crosswalk (must be a documented interpretation, never a silent name match), (iii) graded ρ(T). ADR-005 updated with the numbers table + blocking items; `passive_resistivity` stays `awaiting_authority` (no partial machine).

### Pre-flight programme screen (user knows BEFORE download/solve)
- **New** `mast_freegsnke/programme_screen.py`: shot-catalogue role → FreeGSNKE suitability **advisories**, fully offline against the declared snapshot. Declared keyword/regex rules, validated over all 722 rows: `plasma_unlikely` / `disruption_focus` warn-tier rules match the **programme title only** (objectives mix day activities — this killed false positives like "Fuel retention experiments"), info-tier rules (`wall_conditioning`, `diagnostic_calibration`, `external_3d_fields` — RMP/error-field/ELM-coil programmes vs the axisymmetric GS assumption) may cite objectives; `analysed_files == 0` warns (Level-2 likely absent); catalogue gaps get `unknown_provenance` instead of a guessed verdict. Tier distribution over the catalogue: 435 plausible, 128 3D-field, 63 plasma-unlikely, 43 conditioning, 40 calibration, 13 disruption.
- **Report-only:** advisories never flip `suitable` (data availability remains the blocking gate). Wired into `assess_shot_suitability` (`checks.programme_screen` + advisory strings, screen messages ordered before the expectation pack so CLI/interactive print them first), `format_unsuitable_message` (new "Advisories:" section), and the UI shot-role strip (`WARN`/`INFO` badge rows under Programme/Objective, `.shot-role-adv*` styles).
- **Expectation pack grew two honest FreeGSNKE notes** (ASCII/cp1252-safe): static forward free-boundary GS can have **multiple solutions** on MAST (Pentland et al., Nucl. Fusion 2025, doi:10.1088/1741-4326/adf3cc) — a converged solve is not necessarily unique; and the COCOS-7-like convention (psi in Wb/rad, sigma_Bp=-1) with the GEQDSK cocos flag scaling 2pi only (no sign flips) — straight from the upstream FreeGSNKE README.

### Upstream research (FusionComputingLab/freegsnke + UKAEA open data)
- Upstream **absorbed freegs4e into freegsnke** (freegs4e repo archived) and released **freegsnke 4.0.0** on PyPI; our `.venv-freegsnke` pins `freegsnke 3.0.1 + freegs4e 0.13.1`. **Known follow-up (not done here):** upgrade to 4.0.0 needs an import-migration pass (we import `freegs4e` in `torax_geometry_export`, `efit_forward_replay` venv script) plus a real-shot smoke solve before pinning.
- The UKAEA mast-data table carries per-experiment `analysed_files` counts (now used by the screen); 0-file experiments (TS-laser tests, valve/CE-coil tests) are surfaced before any network probe.

### Validate
- New tests: `tests/test_physics_scalars.py` (21), `tests/test_uncertainty_propagation.py` (10), `tests/test_golden_shot_30201.py` (4), `tests/test_programme_screen.py` (17) + compare-integration assertions in `test_efit_compare_layout.py`.
- Full suite: **520 passed, 1 skipped** (`python -m pytest -q`). Version **11.37.0**.

## 11.36.0 - Shot role catalogue (UKAEA programme/objective) + OpenCode skills/agents

### Shot catalogue (UI)
- **New authority snapshot** `configs/shot_catalogue.json`: 722 programme/objective rows covering shots 19031–30473 (classic MAST + MAST-U), built by `scripts/fetch_shot_catalogue.py` from https://opendata.ukaea.uk/mast-data/ (`#programme-table`, stdlib HTML parser). Source URL + fetch time recorded; ranges validated for overlaps; the 25 catalogue gaps recorded explicitly. Refresh is an explicit developer action — runtime never fetches.
- **New core module** `mast_freegsnke/shot_catalogue.py`: offline loader + binary-search lookup with honest statuses (`ok` / `missing` / `invalid`). Gap, out-of-range, and broken-snapshot shots resolve to `None` — a role is never guessed from neighbouring ranges (design law 4).
- **UI**: typing or picking a shot number now shows its **Programme / Objective / date / shot range** in a `shot-role` strip under the shot input (`panels.shot_role()`, Dash callback on `shot-input` + `shot-picker`, `.shot-role*` styles in `assets/custom.css`). Honest states: partial-input hint, "No catalogue entry" for gap shots with the covered span, "Catalogue unavailable" with the load error. Empty programme/objective cells render as "(no programme listed)".
- **Validate**: `tests/test_shot_catalogue.py` (6 tests: parse/validate/overlap rejection, inclusive boundaries, gap + out-of-range misses, missing/corrupt/wrong-schema snapshots, shipped-snapshot check for 30201, UI states, app wiring).

### OpenCode skills & agents
- **21 skills installed locally and globally** (`.opencode/skills/` shipped; mirrored to `~/.config/opencode/skills/`): physics profiles `plasma-physicist`, `computational-physicist`, `experimental-physicist`, `numerical-analyst`, `nuclear-physicist`, `scientific-critical-thinking`; code craft `code-review`, `code-audit`, `debugging-and-error-recovery`, `test-driven-development`, `test-gap-analysis`, `test-anti-patterns`, `pytest`, `documentation-and-adrs`, `git-workflow-and-versioning`, `code-simplification`, `codebase-design`, `executing-plans`, `doubt-driven-development`, `dispatching-parallel-agents`, `insecure-defaults`. Sourced from skillquarium / K-Dense-AI scientific-agents (MIT where declared); provenance table in `.opencode/README.md`.
- **`opencode.jsonc`** registers `.cursor/skills/` as an OpenCode skill source — the five repo skills (`ship-to-main`, `certify-run`, `one-shot-pipeline`, `authority-hardening`, `passive-resistivity-path-b5`) load without duplication.
- **Project agents** (`.opencode/agents/`, OpenCode V2 format, shipped): `mast-freegsnke-super` (super-agent, `mode: all`, subagent delegation), `pipeline-orchestrator`, `authority-auditor` (read-only), `freegsnke-integrator`, `run-doctor` (read-only) — ported from `.cursor/agents/` with deprecated V1 fields (`model: inherit`, `readonly`) converted to `mode` + deny `edit`/`shell` — plus new read-only `physics-reviewer` (GS equilibrium / EFIT-compare / voltage-model / ADR-005 checklist).
- **Global agents** (`~/.config/opencode/agents/`): `plasma-physicist` (expert profile), read-only `code-reviewer` (standards + spec axes, severity-ranked findings), and super-agents `dev-super` (plan → dispatch → test-first → review → ship loop) and `science-super` (dispatches domain experts; never presents unreviewed numbers).
- **Guard**: `tests/test_opencode_skills_agents.py` keeps agent frontmatter valid (unique IDs, descriptions, modes), read-only agents really denying edit/shell, the super agent able to delegate, and all 21 skills discoverable (no `disable-model-invocation`).

### Docs / packaging
- `AGENTS.md` documents the OpenCode skill/agent sources; README/USER_MANUAL/pyproject/`__version__` bumped to **11.36.0** (version-drift guard respected).

### Validate
- Full suite: **468 passed, 1 skipped** (`python -m pytest -q`). Version **11.36.0**.

## 11.35.1 - Audit fixes (honesty, exit codes, provenance, docs)

### Correctness / honesty
- **Planner limitations:** f-string interpolation fixed (no raw `{planner_auth.*}` placeholders leak into `PLANNER.json`); the voltage-limit claim is now conditional on the active limit policy (fail-closed cited Vmax vs soft `measured_peak_margin` headroom) instead of an unconditional promise.
- **Authority snapshot failures** (`planner` / `plasma_scalars` / `coil_limits` / `circuit_dynamics`) report `ok=false` + a `*_snapshot_failed` degraded note when executors are off — never `ok=true`.
- **experimental_data report** `root`/`files_written` now name the real layout path `02_measured_data/` (legacy `experimental_data/` exists only as a `shot_layout` alias); removed the always-true `or True` conditional.
- SUMMARY's dead `provenance/hashes.json` probe now reads the real `file_hashes.json`.

### Exit codes / batch
- New `EXIT_DEGRADED = 17` (`mast_freegsnke.exit_codes`): a run with `status=degraded` now exits 17 instead of being indistinguishable from failed (11); `blocking_errors`/failed stay 11. `run_exit_for_manifest()` fails closed on unknown status.
- Batch loop marks degraded shots `[DEGRADED]` (never triggers `abort_on_failure`) and ranks hard failures above degraded in the worst exit code (11 outranks 17).

### Provenance / authority
- `coil_map.resolved.json` is hashed at snapshot time (`contracts/coil_map.sha256.json`), mirroring voltage_map; surfaced in SUMMARY authority lines.
- Top-level run config is copied + SHA-256 hashed into `06_authorities/config/` (`config_snapshot` stage, `AppConfig.source_path`) and recorded as `manifest.config_snapshot`.
- Manifest payload builder de-duplicated; the failure path now carries the full payload (incl. `degraded_notes`, `config_snapshot`) instead of a reduced one.

### Corpus / robustness
- `robustness_run` writes a deterministic root `stability_scorecard.json` rollup (worst window tier + max relative degradation) so `corpus-build`/atlas work on genuine robustness output; `test_v5_atlas` fixtures are built through the production writer.

### Docs / packaging / dead code
- `requirements-gsfit.txt` is pip-parseable; `run_ui.cmd` gained the Python 3.11 check; `requires-python = ">=3.11,<3.12"`; README/USER_MANUAL trees document `05_downstream/`; POSIX UI command documented.
- Removed never-consumed `AppConfig.diagnostics_compare` (config files + 3 test constructors updated) and dead `metrics.run_residual_contracts` / `metrics.write_metrics` / `efit_compare._try_freegsnke_boundary` (`metrics.compare_timeseries` retained — used by `robustness.scoring`).

### Validate
- New `tests/test_audit_fixes_11351.py` (9 tests: planner claim, coil-map hash, config snapshot+hash, SUMMARY hash lines, snapshot-failure honesty, version-drift guard) and `tests/test_exit_codes_degraded.py` (9 tests: exit-code matrix + batch degraded semantics).
- Full suite: 452 passed, 6 skipped. Version **11.35.1**.

## 11.35.0 — Forward / Evolutive science-grade honesty (Phase 1)

### Science audit / SUMMARY
- `science_audit` **v1.7**: `forward_gate.not_inverse_dn_peer`, `publish_as`, demo flag for `inverse_dump_currents`.
- `evolutive_science_kpis` primary signals: `clamp_tautology` / `n_passive` / `early_stop` / Raxis drift (not Ip RMS under clamp).
- `publish_claims` table + SUMMARY “What you may publish”.
- `passives_ab` readiness annex (`01_summary/passives_ab_readiness.json`) — blocked until ADR-005 ρ cited.
- Unclamped opt-in: `clamp_ip_to_measured=false` → status `ip_free_evolution` (not happy-path default).

### UI / docs
- Overview flight deck: Forward gate + ≠ Inverse DN; Evolutive status / n_passive / early_stop / Raxis; Ip RMS labeled tautology when clamped.
- USER_MANUAL §8 publish table + unclamped campaign notes; ADR-005 roadmap phases 1–4.

### Authority
- `evolutive_authority` **11.35.0** notes for Phase 4 campaign; `passive_resistivity` **1.2** `science_grade_roadmap` (still `awaiting_authority` — no invented ρ).

### Validate
- Forward gate / Evolutive KPI / passives_ab / ip_free_evolution tests.
- Version **11.35.0**.

## 11.34.6 — UI/core wiring honesty (cascade vs soft-skip + GEQDSK visibility)

### UI
- **Stage taxonomy:** `skipped_blocking_errors` is **CASCADE** (not soft SKIP); cascade does not count as progress “done”.
- **GEQDSK chip** on Overview flight deck; `results_fingerprint` includes `downstream/torax/` (+ `05_downstream`).
- **Blocking banner** stays visible while the run is in progress when blockers accumulate.
- Planner empty-state copy no longer implies `execute_planner` is off when default.json already enables it.

### Core
- Cascade filter accepts stable `code=torax_geometry_export_*` prefixes; docs clarify GEQDSK export verify is non-cascading while forward/authority failures still cascade.
- CHANGELOG 11.34.3 corrected: inverse export is fail-soft WARN (pipeline fail-closed).

### Validate
- UI stage taxonomy + cascade `code=` tests.
- Version **11.34.6**.

## 11.34.5 — GEQDSK export: correct freegs4e signIp

### Root cause (SHOT/30201 re-run)
- Inverse shape audit found **n_xpt=4**, but TORAX export failed with `no X-point`.
- freegs4e `find_critical(..., signIp=±1)` was given **|Ip| in amps** (e.g. `1e6`). Wrong sign vs ψ ordering discards every X-point.
- Peers (evolutive/EFIT/planner) already ran thanks to 11.34.4 cascade fix.

### Core
- Pass `signIp=±1` only; retry opposite sign if X empty; prefer attached `profiles.opt/xpt`.
- If still no X: honest `psi_bndry` fallback (`profiles.psi_bndry` / separatrix median) — never invent X coordinates.
- Same signIp fix in shape honesty (+ presentation fallback).

### Validate
- signIp helper + no-X ψ_bndry fallback tests.
- Version **11.34.5**.

## 11.34.4 — GEQDSK blockers no longer cascade-skip peers

### Why SHOT/30201 skipped EFIT / GSFit / planner / evolutive
- Inverse **succeeded**. The only hard fail was ADR-001 `torax_geometry_export_missing` (empty GEQDSK from a numpy AmbiguousTruthValue bug, fixed in 11.34.3).
- Pipeline treated that as a generic `blocking_error`, so later peers used `skipped_blocking_errors` even though they do not depend on TORAX export.
- Mirnov/saddle/omaha `awaiting_authority` and DN≠Forward GIF notes were **INFO/ADVISORY**, not skips.

### Core
- **`cascade_skip_blockers`:** GEQDSK-only blockers still fail the run (ADR-001), but do not skip evolutive / EFIT archive compare / GSFit / planner.
- Inverse TORAX export stays **fail-soft after dump** (no SystemExit) so Forward/multitime are not aborted when export fails; pipeline still fail-closes on missing/empty GEQDSK.

### Validate
- Cascade helper + template fail-soft regression tests.
- Version **11.34.4**.

## 11.34.3 — GEQDSK export (ADR-001) fail-closed fix

### Core
- **TORAX GEQDSK export:** freegs4e `find_critical` returns numpy arrays; old `if not opoint` raised AmbiguousTruthValue, left a **0-byte** `geqdsk_t0.eqdsk`, and inverse only printed WARN — pipeline then fail-closed with `torax_geometry_export_missing` (SHOT/30201).
- Emptiness checks use `len()`; Ip-aware `find_critical` aligned with shape honesty; **atomic write** (no empty stubs); inverse **fail-soft WARN** after dump (pipeline fail-closes on missing/empty GEQDSK).
- Pipeline verify surfaces the inverse WARN/child exit line; accepts `05_downstream/torax/` if layout already moved.
- **Multitime shape gate:** `grid=ea["grid"]` (was NameError `grid is not defined` every window sample).

### UI
- GEQDSK toggle hint notes fail-closed non-empty export.

### Validate
- Numpy critical-point + atomic-export regression tests.
- Version **11.34.3**.

## 11.34.2 — Remaining UI/core honesty

### Core
- **AppConfig.load:** `s3_no_sign_request` default True; shot-centric `s3_layout_patterns`; richer `optional_groups` (match shipped default.json). execute_* remain opt-in when omitted.
- **Evolutive** skipped when `blocking_errors` already set (no burn after forward fail).
- **EFIT compare** soft-fail / no-cache → `degraded_notes` (overall `degraded`, not quiet success).
- **shape_targets** no-window path honors `require` (mirror profile_trajectory).
- **plasma_scalars** snapshot failure / missing path blocks when `execute_planner=true`.
- **Planner** stage ok/status from prep (limit overruns → degraded).

### UI
- **Refresh** busts tab-body cache (was a no-op on cache hit).
- Keyboard 1–9 / `r` flush immediately via hidden `#kbd-flush` (not poll-gated).
- Soft-skips count toward stage progress; `degraded` bar tone.
- EFIT SBS caption/chips from `side_by_side_meta.json`; media badge `efit_sbs`.
- Results fingerprint includes plot-dir mtimes + SBS meta.

### Validate
- Config partial-JSON S3 layout / no-sign defaults.
- Version **11.34.2**.

## 11.34.1 — UI + core honesty fixes

### Core
- **`ip_prepeak_floor`:** peak search constrained to the formed window; cut only for late spikes (≥65% of window span) so mid-flattop peaks no longer collapse `t_end` to the early ramp. Missing/empty Ip fails closed.
- **Window consensus:** `ip.csv` nonstandard columns align with windowing; proxy-only / full-extent consensus is blocked like other window fallbacks.
- **Blocking errors gate** planner / EFIT compare / GSFit (no misleading late artifacts).
- **Passive resistivity** load/path failures are staged and blocking (no silent swallow).
- **Evolutive soft timeout** marks run `degraded` (not `success`) with `degraded_notes`.
- **`apply_voltage_map`** uses the same `_default_combine` as validation.

### UI
- Keyboard shortcuts include **GSFit**; Open-shot tab list corrected.
- L2 chip distinguishes **empty** vs **partial** cache.
- Equilibria GIFs = Inverse/Forward/Evolutive only (not EFIT/planner).
- Soft-skipped stages show **SKIP** (not FAIL); GSFit awaiting no longer paints `ok=False` as hard fail.
- Config parse failures surface a warning banner; overview KPIs skip GIF directory walks.

### Validate
- Window end-policy regression tests (mid-window peak, fail-closed without Ip).
- Equilibria `gif_paths` exclusion test.
- Version **11.34.1**.

## Docs — User Manual + README graphics

- Added `docs/USER_MANUAL.md`: professional deep guide (install, stages, authorities, Inverse/Forward/Evolutive honesty, planner/voltage map, Path B5, CLI, troubleshooting).
- Refreshed `README.md` with two graphics under `docs/assets/` and clearer links to the manual and ADRs.

## 11.34.0 — P4/P5 voltage sign + Solenoid early-gap honesty

### Voltage map (authority)
- **P4/P5 `sign=-1` (v2.2):** Level-2 `p4`/`p5` anti-correlate with `dI/dt` of coil_map currents under FreeGSNKE filament polarity=+1 (SHOT/30201: corr(V,dI/dt)≈−0.91/−0.69). Declared bridge restores active-circuit plant `V≈RI+L dI/dt` for planner/evolutive. Remaining residual is active-only model gap (passives awaiting ADR-005).
- **Solenoid/P2 stay `sign=+1`:** same-sign model gap (plan≈dyn); flipping would worsen RMS by >10×. Early-window bias is larger under high `|dI/dt|` — not a p1 flip.

### Planner diagnostics
- Gap annex: early/late bias, `corr_V_dIdt`, `gap_status_label` (expert-facing), `early_window_elevated`.
- SUMMARY / UI use clearer labels (`sign mismatch`, `active-only gap`) while keeping stable status keys.

### Validate
- Unit tests for shipped P4/P5 signs, classic voltage apply, early-bias fields.
- Version **11.34.0**.

## 11.33.0 — Pre-peak window trim + Solenoid gap annex

### Window
- Default `window_end_policy=ip_prepeak_floor` (keep `window_end_ip_frac=0.90`): `t_end` is the last sample **before** |Ip| peak with `|Ip| < frac × Ip_peak`, excluding the pre-disruption Ip spike. Provenance in `window.json` (`ip_peak_t`, `t_end_cut`, …).
- `ip_peak_then_floor` remains a supported alternate (post-peak cut).

### Planner honesty
- Voltage model-gap annex: per-circuit `mean_bias_plan_minus_meas_V`, `rms_RI_V`, `rms_L_dI_V`, `same_sign_model_gap`.
- Loud note: Solenoid/CS same-sign offset is `model_gap_expected` (active-only RI+L dI/dt vs terminal V) — **not** a p1 / polarity flip; window trim does **not** close CS ΔV.
- No auto-flip of `voltage_map` / Solenoid; no CS R fit to measured V; no invented ρ.

### Validate
- Unit tests for `ip_prepeak_floor` vs `ip_peak_then_floor`, gap annex fields.
- Version **11.33.0**.

## 11.32.0 — Planner voltage model-gap honesty

### Planner (ADR-004)
- Decompose planned vs measured V: `V_dyn(I_meas)`, I-track RMS, `plan−dyn`, polarity correlation → `07_planner/voltage_model_gap.json`.
- P3/P6 deferred ohmic residuals score vs **I×R_cited** (finite), not NaN vs missing FAIR-MAST V; dual-R vs FreeGSNKE coil_resist called out.
- Primary KPIs / certify / SUMMARY prefer I-track + model-gap; `polarity_suspect` is YELLOW only (never auto-flip `voltage_map`).
- Keep I-primary QP (`weight_V≪weight_track_I`); raw ΔV remains annex.

### Validate
- Unit tests for gap identity, ohmic IxR residual, polarity classify, certify warning.
- Version **11.32.0**.

## 11.31.0 — Evolutive feed default measured_pf + scorecard honesty

### Evolutive (nlstepper)
- Default `ic_coil_currents=measured_pf` so experimental PF currents and measured voltages are consistent at t₀ (`inverse_dump` remains DEMO/shape-IC).
- Soft-stop gates run **before** equilibrium snapshots so the aborting frame title carries `[early_stop=…]`.
- `history_overview.png` / GIF report caption stamp `early_stop`, step counts, `n_passive`, `clamp_ip`.
- Science audit: Ip residual `status=clamp_tautology` when `clamp_ip_to_measured`; new `evolutive_raxis_drift` soft metric (`raxis_drift.csv`).
- SUMMARY / certify surface clamp tautology and axis-drift early_stop honestly.

### Validate
- Unit tests for authority default, clamp tautology, Raxis drift, template soft-stop order.
- Version **11.31.0**.

## 11.30.0 — Structure-masked open-field contours (Inverse/Forward/Evolutive)

### Presentation
- Curated plots default **`show_open_field=True`**: fill white space with vacuum/open-field ψ contours.
- Contours are **structure-masked**: only **inside the limiter**; NaN through **solenoid / PF coil** filament boxes (and passives if present) — not drawn through copper.
- Applies to Inverse, Forward, and Evolutive via shared `plot_equilibrium_curated` / `save_equilibrium_png`.
- Presentation authority: `show_open_field`, `n_open_contours` (defaults on / 6).

### Validate
- Unit tests for limiter/coil mask + curated defaults.
- Version **11.30.0**.

## 11.29.0 — LCFS domain hygiene (no solenoid-crossing red beaks)

### Presentation / extract
- `sanitize_lcfs_polyline`: drop R≤0 and points outside GS grid (`Rmin`/`Rmax`/`Zmin`/`Zmax`); keep longest contiguous run — never invent replacement geometry.
- `lcfs_arrays_from_eq` always sanitizes (fixes FreeGSNKE `separatrix` R≈−0.1 artifacts drawn through the CS).
- Curated Forward/Evolutive plots: no solid ψ=ψ_bndry contour fallback when Inverse dump LCFS is disabled (that contour snakes through coils).

### Honesty unchanged
- Forward still uses live measured-PF LCFS (not Inverse dump cosplay). Measured-PF ≠ Inverse DN remains expected physics.

### Validate
- Unit tests for sanitize / extract / Forward honesty tokens.
- Version **11.29.0**.

## 11.28.0 — ADR-006: GSFit live peer scaffold

### Authority / GSFit
- Optional stage `gsfit` → `SHOT/<N>/08_gsfit/` (live Grad-Shafranov fit peer — not EFIT++ / efit-ai).
- `configs/gsfit_authority.json` ships `status=awaiting_authority`; soft-skip with checklist until calib + Green’s + settings cited.
- Fail-closed when `execute_gsfit=true` and authority missing, or status ready but `gsfit` not installed.
- Does **not** replace ADR-002 EFIT++ archive compare or ADR-004 archive-derived targets.
- UI: GSFit tab + stage strip; three-way ready when products exist.
- Optional install: `requirements-gsfit.txt` (`pip install -r requirements-gsfit.txt`).

### Validate
- Unit tests for readiness gate, awaiting soft-skip, fail-closed, certify warning.
- Windows cp1252-safe suitability advisories + `console_print` (no UnicodeEncodeError on `≠`).
- Version **11.28.0**.

## 11.27.0 — Forward current mode + GIF-expectation advisories

### Authority / Forward
- Declared `solver.forward_window_currents`: **`measured_pf`** (science default) vs **`inverse_dump_currents`** (shape DEMO only — loud titles/WARN).
- `forward_times.json` / `forward_gate` record `window_currents`.

### Suitability / SUMMARY
- Suitable shots carry non-blocking `advisories` (Inverse DN ≠ measured-PF GIF ≠ archive EFIT DN).
- `presentation_advisories.expect_gif_mismatch_vs_archive_dn` + `profile_trajectory` audit (α from cited p′ vs scalar_bridge).

### Profile trajectory
- Policy **1.1.0**: `auto` prefers `archive_profiles` when EFIT++ pprime exists; knot residuals mark `alphas_source=efit_pprime_fit`; never invent α.

### Also includes 11.26.0
- Equal-aspect `adjustable="box"`, Evolutive live LCFS honesty, axis_drift vs Ip text.

### Validate
- Unit tests for current mode, advisories, trajectory audit.
- Version **11.27.0**.

## 11.26.0 — Forward/Evolutive plot honesty + aspect fix

### Presentation
- Equal R–Z aspect: limits first, then `adjustable="box"` (`apply_equal_aspect_rz`) — silences Matplotlib “Ignoring fixed x limits…” spam in EFIT side-by-side / curated plots.
- Evolutive frames match Forward honesty: live LCFS only (`use_inverse_dump_lcfs=False`, `use_inverse_targets=False`), label **LCFS (Evolutive)**, curated default.
- Forward frame titles: measured-PF replay **— not Inverse DN**.
- Evolutive `early_stop` limitations text distinguishes `axis_drift` vs Ip collapse (no blanket “Ip diverged”).

### SUMMARY
- `science_audit.presentation_advisories` + SUMMARY **Presentation advisories** when Inverse shape_unverified, high EFIT LCFS residual, or Evolutive soft-stop.

### Validate
- Unit tests for aspect helper, Evolutive template tokens, advisories, SUMMARY banner.
- Version **11.26.0**.

## 11.25.0 — Forward FreeGSNKE solve: dump ψ IC + trajectory-if-ok + honest convergence

### Solve
- `solver.forward_ic_psi` default `inverse_dump`: restore Inverse dump `plasma_psi` before t0 GS (never invent).
- `solver.forward_profile_source` default `profile_trajectory_if_ok`: use cited ADR-004 trajectory when `status=ok`, else freeze dump profiles.
- Window counts: `n_converged` / `n_completed_max_iter` / `n_timeout` / `n_error` (tol-met vs soft max-iter).
- Per-time Forward `shape_audit` labels (n_xpt / vs Inverse targets) — not an acceptance gate.

### SUMMARY
- `forward_gate` surfaces `n_converged`, `ic_psi_used`, profile sources.

### Validate
- Unit tests for authority defaults + Forward template tokens.
- Version **11.25.0**.

## 11.24.0 — Forward plot honesty + profile-source authority

### Presentation
- Forward frames never auto-load Inverse dump LCFS or Inverse null targets (`use_inverse_dump_lcfs=False`, `use_inverse_targets=False`).
- Live Forward LCFS polyline labeled **LCFS (Forward)** so Primary X sits on the drawn boundary.
- Forward template curated fallback (no silent `freegsnke_native`).

### Physics / authority
- `solver.forward_profile_source`: default `inverse_dump_frozen`; optional `profile_trajectory` (fail-closed when policy `require`, else loud frozen fallback).
- Persist `profile_source_requested` / `profile_source_used` on `forward_times.json`.

### SUMMARY
- `science_audit.forward_gate` + SUMMARY **Static Forward (measured-PF replay)** note: Forward ≠ Inverse DN.

### Validate
- Unit tests for presentation flags, authority default, forward template tokens, forward_gate.
- Version **11.24.0**.

## 11.23.0 — Honest Inverse shape acceptance (no forged FreeGSNKE stop)

### Authority
- Declared `solver.inverse_shape_acceptance` thresholds (DN X count, O/X target distance, optional constrain_loss / ψ-span, `on_fail`).
- Declared `solver.inverse_shape_retry`: real FreeGSNKE re-solve with tighter tol / max_iter / lower `l2_reg` only — never patches GS stop.

### Inverse template
- Post-solve `shape_audit` + optional retries; statuses `shape_accepted` / `gs_converged_shape_unverified` / `dn_missing_xpoints`.
- Persist `inverse_result.json` + dump `shape_audit` / `shape_attempts`; multitime soft-skip when `on_fail=soft_skip_time`.

### Presentation / SUMMARY
- Curated default: dump LCFS + core only; `show_open_field=False` with legend “open-field omitted (vacuum ψ at coils; not plasma)”.
- `science_audit.inverse_shape_gate` + SUMMARY note: FreeGSNKE stop = GS/ψ-update; shape gate = declared authority.

### Validate
- Unit tests for acceptance math, retry knobs in authority/template, SUMMARY/science_audit surface.
- Version **11.23.0**.

## 11.22.0 — Inverse plot honesty + DN shape audit + coil current_vec fix

### Plot
- Default Inverse/presentation `plot_style=curated` again (native domain-wide levels pierce coils and hide missing LCFS).
- Overlay persisted dump `lcfs_R/Z` when live primary-X ψ is missing; core contours prefer axis→LCFS ψ (not whole-domain spray).
- `attach_profiles_after_restore` finds critical points on **total** ψ and ports `eq.xpt`/`eq.opt`.

### Physics / honesty
- **Root cause of false 0-X after restore:** assigning `coil.current` does not update FreeGSNKE `tokamak.current_vec`, so `eq.psi()` ignored coil flux (plasma_psi only). Fix: `set_tokamak_currents` → `set_coil_current` (wired in Inverse/Forward/Evolutive + LCFS recover).
- FreeGSNKE Inverse stop gate is GS residual — constraint loss is not a stop condition. New `shape_audit` scores total-ψ O/X vs declared null targets; status may become `gs_converged_shape_unverified` / `dn_missing_xpoints`.
- Shape extractor reads FreeGSNKE `eq.xpt` (was looking for nonexistent `x_points`).
- DN packing unchanged (already correct for FreeGSNKE 3.0.1).

### Validate
- Unit tests for shape honesty + presentation defaults.
- Version **11.22.0**.

## 11.21.0 — FreeGSNKE example alignment (native plots + per-time Inverse shape)

### Plot (example01a / 02 / 05 style)
- Default `plot_style=freegsnke_native`: `tokamak.plot` + `eq.plot` (+ Inverse `constrain.plot`); curated remains available.
- `attach_profiles_after_restore` before every Inverse/Forward/Evolutive plot and LCFS (fixes blank contours after spawn-child `plasma_psi` restore).
- Forward frames labeled **measured-PF replay** vs dump-current t0 PNG so SN-vs-DN is not misread as Inverse failure.

### Physics / wiring
- Per-sample Inverse boundary from nearest `shape_targets` knot at `t_i` (soft-fallback; never invent). Optional `coil_current_limits` wired into `Inverse_optimizer`.
- Evolutive default `ic_coil_currents=inverse_dump` (prefer converged Inverse IC); `measured_pf` remains an explicit authority choice.
- `n_passive=0` loud preflight + meta: example05-class stability not expected; early soft-stop is honest success (still do not invent ρ).

### Validate
- Shot 30201 re-run checklist vs archive DN + FreeGSNKE example plot style.
- Version **11.21.0**.

## 11.20.1 — Windows FreeGSNKE runner: stop orphan-pipe hangs + reliable per-time kill

- **Root cause (shot 30202):** multitime `multiprocessing` children survived per-time kill and kept inherited stdout/stderr PIPEs open, so `subprocess.run(capture_output=True)` never returned after the script parent exited.
- **Fix (runner):** FreeGSNKERunner writes logs to files (not PIPE), starts a new process group on Windows, and `taskkill /T` on timeout.
- **Fix (multitime):** per-sample kill uses `threading.Timer` + `taskkill` — `Process.join(timeout=…)` can hang forever in native freegs4e on Windows (30202 burned the full script budget on one sample).
- **Fix (evolutive):** watchdog IC static GS; pass `max_solving_iterations`; IC tol floor 1e-4; pipeline soft-skips IC `os._exit(124)` timeouts when inverse+forward already succeeded (30202/30204 measured_pf IC can hang inside one freegs4e Jacobian). Default `freegsnke_script_timeout_s` **1200→3600**. Batch summary ASCII-safe on Windows cp1252.
- **30201 Inverse dig:** DN isoflux packing `[[R],[Z]]` / `(1,2,N)` is correct for FreeGSNKE 3.0.1; default grid 65×129 (~3 cm) is coarse but not the t0 failure. Cold t0 Inverse stalled (`rel_change~0.3`) while continuation neighbors converged; boundary remap now uses formed-plasma t0 (not window start); t0 retries `full_inverse` once after a successful `forward_gs` seed.
- **30201 blank Inverse contours:** after spawn-child restore, curated plot used empty/stale `_profiles.xpt` so ψ levels were skipped (machine+targets only). Fix: `attach_profiles_after_restore` (Jtor + critical refresh) before LCFS/plot/frames; curated falls back to ψ linspace if X/O ψ missing.
- Version **11.20.1**.

## 11.20.0 — LCFS SN/DN isoflux, window end before disruption, denser times, Planner V honesty

- **SN/DN boundary:** archive-LCFS divertor tips prepended to Inverse isoflux; provenance `null_topology` / tip sources (never invent coordinates).
- **Presentation:** Inverse X/O targets (`+/o`) on curated GIF frames and EFIT side-by-side FreeGSNKE panel; captions clarify solved × vs targets.
- **Window end:** `window_end_policy=ip_peak_then_floor` with `window_end_ip_frac=0.90` cuts `t_end` after Ip peak (declared in `window.json`); start still uses `formed_plasma_frac=0.8`.
- **Density:** `metrics_n_times` / planner `n_knots` **21→41**; EFIT SBS frames **16→24** (~2× inverse wall-clock; hard per-time timeout unchanged).
- **Planner V honesty:** UI/PLANNER.md note that planned V is `RI+L dI/dt` with `weight_V≪weight_I`; residual CSV tags `deferred_ohmic_synthetic`; mutuals label prefers `fill_notes["mutuals"]` / exact tokens (no silent `weight_V` raise).
- Version **11.20.0**.

## 11.19.3 — Level-2 2D plots + t0 dump/plot + idle-coil limits

- **Thomson/CXRS 2D plots:** transpose DataArrays to `(time, y)` before `pcolormesh` (`shading=nearest`); shape mismatch → honest skip warning (fixes `diag_plot_2d_failed:t_e:TypeError` on shot 30201).
- **Inverse dump:** after hard-kill child restore, call `profiles.Jtor` + attach `eq._profiles` before `pprime`/`ffprime`; guard dump so t0 `forward_gs` fallback still writes `inverse_dump.pkl`.
- **Inverse plot fail-soft:** curated/`eq.plot` failures after dump no longer abort the script (shot 30202: missing `_profiles` → `RuntimeError`); optional TORAX export warns without re-raise.
- **Coil limits:** `measured_peak_margin` allows peak `|I|=0` (idle circuit → Imax/Vmax=0), fixing planner fail on shot 30203 P6.
- Version **11.19.3**.

## 11.19.2 — t0 inverse hard-timeout + fail-cascade gate (shot 30202)

- Root cause: uncapped t0 `solver.solve` hung in freegs4e jtor / residual-resize until the 1200s script kill; forward then `FileNotFoundError` on `inverse_dump.pkl`; contracts exploded into one `syn.csv not found` per channel.
- **t0** now uses the same spawn hard-kill + `max_solving_iterations` as multitime, with declared `fallback_mode=forward_gs` when inverse times out; dump records `t0_solve_mode`.
- Pipeline: skip forward + contract metrics when inverse fails (`skipped_inverse_not_ok`) — keep one primary `freegsnke_inverse_failed`, not a wall of cascading blockers.
- Version **11.19.2**.

## 11.19.1 — Smoother Compare / Planner / EFIT tab switches

- Cache rendered tab bodies (fingerprint + refresh keyed) so switching back is instant.
- Cache shot-library dropdown options; prefer existing `ip_residual.csv` on Planner A/B.
- Faster EFIT plot discovery (flat curated first, capped SBS frames); lazy image decode.
- No layout/UI changes. Version **11.19.1**.

## 11.19.0 — Planner hardening: evolutive A/B, require isoflux/Picard, SLSQP, Plotly, ψ_bry UI

- **Evolutive-from-plan A/B:** `execute_evolutive_from_plan` default **true**; measured-V vs plan-V Ip RMS compare + GIF gallery on Planner tab; `evolutive_plan/` catalogued.
- **Require flags:** `require_isoflux` + `require_picard` **true** in planner authority v1.4.0 (fail-closed after FreeGSNKE bridge); certify blocks when unmet.
- **QP knobs:** `qp_solver` (`projected_iter` | `slsqp`) + `qp_rel_tol`; optional scipy SLSQP path.
- **Plotly:** `07_planner/planning_iv_interactive.html` alongside static PNGs.
- **ψ_bry:** mode attempt inventory + Ejima status on Planner tab when archive modes fail. Version **11.19.0**.

## 11.18.0 — Planner I/V small-multiples + cited limit bands

- Static planner plots: per-circuit small-multiples for planned vs measured I and planned vs observed V, plus ΔI/ΔV panels; cited coil-limit bands and ohmic-drive tags (`ohmic_synthetic_IxR`).
- New filenames under `07_planner/`; UI prefers them with legacy `*_residual.png` fallback for older runs.
- Version **11.18.0**.

## 11.17.0 — Planner isoflux via FreeGSNKE python bridge

- Run planner stage under ``freegsnke_python`` when configured so Path B2 isoflux Green’s and Path B3 Picard can ``import freegsnke`` (shot 30201 previously soft-failed with ModuleNotFoundError in host Python).
- UI: surface isoflux/Picard status + note on Planner tab; bridge fallback recorded in ``PLANNER.json``.
- Soft-skip / certify YELLOW unchanged when FreeGSNKE env missing. Version **11.17.0**.

## 11.16.0 — Planner honesty hardening + Path B5 wiring + evolutive-from-plan

- **P0 honesty:** certify warns on `planner_voltage_exceeds_measured_peak_margin`; coil-limits V peaks use full L mutuals when available; UI primary KPI is measured-only V RMS; Picard reports `picard_rel_tol` + `converged`.
- **P1 Path B5:** ADR-005 citation draft; when `passive_resistivity` is cited, rebuild writes FreeGSNKE passives from FAIR-MAST `pf_passive` + cited ρ (never invent / never copy MAST-U).
- **P2:** optional `execute_evolutive_from_plan` (default **false**) drives a second evolutive from `07_planner/planned_voltages.csv` into `03_reconstruction/evolutive_plan/`. Version **11.16.0**.

## 11.15.1 — Evolutive axis-drift soft-stop + curated eq plots + LCFS isoflux fix
- Shot 30201 after Ip clamp: residual Ip~0 but Raxis drifted 0.77→1.13 (no passives / Alfvén-unstable) then hung on step 4 — `abort_when_axis_drift_m=0.12` soft-stops before the 180s kill.
- Curated equilibrium plots (core + LCFS + honest primary/secondary X) for inverse/forward/evolutive — no freegs4e contour soup.
- Fix: shape_targets `r_m`/`z_m` were ignored (looked for `R_m`) so Inverse isoflux fell back to a weak template; now uses archive LCFS control points + divertor X. Version **11.15.1**.

## 11.15.0 — Evolutive Ip science: measured-PF IC + Ip clamp
- Root cause (shot 30201): FreeGSNKE linear stepper has `forcing[-1]=0` (no Ip voltage drive); inverse Solenoid IC was ~7× measured so applied FAIR-MAST V unloaded coils and dragged Ip 777→92 kA while measured stayed ~890 kA.
- Declared laws (no invented metrology): `ic_coil_currents=measured_pf` (start from `pf_currents.csv` so V≈IR) + `clamp_ip_to_measured=true` (pin Ip each step from `ip.csv`).
- Passives still awaiting cited `passive_resistivity.json` (Alfvén-unstable risk remains). Soft-stop abort retained as safety net. Version **11.15.0**.

## 11.14.1 — Evolutive Ip-collapse soft-stop (shot 30201)
- Shot 30201: evolutive completed steps 0–9 then hung on step 10 (`per_step_timeout_s=180`); measured Ip stayed ~890 kA while evolutive Ip collapsed 777→92 kA (linearization departed).
- Soft-stop when `|Ip_evo|/|Ip_meas| < abort_when_ip_below_measured_frac` (default 0.25): write history/meta/GIF and exit 0 instead of a 180s hard-kill.
- Honest `error_hint`: `evolutive_per_step_timeout` (not `freegsnke_script_timeout`) when the per-step watchdog fires. Version **11.14.1**.

## 11.14.0 — Archive X on LCFS (Inverse boundary + honest plots)
- Run `shape_targets` before FreeGSNKE execute; remap Inverse `null_points` / isoflux from archived EFIT++ X + LCFS control points (soft-skip; never invent).
- GIF / `inverse_equilibrium.png`: primary X (ψ=ψ_bndry) vs secondary nulls (ψ≠ψ_bndry) so divertor × off the red contour are not implied to lie on the LCFS.
- `BoundarySpec` allows N≥2 nulls. Version **11.14.0**.

## 11.13.0 — EFIT forward_replay scorecard (matched drive)
- ADR-002 v1.2: `compare_mode=both` prefers **forward_replay** — measured PF (`pf_active`/coil_map) + ADR-004 `profile_trajectory` → FreeGSNKE forward GS, scored vs archived EFIT++ shapes (Pentland-style matched drive).
- Soft-skips to reconstruction_vs_archive when trajectory/FreeGSNKE unavailable (loud notes); UI chips for scorecard source + forward_replay ok.
- New `efit_forward_replay.py`; COMPARE.md honesty updated. Version **11.13.0**.

## 11.12.4 — EFIT compare time-align + honest ψ / scorecard UI
- Scorecard: align EFIT archive to FreeGSNKE inverse `t0` when only a single-time LCFS exists (was window-mid vs t0 — major false divergence); prefer FG LCFS timeseries nearest to compare time.
- Fill FreeGSNKE midplane Rin/Rout from LCFS polyline when no live `eq` object; dump `total_psi` + axis scalars from inverse.
- Side-by-side: omit plasma-only ψ fills (not comparable to EFIT total ψ); LCFS is the primary geometry compare; independent relative scales labeled.
- EFIT UI: render scorecard `rows` as a real table; prefer presentation LCFS path; gallery ranks GIF ahead of frame dumps. Version **11.12.4**.

## 11.12.3 — EFIT side-by-side FreeGSNKE LCFS + color panels + denser solves
- Persist FreeGSNKE LCFS (`separatrix`) into `inverse_dump` + `presentation/freegsnke_lcfs.csv` (+ timeseries); recover from dump via FreeGSNKE venv when older runs lack CSV.
- EFIT side-by-side: both panels use colored ψ fills; FreeGSNKE LCFS no longer shows “unavailable” after a successful solve.
- UI subsections start **collapsed** (click to open); `metrics_n_times=21`; evolutive `max_steps=200`. Version **11.12.3**.

## 11.12.2 — Replan mutuals + Planner/EFIT UI wiring
- Replan: FreeGSNKE mutual extract via in-process → venv subprocess → prior `circuit_dynamics_snapshot` (never silently wipe mutuals); `machine_dir` on build; fail-closed for `L_model=full_matrix`.
- CLI `plan` / `ui`: package repo root (`Path(__file__).parents[2]`), not fragile cwd.
- Planner empty / no-shot states always mount Save / Re-calculate Dash IDs; R/L from authority when no snapshot.
- EFIT: discover nested `side_by_side_frames/sbs_*.png`; SBS gallery no longer falls back to unrelated plots; legacy `efit_compare/plots` in GIFs. Version **11.12.2**.

## 11.12.1 — Planner replan / UI wiring fixes
- Fix `mast-freegsnke plan` / UI re-calc: `AppConfig.load`, `machine_authority_dir`, measured-peak Vmax with R/L + n_knots.
- Do not wipe cited passive ρ when Planner textarea is empty; pass `repo_root` into Planner panel.
- Accordion/`ui_kit.section` HTML validity; LCFS time-axis extract; GIFs include `07_planner/`. Version **11.12.1**.

## 11.12.0 — Classic MAST FreeGSNKE|EFIT side-by-side + Planner edit/replan
- EFIT tab: FreeGSNKE | FAIR-MAST EFIT++ side-by-side GIF (classic MAST; archive only — mirrors FreeGSNKE README layout).
- Planner: collapsible decks (start open), media gallery Open/Download, Files catalog for `07_planner/`.
- Planner: edit cited R/L + passive ρ (citation required) and re-calculate via `mast-freegsnke plan` / UI.
- All `ui_kit.section` / accordion subsections start expanded and are click-to-collapse. Version **11.12.0**.

## 11.11.0 — ADR-004 Phase 2b GSPulse-method planner (Path B)
- Path B0–B4 + B6-full + B7: honesty labels, EFIT shape targets, vacuum isoflux / x-point B, Picard plasma freeze, ψ_bry (Ejima only when Rp+L_I cited), Planner tab + Compare A|B ΔI/ΔV.
- Certify **YELLOW** when Picard/isoflux soft-skipped; passives (B5) still blocked on classic-MAST `passive_resistivity`.
- ADR-004 Phase 2b + README honesty; products under `07_planner/` labeled `method=gspulse_python` (not MATLAB/MEQ GSPulse). Version **11.11.0**.

## 11.10.0 — Shape scorecard from arXiv:2407.12432 metric family
- `04_efit_compare/shape_scorecard.{json,csv}`: magnetic axis, X-point, midplane Rin/Rout, LCFS mean NN distance.
- Declared `psi_convention=Wb_per_2pi` and `compare_mode=reconstruction_vs_archive` (honest vs Pentland forward-replay).
- Authority `efit_compare` v1.1 + `validation_reference` → arXiv:2407.12432. Version **11.10.0**.

## 11.9.1 — ADR-003: reject Py-EFIT / efit-ai on Windows path
- Document decision: Windows reconstruction stays FreeGSNKE; EFIT insight via FAIR-MAST archive (ADR-002).
- Do not integrate Py-EFIT, efit-ai, OMFIT-EFIT, or treat eqtools as a solver.
- `AGENTS.md` equilibrium-stack section. Version **11.9.1**.

## 11.9.0 — FAIR-MAST EFIT++ compare + expert SHOT layout (ADR-002)
- After FreeGSNKE: optional stage compares to **FAIR-MAST Level-2 `equilibrium`** (archived EFIT++), not efit-ai Fortran — Windows-friendly.
- Outputs: `SHOT/<N>/04_efit_compare/` (shape timeseries, LCFS, ψ, plots, COMPARE.md). Default **on** in `configs/default.json`; authority-gated.
- Downloads `equilibrium` via `optional_groups`. Soft-fail if archive missing unless `fail_closed_if_missing`.
- Expert folder layout: `00_START_HERE`, `01_summary`, `02_measured_data`, `03_reconstruction`, `04_efit_compare`, `05_downstream`, `06_authorities` (scripts/dumps stay at run root).
- Fresh-install: `xarray`/`zarr`/`s3fs` are core deps; `requirements.txt` for new machines.
- Version **11.9.0**.

## 11.8.0 — Optional TORAX GEQDSK export (ADR-001)
- Authority-gated FreeGSNKE → GEQDSK export for TORAX ingest (`export_torax_geometry`, default **false**).
- Declared `rcentr_m` + `cocos_declared` (never silent freegs4e R0=1.0); parametric profiles labeled `ConstrainPaxisIp`.
- Output: `downstream/torax/geqdsk_t0.eqdsk` + `export_manifest.json`. CLI: `--export-torax-geometry`. Does **not** run TORAX.
- Version **11.8.0**.

## 11.7.0 — Science audit pack (residuals-first SUMMARY, Ip match, certify gates)
- `01_summary/science_audit.json`: reconstruction solve_mode quality, evolutive **Ip vs measured** (`evolutive/ip_residual.csv`), ohmic I×R inventory, window-derived phase timeline, passive resistivity status.
- SUMMARY is science-first (probe RMS, Ip residual, ohmic uncertainty); GIFs demoted to annex.
- Certify: mixed inverse/forward_gs → YELLOW; awaiting passives → YELLOW; no invented ρ/calibration.
- Version **11.7.0**.

## 11.6.2 — Forward multi-time hard timeout (shot 30201 hang)
- Root cause: `forward_run` multi-time presentation cold-started each window sample **without** `max_solving_iterations` / hard `per_time_timeout_s` → FreeGSNKE residual-resize hang at last sample (t≈0.378) until the 1200s script timeout → `freegsnke_forward_failed`.
- Fix: spawn-child per-sample solve with declared multitime caps + psi continuation; skip timed-out samples and still stitch GIF from successful frames. Inverse GIF path already worked (v11.6.1).
- Version **11.6.2**.

## 11.6.1 — FreeGSNKE venv can import mast_freegsnke (GIF fix)
- Root cause (30201): FreeGSNKE scripts run under `.venv-freegsnke`, which did not have `mast_freegsnke` installed → `No module named 'mast_freegsnke'` → presentation frames/GIFs skipped (logs showed WARN only).
- Fix: `FreeGSNKERunner` prepends repo `src/` to `PYTHONPATH`; `requirements-freegsnke.txt` adds **Pillow**; bootstrap checks Pillow.
- Version **11.6.1**.

## 11.6.0 — Multi-time equilibria GIFs (inverse / forward / evolutive)
- Across the **formed-plasma window** (`formed_plasma_frac`, default 0.8×max|Ip|): inverse already sampled `metrics_n_times` (default 5); **forward** now also solves Grad–Shafranov at those times; **evolutive** snapshots every step (`snapshot_equilibria_every_n=1`).
- Animated GIFs (Pillow): `presentation/inverse_equilibria.gif`, `presentation/forward_equilibria.gif`, `evolutive/evolutive_equilibria.gif` (+ PNG frames). Config: `write_equilibrium_gifs`, `write_eq_frames`, `equilibrium_gif_fps`, `equilibrium_gif_dpi` (shot-only defaults on).
- Presentation authority snapshotted at `inputs/presentation_authority.json`. Version **11.6.0**.

## 11.5.2 — Optional P6 when FAIR-MAST omits channels (shot 30203)
- Root cause: shot **30203** Level-2 `pf_active` has no `P6U`/`P6L` current channels → `coil_map_apply` failed → no `pf_currents.csv` → `voltage_map` ohmic path failed.
- Fix: coil_map **v1.6** marks P6 `optional=true` with `absent_policy=zero` (declared absence → `I_P6=0 A`, recorded in apply report warnings — not invented metrology). Required circuits still fail closed.
- Version **11.5.2**.

## 11.5.1 — Shot suitability gate (skip / re-prompt)
- Before download/execute, assess whether a shot is suitable: positive shot id, local `data_cache` hit for required Level-2 groups, else MastApp listing + S3 discovery of `required_groups`.
- **Interactive:** unsuitable single shot → professional message + ask for another; multi-shot queue → skip unsuitable and continue; if none suitable → re-prompt.
- **CLI `--shots`:** skip unsuitable and move to the next (exit `20` only if every shot is unsuitable).
- Config: `enable_shot_suitability_gate` (default **true**). Version **11.5.1**.

## 11.5.0 — experimental_data pack (categorized CSV + plots)
- New stage writes `SHOT/<N>/experimental_data/` with professional folders:
  `00_index` (catalog), `01_plasma`, `02_pf`, `03_magnetics`, `04_geometry`, `05_plots`, `l1/`, `l3/`.
- L2 measured vs derived (coil_map / voltage_map) labeled in `catalog.json`; audit mirnov/saddle/omaha watermarked uncalibrated.
- Portable headless plots (matplotlib Agg); no new interactive prompts (config: `enable_experimental_data=true`).
- L1: inventory + cached sidecars only (no invented channels). L3: status-only until public groups + authority exist.
- Version **11.5.0**.

## 11.4.3 — P6 antisym sign + hard multi-time timeout
- **Root cause (Desktop 30201 hang):** coil_map v1.4 used `antisym_mean` with `[P6L,P6U]` → `I_c=0.5*(P6L-P6U)`. FreeGSNKE Circuit applies `I_fil=I_c*polarity` with P6 lower `polarity=-1`, so that order **inverted** vertical control vs measured P6U/P6L and hung the FreeGSNKE residual-resize loop at window sample t≈0.2454. Stale `sum` extracts (near-zero P6) masked the bug on older local runs.
- **Fix:** coil_map **v1.5** lists `[P6U,P6L]` so `I_c=0.5*(P6U-P6L)` → `I_upper=+I_c`, `I_lower=-I_c` match experiment.
- **Hard per-sample kill:** multi-time inverse runs each sample in a spawn child; `per_time_timeout_s` terminates the child so `fallback_mode` can still run (soft post-hoc timing cannot escape an uncapped FreeGSNKE hang).
- Version **11.4.3**.

## 11.4.2 — Fresh-clone bootstrap + PF current map physics fixes
- **Bootstrap:** launchers call `scripts/ensure_s5cmd.py` + `scripts/ensure_freegsnke_env.py` (Python **3.11 required**); interactive preflight via `preflight.py`.
- **Doctor:** zarr extras are **FAIL** (not WARN) when execute is on; validates diagnostic contracts.
- **P6 anti-series:** `antisym_mean` = `0.5*(P6U-P6L)` with column order `[P6U,P6L]` (v1.5; v1.4 had inverted order); lower filament polarity `-1` (sum wrongly cancelled).
- **P2–P5/P3 series:** U/L FEED channels are the same circuit amp → `combine=mean` (sum was **~2×I**).
- Docs: `HOW_TO_RUN` `SHOTS/` → `SHOT/`. Version **11.4.2**.

## 11.4.1 — L1 voltage inventory (P3/P6 stay I×R)
- **Inventory (shot 30201):** Level-1 `amc/` has P3/P6 currents only; no public `xpc` / `XPC_FA DRIVE`; `xma/p6_volts` (~40 mV raw) is **not** usable as FreeGSNKE PF drive. Evidence: `configs/l1_voltage_inventory_30201.json`.
- **No invented channels:** P3/P6 remain `from_current_ohmic`; honest_limits / README / machine provenance updated. Version **11.4.1**.

## 11.4.0 — Hardening: optional pf_passive, machine sync, doctor limits, certify
- **Doctor** prints `honest_limits` from machine provenance (wall≠CAD, no passives without ρ, P3/P6 I×R, copper 1.55e-8).
- **`optional_groups`**: best-effort `pf_passive` download for audit (non-blocking); `configs/passive_resistivity.json` awaits cited ρ (never invent).
- **`rebuild_machine_authority`**: fingerprints of `wall` + `pf_active` geometry; auto-rebuild classic pickles when they change (`machine-rebuild` CLI).
- **`mast-freegsnke certify`**: reviewer-pack + replay → `CERTIFY_REPORT.json` (GREEN/YELLOW/RED).
- Docs: stale `SHOTS/` → `SHOT/`; removed dead `machine_stub` + placeholder `machine_configs/`; evolutive notes classic-MAST-correct. Version **11.4.0**.

## 11.3.0 — Honest wall limiter + refined FAIR-MAST limits
- **Re-investigation:** FAIR-MAST Level-2 publishes `wall/` (`limiter_r`/`limiter_z`, EFIT limiter) and `pf_passive/` (parallelogram geometry). Production limiter/wall now comes from **`wall.zarr`**, not a flux-loop angle-sorted proxy.
- **Honest limits (documented + provenance):** EFIT wall limiter ≠ CAD vessel; **no FreeGSNKE passives** (`pf_passive` has geometry but **no resistivity** — do not invent ρ); **P3/P6** measured V absent → I×R only; active-coil **resistivity** = FreeGSNKE copper default **1.55e-8** (declared).
- `configs/default.json` `required_groups` includes `wall`. Flux-loop limiter kept only as explicit legacy fallback. Version **11.3.0**.

## 11.2.0 — Classic MAST FreeGSNKE machine from FAIR-MAST Level-2
- **Critical correction:** FAIR-MAST publishes **classic MAST**, not MAST-U. Production `machine_authority/` no longer uses FreeGSNKE public MAST-U-like pickles (divertors D1–D7/Dp/PX).
- **Builder:** `classic_mast_machine.py` + `scripts/build_classic_mast_machine.py` reads `pf_active.zarr` filaments → `active_coils.pickle` circuits `Solenoid, P2_inner, P2_outer, P3, P4, P5, P6`; limiter from `flux_loop_r/z` sorted by poloidal angle about centroid (computational, not CAD); passives empty; resistivity `1.55e-8` declared as FreeGSNKE copper default.
- **Authorities:** `voltage_map.json` classic order only; `p1→Solenoid`, `p2→P2_inner` and `P2_outer` (same-V policy), `p4→P4`, `p5→P5`; P3/P6 `from_current_ohmic`. Coil map circuit names match active keys. Doctor reports classic MAST (fails if divertors remain).
- Prior MAST-U-like pickles archived under `machine_authority/archive_mastu_like/`. Version **11.2.0**.

## 11.1.0 — FAIR-MAST voltages primary + window-cover evolutive + ohmic I×R
- **Honest voltage policy corrected:** FAIR-MAST Level-2 **does** supply measured voltages (`p1`/`p2`/`p4`/`p5`, units V) — these are the primary evolutive drive. The remaining mismatch is FreeGSNKE’s MAST-U-like structural divertor circuits vs classic MAST PF set (not “missing voltages”).
- **`from_current_ohmic`:** circuits with mapped FAIR-MAST currents but no voltage (P6 via coil_map `P6L+P6U`) build `V(t)=sign*scale*I(t)*R` using FreeGSNKE `evol_metal_curr.active_coil_resistances` after load; R snapshotted to `evolutive/coil_resist_snapshot.json`; fail-closed if R unavailable. Divertors D1–D7/Dp stay declared `default_V=0` (`machine_circuits_without_fairmast_drive`).
- **Window-length evolutive:** `cover_window=true` + `max_steps=50` + `full_timestep_s=0.02` → `n_steps=min(max_steps, ceil((t_end-t_start)/dt))` (shot 30201 ≈ 9 steps); optional `n_steps` override. `linear_only=true` default; `script_timeout_s` + `max_solving_iterations` bound runtime.
- **Optional profile law:** `scale_paxis_with_ip` (default **false** for smoke stability) scales `paxis` with measured `Ip(t)/Ip(t0)` when enabled — declared law, not invented numbers.
- Doctor banner: `N/M measured FAIR-MAST V; K by I×R; J by declared 0 V`. Version **11.1.0**.

## 11.0.0 — Evolutive forward + SHOT/ layout + repo rename
- **Evolutive forward from FAIR-MAST voltages:** extract `coil_voltage` → `inputs/pf_voltages_raw.csv` (units V from zarr attrs); binding `configs/voltage_map.json` maps `p1/p2/p4/p5` onto FreeGSNKE active circuit order (`Solenoid`, `PX`, …, `P4`, `P5`, `P6`) with explicit `default_V=0` for circuits without Level-2 voltage channels; snapshot+hash into `contracts/`.
- New `templates/evolutive_run.py.tpl` drives FreeGSNKE `nl_solver` / `initialize_from_ICs` / `nlstepper(active_voltage_vec=…)` using mapped voltages; numerics from fail-closed `configs/evolutive_authority.json` (default short window-friendly `n_steps=10`, `full_timestep_s=0.02`, `linear_only=true`). Profile parameters held from inverse IC — never invented.
- Happy path: `execute_evolutive: true` in `configs/default.json` (no new interactive prompts). Doctor validates voltage_map + evolutive_authority.
- **SHOT/<N>/** default `runs_dir` (was `SHOTS/`); expert overlay `00_README.txt` + `01_summary/SUMMARY.md` while keeping operational `inputs/` / `manifest.json` paths stable. `.gitignore` covers both `SHOT/` and `SHOTS/`.
- GitHub repo renamed to **fair-mast-freegsnke**; README rewritten with Mermaid diagrams; version **11.0.0**.

## 10.6.0 — Optional diagnostic calibration authority (mirnov/saddle/omaha)
- Convert mirnov / saddle / omaha from a hard forever-block into an **explicit optional authority**: `configs/diagnostic_calibration.json` ships with `status=awaiting_authority` and empty `channels` (no fabricated V→T / V→Wb numbers). Config key `diagnostic_calibration_path` points at it by default.
- Schema: per-channel `{source_variable, exp_column, units_in, units_out, scale, sign, offset?, source, notes, synthesize?, syn_probe?}` plus optional `unit_resolution` to resolve units-vs-label contradictions **only** via explicit declaration (never silent heuristics). Snapshot + SHA-256 into `SHOTS/<N>/contracts/`.
- When channels are populated: calibrated traces are written to production `inputs/mirnov.csv` / `inputs/saddle.csv` / `inputs/omaha.csv` in `units_out`; uncalibrated channels stay under `inputs/audit_other_timebase/`.
- FreeGSNKE synthesizer / identity contracts: only for `synthesize=true` mirnov/pickup point probes with `units_out` in {T, Wb} and a geometry `syn_probe` (OMV_*/CC_MV_* already in `machine_authority`). **Saddle**: no FreeGSNKE path-integral synthesizer (28-point polylines) — calibrate for audit/future only. **OMAHA**: no R/Z in machine_authority — experimental calibration only until geometry is imported honestly from FAIR-MAST.
- Doctor + interactive / CLI banner: one clear line — awaiting vs N channels calibrated & scored.
- Example template: `configs/diagnostic_calibration.example.json` (not wired by default; illustrative scales are placeholders).

## 10.5.0 — Full-inverse multi-time residual scoring (honest, capped)
- Multi-time synthetic diagnostics now prefer a **full FreeGSNKE inverse** (shape/profile optimisation via `Inverse_optimizer` + `NKGSsolver.inverse_solve`) at each `metrics_timebase` sample, not the forward-GS-at-measured-PF/Ip fallback.
- **Stall root cause (evidence-based):** reusing one `Inverse_optimizer` across sample times (or a bad residual-resize path) can hang inside FreeGSNKE 3.0.1's uncapped `while new_residual_flag:` loop in `GSstaticsolver.forward_solve` (called from `inverse_solve`), stuck in `freegs4e.critical.fastcrit` / `find_critical` while repeatedly shrinking the update (`update *= 0.75` / `reduce_by *= 0.75`) with **no iteration cap**. Declared FreeGSNKE knobs that matter: `max_solving_iterations` (outer inverse loop only — does **not** cap the inner residual-resize while), `target_relative_tolerance`, `target_relative_psit_update`, `l2_reg`. The hang is **not** cured by tightening tolerances alone.
- **Honest converging configuration (shot 30201, FreeGSNKE 3.0.1):** fresh `Inverse_optimizer` per sample time + cold-start of the multi-time loop (reset `plasma_psi` after the t0 inverse so it is not paired with a different time's measured PF) + sample-to-sample continuation thereafter + measured PF/Ip + `max_solving_iterations=50` + `inverse_target_relative_tolerance=1e-3`. Pipeline evidence (in-process): t=0.2012s → 19 iters, rel=6.46e-4 (inverse); t=0.2454s → 6, 4.63e-4 (inverse); t=0.2896s → inverse not_converged (50 iters, rel=1.35e-1) then forward_gs fallback; t=0.3338s → 1, 2.73e-4 (inverse); t=0.3780s → 1, 8.51e-5 (inverse). Overall `solve_mode=mixed_inverse_and_forward_gs` (4/5 inverse).
- New `solver.multitime` execution authority (snapshotted + hashed): `preferred_mode=full_inverse`, `fresh_constrain_per_time=true` (fail-closed if false), `continuation=true`, `max_solving_iterations=50`, `per_time_timeout_s=180`, `fallback_mode=forward_gs|skip`.
- Each sample-time solve runs **in-process** with declared `max_solving_iterations` and soft `per_time_timeout_s` accounting; FreeGSNKERunner also enforces `freegsnke_script_timeout_s` (default 1200) so the pipeline can never hang indefinitely. (A child-process isolation prototype was tried; on Windows each child rebuilds the tokamak and five solves exceeded the script budget — the stall itself is avoided by the fresh-constrain + continuation policy.)
- Per-time solve status (`converged` / `timeout` / `not_converged` / `skipped` / `completed_max_iter`) is recorded in `synthetic/synthetic_times.json` and embedded in metrics. Failed times fall back to forward-GS or are skipped — **never fabricated**.
- Version / docs / HOW_TO_RUN updated for solve_mode=`full_inverse`.

## 10.4.0 — Honest residual-metrics coverage: full contracts, shot-scoped NaN skip, multi-time scoring
- **A) Mirnov/saddle/omaha families investigated and honestly dispositioned.** New Level-2 evidence recorded per variable: `b_field_pol_probe_omv_voltage`, `b_field_tor_probe_saddle_voltage`, `b_field_tor_probe_omaha_voltage` are raw volts (omaha label `arb`) with no published V→T / V→Wb calibration factors anywhere in Level-2 attrs (geometry attrs state `calibration: "None"`); `b_field_pol_probe_cc_field` / `b_field_tor_probe_cc_field` declare `units: "T"` but `label: "Tesla/sec"` (self-contradictory unit metadata; flat-top amplitude ~1e-6 vs ~1e-1 T for the calibrated pickups, i.e. AC fluctuation signals); `b_field_tor_probe_saddle_field` declares `units: "T"` but `label: "mT"`; and FreeGSNKE 3.0.1 `Probes` synthesizes only point flux loops (psi) and point pickups (B·n) — no dB/dt fluctuation or saddle surface-flux model exists. No sensitivities were invented. These families are now extracted **verbatim for audit** onto their native timebases under `inputs/audit_other_timebase/<variable>.csv`, with per-variable evidence (units/label/uda_name/finite fraction/exclusion reasons) in `extract_meta.json`.
- **B) No more per-shot NaN hard-exclusions in the contracts authority.** `configs/diagnostic_contracts.json` now contracts ALL 93 identity-mapped channels of the shared-timebase families (15 flux loops + 40 CCBV + 19 OBV + 19 OBR pickups), including the 21 channels that are all-NaN on reference shot 30201. Metrics apply a **shot-scoped skip**: a contracted channel whose experimental trace has <2 finite samples on the current shot is reported as `skipped_all_nan` in `metrics/reconstruction_metrics.json` (`n_skipped_all_nan` + `skipped` list) — not a blocking failure, never a fabricated zero. Channels with real data still score.
- **C) Window-aware multi-time residual scoring.** New `metrics_timebase` execution authority (rule `linspace_window_inclusive`, config key `metrics_n_times`, default 5): after the t0 inverse solve, the runner performs an independent **forward-style Grad-Shafranov solve** (`constrain=None`) at each deterministic sample time inside the finalized window `[t_start, t_end]` with measured PF currents and Ip interpolated at that time, and emits one synthetic row per solved equilibrium plus `synthetic/synthetic_times.json` (rule + times + `solve_mode=forward_gs_at_measured_pf_ip`). Metrics interpolate experimental traces onto the solved times and compute RMS/MAE/max_abs across ALL sample times; the timebase record is embedded in the metrics summary and manifest. Never repeats a single solve across times. (Repeating the full inverse/shape optimization at every sample time stalls indefinitely under FreeGSNKE 3.0.1 for this MAST setup; the single t0 inverse remains the source of `inverse_dump.pkl` / plots / forward replay.)
- The `t0` formed-plasma solve is still performed first and remains the source of `inverse_dump.pkl` / plots / forward replay.

## 10.3.0 — Real contract-driven residual metrics
- Extractor exports FAIR-MAST 2-D per-probe traces onto the shared magnetics timebase as family CSVs:
  - `inputs/flux_loops.csv` from `flux_loop_flux` (`flux_loop_channel` × `time`, units Wb)
  - `inputs/pickups.csv` from `b_field_pol_probe_{ccbv,obv,obr}_field` (channel × `time`, units T)
  Channel names are FAIR-MAST coordinate values verbatim; units are copied from zarr attrs into `extract_meta`. Probe families on other timebases (mirnov/saddle/omaha) are skipped and reported.
- Inverse FreeGSNKE runner emits `synthetic/synthetic_fluxloops.csv` and `synthetic/synthetic_pickups.csv` via FreeGSNKE 3.0.1 `tokamak.probes` (`initialise_setup` + `calculate_fluxloop_value` / `calculate_pickup_value`) at the solved time slice `t0`.
- Ship `configs/diagnostic_contracts.json` (72 identity contracts after excluding 21 channels that are entirely NaN in FAIR-MAST Level-2 for reference shot 30201: 14 flux loops + 58 pickups). Flux-loop pairs declare the FAIR-MAST-internal rename `FL_<channel with / → _>` (corroborated by zarr attrs `label`/`uda_name` and `flux_loop_geometry_channel`); pickups use verbatim name identity. Units verified from zarr attrs (Wb / T). No fabricated scale factors.
- Enable `diagnostic_contracts_path` + `enable_contract_metrics=true` in `configs/default.json`. Metrics interpolate experimental traces onto the synthetic solve time(s); synthetic-extract and residual-metrics failures remain blocking when enabled.
- Docs / `contracts_status` updated to reflect the new reality.

## 10.2.0 — P1/P2 hardening: install hygiene, cache reuse, batch CLI, honest contracts status
- Launcher install hygiene: `RUN_PIPELINE_SKIP_INSTALL=1` skips pip upgrade/install entirely; otherwise `run_pipeline.cmd`/`run_pipeline.sh` reinstall only when `pyproject.toml` changed (SHA256 marker at `.venv/.install_marker`).
- Download cache reuse (`allow_cache_reuse`, default true): non-empty `data_cache/shot_<N>/<group>.zarr` trees are not re-synced; when every required group is cached the run skips MastApp REST, S3 preflight, availability, and sync entirely (no network). Per-group `download_report` (resolved S3 path, `cache_hit`, cheap file counts + bytes; no tree hashing) is recorded in the manifest and next to the cache.
- CLI batch mode: `mast-freegsnke run --shots N1 N2 ...` shares the exact loop/summary/worst-exit-code semantics with the interactive launcher (new `batch.run_shot_batch`).
- `batch_abort_on_failure` (default false): when true, a multi-shot batch stops at the first failing shot; remaining shots are reported as skipped in the summary.
- Path helpers `run_dir_for_shot(cfg, shot)` / `cache_dir_for_shot(cfg, shot)` centralize the `SHOTS/<N>` and `data_cache/shot_<N>` conventions (pipeline/cli/download refactored onto them).
- Diagnostic contracts decision (investigated, NOT wired): contract residual metrics stay disabled because channel identity cannot be established from repo data — the extractor exports only 1-D magnetics variables (FAIR-MAST per-probe traces such as `flux_loop_flux` are 2-D `(channel, time)` and are not extracted into named columns; shot 30201's `magnetics_timeseries.csv` contains only `time`), and the generated FreeGSNKE runners emit no synthetic probe CSVs under `SHOTS/<N>/synthetic/`. No scale/sign factors were fabricated. The launcher and `run` now print one clear line explaining the missing authority and how to provide it (`contracts_status.contract_metrics_status_line`).
- Docs updated to `SHOTS/<N>` paths and current flags (skills, run-doctor agent, AGENTS.md, README, HOW_TO_RUN.txt, config.example.json).

## 10.1.3 — Multi-shot launcher + SHOTS/<N> outputs + window authority fixes
- Interactive launcher accepts one or more shot numbers (space/comma separated); batch summary lists failed shots and exits with the worst code.
- Run outputs write to `SHOTS/<shot>` (e.g. `SHOTS/30201`) via `runs_dir` in `configs/default.json`.
- `run_pipeline.cmd` always pauses on exit (success or failure); set `RUN_PIPELINE_NO_PAUSE=1` to disable.
- Rerun hygiene: rerunning a shot archives the prior run into `SHOTS/<N>/history/<timestamp>/` (recorded in manifest as `prior_run_archived_to`); nothing is deleted.
- Fail-closed execution: FreeGSNKE inverse/forward are skipped when blocking errors already exist (extract/coil-map/geometry), recorded as `skipped_fail_closed_due_to_blocking_errors`.
- Window inference/QC/consensus now read the files extract actually writes (`ip.csv`, `magnetics_timeseries.csv`; legacy names still accepted).
- Consensus physics fix: Ip sources are authoritative for the formed-plasma window; PF proxy windows are audited but no longer vote when an Ip source exists (shot 30201 window corrected from pre-plasma −0.003..0.001 s to 0.201..0.378 s; QC confidence 0.0 → 0.65).

## 10.1.2 — Shot-only launcher hardening + FAIR-MAST Zarr stack
- `run_pipeline.cmd` / `run_pipeline.sh` are shot-only (no stale machine-authority flag; no y/n prompts).
- Prefer Python 3.11 when creating the pipeline venv; FreeGSNKE python path resolves across Windows/`bin` layouts.
- Pin `zarr>=3.1.0` so FAIR-MAST Level-2 `fixed_length_utf32` arrays extract correctly.
- Regression tests for interactive launcher wrappers and FreeGSNKE runner import hints.
- Verified end-to-end smoke: shot 30201 inverse + forward success under `configs/default.json`.
- Contract residual metrics remain opt-in (`enable_contract_metrics=false`) until a real diagnostic-contracts authority is shipped (no fabrication).

## 10.1.1 — Unblock full FreeGSNKE path
- Build `machine_authority/` from FAIR-MAST Level-2 geometry (no invented metrology).
- Export `coil_current` channels into `pf_active_raw.csv`; ship `configs/coil_map.json` with explicit feed sums.
- Resolve `s5cmd` via PATH or `tools/s5cmd.exe`; add `scripts/ensure_s5cmd.py`.
- Document FreeGSNKE in `.venv-freegsnke` (Python 3.11) via `freegsnke_python` in `configs/default.json`.

## 10.1.0 — Shot-only automation + authority binding
- Interactive launcher prompts for shot number only (config-driven defaults).
- CLI `--machine` optional when `machine_authority_dir` is set.
- Coil map authority now **applies** PF mapping (`apply_coil_map`); heuristic mapper demoted to suggest-only.
- Template/`CHANGE_ME` machine authority fail-closed; shipped probe geometry emptied.
- Shot-scoped diagnostic contract resolution (`resolve_contracts_for_run`) with `require_files=True` when metrics enabled.
- Doctor checks machine authority, coil map, and FreeGSNKE availability.
- Unmeasured residual-budget buckets omitted (not fake zeros).
- Fix `s5cmd sync` to use `/*` source trees (empty downloads were silently succeeding).
- `check`/`run` pass S3 endpoint + no-sign settings; absolute `s5cmd` paths accepted.

## 10.0.10
- Template Safety Authority: eliminate unsafe str.format() rendering for generated Python scripts; use token substitution to avoid brace collisions (f-strings/dicts).
- Added regression test for template rendering.

## 10.0.9
- Write full traceback to launcher log and runs/shot_<N>/EXCEPTION_TRACEBACK.txt on failure.

## v10.0.7 — S3 Transport Authority (endpoint/no-sign + timeout)

## 10.0.8
- Shot-scoped S3 preflight: avoid listing entire Level-2 shots prefix; probe only candidate shot roots derived from layout patterns.
- Pipeline stage renamed to s3_shot_preflight.

- Added config keys: `s3_endpoint_url`, `s3_no_sign_request`, `s5cmd_timeout_s`.
- Wired these into all `s5cmd` calls and added transport preflight.
- Added hard timeout to prevent indefinite hangs.

## v10.0.0 — FreeGSNKE Internal State Audit & Default-Elimination Authority

## 10.0.6

- Added shipped default config at `configs/default.json` (JSON is the canonical format).
- Interactive runner: default config path now `configs/default.json` and fails fast with a friendly message if config is missing.
- Config loader: now supports JSON and YAML (`.json` / `.yaml` / `.yml`) and correctly populates all AppConfig fields.
- Windows launcher: fixed `findstr` invocation to avoid `FINDSTR: Bad command line` noise.

## 10.0.5

- Fix Windows interactive runner: pass --machine (CLI contract) instead of --machine-authority.


## v10.0.1
## v10.0.2
- Windows launcher: switched logging from `Tee-Object` piping to PowerShell `Start-Transcript` to preserve interactive stdin (prevents apparent “freeze” / premature exit on prompts).
- Launchers: required inputs (shot number) now reprompt until valid (digits only) or user quits (`q`).
- Windows launcher: keeps the window open on error when launched by double-click (can disable via `RUN_PIPELINE_NO_PAUSE=1`).

- Launcher logging: `run_pipeline.cmd` and `run_pipeline.sh` now tee full stdout/stderr to timestamped logs under `logs/` for easy issue reporting.
- README updated with log-file locations and troubleshooting workflow.

- Added default-detection sentinel report: `solver_introspection/DEFAULT_DETECTION_REPORT.json` (mismatch flagged where discoverable).
- Added numerics trace evidence: `solver_introspection/numerics_trace.json` (best-effort convergence history extraction).
- Hardened profile basis governance via `profile_basis_authority.json` and `profile_basis` section in execution authority bundle.
- Updated FreeGSNKE script templates to write solver introspection artifacts automatically after inverse/forward runs.

## 5.0.0
- Added cross-shot corpus indexing, atlas builder, certified atlas comparator, and deterministic regression guard.

# Changelog

## v9.0.0 — FreeGSNKE Execution-State Authority (2026-02-26)
- Added execution authority bundle exported to `inputs/execution_authority/` for every run.
- Eliminated hidden defaults in generated `inverse_run.py` / `forward_run.py` by sourcing grid/profile/boundary/solver settings from the bundle.
- Embedded the authority bundle into `inverse_dump.pkl` for forward replay integrity.
- Updated generated `HOW_TO_RUN.txt` to require reviewing the authority bundle.

## v9.0.1 — One-command bootstrap launchers (2026-02-26)
- Added `run_pipeline.cmd` and `run_pipeline.sh` launchers that create/verify `.venv`, install dependencies, prompt for a shot number, and run the pipeline interactively.
- Updated `README.md` and `HOW_TO_RUN.txt` to document the launchers.

## v4.1.0 (2026-02-19)
- Added phase-consistency authority and scorecard outputs
- Added sensitivity attribution ledger and dominant failure modes report
- Added deterministic plot authority with plots manifest (SHA256)
- Robustness reviewer pack now includes new evidence artifacts and plots



All notable changes to this project are documented in this file.

## 1.2.0 — Documentation & examples (Git-ready)
- Professional, GitHub-ready `README.md` (installation, quick start, end-to-end workflow, geometry/contract authority).
- Added `examples/` onboarding suite with progressive workflows.
- Added `.gitignore`, `CHANGELOG.md`, and `LICENSE`.

## 1.1.0 — Diagnostic contracts + synthetic normalization + coil authority
- Added explicit diagnostic contracts mapping experimental ↔ synthetic diagnostics.
- Added contract-driven synthetic extraction normalization layer.
- Added PF/coil mapping authority schema + validator.

## 1.0.0 — FreeGSNKE execution harness + residual metrics
- Added subprocess execution harness with log capture.
- Added residual metrics engine (RMS/MAE/max residual).

## 0.9.0 — FreeGSNKE-native magnetic probe dict export
- Emitted `magnetic_probes.pickle` in FreeGSNKE-native dict format.



## v4.0.0 — Regime-Segmented Robustness & Continuity Authority
- Added v4 robustness package under src/mast_freegsnke/robustness
- Added CLI commands: robustness-run, robustness-pack
- Multi-window library generation around baseline window
- Deterministic DOE scenarios per window (window clipping, leave-one-out, contract scale perturbations)
- Stability tiering (GREEN/YELLOW/RED) and continuity metrics
- Robustness reviewer pack export


## v6.0.0 — Certified Physics-Consistency Authority
- Physics audit runner (closure tests + residual budget ledger)
- Physics-consistency tiering (PHYSICS-GREEN/YELLOW/RED)
- Physics audit reviewer pack + deterministic plots (hashed)
- Corpus closure atlas + comparator/regression-guard extensions


## v7.0.0 — Traceable Model-Form Error Authority
- Deterministic CV splits + forward checks from scenario outputs
- Model-form tiering (MFE-GREEN/YELLOW/RED)
- Consistency Triangle reviewer pack (robustness + physics + model-form)
- Atlas/comparator/regression-guard extensions for MFE


## v8.0.0 — Truth-by-Replay Authority
- replay-run: verifies artifacts vs declared hashes (strict/relaxed env closure)
- forensic-compare: deterministic divergence attribution + first-difference
- nondeterminism-check: replay hashing stability sentinel


## v10.0.4 — Windows interactive runner hardening (Python-driven prompts)
- Move interactive prompts out of cmd/bash into Python module to eliminate cmd.exe parser edge cases.
- run_pipeline.cmd/.sh now call python -m mast_freegsnke.interactive_run.
- README updated accordingly.

## v10.0.3
- Windows launcher: escaped parentheses in interactive prompts to avoid CMD parser errors like `. was unexpected at this time.` on some systems.
- Windows launcher: quit (`q`) now exits with code 0 (clean exit).