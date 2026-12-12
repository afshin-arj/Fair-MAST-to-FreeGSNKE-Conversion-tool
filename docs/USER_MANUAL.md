# Fair-MAST → FreeGSNKE — User Manual

**Version:** 11.45.0  
**Audience:** fusion researchers, data engineers, and reviewers who need a shot-only, authority-bound path from classic MAST Level-2 data to FreeGSNKE reconstructions  
**North star:** enter a MAST shot number; everything else is automatic  

---

## Table of contents

1. [What this software is](#1-what-this-software-is)
2. [Design laws](#2-design-laws)
3. [Install and environment](#3-install-and-environment)
4. [Shot-only happy path](#4-shot-only-happy-path)
5. [Pipeline stages in depth](#5-pipeline-stages-in-depth)
6. [The SHOT pack](#6-the-shot-pack)
7. [Authorities and contracts](#7-authorities-and-contracts)
8. [Inverse, Forward, and Evolutive honesty](#8-inverse-forward-and-evolutive-honesty)
9. [Planner and voltage map](#9-planner-and-voltage-map)
10. [EFIT archive compare and GSFit peer](#10-efit-archive-compare-and-gsfit-peer)
11. [Passives (Path B5)](#11-passives-path-b5)
12. [Browser UI](#12-browser-ui)
13. [CLI reference](#13-cli-reference)
14. [Configuration knobs](#14-configuration-knobs)
15. [Troubleshooting](#15-troubleshooting)
16. [Reviewer certification](#16-reviewer-certification)
17. [Further reading](#17-further-reading)

---

## 1. What this software is

**Fair-MAST → FreeGSNKE** converts classic MAST FAIR-MAST Level-2 archives into a reproducible FreeGSNKE equilibrium pack under `SHOT/<N>/`.

| Role | Tool |
|------|------|
| Data source | [FAIR-MAST](https://github.com/ukaea/fair-mast) / [mastapp Level-2](https://mastapp.site/level2-data.html) |
| GS solver | [FreeGSNKE](https://github.com/FusionComputingLab/freegsnke) only |
| EFIT insight | Archive compare vs FAIR-MAST `equilibrium` (ADR-002) — **not** live EFIT++ |
| Machine | Classic MAST — **not** MAST-U |

The pipeline downloads required Zarr groups, extracts PF/magnetics/geometry, resolves declared JSON authorities, generates and (by default) executes FreeGSNKE inverse/forward/evolutive scripts, scores residuals, writes plots and provenance, and optionally runs a GSPulse-method planner and an EFIT archive compare.

```text
Shot N  →  FAIR-MAST L2  →  Authorities  →  FreeGSNKE  →  SHOT/N pack
```

![Pipeline overview](assets/readme-hero-pipeline.png)

---

## 2. Design laws

These are non-negotiable. Violating them produces incorrect science even if the run “succeeds.”

| Law | Meaning in practice |
|-----|---------------------|
| **Determinism** | No hidden optimization, smoothing, or silent unit conventions. Same authorities + same cache → same hashes. |
| **Explicit authority** | Machine, coil map, voltage map, contracts, calibration, evolutive/planner knobs are declared JSON, snapshotted, and hashed into the run. |
| **Fail fast** | Missing or invalid authority **blocks** the run. Soft continue that invents metrology is forbidden. |
| **Do not invent geometry** | Templates must not look like real MAST probes; V→T / V→Wb factors only come from optional `diagnostic_calibration` when real factors exist. |
| **One binding coil path** | `coil_map` authority drives PF mapping. Heuristic `pf_map_rules` must not silently write production inputs. |
| **Manifest everything** | Stage outcomes land in `manifest.json` / provenance under the shot pack. |

**Implication for newcomers:** if something is awaiting a citation (e.g. classic-MAST vessel resistivity), the software will leave that physics **empty and loud**, not fill it with a convenient guess.

---

## 3. Install and environment

### Prerequisites

- **Python 3.11** for the pipeline venv and for FreeGSNKE (3.14 may lack SciPy wheels)
- Network access to the STFC Echo S3 endpoint (Level-2 download)
- Windows: recommended; Linux/macOS launchers are also shipped

### Windows (recommended)

```bat
git clone https://github.com/afshin-arj/Fair-MAST-to-FreeGSNKE-Conversion-tool.git
cd Fair-MAST-to-FreeGSNKE-Conversion-tool
setup_fresh.cmd
```

`setup_fresh.cmd` creates `.venv`, installs the package editable, bootstraps `tools/s5cmd`, and prepares `.venv-freegsnke` for FreeGSNKE execution.

### Linux / macOS

```bash
git clone https://github.com/afshin-arj/Fair-MAST-to-FreeGSNKE-Conversion-tool.git
cd Fair-MAST-to-FreeGSNKE-Conversion-tool
chmod +x setup_fresh.sh run_pipeline.sh
./setup_fresh.sh
```

### Manual install

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Unix:    source .venv/bin/activate
pip install -e .
pip install -e ".[ui]"    # optional Dash UI
pip install -e ".[dev]"   # pytest
```

FreeGSNKE lives in a **separate** Python 3.11 environment (default path in `configs/default.json`):

```bat
py -3.11 -m venv .venv-freegsnke
.venv-freegsnke\Scripts\python -m pip install -r requirements-freegsnke.txt
```

Point at another interpreter with `--freegsnke-python` or config key `freegsnke_python`.

### Sanity check

```bash
mast-freegsnke doctor --config configs/default.json
```

Doctor reports Python packages, s5cmd, FreeGSNKE interpreter, and key authority paths.

### Execution preview (know beforehand, offline)

```bash
mast-freegsnke preview --shot 30201 --config configs/default.json
```

Prints a stage-by-stage forecast — `RUN` / `AFTER_DOWNLOAD` / `SOFT_SKIP` / `BLOCKED` / `OFF` —
derived only from declared authorities, the local cache, and the shot catalogue (no network, no
solve): which stages will run, which soft-skip (ADR-006 GSFit, A5 uncertainty), which would
block on an uncited authority, plus the programme-screen advisories
(commissioning / 0-file / RMP rows) for the shot.

---

## 4. Shot-only happy path

Happy path prompts **only** for the shot number. Download, extract, machine rebuild, FreeGSNKE execute, metrics, EFIT compare, planner, and GSFit peer flags come from shipped `configs/default.json`.

### Interactive launcher

```bat
run_pipeline.cmd
```

```bash
./run_pipeline.sh
```

Enter one or more shots (space/comma separated), e.g. `30201` or `30201 30202`.

### CLI

```bash
mast-freegsnke run --shot 30201 --config configs/default.json
mast-freegsnke run --shots 30201 30202 --config configs/default.json
```

Batch mode returns the worst exit code and prints a summary. Set `batch_abort_on_failure: true` in config to stop at the first failure.

### Launcher hygiene (Windows)

| Env var | Effect |
|---------|--------|
| `RUN_PIPELINE_NO_PAUSE=1` | Skip end-of-run pause |
| `RUN_PIPELINE_SKIP_INSTALL=1` | Skip pip reinstall |
| `RUN_PIPELINE_SKIP_FREEGSNKE_ENV=1` | Skip FreeGSNKE venv ensure |

Install markers avoid redundant pip work when `pyproject.toml` is unchanged.

### Cache reuse

With `allow_cache_reuse: true` (default), non-empty `data_cache/shot_<N>/<group>.zarr` trees are reused. Fully cached required groups skip the network. Hits are recorded in the manifest `download_report`.

---

## 5. Pipeline stages in depth

```mermaid
flowchart TB
  subgraph data [Data]
    dl[Download L2]
    ex[Extract inputs]
    meas[02_measured_data]
  end
  subgraph freeg [FreeGSNKE]
    inv[Inverse]
    fwd[Forward]
    evo[Evolutive]
  end
  subgraph review [Review]
    met[Residuals / GIFs]
    efit[EFIT archive]
    plan[Planner]
    sum[01_summary]
  end
  dl --> ex --> meas
  ex --> inv --> fwd
  inv --> evo
  inv --> met --> sum
  fwd --> efit --> sum
  evo --> sum
  inv --> plan --> sum
```

| Stage | Purpose |
|-------|---------|
| **Download** | Sync required Level-2 groups (`pf_active`, `magnetics`, `wall`, …) via s5cmd |
| **Extract** | Write circuit currents/voltages, pickups, flux loops, geometry CSVs |
| **Window** | Infer formed-plasma `[t_start, t_end]` (default end policy: `ip_prepeak_floor`) |
| **Machine** | Rebuild classic-MAST FreeGSNKE pickles from FAIR-MAST + authorities when enabled |
| **Inverse** | Static Grad–Shafranov with declared shape targets |
| **Forward** | Dump-current t0 + measured PF window; live LCFS |
| **Evolutive** | nlstepper from Inverse IC + mapped voltages; soft-stop honesty |
| **Metrics** | Contract-driven residuals, optional equilibrium GIFs |
| **EFIT compare** | FreeGSNKE vs archived FAIR-MAST EFIT++ |
| **Planner** | Optional GSPulse-method Python planner (ADR-004) |
| **GSFit peer** | Optional live peer scaffold (ADR-006); soft-skips until calib + Green’s cited |
| **Summary** | Human-readable SUMMARY + science audit |

Suitability gate (`enable_shot_suitability_gate`) can exit early with a clear “unsuitable” message when Level-2 coverage is inadequate for reconstruction.

---

## 6. The SHOT pack

Every successful (or partially successful, manifested) run writes under `SHOT/<N>/` (config key `runs_dir`).

![Shot pack layout](assets/readme-shot-pack.png)

```text
SHOT/<N>/
├── 00_START_HERE.txt          # Entry point for humans
├── 01_summary/                # SUMMARY · science_audit.json
├── 02_measured_data/          # Level-2 CSV + diagnostic plots
├── 03_reconstruction/         # metrics · GIFs · evolutive · scripts
├── 04_efit_compare/           # vs EFIT++ archive
├── 05_downstream/             # optional TORAX GEQDSK export (ADR-001)
├── 06_authorities/            # snapshotted JSON + hashes
├── 07_planner/                # GSPulse-method planner outputs
├── 08_gsfit/                  # GSFit live peer (often awaiting)
└── manifest.json              # Stage outcomes + provenance
```

**How to read a pack**

1. Open `00_START_HERE.txt` and `01_summary/`.
2. Check `manifest.json` for stage status (ok / skipped / blocked / awaiting).
3. Inspect `06_authorities/` hashes if comparing two runs.
4. Use reconstruction GIFs and residual tables under `03_reconstruction/` for physics review.
5. Treat `04_efit_compare/` as **archive insight**, not a second live solver.

Do not commit large `SHOT/` trees or `data_cache/` to git unless you intentionally curate small examples.

---

## 7. Authorities and contracts

Authorities are the scientific “constitution” of a run. Defaults live under `configs/` and are snapshotted into `SHOT/<N>/06_authorities/`.

| Authority / config | Role |
|--------------------|------|
| `machine_authority/` | Classic-MAST coils, limiter, probe geometry pickles/JSON |
| `coil_map.json` | FAIR-MAST PF tokens → FreeGSNKE circuit names |
| `voltage_map.json` | Voltage channel → circuit map, signs, ohmic drive rules |
| `diagnostic_contracts.json` | Which signals participate in residual scoring |
| `diagnostic_calibration.json` | Optional real V→physical scales (never invent) |
| `shape_targets_authority.json` | Inverse shape targets |
| `evolutive_authority.json` | Evolutive stepper / soft-stop knobs |
| `profile_trajectory_authority.json` | Profile trajectory build (basis `ConstrainPaxisIp` or `Lao85_np1`, fit mode `auto`/`archive_profiles`/`archive_lao_np1`/`scalar_bridge`) |
| `planner_authority.json` | Planner enablement and method knobs |
| `circuit_dynamics_authority.json` | Circuit dynamics / RI terms |
| `coil_limits_authority.json` | Coil current/voltage limits for planner |
| `plasma_scalars_authority.json` | Plasma scalar targets |
| `passive_resistivity.json` | Cited ρ for Path B5 (**cited v1.3** — 16 stems / 126 segments; evolutive only) |
| `conductor_drive_authority.json` | Static forward drive with Level-2 `pf_passive` conductor currents (B5-static; no ρ) |
| `efit_compare_authority.json` | Archive compare gates |
| `gsfit_authority.json` | GSFit peer gates (ADR-006) |
| `uniqueness_authority.json` | Forward-solve basin sweep (perturbed restarts + root-discrimination tolerances) |
| `cohort_thresholds.json` | Activated cohort disagreement thresholds (absent until `cohort --emit-thresholds`) |
| `execution` via `default.json` | Timeouts, modes, GIF settings, cache |

**Validation helpers**

```bash
mast-freegsnke coilmap-validate --coil-map configs/coil_map.json
mast-freegsnke contracts-validate --contracts configs/diagnostic_contracts.json
mast-freegsnke machine-validate --machine-authority machine_authority
```

Missing required authority → blocking error with a fix hint. That is intentional.

---

## 8. Inverse, Forward, and Evolutive honesty

Three FreeGSNKE modes answer different questions. Do not conflate their LCFS or stop criteria.

| Mode | Initial / drive | What “success” means |
|------|-----------------|----------------------|
| **Inverse** | Static GS; declared shape targets | Shape gate ≠ FreeGSNKE GS numerical stop |
| **Forward** | Dump-current t0 + measured PF currents in window | Live LCFS; **not** Inverse / archive EFIT DN peer (`not_inverse_dn_peer`) |
| **Evolutive** | Inverse IC + mapped voltages via nlstepper, plus cited passives (`n_passive=126` since v11.45.0) | Live LCFS; soft-stops (e.g. axis drift) are guards — stability under passives **not yet validated** (Phase 3 A/B) |

### What you may publish

| Product | May publish as | Not as |
|---------|----------------|--------|
| **Inverse** | Static GS fit to declared shape/isoflux targets (read shape gate separately from GS stop) | Automatic DN success if `status=converged` only |
| **Forward** | Measured-PF / Ip static Grad–Shafranov plant check (seeded from Inverse ψ/profiles) | Inverse DN peer / archive EFIT DN reconstruction |
| **Evolutive** | Voltage-driven probe with cited-ρ passives (`n_passive=126`); under default clamp, prefer Raxis drift / early_stop / `n_passive` | Validated MAST vessel-eddy / Ip dynamics until the Phase 3 passives A/B + unclamped campaign |
| **EFIT archive** | FreeGSNKE vs FAIR-MAST Level-2 EFIT++ archive (ADR-002 labels) | Live EFIT++ / Py-EFIT / efit-ai run |

**Why evolutive may soft-stop early:** soft-stops stay **on by design** even with cited passives loaded (v11.45.0) — vessel-eddy stability is exactly what the Phase 3 with/without-passives A/B must demonstrate before any soft-stop is relaxed. Soft-stop + loud notes are correct science communication, not a mapping bug. (Pre-v11.45 runs with `n_passive=0` had the additional active-only limitation: no eddy-current screening at all.)

**Primary Evolutive KPIs (default clamp path):** `clamp_tautology`, `n_passive`, `early_stop`, Raxis drift — **not** Ip RMS (near-zero residual is expected by construction when `clamp_ip_to_measured=true`).

**Unclamped Ip campaign (opt-in):** set `clamp_ip_to_measured=false` in `configs/evolutive_authority.json` (or a dedicated campaign snapshot). SUMMARY/UI label `ip_free_evolution`. Soft-stops (`abort_when_ip_below_measured_frac`, axis drift) remain. Score Ip vs `ip.csv` only in this mode. **Do not** make unclamped the happy-path default until the Phase 3 passives A/B shows longer stable runs.

**Shape gate vs solver stop:** Inverse may report shape residuals separately from FreeGSNKE’s internal GS convergence. Read both in the summary/science audit.

**GIFs are annex:** Overview flight deck surfaces Forward gate + Evolutive science KPIs; equilibrium GIFs are not the science signal.

---

## 9. Planner and voltage map

### Planner (ADR-004)

When `execute_planner: true`, a Phase 2b **Python** GSPulse-method planner writes `07_planner/` (isoflux / Picard / ψ_bry style methods — **no MATLAB**). Planner passives are **excluded by design**: the voltage QP is active-circuit only and static planner solves build without machine passives (cited-ρ passives evolve in the evolutive — ADR-005 decision 11). The voltage model therefore remains an active-only `RI + L dI/dt` vs terminal-V comparison (declared `voltage_model_gap`), and planner status stays YELLOW on that axis.

### Voltage map

`configs/voltage_map.json` binds Level-2 (and declared L1 inventory where used) voltage channels to FreeGSNKE circuits with explicit **signs**.

Science notes for v11.34:

- **P4/P5** use `sign = −1` so `corr(V, dI/dt) > 0` under FreeGSNKE current polarity.
- **Solenoid** remains `sign = +1`.
- Solenoid ΔV gaps are treated as **same-sign active-only model gaps** (not a p1 sign flip): early bias is larger under high `|dI/dt|`.
- **P3/P6** may use declared `I×R` ohmic drive when public PF voltages are absent — always via authority, never silent invention.

Annex plots and gap labels (bias, RI, L dI/dt, same-sign honesty) live under planner / reconstruction science outputs when enabled.

---

## 10. EFIT archive compare and GSFit peer

### EFIT (ADR-002)

`compare_efit_archive: true` compares FreeGSNKE outputs to FAIR-MAST Level-2 **archived** EFIT++ fields. This is Windows-friendly insight, **not** a live EFIT++ / Py-EFIT / efit-ai run (ADR-003 rejects those on the happy path).

### Profile basis: Lao85_np1 (the EFIT++ basis itself)

`configs/profile_trajectory_authority.json` (policy **v1.2.0**) declares which FreeGSNKE profile basis the forward replay is driven with:

| `basis_type` | `fit_mode` | What it does |
|--------------|-----------|--------------|
| `ConstrainPaxisIp` | `archive_profiles` | Fits the monotone `(1−ψ^αm)^αn` family to cited archive p′ (shape family is structurally monotone — documented limitation). |
| `Lao85_np1` | `archive_lao_np1` | Least-squares fit of the **Lao (1985) np=nF=1 polynomial** to cited `dpressure_dpsi` / `f_df_dpsi` on `psi_norm` — the exact basis magnetics-only EFIT++ uses and the one Pentland et al. (Sec. 4) pass into FreeGSNKE's `Lao85` class. `paxis` = ∫p′dψ over the archive's own Δψ (ψ at magnetic axis vs X-point). |
| either | `auto` | Capability order: declared Lao basis → `archive_lao_np1` when both profiles exist; `ConstrainPaxisIp` → `archive_profiles` when p′ exists; else `scalar_bridge` (paxis ∝ wmhd, authority α held). |

Honesty rules:

- A declared basis that the archive cannot support **soft-skips** (`require=false`) or **blocks** (`require=true`) — `auto` never silently downgrades a declared `Lao85_np1` to another basis, and a fit-mode/basis mismatch is a blocking error.
- Every Lao85 knot also records a best-fit monotone `(αm, αn)` (with fit rms) for ConstrainPaxisIp-only consumers. The evolutive nlstepper uses it **with disclosure** (`profile_trajectory_basis_used_by_nlsteepper` in `evolutive_meta.json`); the forward replay uses the Lao basis itself. All solves route through `make_profiles` — an unsupported basis fails fast instead of substituting.

### Boundary metrics ζ and η (paper's own scorecard)

`shape_scorecard.json` reports the Pentland et al. (arXiv:2407.12432, Sec. 5) boundary metrics: **ζ** — max/p95/median distance between the two LCFS resampled at equal geometric poloidal angles about the magnetic axis (rows `lcfs_zeta_max`, reference < 3.5 cm); **η** — domain mismatch fraction (symmetric difference / union on a deterministic grid, row `lcfs_eta_domain_mismatch`, reference ≤ 0.01). Missing magnetic axis → ζ is null with a reason, never an invented angle reference.

### Forward-solve uniqueness (basin sweep)

Inside the forward replay, the baseline solve is **re-run from each declared perturbed initial guess** (`configs/uniqueness_authority.json`, active by default: 2 probes). If the converged roots disagree beyond the declared root-discrimination tolerances, certify warns `forward_solution_nonunique`; if a perturbed start fails to converge, it warns `forward_solution_uniqueness_inconclusive`. This turns "which root did the solver pick?" into a measured answer instead of a blind spot.

- Perturbation and tolerances are **declared method parameters** (execution numerics in JSON), not metrology — edit them deliberately in the authority.
- Cost: `len(perturbations)` extra solves per forward replay. Set `enabled: false` for zero extra solves (the preview shows `OFF`).
- Malformed authority → blocking error (fail fast). Snapshot with sha256 is written next to `uniqueness_sweep.json`.

### Cohort validation study (evidence-based thresholds)

Once several shots have `04_efit_compare` products, aggregate their **measured** disagreement:

```bash
mast-freegsnke cohort --runs-dir SHOT --config configs/default.json
```

Writes `SHOT/cohort_validation_report.json`: per-quantity `n` / median / rmse / max_abs / p95_abs of |FreeGSNKE − EFIT++| plus the LCFS nearest-neighbour distance, each with source sha256 provenance. Nothing is re-solved; a missing row is a missing row (honest `n`), never a zero.

The report only **proposes** thresholds (cohort p95). To activate them for the preflight screen:

```bash
mast-freegsnke cohort --runs-dir SHOT --emit-thresholds configs/cohort_thresholds.json
```

Activation refuses cohorts below `--min-shots` (default 10) unless `--allow-small-cohort` is passed — and the override is recorded in the emitted file. Once activated, the suitability gate adds a **report-only** advisory (`cohort_disagreement_exceeds`) citing the cohort sha when a shot's already-measured disagreement exceeds a declared threshold. It never flips a shot unsuitable.

### GSFit (ADR-006)

`execute_gsfit: true` runs an authority-gated **live peer** scaffold. Until calibration factors and Green’s functions are cited, the stage **soft-skips** and records awaiting status. Empty peer folders with clear notes beat invented metrology.

---

## 11. Passives (Path B5)

### B5-static: static conductor drive (shipped, `enabled: false` — measured A/B)

FAIR-MAST `pf_passive` publishes **both** parallelogram geometry **and** per-segment
`*_current` time series (EFIT-fitted conductor currents: 15 structures / 126 segments
on shot 30201; `coil_cases` has no current channel and is skipped — its currents ARE
the active-coil case currents). A **static** field source needs no resistivity, so the
machinery to reproduce the Pentland et al. conductor setup ships complete:

- `build_conductor_drive: true` (default) snapshots the declared authority into
  `inputs/conductor_drive/`; when `conductor_drive_authority.json` has
  `enabled: true` it builds `conductor_coils.pickle` (geometry, `static_only: true`,
  **NaN** as the schema's `resistivity` — a fail-loud marker, never an invented ρ)
  + `conductor_currents.csv`, and the forward replay applies the currents at the
  compare time alongside active PF, recording `drive_mode` in the scorecard.
- **The authority ships `enabled: false` because the measured A/B says so** (shot
  30201, v11.41.0): driving the archive conductors next to *plant-measured* active
  currents degraded typical agreement (η 0.049→0.087, ζ_median 3.1→7.2 cm, boundary
  pushed outboard). The archive currents were fitted by EFIT++ jointly with EFIT's
  own asymmetric **active** currents — which Level-2 does not publish — so the hybrid
  drive is an inconsistent reference frame. Flip `enabled: true` only for a
  consistent-drive experiment; the machinery never turns itself on.
- Segments whose published `shapeAngle1 == shapeAngle2` (70/78 on shot 30201 —
  degenerate zero-area parallelograms) get the documented converter fallback
  (height perpendicular to width, this converter's 0°/90° default); the count is
  recorded in the stage report.
- **Quarantine:** the artifact lives only under `inputs/` — static consumers
  (inverse, forward replay, planner) never load it implicitly (ADR-005
  decision 11), and the evolutive never mentions it. Out-of-range
  time or non-finite current at the query time is a blocking error (never
  extrapolated). Resolve-time integrity checks reject a pickle without the NaN /
  `static_only` markers or a CSV whose columns do not match the pickle order.

### Dynamic passives: cited ρ (ADR-005 Phase 2, v11.45.0)

`configs/passive_resistivity.json` is **`cited` (v1.3)**: all 16 `pf_passive`
stems / 126 segments carry bulk-material ρ + source (steel ρ(20 °C) = 7.17e-7
Ω·m from NBS Report 9869 on AISI 304; Inconel ρ(21 °C) = 1.25e-6 Ω·m from the
Special Metals INCONEL 718 datasheet), with the material crosswalk (RSI 2001 +
Berkery 2021), both ρ(T) tables, and the declared temperature policy recorded
in the authority. `machine_authority/passive_coils.pickle` is rebuilt with all
126 elements, so the evolutive reports `n_passive = 126`.

Per ADR-005 (still binding):

1. Do **not** invent classic-MAST ρ.
2. Do **not** copy MAST-U / FUSE / FreeGSNKE MAST-U passives onto classic MAST.
3. Populate `configs/passive_resistivity.json` only with published values and a
   `source` citation (done — v1.3; edits must keep ρ > 0 + source per
   component or the loader fails fast).
4. **Static solves build without passives** (zero-current conductors add no
   field): passive currents in a static context come only from the explicit
   `conductor_drive` artifact; ρ dynamics belong to the evolutive (ADR-005
   decision 11).

Literature that documents **method** (VALEN / CREATE-L eddy models) is not a
paste-ready ρ table — the form-2 segment-R_eff route stays partial (3/18
published). See `docs/adr/005-classic-mast-passive-resistivity.md`.

---

## 12. Browser UI

```bat
run_ui.cmd
```

```bash
mast-freegsnke ui --config configs/default.json
```

Default: `http://127.0.0.1:8050`  
Requires `pip install -e ".[ui]"`.

The UI is shot-only: run a shot, browse existing `SHOT/<N>/` packs, and inspect summary/reconstruction tabs. It does not invent authorities; it drives the same pipeline config as the CLI.

**Optional GEQDSK toggle:** under Reconstruct, switch **GEQDSK export (ADR-001 / TORAX)** on to write `downstream/torax/geqdsk_t0.eqdsk` after inverse (declared R0; does not run TORAX). Fail-closed when enabled: missing/empty GEQDSK blocks the run. Off by default unless `export_torax_geometry` is true in the loaded config.

---

## 13. CLI reference

Core happy-path commands:

| Command | Purpose |
|---------|---------|
| `doctor` | Environment prerequisites |
| `check` | Level-2 group availability (no download) |
| `run` | Full pipeline (`--shot` or `--shots`) |
| `preview` | Offline stage forecast (RUN/SOFT_SKIP/BLOCKED/OFF, no network, no solve) |
| `cohort` | Cohort validation: aggregate measured FreeGSNKE-vs-EFIT++ disagreement (`--emit-thresholds` activates screen thresholds) |
| `ui` | Dash UI |
| `window` / `windowqc` / `consensus` | Recompute window / QC / multi-signal consensus |
| `plan` | Planner-focused entry (see `--help`) |
| `certify-run` | Reviewer-grade pack + optional replay |
| `coilmap-validate` / `contracts-validate` / `machine-validate` | Authority validation |
| `geom-template` / `geom-validate` / `geom-smoke` | Probe geometry tooling |
| `reviewer-pack` | Self-contained reviewer export |
| `robustness-run` / `robustness-pack` | Multi-window robustness (v4) |
| `physics-audit-run` / `physics-audit-pack` | Physics consistency (v6) |
| `model-form-run` / `forward-check-run` / `consistency-pack` | Model-form / Consistency Triangle (v7) |
| `replay-run` / `forensic-compare` / `nondeterminism-check` | Hash/replay forensics (v8) |
| `corpus-build` / `atlas-build` / `compare-run` / `regression-guard` | Cross-shot corpus (v5) |
| `closure-atlas-build` | Corpus-level closure atlas |

Always pass `--config configs/default.json` (or your fork) for config-bearing commands. Use `mast-freegsnke <cmd> --help` for full flags.

**Common `run` overrides**

```bash
mast-freegsnke run --shot 30201 --config configs/default.json \
  --tstart 0.20 --tend 0.35 \
  --freegsnke-mode both \
  --freegsnke-python .venv-freegsnke/Scripts/python.exe
```

---

## 14. Configuration knobs

Primary file: `configs/default.json`.

| Key | Default intent |
|-----|----------------|
| `required_groups` | `pf_active`, `magnetics`, `wall` |
| `window_end_policy` | `ip_prepeak_floor` |
| `execute_freegsnke` | `true` |
| `freegsnke_run_mode` | `both` (inverse + forward) |
| `execute_evolutive` | `true` |
| `execute_planner` | `true` |
| `compare_efit_archive` | `true` |
| `execute_gsfit` | `true` (soft-skips if awaiting) |
| `require_machine_authority` | `true` |
| `rebuild_machine_authority` | `true` |
| `allow_cache_reuse` | `true` |
| `enable_contract_metrics` | `true` |
| `enable_experimental_data` | `true` |
| `metrics_n_times` | sample count for residual time grid |
| `export_torax_geometry` | `false` (ADR-001 optional) |

Change authorities by editing the referenced JSON paths — do not embed silent heuristics in scripts.

---

## 15. Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| Doctor fails on FreeGSNKE | Missing / wrong Python | Rebuild `.venv-freegsnke` with 3.11; set `freegsnke_python` |
| Download timeouts | Network / s5cmd | Run `python scripts/ensure_s5cmd.py`; check `s3_endpoint_url` |
| Blocking “missing authority” | Required JSON / machine dir absent | Follow error hint; validate with `*-validate` commands |
| `n_passive=0` / early soft-stop | Passives not wired (ρ is cited since v1.3) | Rebuild `machine_authority` (`machine-rebuild` or pipeline sync); check `passive_resistivity` status — do not invent |
| GSFit skipped | ADR-006 awaiting calib/Green’s | Expected; inspect `08_gsfit/` notes |
| Unsuitable shot exit | Suitability gate | Read message; choose another shot or relax only with science justification |
| Cache confusion | Stale `data_cache` | Delete `data_cache/shot_<N>/` for a clean re-sync |
| Windows console closes | Launcher pause skipped | Unset `RUN_PIPELINE_NO_PAUSE` |

For a failed pack, start at `manifest.json` and `01_summary/`, then the failing stage directory. The `run-doctor` agent role / skill is intended for structured diagnosis of `SHOT/<N>/`.

---

## 16. Reviewer certification

After a completed run:

```bash
mast-freegsnke certify-run --shot 30201 --config configs/default.json
# or
mast-freegsnke reviewer-pack --run SHOT/30201
mast-freegsnke replay-run --target SHOT/30201 --mode strict
```

Certification checks authority snapshots, hashes, and (unless skipped) replay closure. Use forensic compare when two packs disagree:

```bash
mast-freegsnke forensic-compare --A SHOT/30201 --B SHOT/30202 --out ./forensics
```

---

## 17. Further reading

| Document | Contents |
|----------|----------|
| [README.md](../README.md) | Quick start + graphics |
| [AGENTS.md](../AGENTS.md) | North star, agent roles, design laws |
| [HOW_TO_RUN.txt](../HOW_TO_RUN.txt) | Launcher / CLI cheat sheet |
| [docs/adr/](adr/README.md) | Architecture Decision Records |
| ADR-001 | Optional TORAX GEQDSK export |
| ADR-002 | FAIR-MAST EFIT++ archive compare |
| ADR-003 | Reject Py-EFIT / efit-ai on Windows happy path |
| ADR-004 | Profile trajectory + planner |
| ADR-005 | Classic-MAST passive resistivity (Path B5) |
| ADR-006 | GSFit live peer scaffold |

Upstream: [FAIR-MAST](https://github.com/ukaea/fair-mast) · [FreeGSNKE](https://github.com/FusionComputingLab/freegsnke) · [mastapp Level-2](https://mastapp.site/level2-data.html)

---

© 2026 Afshin Arjhangmehr — Fair-MAST → FreeGSNKE
