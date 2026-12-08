# Planner plot upgrades (static PNG)

## Scope

**In:** better static matplotlib PNGs under `07_planner/` + UI gallery picks them up.

**Out (later):** interactive Plotly; dedicated isoflux/Picard residual figure panels.

## Approach

Extract plotting into `src/mast_freegsnke/planner_plots.py` called from `run_planner_stage`.

### Files written

| File | Content |
|------|---------|
| `planning_current_by_circuit.png` | I plan vs meas, one panel/circuit + limit bands |
| `planning_current_delta.png` | ΔI small-multiples |
| `planning_voltage_by_circuit.png` | V plan vs obs + limit bands + drive labels |
| `planning_voltage_delta.png` | ΔV small-multiples |

Replace crowded overlays; UI falls back to legacy `planning_*_residual.png` if only those exist.

### Limit bands + honesty

- Shade `±Imax` / `±Vmax` from cited `coil_limits`.
- Panel tag for `ohmic_synthetic_IxR` vs measured V (P3/P6).

### Ship

Unit tests + CHANGELOG **11.18.0** + land on `main`.
