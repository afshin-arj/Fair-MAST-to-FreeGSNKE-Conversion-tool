---
name: Forward Evolutive plot deep plan
overview: "Explain matplotlib aspect-limit spam (cosmetic), then separate remaining Forward/Evolutive ‘wrong plasma’ into presentation bugs vs honest physics vs expectation — ship plot honesty + aspect fix first (11.26), then declared physics/suitability (11.27)."
todos:
  - id: aspect-noise
    content: "Fix equal-aspect + fixed xlim conflict (efit_side_by_side / presentation); silence log spam"
    status: pending
  - id: evo-plot-honesty
    content: "Evolutive frames: live LCFS only; no Inverse dump LCFS/targets (parity with Forward 11.24)"
    status: pending
  - id: frame-banners
    content: "Honest frame titles/SUMMARY banners — measured-PF ≠ Inverse DN; axis_drift vs Ip text"
    status: pending
  - id: physics-modes-1127
    content: "Later 11.27 — declared Forward current mode + suitability advisory (no invent ρ)"
    status: pending
isProject: false
---

# Forward / Evolutive plots — deep plan (after Inverse OK)

## First: what that log line is

```text
Ignoring fixed x limits to fulfill fixed data aspect with adjustable data limits.
```

This is a **Matplotlib warning**, not a FreeGSNKE solve failure.

- Axes use `set_aspect("equal", adjustable="datalim")` (equal R–Z scale) **and** then `set_xlim` / `set_ylim`.
- Matplotlib then **overrides** the fixed X limits to keep aspect, and logs a warning each time.

**Smoking gun** in this repo: [`efit_side_by_side.py`](src/mast_freegsnke/efit_side_by_side.py) (~399–482) — every FreeGSNKE|EFIT frame can emit it. Secondary: curated/native plots (`set_aspect("equal")`) + tall `figsize=(4,8)`.

**Impact:** cosmetic / log spam; may slightly skew how elongated the plasma looks. **Does not** mean GS failed or FAIR-MAST data is missing.

---

## Why Forward / Evolutive still feel “not okay”

Separate four buckets (30201 evidence):

```mermaid
flowchart TB
  feel[Plots feel wrong]
  feel --> A[A Cosmetic aspect spam]
  feel --> B[B Presentation bugs]
  feel --> C[C Honest physics mismatch]
  feel --> D[D Expectation / suitability UX]
```

### A — Cosmetic (aspect)

- Equal aspect + fixed limits (EFIT side-by-side dominant).
- Fix: set shared R–Z limits from wall/LCFS first, then `set_aspect("equal", adjustable="box")` — never `datalim` then `set_xlim`.
- Optional: filter this known UserWarning only in Agg save paths.

### B — Presentation bugs still open

| Issue | Evidence |
|-------|----------|
| **Evolutive still paints Inverse dump LCFS + Inverse `+/o`** | [`evolutive_run.py.tpl`](templates/evolutive_run.py.tpl) `save_equilibrium_png(..., run_dir=HERE)` without `use_inverse_dump_lcfs=False` — Forward got this in **11.24**, Evolutive did not |
| Forward `topology_hint=double_null` from raw `n_xpt` while LCFS often looks SN | Coarse label ≠ Inverse acceptance |
| Evolutive soft-stop text can blame Ip when stop was **`axis_drift`** | 30201: drift 0.19 m > 0.12 m, only ~2 steps |

### C — Honest physics (dominant for “wrong plasma”)

**These shots are not “missing equilibrium.”** FAIR-MAST `equilibrium` exists for 30201–30205. Suitability only requires `pf_active` / `magnetics` / `wall`. We are **not** inventing a shot from nothing.

What we *are* doing:

| Product | Drive | Why it ≠ archive DN / Inverse DN |
|---------|--------|-----------------------------------|
| **Inverse** | Optimizes PF currents toward declared null/isoflux | Can look DN-ish; still often `gs_converged_shape_unverified` |
| **Forward window** | **Measured** PF + Ip (+ thin `profile_trajectory` paxis∝wmhd) | Measured coils ≠ Inverse-optimized coils → inboard / SN-like LCFS; EFIT scorecard ΔR_out ~0.26 m on 30201 |
| **Evolutive** | Measured voltages + Inverse IC currents, **`n_passive=0`** | Alfvén-unstable / axis drifts; soft-stop is correct honesty (ADR-005 — do **not** invent ρ) |

So: FreeGSNKE *can* solve GS; it cannot magically turn measured-PF + no-passive drive into FAIR-MAST EFIT DN pictures. Forcing prettier DN without cited passives / richer profiles would violate design laws.

### D — Expectation / suitability UX

- GIFs read as “the reconstruction of the plasma” but Forward GIF = **measured-PF replay**, Evolutive GIF = **short soft-stop trajectory**.
- Missing loud SUMMARY/frame banners when Inverse shape unverified or EFIT LCFS residual large.
- Do **not** hard-fail shots that have equilibrium but weak Inverse shape — advisory only.

**Ranked causes of “plots look wrong”:**

1. Measured-PF Forward ≠ Inverse/EFIT DN (physics)
2. Evolutive no-passive axis drift + short GIF (physics + honesty)
3. Evolutive Inverse-LCFS overlay (presentation bug)
4. Expectation that GIF = archive DN (UX)
5. Aspect xlim spam (cosmetic)

---

## What we will NOT do

- Invent vessel ρ / passives to “stabilize” evolutive
- Forge FreeGSNKE stop on constrain loss
- Paint Inverse dump LCFS as live Forward/Evolutive plasma
- Hard-fail classic MAST shots solely because Forward GIF ≠ EFIT DN
- Claim FAIR-MAST equilibrium plots mean measured-PF Forward must match them

---

## Implementation order

### Track 1 — v11.26.0 (plot honesty + aspect; ship first)

1. **Aspect:** fix [`efit_side_by_side.py`](src/mast_freegsnke/efit_side_by_side.py) (+ presentation if needed) so equal aspect does not fight `set_xlim`.
2. **Evolutive presentation parity with Forward:** live LCFS, `use_inverse_dump_lcfs=False`, `use_inverse_targets=False`, curated default, label `LCFS (Evolutive)`.
3. **Honest captions:** Forward frames “measured-PF replay — not Inverse DN”; Evolutive “soft-stop / n_passive=0” when early_stop fires; fix axis_drift vs Ip limitation string.
4. **SUMMARY banner** when Inverse `shape_unverified` or Forward vs-EFIT LCFS residual high (advisory).
5. Tests + replot smoke 30201 (Forward + Evolutive frames).

### Track 2 — v11.27.0 (declared physics / modes; after Track 1)

1. Declared Forward window current mode: `measured_pf` (default, science) vs optional `inverse_dump_currents` (shape demo only — loud labels).
2. Suitability advisory pack: Inverse shape gate + EFIT LCFS residual → “expect Forward/Evolutive GIFs ≠ archive DN”.
3. Richer `profile_trajectory` only from cited EFIT p′/ff′ if archive supports — never invent α.
4. Evolutive stays soft-stop until cited ρ exists.

---

## Decision lock for Track 1

Ship **11.26.0** with Tracks A+B (+ light D banners) only. Hold current-mode switches and trajectory enrichment for **11.27.0**.

Confirm to implement Track 1.
