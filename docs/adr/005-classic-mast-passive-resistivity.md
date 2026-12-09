# ADR-005: Classic-MAST passive resistivity citation (Path B5)

- **Status:** proposed for **dynamic** use (wiring ready; ρ / segment \(R\) still awaiting citation); **B5-static shipped** (static conductor drive, no ρ needed)
- **Date:** 2026-07-26
- **Updated:** 2026-08-04 (literature hunt notes)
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
10. B5-static changes **nothing** about ρ, eddy evolution, or evolutive honesty:
    the dynamic phases below stay exactly as blocked as before.

## Citation hunt (literature status 2026-08)

| Candidate source | What to extract | Status |
|------------------|-----------------|--------|
| Berkery et al. 2021 PPCF 63 055014 / UKAEA-CCFE-PR(21)79 | VALEN 3D → 18 classic-MAST EFIT vessel segments; **effective \(R\)** + loop voltage → \(I_\mathrm{vessel}\). Materials: **only stainless steel and Inconel** (carbon tiles omitted; stated in text + fig. 4). | **PARTIAL NUMBERS FOUND (2026-12)** — see findings below; full table + stem crosswalk still **awaiting** |
| Artaserse et al. FED 88 (2013) 1091 (`10.1016/j.fusengdes.2012.12.033`) | CREATE-L linearized MAST model with **vessel + conducting structures** (eddy currents); validated vs EFIT / probes | **method cited** — no ρ table |
| Pangione et al. FED 88 (2013) 1087 (`10.1016/j.fusengdes.2013.01.048`) | rtEFIT + FIESTA + CREATE-L shape-control toolchain | context only |
| Classic-MAST EFIT++ / UDA vessel namelists | segment \(R_\mathrm{eff}\) or conductivity | **awaiting** |
| UKAEA metrology / machine description | Ω·m for named structures | **awaiting** |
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

**Still blocking Path B5 after this finding:**

1. The remaining ~15 of 18 segments' \(R_\mathrm{eff}\) are *used* in the paper
   but **not tabulated** (need EFIT++ vessel namelist / UKAEA memo — remains
   `awaiting`).
2. **Stem crosswalk missing:** EFIT segment names (VS1U, VS3U, 7U, …, fig. 4)
   do not map 1:1 onto FAIR-MAST `pf_passive` stems (`vertw`, `mid`, `ring`,
   `rodgr`, `coil_cases`, `endcrowns`, …). Deriving that crosswalk must be a
   **documented, cited interpretation** (fig. 4 + FAIR-MAST geometry), never a
   silent name match.
3. Material \(\rho\) values are **not stated** (only "stainless steel and
   Inconel"), so the bulk-\(\rho\) alternative (form 1) still needs a graded
   \(\rho(T)\) citation.

Record all three \(R_\mathrm{eff}\) numbers in the eventual authority
`source`/`notes` fields when (1)+(2) land; do **not** populate partial
`components` before the crosswalk exists (a half-mapped machine would silently
drive only some structures).

## Science-grade roadmap (software phases)

| Phase | Status | Gate |
|-------|--------|------|
| 1 Honesty / scorecards | software | Forward `not_inverse_dn_peer`; Evolutive primary KPIs |
| 1b B5-**static** conductor drive | **shipped, enabled=false (v11.41.0)** | Machinery + tests ready; measured A/B: hybrid drive worsens agreement (inconsistent reference frame) — needs EFIT-fitted active currents to be valid |
| 2 Cite classic-MAST ρ | **blocked** | Real DOI / UDA / UKAEA memo → populate `components` |
| 3 Passives A/B (dynamic) | blocked on 2 | Same shot with vs without passives in the evolutive |
| 4 Unclamped Ip campaign | opt-in authority | `clamp_ip_to_measured=false` — not happy-path default |

Until Phase 2 lands, `science_grade_roadmap.blocked_until` in
`configs/passive_resistivity.json` stays `cited_classic_mast_rho_or_R_eff`.

## Green’s functions (related, separate ADRs)

| Kind | Authority path | Notes |
|------|----------------|-------|
| FreeGSNKE active mutuals / vacuum Green’s | Cited coil geometry → solver | Already used for planner \(L\), isoflux |
| Passive–plasma / vessel Green’s in evolutive | Requires passives present | Blocked with ADR-005 |
| GSFit reconstruction Green’s pack | `machine_authority/gsfit_greens/` + provenance (ADR-006) | Never invent; never silent-copy ST40 / MAST-U |

## Consequences

- Path B5 can close once a real citation lands — no further geometry invention.
- Rebuild `machine_authority` after citing ρ; compare Ip/flux residuals with vs
  without passives.
- Planner UI ρ edits still require a machine rebuild to enter FreeGSNKE dynamics
  (existing foot-gun note retained).
- Agents/skills: use `passive-resistivity-path-b5` for citation work; never “fix”
  evolutive by inventing ρ.

## Rejected alternatives

- Soft-continue with steel “typical” 5.5e-7 Ω·m without citation.
- Import MAST-U / FUSE.jl / CREATE-L numerical decks without a classic-MAST citation.
- Disable evolutive soft-stops to fake a long GIF while `n_passive=0`.
- Claim Berkery/CREATE-L *papers alone* unlock Path B5 without numbers.
