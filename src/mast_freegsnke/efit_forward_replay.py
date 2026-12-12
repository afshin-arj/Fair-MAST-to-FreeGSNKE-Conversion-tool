"""ADR-002 forward replay: measured PF + EFIT-derived profiles → FreeGSNKE GS.

Pentland-style compare (arXiv:2407.12432 spirit): drive FreeGSNKE forward at the
EFIT compare time with plant coil currents (FAIR-MAST ``pf_active`` via coil_map)
and basis-declared knobs from ``profile_trajectory`` (EFIT++ archive fit), plus
the declared static conductor drive (``inputs/conductor_drive`` — ADR-005 static
path, Level-2 ``pf_passive`` currents) when enabled, then score that LCFS/shape
against the archived EFIT++ solve. The report records ``drive_mode`` so the
scorecard always says which drive produced the boundary.

Never invents currents, Ip, or profile coefficients. Soft-skips when authorities
or FreeGSNKE are unavailable unless the compare authority requires otherwise;
a declared-but-broken conductor drive blocks (law 3).
"""

from __future__ import annotations

import json
import pickle
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

DEFAULT_CIRCUITS = ("P2_inner", "P2_outer", "P3", "P4", "P5", "P6", "Solenoid")


class ForwardReplayError(ValueError):
    pass


def _interp_col(df: pd.DataFrame, t: float, col: str) -> float:
    tt = df["time"].to_numpy(dtype=float)
    yy = df[col].to_numpy(dtype=float)
    m = np.isfinite(tt) & np.isfinite(yy)
    if int(m.sum()) < 1:
        raise ForwardReplayError(f"no finite samples for column {col!r}")
    tt, yy = tt[m], yy[m]
    order = np.argsort(tt)
    tt, yy = tt[order], yy[order]
    if float(t) < float(tt[0]) - 1e-9 or float(t) > float(tt[-1]) + 1e-9:
        raise ForwardReplayError(
            f"t={t} outside {col} coverage [{tt[0]}, {tt[-1]}]"
        )
    return float(np.interp(float(t), tt, yy))


def load_measured_pf_at_time(
    run_dir: Path,
    t_s: float,
    *,
    circuits: Sequence[str] = DEFAULT_CIRCUITS,
) -> Dict[str, float]:
    """Plant PF currents at ``t_s`` from ``inputs/pf_currents.csv`` (coil_map product)."""
    run_dir = Path(run_dir)
    path = None
    for rel in ("inputs/pf_currents.csv", "02_measured_data/02_pf/pf_currents.csv"):
        cand = run_dir / rel
        if cand.is_file():
            path = cand
            break
    if path is None:
        raise ForwardReplayError(
            "forward_replay requires inputs/pf_currents.csv "
            "(measured pf_active via coil_map) — never invent coil currents"
        )
    df = pd.read_csv(path)
    if "time" not in df.columns:
        raise ForwardReplayError("pf_currents.csv missing time column")
    out: Dict[str, float] = {}
    missing: List[str] = []
    for c in circuits:
        if c not in df.columns or not np.isfinite(df[c]).any():
            missing.append(c)
            continue
        out[str(c)] = _interp_col(df, float(t_s), str(c))
    if missing:
        raise ForwardReplayError(
            "PF currents missing/non-finite for circuits: "
            + ", ".join(missing)
            + " (no silent 0 A)"
        )
    return out


def load_measured_ip_at_time(run_dir: Path, t_s: float) -> float:
    from .planner_picard import interp_ip, load_ip_series

    for rel in ("inputs", ""):
        base = Path(run_dir) / rel if rel else Path(run_dir)
        if (base / "ip.csv").is_file():
            return interp_ip(float(t_s), *load_ip_series(base))
    for rel in ("02_measured_data/01_magnetics",):
        p = Path(run_dir) / rel / "ip.csv"
        if p.is_file():
            return interp_ip(float(t_s), *load_ip_series(p.parent))
    raise ForwardReplayError(
        "forward_replay requires measured ip.csv — never invent Ip"
    )


