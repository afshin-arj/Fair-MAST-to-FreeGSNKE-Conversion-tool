# ADR-005: Classic-MAST passive resistivity citation (Path B5)

- **Status:** ρ **cited** — form 1 (bulk material ρ) landed in `configs/passive_resistivity.json` v1.3 (2026-12-12); **B5-static shipped** (static conductor drive, no ρ needed); form-2 segment \(R_\mathrm{eff}\) remains partial (3/18 published)
- **Date:** 2026-07-26
- **Updated:** 2026-12-12 (Phase 2 closed: material crosswalk + ρ(T) citations; machine rebuilt with 126 passives)
- **Deciders:** project maintainers
- **Depends-on:** AGENTS.md design laws; ADR-004 Path B5; `configs/passive_resistivity.json`

## Context

FAIR-MAST Level-2 `pf_passive` publishes classic-MAST parallelogram geometry
(`r`/`z`/`width`/`height`/`shapeAngle1`/`shapeAngle2`) for structures such as
`vertw`, `mid`, `ring`, `rodgr`, `coil_cases`, endcrowns, etc., but **does not**
publish resistivity. FreeGSNKE `passive_coils.pickle` entries require
`resistivity` (Ω·m). Inventing ρ or copying FreeGSNKE / MAST-U vessel values onto
classic MAST is forbidden.

ADR-004 Path B5 (planner / evolutive circuit dynamics with passives) remains
science-blocked until a **cited** classic-MAST ρ table (or an explicitly accepted
segment-\(R\) authority mapped to FreeGSNKE filaments) exists.

Evolutive honesty today: `n_passive=0` + soft-stop (axis drift) is **correct**
under declared laws — not a mapping bug. CREATE-L / VALEN literature confirms
vessel eddy currents matter on classic MAST; empty pickles until citation is
intentional.

## Decision

1. **Do not invent** classic-MAST vessel/structure resistivity.
2. **Do not copy** MAST-U `passive_coils.pickle` ρ, FUSE.jl MAST-U cases, or
   FreeGSNKE MAST-U example passives onto classic MAST.
3. Populate `configs/passive_resistivity.json` **only** with published values and
   an explicit `source` citation (paper DOI, UDA/EFIT note, or UKAEA metrology
   memo). Prefer exact `pf_passive` stem names (`vertw`, `mid`, …); optional
   `default` / `*` applies the same cited ρ to unmatched stems.
4. When components are cited (status ≠ `awaiting_authority`),
   `write_classic_mast_machine` / `maybe_rebuild_classic_machine` rebuild
   `passive_coils.pickle` from FAIR-MAST geometry + cited ρ (ADR-005 wiring).
5. Until then: empty passives, certify warning `passive_resistivity_awaiting_authority`,
   planner notes passives excluded; evolutive soft-stop stays loud.
6. **Acceptable citation forms** (all require `source` + status `cited`):
   - Bulk material \(\rho\) (Ω·m) per structure stem, or
   - Documented conversion from cited segment **effective resistance** \(R_\mathrm{eff}\)
     + FAIR-MAST parallelogram geometry \(\rightarrow\) \(\rho\) (formula + inputs
     recorded in the authority notes — never silent).

### Decision update — B5-static (shipped, v11.41.0): static conductor drive, no ρ

**The dynamic ρ gate above concerns time-dependent eddy evolution. A STATIC
field source needs no resistivity** — and Level-2 publishes the currents
themselves: `pf_passive` carries per-segment `*_current` time series
(EFIT-fitted conductor currents; 15 structures / 126 segments on shot 30201;
`coil_cases` has no current channel — its currents ARE the active-coil case
currents, so it is skipped, never zero-filled). Pentland et al.
(arXiv:2407.12432) drive their forward benchmark with the conductor currents
and call the structures "essential".

7. **Ship a static-only conductor drive** (`configs/conductor_drive_authority.json`
   → `inputs/conductor_drive/`): parallelogram geometry → FreeGSNKE passive
   polygons; segment currents interpolated from the published time series at the
   query time (out-of-range or non-finite ⇒ blocking error, never extrapolated);
   the forward replay applies them as vacuum field sources alongside active PF and
   records `drive_mode` in the scorecard. **Ships `enabled: false`**: the v11.41.0
   A/B on shot 30201 measured that driving the archive conductors next to
   *plant-measured* active currents degrades typical agreement (η 0.049→0.087,
   ζ_median 3.1→7.2 cm, boundary pushed outboard) — the archive currents were
   fitted by EFIT++ jointly with EFIT's own (asymmetric, unpublished) active
   currents, so the hybrid drive is an inconsistent reference frame. The machinery
   ships ready for a future consistent-drive experiment; it is never silently on.
8. **The pickle schema's required `resistivity` key carries `NaN`** plus
   `static_only: true` — a fail-loud marker, never a plausible invented ρ. The
   static solve path never reads `coil_resist`; any dynamic consumer would go
   non-finite immediately instead of pretending a physics.
9. **Quarantine by path**: the artifact lives only under `inputs/conductor_drive/`;
   inverse / evolutive / planner keep loading `machine_authority/
   passive_coils.pickle` (empty until citation). Resolve-time integrity checks
   reject any pickle entry lacking the NaN marker or `static_only` flag, or a
   currents CSV whose columns do not match the pickle element order.
10. B5-static changed **nothing** about ρ, eddy evolution, or evolutive honesty
    *at the time it shipped* (the dynamic gate below was still blocked then;
    it closed when Phase 2 landed 2026-12-12 — see decision 11).

### Decision 11 — static-solve scope after Phase 2 (2026-12-12)

With the cited-ρ `machine_authority/passive_coils.pickle` (126 elements) now
non-empty, **dynamic and static consumers diverge deliberately**:

- **Dynamic (loads the cited passives):** `evolutive_run.py.tpl` builds with
  `machine_authority/passive_coils.pickle` and reports `n_passive` — this is
  the Phase 2→3 path the ρ authority exists for.
- **Static (builds WITHOUT passive structures):** inverse solve, forward
  replay (± explicit `conductor_drive` override), planner isoflux/Picard
  forward GS, the circuit-dynamics extract, and the LCFS static re-solve all
  pass `passive_coils_path=None` unless the conductor-drive artifact supplies
  an explicit static-current pickle. Rationale: zero-current passives add
  **no field** to a static solve (identical physics), but cost a full
  133-coil R/M build (~14 s) plus ~19× the vacuum-field work per GS residual;
  keeping them out also keeps static scorecards byte-comparable to the
  validated pre-citation baselines. Static passive currents remain exactly
  one binding path: the `conductor_drive` opt-in (decisions 7–9).

## Citation hunt (literature status 2026-08)