def resolve_forward_replay_profiles(run_dir: Path, t_s: float) -> Dict[str, Any]:
    """Prefer EFIT-derived profile_trajectory; fail if only held IC (not Pentland)."""
    from .planner_picard import resolve_profile_knobs

    inputs = Path(run_dir) / "inputs"
    if not inputs.is_dir():
        inputs = Path(run_dir)
    knobs = resolve_profile_knobs(inputs_dir=inputs, t_s=float(t_s))
    if knobs.get("source") != "profile_trajectory":
        raise ForwardReplayError(
            "forward_replay requires inputs/profile_trajectory_authority/"
            "profile_trajectory.json with status=ok (ADR-004 EFIT++ fit). "
            f"Got source={knobs.get('source')!r} — refusing execution_authority hold "
            "as a fake Pentland compare."
        )
    return knobs


def run_efit_forward_replay(
    *,
    run_dir: Path,
    t_s: float,
    machine_dir: Path,
    freegsnke_python: Optional[str] = None,
    repo_root: Optional[Path] = None,
    circuits: Sequence[str] = DEFAULT_CIRCUITS,
    solve_gs_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    out_dir: Optional[Path] = None,
    profile_samples_R: Optional[Sequence[float]] = None,
) -> Dict[str, Any]:
    """Forward GS at ``t_s``; persist LCFS/shape under ``04_efit_compare/forward_replay/``."""
    from .freegsnke_lcfs import lcfs_arrays_from_eq, persist_lcfs_from_eq, write_freegsnke_lcfs_csv
    from .physics_scalars import extract_physics_scalars, extract_profile_bundle, ip_closure
    from .planner_picard import load_grid_and_solver, solve_forward_gs_at_currents
    from .profile_basis import profile_knobs_for_solve
    from .shape_scorecard import extract_freegsnke_shape_targets, shape_from_lcfs_polyline

    run_dir = Path(run_dir)
    machine_dir = Path(machine_dir)
    out = Path(out_dir) if out_dir is not None else (
        run_dir / "04_efit_compare" / "forward_replay"
    )
    out.mkdir(parents=True, exist_ok=True)
    report: Dict[str, Any] = {
        "ok": False,
        "status": "failed",
        "t_s": float(t_s),
        "compare_mode": "forward_replay",
        "current_source": "measured_pf_at_compare_time",
        "profile_source": None,
        "notes": [],
        "errors": [],
        "files": [],
    }

    try:
        currents = load_measured_pf_at_time(run_dir, float(t_s), circuits=circuits)
        Ip = load_measured_ip_at_time(run_dir, float(t_s))
        knobs = resolve_forward_replay_profiles(run_dir, float(t_s))
        report["profile_source"] = knobs.get("source")
        report["profile_knobs"] = profile_knobs_for_solve(knobs)
        report["Ip_A"] = float(Ip)
        report["coil_currents_A"] = {k: float(v) for k, v in currents.items()}
    except Exception as e:
        report["errors"].append(f"{type(e).__name__}:{e}")
        report["status"] = "skipped_insufficient_inputs"
        (out / "FORWARD_REPLAY.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        report["files"].append(str((out / "FORWARD_REPLAY.json").as_posix()))
        return report

    inputs = run_dir / "inputs"
    if not (inputs / "execution_authority" / "execution_authority_bundle.json").is_file():
        for cand in (run_dir / "inputs", run_dir):
            if (cand / "execution_authority" / "execution_authority_bundle.json").is_file():
                inputs = cand
                break

    # ADR-005 static path: declared conductor drive (Level-2 pf_passive currents).
    # Declared-but-broken artifacts block the replay (law 3); absent/disabled is
    # an honest active-only drive.
    from .conductor_drive import ConductorDriveError, resolve_conductor_drive

    try:
        drive, drive_status = resolve_conductor_drive(inputs)
    except ConductorDriveError as e:
        report["errors"].append(f"conductor_drive:{type(e).__name__}:{e}")
        report["status"] = "failed"
        (out / "FORWARD_REPLAY.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        report["files"].append(str((out / "FORWARD_REPLAY.json").as_posix()))
        return report
    cd_payload = drive.solve_payload(float(t_s)) if drive is not None else None
    report["conductor_drive"] = (
        drive.summary() if drive is not None else {"enabled": False, "status": drive_status}
    )
    report["drive_mode"] = (
        "measured_pf_plus_static_conductors"
        if drive is not None
        else "measured_pf_active_only"
    )

    try:
        grid, solv = load_grid_and_solver(inputs)
    except Exception as e:
        report["errors"].append(f"grid_solver:{type(e).__name__}:{e}")
        report["status"] = "skipped_missing_execution_authority"
        (out / "FORWARD_REPLAY.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        return report

    solve = solve_gs_fn or solve_forward_gs_at_currents
    try:
        gs = solve(
            machine_dir=machine_dir,
            circuit_order=list(circuits),
            currents_A=currents,
            Ip_A=float(Ip),
            profile_knobs=profile_knobs_for_solve(knobs),
            grid=grid,
            solver_spec=solv,
            conductor_drive=cd_payload,
        )
    except Exception as e:
        report["notes"].append(f"in_process_gs_failed:{type(e).__name__}:{e}")
        try:
            gs = _solve_via_freegsnke_venv(
                run_dir=run_dir,
                machine_dir=machine_dir,
                t_s=float(t_s),
                currents=currents,
                Ip=float(Ip),
                knobs=knobs,
                grid=grid,
                solv=solv,
                freegsnke_python=freegsnke_python,
                repo_root=repo_root,
                conductor_drive=cd_payload,
                profile_samples_R=profile_samples_R,
            )
        except Exception as e2:
            report["errors"].append(f"gs_solve_failed:{type(e2).__name__}:{e2}")
            report["status"] = "skipped_freegsnke_unavailable"
            (out / "FORWARD_REPLAY.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
            return report

    eq = gs.get("eq")
    if eq is None and gs.get("lcfs_R") is not None:
        rr = np.asarray(gs["lcfs_R"], dtype=float)
        zz = np.asarray(gs["lcfs_Z"], dtype=float)
        shape = shape_from_lcfs_polyline(rr, zz)
        boundary = (rr, zz)
    elif eq is None:
        report["errors"].append("gs_solve_returned_no_eq")
        report["status"] = "failed"
        (out / "FORWARD_REPLAY.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        return report
    else:
        lc = lcfs_arrays_from_eq(eq)
        if lc is None:
            report["errors"].append("lcfs_extract_failed_after_forward_replay")
            report["status"] = "failed"
            (out / "FORWARD_REPLAY.json").write_text(
                json.dumps(report, indent=2) + "\n", encoding="utf-8"
            )
            return report
        boundary = lc
        try:
            shape = extract_freegsnke_shape_targets(eq)
        except Exception:
            shape = shape_from_lcfs_polyline(lc[0], lc[1])

    # A1/A2: physics scalars + Ip closure — derived from the solved equilibrium
    # (or the venv-solve subprocess payload); never invented.
    phys = None
    if eq is not None:
        try:
            phys = extract_physics_scalars(eq)
        except Exception as e:  # noqa: BLE001
            report["notes"].append(f"physics_scalars_failed:{type(e).__name__}:{e}")
    if phys is None and isinstance(gs.get("physics_scalars"), dict):
        phys = gs["physics_scalars"]
    if phys is not None:
        report["physics_scalars"] = phys
        report["ip_closure"] = ip_closure(
            eq_ip_A=(phys.get("scalars") or {}).get("ip_A"),
            measured_ip_A=float(Ip),
            t_s=float(t_s),
            source="ip.csv via load_measured_ip_at_time (inputs/ preferred; "
            "interpolated at t_s; never invented)",
        )
        try:
            _ps_path = out / "physics_scalars.json"
            _ps_path.write_text(
                json.dumps(
                    {"physics_scalars": phys, "ip_closure": report["ip_closure"]},
                    indent=2,
                    default=str,
                )
                + "\n",
                encoding="utf-8",
            )
            report["files"].append(str(_ps_path.as_posix()))
        except Exception as e:  # noqa: BLE001
            report["notes"].append(f"physics_scalars_write_warn:{type(e).__name__}:{e}")

    # A4: 1D profile bundle for the profile-level compare (q/p/p'/FF' + psi
    # reference + optional Thomson midplane samples) — solved eq or venv payload.
    bundle = None
    if eq is not None:
        try:
            bundle = extract_profile_bundle(eq, midplane_R=profile_samples_R)
        except Exception as e:  # noqa: BLE001
            report["notes"].append(f"profile_bundle_failed:{type(e).__name__}:{e}")
    if bundle is None and isinstance(gs.get("profile_bundle"), dict):
        bundle = gs["profile_bundle"]
    if bundle is not None:
        report["profile_bundle_ok"] = bool(bundle.get("ok"))
        # carried in the RETURN value for the caller (efit_compare) — the
        # persisted FORWARD_REPLAY.json excludes it (own file, see meta_out)
        report["profile_bundle"] = bundle
        try:
            _pb_path = out / "profile_bundle.json"
            _pb_path.write_text(
                json.dumps(bundle, indent=2) + "\n", encoding="utf-8"
            )
            report["files"].append(str(_pb_path.as_posix()))
        except Exception as e:  # noqa: BLE001
            report["notes"].append(f"profile_bundle_write_warn:{type(e).__name__}:{e}")

    # A5: authority-gated input-uncertainty -> KPI error budget.
    # Shipped authority is awaiting_authority => honest soft-skip (no solves).
    try:
        from .uncertainty_propagation import (
            load_uncertainty_authority,
            propagate,
            resolve_authority_path,
            snapshot_authority,
        )

        _uauth_path = resolve_authority_path(inputs, repo_root)
        if _uauth_path is not None and str(knobs.get("basis") or "ConstrainPaxisIp") != "ConstrainPaxisIp":
            # The scalar-perturbation budget assumes ConstrainPaxisIp knobs; a
            # Lao85 trajectory cannot be perturbed this way. Skip honestly —
            # never silently re-solve with a substituted basis.
            report["notes"].append("uncertainty_budget_skipped:basis_not_ConstrainPaxisIp")
            _uauth_path = None
        if _uauth_path is not None:
            _uauth = load_uncertainty_authority(_uauth_path)
            _base_inputs: Dict[str, float] = {
                "paxis": float(knobs["paxis"]),
                "fvac": float(knobs["fvac"]),
                "alpha_m": float(knobs["alpha_m"]),
                "alpha_n": float(knobs["alpha_n"]),
                **{k: float(v) for k, v in currents.items()},
                "Ip": float(Ip),
            }

            def _solve_once(sampled: Dict[str, float]) -> Optional[Dict[str, float]]:
                g2 = solve(
                    machine_dir=machine_dir,
                    circuit_order=list(circuits),
                    currents_A={c: sampled[c] for c in currents},
                    Ip_A=sampled["Ip"],
                    profile_knobs={
                        "paxis": sampled["paxis"],
                        "fvac": sampled["fvac"],
                        "alpha_m": sampled["alpha_m"],
                        "alpha_n": sampled["alpha_n"],
                    },
                    grid=grid,
                    solver_spec=solv,
                    conductor_drive=cd_payload,
                )
                p2 = g2.get("physics_scalars") if isinstance(g2, dict) else None
                if not isinstance(p2, dict) and isinstance(g2, dict) and g2.get("eq") is not None:
                    p2 = extract_physics_scalars(g2["eq"])
                if not isinstance(p2, dict):
                    return None
                s2 = p2.get("scalars") or {}
                return {
                    k: float(s2[k])
                    for k in (
                        "q95",
                        "q0",
                        "beta_n",
                        "li",
                        "ip_A",
                        "elongation_eff",
                        "minor_radius_m",
                    )
                    if s2.get(k) is not None
                }

            budget = propagate(
                base_inputs=_base_inputs, authority=_uauth, solve_once=_solve_once
            )
            report["uncertainty_budget"] = budget
            _snap = snapshot_authority(
                _uauth, out / "uncertainty_authority_snapshot.json", _uauth_path
            )
            report["files"].append(str(_snap.as_posix()))
            if budget.get("status") in ("ok", "all_draws_failed"):
                _ub = out / "uncertainty_budget.json"
                _ub.write_text(
                    json.dumps(budget, indent=2, default=str) + "\n", encoding="utf-8"
                )
                report["files"].append(str(_ub.as_posix()))
    except Exception as e:  # noqa: BLE001
        report["notes"].append(f"uncertainty_budget_warn:{type(e).__name__}:{e}")

    # #5: authority-gated forward-solve uniqueness basin sweep (perturbed
    # restarts). A malformed declared authority re-raises (law 3 fail-fast);
    # an inactive authority soft-skips with an honest not_run report and
    # zero extra solves.
    from .uniqueness_sweep import (
        load_uniqueness_authority,
        normalize_root,
        resolve_uniqueness_authority_path,
        run_uniqueness_sweep,
        snapshot_uniqueness_authority,
    )

    _us_path = resolve_uniqueness_authority_path(inputs, repo_root)
    if _us_path is None:
        report["uniqueness_sweep"] = {
            "status": "not_run",
            "unique": None,
            "reason": "uniqueness_authority not found",
        }
    else:
        _uauth = load_uniqueness_authority(_us_path)  # raises => blocks (law 3)
        _snap = snapshot_uniqueness_authority(
            _uauth, out / "uniqueness_authority_snapshot.json", _us_path
        )
        report["files"].append(str(_snap.as_posix()))

        def _normalize(g: Any) -> Dict[str, Any]:
            return normalize_root(
                g,
                extract_scalars=extract_physics_scalars,
                extract_lcfs=lcfs_arrays_from_eq,
            )

        def _solve_root(spec: Dict[str, Any]) -> Dict[str, Any]:
            try:
                g2 = solve(
                    machine_dir=machine_dir,
                    circuit_order=list(circuits),
                    currents_A=currents,
                    Ip_A=float(Ip),
                    profile_knobs=profile_knobs_for_solve(knobs),
                    grid=grid,
                    solver_spec=solv,
                    psi_perturbation=spec,
                    conductor_drive=cd_payload,
                )
            except Exception:
                g2 = _solve_via_freegsnke_venv(
                    run_dir=run_dir,
                    machine_dir=machine_dir,
                    t_s=float(t_s),
                    currents=currents,
                    Ip=float(Ip),
                    knobs=knobs,
                    grid=grid,
                    solv=solv,
                    freegsnke_python=freegsnke_python,
                    repo_root=repo_root,
                    psi_perturbation=spec,
                    conductor_drive=cd_payload,
                )
            return _normalize(g2)

        try:
            sweep = run_uniqueness_sweep(
                authority=_uauth,
                baseline=_normalize(gs),
                solve_root=_solve_root,
                ip_A=float(Ip),
            )
            report["uniqueness_sweep"] = sweep
            if sweep.get("status") in ("ok", "inconclusive"):
                _us_out = out / "uniqueness_sweep.json"
                _us_out.write_text(
                    json.dumps(sweep, indent=2, default=str) + "\n", encoding="utf-8"
                )
                report["files"].append(str(_us_out.as_posix()))
        except Exception as e:  # noqa: BLE001
            report["notes"].append(f"uniqueness_sweep_warn:{type(e).__name__}:{e}")

    rr, zz = boundary
    lcfs_path = out / "freegsnke_forward_replay_lcfs.csv"
    write_freegsnke_lcfs_csv(lcfs_path, rr, zz, time_s=float(t_s))
    report["files"].append(str(lcfs_path.as_posix()))
    if eq is not None:
        try:
            persist_lcfs_from_eq(out, eq, time_s=float(t_s))
        except Exception as e:
            report["notes"].append(f"persist_lcfs_warn:{type(e).__name__}:{e}")

    dump: Dict[str, Any] = {
        "t0": float(t_s),
        "Ip": float(Ip),
        "coil_currents": {k: float(v) for k, v in currents.items()},
        "profile_kwargs": {
            **profile_knobs_for_solve(knobs),
            "Ip": float(Ip),
        },
        "fvac": float(knobs["fvac"]),
        "lcfs_R": np.asarray(rr, dtype=float),
        "lcfs_Z": np.asarray(zz, dtype=float),
        "compare_mode": "forward_replay",
        "current_source": "measured_pf_at_compare_time",
        "profile_source": knobs.get("source"),
        "magnetic_axis_r": shape.get("magnetic_axis_r"),
        "magnetic_axis_z": shape.get("magnetic_axis_z"),
        "x_point_r": shape.get("x_point_r"),
        "x_point_z": shape.get("x_point_z"),
        "R_in_m": shape.get("R_in_m"),
        "R_out_m": shape.get("R_out_m"),
    }
    if eq is not None:
        try:
            dump["plasma_psi"] = np.asarray(eq.plasma_psi, dtype=float)
            dump["grid"] = {
                "R": np.asarray(eq.R, dtype=float),
                "Z": np.asarray(eq.Z, dtype=float),
                "nx": int(eq.nx),
                "ny": int(eq.ny),
            }
            _psi = eq.psi() if callable(getattr(eq, "psi", None)) else None
            if _psi is not None:
                dump["total_psi"] = np.asarray(_psi, dtype=float)
        except Exception as e:
            report["notes"].append(f"psi_dump_warn:{type(e).__name__}:{e}")
    elif gs.get("plasma_psi") is not None:
        dump["plasma_psi"] = np.asarray(gs["plasma_psi"], dtype=float)
        if gs.get("grid"):
            dump["grid"] = gs["grid"]
        if gs.get("total_psi") is not None:
            dump["total_psi"] = np.asarray(gs["total_psi"], dtype=float)

    dump_path = out / "forward_replay_dump.pkl"
    with open(dump_path, "wb") as f:
        pickle.dump(dump, f)
    report["files"].append(str(dump_path.as_posix()))

    shape_path = out / "freegsnke_forward_replay_shape.json"
    shape_path.write_text(json.dumps(shape, indent=2) + "\n", encoding="utf-8")
    report["files"].append(str(shape_path.as_posix()))

    report["ok"] = True
    report["status"] = "ok"
    report["converged"] = bool(gs.get("converged", True))
    try:
        _rel = gs.get("rel_change")
        report["rel_change"] = float(_rel) if _rel is not None else None
    except (TypeError, ValueError):
        report["rel_change"] = None
    # declared solver numerics — the stall attribution (efit_compare) reads
    # these instead of guessing the tolerance from the note text
    try:
        report["solver"] = {
            "forward_target_relative_tolerance": float(
                solv.get("forward_target_relative_tolerance", 1e-6)
            ),
            "max_solving_iterations": int(solv.get("max_solving_iterations", 50)),
        }
    except (TypeError, ValueError, AttributeError):
        report["solver"] = None
    if not report["converged"]:
        report["notes"].append(
            "gs_stalled_above_declared_tol: relative_change did not reach "
            "solver.forward_target_relative_tolerance within "
            "max_solving_iterations; boundary is the solver's fixed point "
            "(verify stability by re-running with a higher iteration budget)"
        )
    report["lcfs_n_points"] = int(len(rr))
    report["notes"].append(
        "Pentland-style drive: measured PF currents + ADR-004 profile_trajectory "
        "→ FreeGSNKE forward GS (constrain=None); scored vs FAIR-MAST EFIT++ archive"
    )
    if drive is not None:
        report["notes"].append(
            "conductor_drive: static Level-2 pf_passive currents "
            f"({len(drive.elements)} elements) applied as vacuum field sources "
            "(ADR-005 static path; no ρ — NaN marker, dynamic stages unaffected)"
        )
    meta_out = {
        k: v
        for k, v in report.items()
        if k not in ("lcfs", "freegsnke_shape", "profile_bundle")
    }
    (out / "FORWARD_REPLAY.json").write_text(
        json.dumps(meta_out, indent=2, default=str) + "\n", encoding="utf-8"
    )
    report["files"].append(str((out / "FORWARD_REPLAY.json").as_posix()))
    report["lcfs"] = boundary
    report["freegsnke_shape"] = shape
    return report


def load_forward_replay_products(
    run_dir: Path,
) -> Tuple[
    Optional[Tuple[np.ndarray, np.ndarray]],
    Optional[Dict[str, Any]],
    Optional[Dict[str, Any]],
]:
    """Load persisted forward-replay LCFS/shape if present."""
    from .freegsnke_lcfs import read_lcfs_csv

    root = Path(run_dir) / "04_efit_compare" / "forward_replay"
    meta_path = root / "FORWARD_REPLAY.json"
    meta = None
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = None
    if not isinstance(meta, dict) or not meta.get("ok"):
        return None, None, meta
    boundary = None
    lcfs_path = root / "freegsnke_forward_replay_lcfs.csv"
    if lcfs_path.is_file():
        boundary = read_lcfs_csv(lcfs_path)
    shape = None
    shape_path = root / "freegsnke_forward_replay_shape.json"
    if shape_path.is_file():
        try:
            shape = json.loads(shape_path.read_text(encoding="utf-8"))
        except Exception:
            shape = None
    return boundary, shape if isinstance(shape, dict) else None, meta


def _solve_via_freegsnke_venv(
    *,
    run_dir: Path,
    machine_dir: Path,
    t_s: float,
    currents: Dict[str, float],
    Ip: float,
    knobs: Dict[str, Any],
    grid: Dict[str, Any],
    solv: Dict[str, Any],
    freegsnke_python: Optional[str],
    repo_root: Optional[Path],
    psi_perturbation: Optional[Dict[str, Any]] = None,
    conductor_drive: Optional[Dict[str, Any]] = None,
    profile_samples_R: Optional[Sequence[float]] = None,
) -> Dict[str, Any]:
    """Subprocess FreeGSNKE solve when in-process import fails (Windows happy path)."""
    import os
    import subprocess
    import tempfile

    from .freegsnke_runner import resolve_freegsnke_python
    from .profile_basis import profile_knobs_for_solve

    root = Path(repo_root).resolve() if repo_root else Path(__file__).resolve().parents[2]
    py = resolve_freegsnke_python(freegsnke_python, root)
    payload = {
        "machine_dir": str(Path(machine_dir).resolve()),
        "currents": {k: float(v) for k, v in currents.items()},
        "Ip": float(Ip),
        "knobs": profile_knobs_for_solve(knobs),
        "grid": grid,
        "solv": solv,
        "t_s": float(t_s),
        "psi_perturbation": dict(psi_perturbation) if psi_perturbation else None,
        "conductor_drive": dict(conductor_drive) if conductor_drive else None,
        "profile_samples_R": (
            [float(x) for x in profile_samples_R]
            if profile_samples_R is not None
            else None
        ),
    }
    with tempfile.TemporaryDirectory(prefix="efit_fwd_") as td:
        pay_path = Path(td) / "payload.json"
        out_path = Path(td) / "result.pkl"
        pay_path.write_text(json.dumps(payload), encoding="utf-8")
        script = f"""
import json, pickle
from pathlib import Path
import numpy as np
from freegsnke import build_machine, equilibrium_update, GSstaticsolver
from mast_freegsnke.freegsnke_lcfs import lcfs_arrays_from_eq
from mast_freegsnke.physics_scalars import extract_physics_scalars, extract_profile_bundle
from mast_freegsnke.profile_basis import make_profiles
pay = json.loads(Path({str(pay_path)!r}).read_text(encoding="utf-8"))
md = Path(pay["machine_dir"])
cd = pay.get("conductor_drive")
tokamak = build_machine.tokamak(
    active_coils_path=str(md / "active_coils.pickle"),
    # Static solve: passive currents only via the explicit conductor drive (cd).
    # Otherwise no passives — the cited-ρ machine passives evolve only in the
    # evolutive (ADR-005 Phase 3); zero-current passives add no field.
    passive_coils_path=(cd["passive_coils_path"] if cd else None),
    limiter_path=str(md / "limiter.pickle"),
    wall_path=str(md / "wall.pickle"),
)
curr = pay["currents"]
from mast_freegsnke.tokamak_currents import set_tokamak_currents
set_tokamak_currents(tokamak, curr)
if cd:
    _applied_cd = set_tokamak_currents(tokamak, cd["currents"])
    _missing_cd = sorted(set(cd["currents"]) - set(_applied_cd))
    if _missing_cd:
        raise SystemExit("conductor currents not applied: " + ",".join(_missing_cd[:6]))
g = pay["grid"]
eq = equilibrium_update.Equilibrium(
    tokamak=tokamak,
    Rmin=float(g["Rmin"]), Rmax=float(g["Rmax"]),
    Zmin=float(g["Zmin"]), Zmax=float(g["Zmax"]),
    nx=int(g["nx"]), ny=int(g["ny"]),
)
pert = pay.get("psi_perturbation")
if pert:
    from mast_freegsnke.uniqueness_sweep import apply_psi_perturbation
    apply_psi_perturbation(eq, pert, pay["Ip"])
k = pay["knobs"]
profiles = make_profiles(eq=eq, Ip=float(pay["Ip"]), knobs=k)
GS = GSstaticsolver.NKGSsolver(eq)
tol = float(pay["solv"].get("forward_target_relative_tolerance", 1e-6))
maxit = int(pay["solv"].get("max_solving_iterations", 50))
GS.solve(eq=eq, profiles=profiles, constrain=None,
         target_relative_tolerance=tol, max_solving_iterations=maxit, verbose=0)
lc = lcfs_arrays_from_eq(eq)
if lc is None:
    raise SystemExit("lcfs_extract_failed")
rel = float(getattr(GS, "relative_change", float("nan")))
out = {{
    "ok": True,
    "converged": bool(np.isfinite(rel) and rel <= tol),
    "rel_change": rel,
    "lcfs_R": np.asarray(lc[0], dtype=float),
    "lcfs_Z": np.asarray(lc[1], dtype=float),
    "plasma_psi": np.asarray(eq.plasma_psi, dtype=float),
    "grid": {{"R": np.asarray(eq.R, dtype=float), "Z": np.asarray(eq.Z, dtype=float),
             "nx": int(eq.nx), "ny": int(eq.ny)}},
    "physics_scalars": extract_physics_scalars(eq),
    "profile_bundle": extract_profile_bundle(
        eq, midplane_R=pay.get("profile_samples_R")
    ),
}}
try:
    out["total_psi"] = np.asarray(eq.psi(), dtype=float)
except Exception:
    pass
with open({str(out_path)!r}, "wb") as f:
    pickle.dump(out, f)
print("ok")
"""
        env = dict(os.environ)
        src_path = str((root / "src").resolve())
        prev = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = src_path + ((os.pathsep + prev) if prev else "")
        r = subprocess.run(
            [str(py), "-c", script],
            capture_output=True,
            text=True,
            env=env,
            timeout=600.0,
        )
        if r.returncode != 0:
            raise ForwardReplayError(
                f"freegsnke_venv_forward_replay_failed:rc={r.returncode}:"
                f"{(r.stderr or r.stdout or '')[-500:]}"
            )
        with open(out_path, "rb") as f:
            return pickle.load(f)