| Candidate source | What to extract | Status |
|------------------|-----------------|--------|
| Berkery et al. 2021 PPCF 63 055014 / UKAEA-CCFE-PR(21)79 | VALEN 3D → 18 classic-MAST EFIT vessel segments; **effective \(R\)** + loop voltage → \(I_\mathrm{vessel}\). Materials: **only stainless steel and Inconel** (carbon tiles omitted; stated in text + fig. 4). | **PARTIAL NUMBERS + MATERIAL RANGE FOUND** — 3/18 \(R_\mathrm{eff}\) tabulated (context only); the "only SS and Inconel" statement is the material-range citation for the form-1 crosswalk |
| Artaserse et al. FED 88 (2013) 1091 (`10.1016/j.fusengdes.2012.12.033`) | CREATE-L linearized MAST model with **vessel + conducting structures** (eddy currents); validated vs EFIT / probes | **method cited** — no ρ table |
| Pangione et al. FED 88 (2013) 1087 (`10.1016/j.fusengdes.2013.01.048`) | rtEFIT + FIESTA + CREATE-L shape-control toolchain | context only |
| Classic-MAST EFIT++ / UDA vessel namelists | segment \(R_\mathrm{eff}\) or conductivity | **awaiting** (internal: `git.ccfe.ac.uk` / UDA not publicly reachable) |
| Edlington, Martin & Pinfold RSI 72, 421 (2001) `10.1063/1.1309009` | Machine materials: stainless steel vessel/cans/P2 plate; **Inconel centre tube**; 200 °C design point | **WON (material crosswalk)** — cited in every component `source` |
| NBS Report 9869 (Flynn, 1968) | ρ(T) for AISI Type 304, −20…+150 °C, ±0.5 % | **WON (steel ρ)** — `materials.stainless_steel_304` |
| Special Metals INCONEL 718 datasheet, Table 5 | ρ(T) for Inconel 718, 70…1200 °F | **WON (Inconel ρ)** — `materials.inconel_718` (grade declared with sensitivity) |
| UKAEA metrology / machine description | Ω·m for named structures | **superseded by the three WON rows above** (no per-structure Ω·m exists publicly; material crosswalk + bulk ρ(T) is the citable path) |
| FreeGSNKE / FUSE.jl public **MAST-U** pickles / cases | — | **rejected** (wrong machine) |
| Buttery EX/S1-6; Valovič EX/P6-30; EUDAT mirror; Virtual Tokamak WILL | confinement / data / digital twin | **not ρ sources** |
| Appel & Lupelli CPC 223 (2018) iron-core EFIT++ | JET-like iron core | **out of scope** for classic MAST Path B5 |

Record the winning citation in each component’s `source` field and bump
`configs/passive_resistivity.json` `version` / `status` to `cited`.

### Findings 2026-12 (Berkery 2021 full text, DOI 10.1088/1361-6587/abf230)

Three **classic-MAST** segment effective resistances are published in-text
(calibrated VALEN ↔ loop-voltage, discharge 23588):

| EFIT segment | Geometric model \(R\) | VALEN-determined \(R\) | Note |
|--------------|----------------------|------------------------|------|
| VS1U (centre-stack casing section) | \(1.90\times10^{-4}\,\Omega\) | \(1.86\times10^{-4}\,\Omega\) | simple geometry; methods agree |
| VS3U (3 parts, upper left) | \(2.30\times10^{-5}\,\Omega\) | \(4.17\times10^{-5}\,\Omega\) | complex geometry; VALEN needed |
| 7U (above outboard midplane) | — | \(1.875\times10^{-5}\,\Omega\) | vs loop-voltage monitor P5U4, "good agreement" |

**Status of the blocking items after this finding (updated 2026-12-12):**

1. The remaining ~15 of 18 segments' \(R_\mathrm{eff}\) are *used* in the paper
   but **not tabulated** (need EFIT++ vessel namelist / UKAEA memo — still
   `awaiting`; internal `git.ccfe.ac.uk` / UDA unreachable). **Form 2 stays
   partial** — the three published numbers are recorded in the authority
   `notes` as context only.
2. ~~Stem crosswalk missing~~ — **RESOLVED 2026-12-12**: the crosswalk below
   maps every FAIR-MAST stem to a structure + material with cited evidence
   (RSI 2001 for vessel/cans/P2/tube; Berkery 2021 material range for the
   remaining stems). Recorded machine-readably per component
   (`structure` / `material` / `assignment` fields).
3. ~~Material ρ values not stated~~ — **RESOLVED 2026-12-12**: graded ρ(T)
   citations landed for both materials (NBS 9869 for AISI 304; Special Metals
   INCONEL 718 datasheet Table 5 for the centre tube), including shipped
   ρ(T) tables and a declared temperature policy.

### Findings 2026-12-12 — form-1 landing (authority v1.3, `status: cited`)

**Winning citation form: bulk material ρ per stem** (ADR-005 decision 6,
form 1). All 16 `pf_passive` stems / 126 segments are covered **explicitly**
(no `default`/`*` key — a future new stem is skipped visibly into
`geometry_components_skipped_no_rho`, never silently driven).

**Material crosswalk** (stem → structure → material → assignment):

| Stem | n | Structure (FAIR-MAST geometry) | Material | Assignment | Evidence |
|------|---|-------------------------------|----------|------------|----------|
| `vertw` | 8 | vessel outer cylinder (r=2.010 m, 20 mm wall, 8×0.52 m ≈ 4.4 m) | 304 SS | cited | RSI 2001: "a 4.4-m-high stainless steel cylinder with two flat 4-m-diam end plates" |
| `lhorw`/`uhorw` | 6+6 | lower/upper end-plate tiles (z=∓2.21 m, r→2.04 m) | 304 SS | cited | RSI 2001: same sentence (end plates) |
| `endcrown_l`/`_u` | 1+1 | vessel end crowns at centre-column exit (z=∓2.458 m) | 304 SS | interpreted | Berkery 2021 material range; not the centre tube |
| `incon` | 10 | centre-column Inconel tube (r=0.1735 m, 7 mm wall) | Inconel 718 | cited (grade declared) | RSI 2001: "A vertical Inconel center tube separates the center rod … from the vacuum" |
| `coil_cases` | 48 | PF coil cans (3 mm walls, r=0.44–1.74 m) | 304 SS | cited | RSI 2001: PF coils "in stainless steel cans electrically connected to the vessel" |
| `p2ldivpl`/`p2udivpl` | 2+2 | P2 divertor support plates (z=±1.6 m) | 304 SS | cited | RSI 2001: "stainless steel P2 graphite support plate" |
| `p2larm`/`p2uarm` | 3+3 | P2 coil support arms | 304 SS | interpreted | same P2 assembly (RSI names the plate only) |
| `mid` | 12 | thin internal walls just inside end plates (r≈0.79/1.66 m, z≈±1.95 m) | 304 SS | interpreted | Berkery 2021 material range; not the centre tube |
| `ring` | 10 | rings/brackets around the centre column (r=0.13–0.23 m) | 304 SS | interpreted | Berkery 2021 material range; not the centre tube |
| `rodgr` | 12 | centre-column tile-support grid on the tube outer surface (inner edge 0.177 m = tube outer edge; 18 mm tile zone) | 304 SS | interpreted | Berkery 2021: carbon tiles omitted → the metallic support is SS or Inconel; not the tube → SS |
| `botcol`/`topcol` | 1+1 | centre-column end structures (z=∓2.025 m) | 304 SS | interpreted | Berkery 2021 material range; not the centre tube |

- **ρ sources:** steel ρ(20 °C) = 7.17×10⁻⁷ Ω·m from **NBS Report 9869**
  (Flynn, 25 June 1968; AISI Type 304; ±0.5 %; full −20…+150 °C table
  shipped); Inconel ρ(21 °C) = 1.25×10⁻⁶ Ω·m from the **Special Metals
  INCONEL 718 datasheet** Table 5 (753 Ω·circ mil/ft at 70 °F;
  70…1200 °F table shipped).
- **Declared residual uncertainty (interpreted stems):** if such a stem were
  Inconel instead of steel, ρ would be ≈1.74× higher — declared per stem,
  never applied silently. Grade caveats: MAST centre-tube grade unpublished
  (718 declared; aged −3.8 %, 625 +3 %, 600 −20 %); machine steel grade
  unpublished (RSI says "stainless steel"; NBS measured AISI 304).
- **Temperature policy:** applied at 20 °C (steel) / 21 °C (Inconel datasheet
  row) — both in cited range. Machine design point 200 °C (RSI 2001:
  "bakable to 200 °C … continuous operation at this temperature") is **not**
  applied: per-shot wall temperature unpublished and the NBS table ends at
  150 °C (no extrapolation). Sensitivity declared: steel +14.2 % at 150 °C,
  Inconel +2.5 % at 204 °C; both ρ(T) tables ship so a future authority can
  apply a cited operating temperature without new literature.
- **Cross-check vs the published geometric model:** ρ=1.25×10⁻⁶ on the
  FAIR-MAST centre-tube wall (7 mm @ r=0.1735 m) gives
  \(R = 1.95\times10^{-4}\,\Omega\) per 1.0 m poloidal section vs Berkery's
  published geometric-model \(R(\mathrm{VS1U}) = 1.90\times10^{-4}\,\Omega\)
  (**2.5 %**; implied section height 1.02 m) — validates the Inconel ρ +
  geometry source in magnitude. Section boundaries are unpublished, so this
  is not a digit-level validation (and ρ/geometry are degenerate without
  them).
- **Model-form limit:** bulk ρ + parallelogram geometry excludes
  inter-structure joint/contact resistance (Berkery 2021: connections
  "modelled, but not precisely known") — effective structure \(R\) may exceed
  the bulk value; declared in the authority `notes`.

Record the winning citation in each component’s `source` field and bump
`configs/passive_resistivity.json` `version` / `status` to `cited` —
**done (v1.3, 2026-12-12)**.

## Science-grade roadmap (software phases)

| Phase | Status | Gate |
|-------|--------|------|
| 1 Honesty / scorecards | software | Forward `not_inverse_dn_peer`; Evolutive primary KPIs |
| 1b B5-**static** conductor drive | **shipped, enabled=false (v11.41.0)** | Machinery + tests ready; measured A/B: hybrid drive worsens agreement (inconsistent reference frame) — needs EFIT-fitted active currents to be valid |
| 2 Cite classic-MAST ρ | **shipped 2026-12-12 (authority v1.3)** | Form-1 bulk ρ(T) + material crosswalk landed (16/16 stems, 126 segments); machine rebuilt (`passive_coils.pickle` 126 elements); evolutive `n_passive` > 0 |
| 3 Passives A/B (dynamic) | **available** (unblocked by 2) | Same shot with vs without passives in the evolutive — deliverable, not a ship gate |
| 4 Unclamped Ip campaign | opt-in authority | `clamp_ip_to_measured=false` — not happy-path default |

Phase 2 exit criteria (from `science_grade_roadmap` in
`configs/passive_resistivity.json`) are all **MET**;
`blocked_until` is now `null`. Phase 3 (A/B evolutive) is the next science
step and is deliberately not a gate for the authority landing itself.

## Green’s functions (related, separate ADRs)

| Kind | Authority path | Notes |
|------|----------------|-------|
| FreeGSNKE active mutuals / vacuum Green’s | Cited coil geometry → solver | Already used for planner \(L\), isoflux |
| Passive–plasma / vessel Green’s in evolutive | Requires passives present | Blocked with ADR-005 |
| GSFit reconstruction Green’s pack | `machine_authority/gsfit_greens/` + provenance (ADR-006) | Never invent; never silent-copy ST40 / MAST-U |

## Consequences

- ~~Path B5 can close once a real citation lands~~ — **citation landed
  2026-12-12**; `machine_authority` is rebuilt with 126 cited-ρ passives.
- Compare Ip/flux residuals with vs without passives (Phase 3 A/B) — the
  honest evolutive soft-stop logic keys off `n_passive`, which is now > 0.
- Planner UI ρ edits still require a machine rebuild to enter FreeGSNKE
  dynamics (existing foot-gun note retained).
- Agents/skills: use `passive-resistivity-path-b5` for citation work; never “fix”
  evolutive by inventing ρ.

## Rejected alternatives

- Soft-continue with steel “typical” 5.5e-7 Ω·m without citation.
- Import MAST-U / FUSE.jl / CREATE-L numerical decks without a classic-MAST citation.
- Disable evolutive soft-stops to fake a long GIF while `n_passive=0`.
- Claim Berkery/CREATE-L *papers alone* unlock Path B5 without numbers.
