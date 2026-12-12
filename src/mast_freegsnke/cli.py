
from __future__ import annotations

import argparse
import json
import traceback
import importlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from .availability import check_groups
from .batch import run_shot_batch
from .shot_suitability import (
    EXIT_UNSUITABLE,
    assess_shot_suitability,
    format_unsuitable_message,
)
from .config import AppConfig, run_dir_for_shot
from .console_io import console_print
from .contracts_status import contract_metrics_status_line
from .download import BulkDownloader
from .exit_codes import EXIT_DEGRADED, run_exit_for_manifest
from .mastapp import MastAppClient
from .pipeline import ShotPipeline
from .probe_geometry import build_geometry_from_machine_dir, write_geometry_templates, smoke_test_geometry
from .diagnostic_contracts import load_contracts, validate_contracts
from .coil_map import load_coil_map, validate_coil_map
from .machine_authority import machine_authority_from_dir, snapshot_machine_authority
from .reviewer_pack import build_reviewer_pack
from .robustness.orchestrator import robustness_run
from .robustness.reviewer_pack import build_robustness_reviewer_pack
from .corpus.corpus_build import build_corpus
from .corpus.atlas import build_atlas
from .corpus.compare import compare_atlases
from .corpus.regression_guard import regression_guard
from .physics_audit.schema import PhysicsAuditConfig
from .physics_audit.audit import run_physics_audit
from .physics_audit.pack import build_physics_audit_pack
from .physics_audit.plots import make_plots as make_physics_plots
from .corpus.closure_atlas import build_closure_atlas
from .model_form.schema import ModelFormConfig
from .model_form.mfe import run_model_form_audit
from .model_form.splits import generate_cv_splits
from .model_form.forward import run_forward_checks
from .model_form.pack import build_consistency_triangle_pack
from .replay.replayer import replay_run
from .replay.nondeterminism import nondeterminism_check
from .forensics.compare import forensic_compare



def _has(pkg: str) -> bool:
    return importlib.util.find_spec(pkg) is not None


def _opt_float(x: Optional[str]) -> Optional[float]:
    if x is None:
        return None
    return float(x)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="mast-freegsnke",
        description="MAST shot -> download -> generate FreeGSNKE scripts",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="Check environment prerequisites")
    d.add_argument("--config", type=str, required=True)

    c = sub.add_parser("check", help="Check availability of required Level-2 groups (no download)")
    c.add_argument("--shot", type=int, required=True)
    c.add_argument("--config", type=str, required=True)

    prev = sub.add_parser(
        "preview",
        help="Offline execution preview: RUN/SOFT_SKIP/BLOCKED forecast from declared authorities (no network, no solve)",
    )
    prev.add_argument("--shot", type=int, required=True)
    prev.add_argument("--config", type=str, default="configs/default.json")

    coh = sub.add_parser(
        "cohort",
        help="Cohort validation study: aggregate measured FreeGSNKE-vs-EFIT++ disagreement across local runs",
    )
    coh.add_argument("--config", type=str, default="configs/default.json")
    coh.add_argument(
        "--runs-dir",
        type=str,
        default=None,
        help="Runs directory to scan (default: config runs_dir, e.g. SHOT)",
    )
    coh.add_argument(
        "--out",
        type=str,
        default=None,
        help="Report path (default: <runs-dir>/cohort_validation_report.json)",
    )
    coh.add_argument(
        "--emit-thresholds",
        type=str,
        default=None,
        metavar="PATH",
        help="Activate this cohort as declared cohort_thresholds for the preflight screen",
    )
    coh.add_argument(
        "--min-shots",
        type=int,
        default=10,
        help="Activation floor recorded in the thresholds file (default 10)",
    )
    coh.add_argument(
        "--allow-small-cohort",
        action="store_true",
        help="Override the activation floor (the override is recorded in the file)",
    )

    wcmd = sub.add_parser("window", help="Infer formed-plasma time window from run inputs")
    wcmd.add_argument("--shot", type=int, required=True)
    wcmd.add_argument("--config", type=str, required=True)

    qcmd = sub.add_parser("windowqc", help="Compute QC diagnostics for inferred time window (requires prior run)")
    qcmd.add_argument("--shot", type=int, required=True)
    qcmd.add_argument("--config", type=str, required=True)

    kcmd = sub.add_parser("consensus", help="Compute multi-signal time window consensus (requires prior run inputs)")
    kcmd.add_argument("--shot", type=int, required=True)
    kcmd.add_argument("--config", type=str, required=True)

    gtmpl = sub.add_parser("geom-template", help="Write probe geometry template files into a machine directory")
    gtmpl.add_argument("--machine", type=str, required=True)

    gval = sub.add_parser("geom-validate", help="Validate probe geometry resolution from a machine directory")
    gval.add_argument("--machine", type=str, required=True)

    gsmk = sub.add_parser("geom-smoke", help="Run a lightweight synthetic diagnostics smoke test on resolved probe geometry")
    gsmk.add_argument("--machine", type=str, required=True)

    cv = sub.add_parser("contracts-validate", help="Validate diagnostic contracts JSON")
    cv.add_argument("--contracts", type=str, required=True)
    cv.add_argument("--require-files", action="store_true", help="Require that referenced CSV files exist")

    mv = sub.add_parser("coilmap-validate", help="Validate PF/coil mapping JSON")
    mv.add_argument("--coil-map", type=str, required=True)


    mav = sub.add_parser("machine-validate", help="Validate and (optionally) snapshot machine authority directory")
    mav.add_argument("--machine-authority", type=str, required=True)
    mav.add_argument("--snapshot-to", type=str, default=None, help="If set, copy authority into this run directory's machine_authority_snapshot/")

    rp = sub.add_parser("reviewer-pack", help="Build a self-contained reviewer pack for a completed run")

    rr = sub.add_parser("robustness-run", help="Run v4 multi-window robustness (DOE + stability) inside an existing run directory")
    rr.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")
    rr.add_argument("--policy", type=str, default="maximin", help="Robust selection policy: maximin|quantile75")
    rr.add_argument("--green", type=float, default=0.05, help="GREEN relative degradation threshold")
    rr.add_argument("--yellow", type=float, default=0.15, help="YELLOW relative degradation threshold")
    rr.add_argument("--allow-sign-toggle", action="store_true", help="Enable explicit sign-toggle perturbation scenarios (default off)")

    rp2 = sub.add_parser("robustness-pack", help="Build robustness reviewer pack (requires prior robustness-run)")
    rp2.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")
    rp2.add_argument("--out", type=str, default=None, help="Optional output directory (defaults to <run>/robustness_v4/ROBUSTNESS_REVIEWER_PACK)")


    pa = sub.add_parser("physics-audit-run", help="Run v6 physics-consistency audit inside an existing run directory (requires robustness_v4)")
    pa.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")
    pa.add_argument("--primary-metric", type=str, default="score_total", help="Primary metric key from robust choice (default score_total)")
    pa.add_argument("--green", type=float, default=0.05, help="PHYSICS-GREEN threshold for normalized violation")
    pa.add_argument("--yellow", type=float, default=0.15, help="PHYSICS-YELLOW threshold for normalized violation")
    pa.add_argument("--plots", action="store_true", help="Generate deterministic physics-audit plots + hashed manifest")

    pp = sub.add_parser("physics-audit-pack", help="Build physics-audit reviewer pack (requires prior physics-audit-run)")
    pp.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")

    ca = sub.add_parser("closure-atlas-build", help="Build a corpus-level closure atlas from physics-audit outputs (v6)")
    ca.add_argument("--corpus", type=str, required=True, help="Corpus directory produced by corpus-build")
    ca.add_argument("--out", type=str, default=None, help="Optional output directory (default <corpus>/atlas/closure_atlas)")


    fc = sub.add_parser("forward-check-run", help="Run deterministic forward checks (v7) using existing scenario outputs")
    fc.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")
    fc.add_argument("--primary-metric", type=str, default="score_total", help="Metric key to evaluate (default score_total)")

    mf = sub.add_parser("model-form-run", help="Run model-form audit: deterministic CV splits + forward checks + MFE tier (v7)")
    mf.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")
    mf.add_argument("--primary-metric", type=str, default="score_total", help="Metric key to evaluate (default score_total)")
    mf.add_argument("--green", type=float, default=0.05, help="MFE-GREEN threshold for worst relative degradation")
    mf.add_argument("--yellow", type=float, default=0.15, help="MFE-YELLOW threshold for worst relative degradation")
    mf.add_argument("--max-splits", type=int, default=64, help="Maximum number of deterministic CV splits")

    cp = sub.add_parser("consistency-pack", help="Build Consistency Triangle reviewer pack (robustness + physics + model-form)")
    cp.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")


    rr = sub.add_parser("replay-run", help="Verify run/pack artifacts against their declared hashes (v8)")
    rr.add_argument("--target", type=str, required=True, help="Run directory or exported pack directory")
    rr.add_argument("--mode", type=str, default="strict", choices=["strict","relaxed"], help="Env closure mode")

    fp = sub.add_parser("forensic-compare", help="Forensic compare two runs/packs (v8)")
    fp.add_argument("--A", type=str, required=True, help="Run or pack path A")
    fp.add_argument("--B", type=str, required=True, help="Run or pack path B")
    fp.add_argument("--out", type=str, default=None, help="Optional output directory (default ./forensics)")

    nd = sub.add_parser("nondeterminism-check", help="Check replay hashing stability N times (v8)")
    nd.add_argument("--target", type=str, required=True, help="Run directory or pack directory")
    nd.add_argument("--n", type=int, default=3, help="Number of repeats (>=2)")
    rp.add_argument("--run", type=str, required=True, help="Run directory, e.g. SHOTS/30201")
    rp.add_argument("--out", type=str, default=None, help="Optional output directory (defaults to <run>/REVIEWER_PACK)")

    
    cb = sub.add_parser("corpus-build", help="Build a deterministic corpus index from completed run directories (v5)")
    cb.add_argument("--runs", type=str, nargs="+", required=True, help="One or more run directories, e.g. SHOTS/30201")
    cb.add_argument("--out", type=str, required=True, help="Output directory for corpus artifacts")
    cb.add_argument("--robustness-subdir", type=str, default="robustness_v4", help="Robustness artifact directory name inside each run (default robustness_v4)")

    ab = sub.add_parser("atlas-build", help="Build a cross-shot robustness atlas from a corpus (v5)")
    ab.add_argument("--corpus", type=str, required=True, help="Corpus directory produced by corpus-build")
    ab.add_argument("--out", type=str, default=None, help="Optional atlas output directory (default <corpus>/atlas)")

    cr = sub.add_parser("compare-run", help="Compare two atlas directories (A/B) and produce certified deltas (v5)")
    cr.add_argument("--A", type=str, required=True, help="Atlas directory A (contains atlas_metrics.csv)")
    cr.add_argument("--B", type=str, required=True, help="Atlas directory B (contains atlas_metrics.csv)")
    cr.add_argument("--out", type=str, required=True, help="Output directory for comparator artifacts")

    rg = sub.add_parser("regression-guard", help="Apply deterministic regression guard to a compare-run output (v5)")
    rg.add_argument("--delta", type=str, required=True, help="Path to delta_scorecards.json from compare-run")
    rg.add_argument("--out", type=str, required=True, help="Output path for regression_guard.json")
    rg.add_argument("--max-red-increase", type=int, default=0, help="Maximum allowed increase in RED tier count (default 0)")
    rg.add_argument("--max-median-degradation-increase", type=float, default=0.0, help="Maximum allowed increase in median relative degradation (default 0.0)")
    rg.add_argument("--max-physics-red-increase", type=int, default=0, help="Maximum allowed increase in PHYSICS-RED tier count (default 0)")
    rg.add_argument("--max-physics-median-violation-increase", type=float, default=0.0, help="Maximum allowed increase in median physics max-violation (default 0.0)")
    rg.add_argument("--max-mfe-red-increase", type=int, default=0, help="Maximum allowed increase in MFE-RED tier count (default 0)")
    rg.add_argument("--max-mfe-median-worst-rel-deg-increase", type=float, default=0.0, help="Maximum allowed increase in median MFE worst-relative-degradation (default 0.0)")

    ui = sub.add_parser(
        "ui",
        help="Launch shot-only Dash UI (run + browse SHOT/<N>); requires pip install -e '.[ui]'",
    )
    ui.add_argument("--port", type=int, default=8050)
    ui.add_argument("--host", type=str, default="127.0.0.1")
    ui.add_argument("--runs-dir", type=str, default=None, help="Override runs dir (default: config runs_dir or SHOT)")
    ui.add_argument("--config", type=str, default="configs/default.json")
    ui.add_argument("--debug", action="store_true")
    ui.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not auto-open the system browser",
    )

    r = sub.add_parser("run", help="Run pipeline for one shot (--shot) or a batch (--shots)")
    r.add_argument("--shot", type=int, default=None, help="Single MAST shot number")
    r.add_argument("--shots", type=int, nargs="+", default=None, help="Multiple MAST shot numbers (batch; worst exit code)")
    r.add_argument("--config", type=str, required=True)
    r.add_argument(
        "--machine",
        type=str,
        default=None,
        help="Machine/authority directory (optional if config.machine_authority_dir is set)",
    )
    r.add_argument("--tstart", type=float, default=None, help="Deterministic window override start time [s]")
    r.add_argument("--tend", type=float, default=None, help="Deterministic window override end time [s]")
    r.add_argument("--execute-freegsnke", action="store_true", help="Execute generated FreeGSNKE scripts (requires freegsnke in selected python)")
    r.add_argument("--freegsnke-mode", type=str, default=None, help="Override config freegsnke_run_mode: none|inverse|forward|both")
    r.add_argument("--freegsnke-python", type=str, default=None, help="Override config freegsnke_python (path to python exe in FreeGSNKE env)")
    r.add_argument("--contracts", type=str, default=None, help="Override config diagnostic_contracts_path")
    r.add_argument("--coil-map", type=str, default=None, help="Override config coil_map_path")
    r.add_argument("--enable-contract-metrics", action="store_true", help="Enable contract-driven synthetic extraction and residual scoring")
    r.add_argument(
        "--export-torax-geometry",
        action="store_true",
        help="ADR-001: enable optional FreeGSNKE→TORAX GEQDSK export (requires torax_geometry_export_authority_path)",
    )
    r.add_argument(
        "--no-export-torax-geometry",
        action="store_true",
        help="Disable ADR-001 FreeGSNKE→TORAX GEQDSK export for this run",
    )
    r.add_argument(
        "--compare-efit-archive",
        action="store_true",
        help="ADR-002: compare FreeGSNKE to FAIR-MAST EFIT++ equilibrium archive",
    )
    r.add_argument(
        "--no-compare-efit-archive",
        action="store_true",
        help="Disable ADR-002 FAIR-MAST EFIT++ compare stage",
    )
    r.add_argument(
        "--execute-gsfit",
        action="store_true",
        help="ADR-006: enable GSFit live peer stage (soft-skips while awaiting_authority)",
    )
    r.add_argument(
        "--no-execute-gsfit",
        action="store_true",
        help="Disable ADR-006 GSFit live peer stage",
    )

    plan = sub.add_parser(
        "plan",
        help="Re-run GSPulse-method planner only on an existing SHOT/<N>/ (after R/L or ρ edits)",
    )
    plan.add_argument("--shot", type=int, required=True)
    plan.add_argument("--config", type=str, required=True)

    cert = sub.add_parser(
        "certify",
        help="Reviewer-grade certify for SHOT/<N> (reviewer-pack + replay -> CERTIFY_REPORT.json)",
    )
    cert.add_argument("--config", type=str, default="configs/default.json")
    cert.add_argument("--shot", type=int, default=None, help="Shot number under runs_dir")
    cert.add_argument("--run", type=str, default=None, help="Run directory, e.g. SHOT/30201")
    cert.add_argument("--skip-replay", action="store_true")
    cert.add_argument("--skip-reviewer-pack", action="store_true")

    mrb = sub.add_parser(
        "machine-rebuild",
        help="Rebuild classic MAST FreeGSNKE pickles from FAIR-MAST shot cache",
    )
    mrb.add_argument("--config", type=str, default="configs/default.json")
    mrb.add_argument("--shot", type=int, default=30201)
    mrb.add_argument("--shot-cache", type=str, default=None)
    mrb.add_argument("--out", type=str, default=None)
    mrb.add_argument("--force", action="store_true")
    mrb.add_argument("--validate-tokamak", action="store_true")

    args = ap.parse_args(argv)

    cfg = None
    templates_dir = Path(__file__).resolve().parents[2] / "templates"
    if hasattr(args, "config") and getattr(args, "config") is not None:
        cfg = AppConfig.load(Path(args.config))

    if args.cmd == "ui":
        runs = args.runs_dir
        if runs is None:
            runs = cfg.runs_dir if cfg is not None else "SHOT"
        try:
            from mast_freegsnke_ui.app import run_server
        except ImportError as e:
            print(
                "[FAIL] UI package/deps not available. Install with:\n"
                '  python -m pip install -e ".[ui]"\n'
                f"Detail: {e}"
            )
            return 1
        run_server(
            repo_root=Path(__file__).resolve().parents[2],
            runs_dir=Path(runs),
            config_path=Path(args.config),
            host=str(args.host),
            port=int(args.port),
            debug=bool(args.debug),
            open_browser=not bool(args.no_browser),
        )
        return 0

    if args.cmd == "doctor":
        ok = True
        from .util import resolve_s5cmd_path

        s5 = resolve_s5cmd_path(cfg.s5cmd_path, Path.cwd())
        if Path(s5).is_file() or shutil.which(s5):
            print(f"[OK] s5cmd: {s5}")
            object.__setattr__(cfg, "s5cmd_path", s5)
        else:
            print(f"[FAIL] s5cmd not found: {cfg.s5cmd_path} (also checked tools/s5cmd.exe)")
            ok = False

        if not cfg.level2_s3_prefix or "CHANGE_ME" in cfg.level2_s3_prefix:
            print("[FAIL] level2_s3_prefix not set in config.json")
            ok = False
        else:
            print("[OK] level2_s3_prefix set")

        if cfg.s3_endpoint_url:
            print(f"[OK] s3_endpoint_url: {cfg.s3_endpoint_url}")
        else:
            print("[WARN] s3_endpoint_url not set")

        # Machine authority
        ma_dir = None
        if cfg.machine_authority_dir:
            ma_dir = Path(cfg.machine_authority_dir)
            if not ma_dir.is_absolute():
                ma_dir = (Path.cwd() / ma_dir).resolve()
        if ma_dir is None or not ma_dir.exists():
            msg = "[FAIL]" if cfg.require_machine_authority else "[WARN]"
            print(f"{msg} machine_authority_dir missing: {cfg.machine_authority_dir}")
            if cfg.require_machine_authority:
                ok = False
        else:
            from .machine_authority import machine_authority_from_dir

            ma, rep = machine_authority_from_dir(ma_dir)
            if ma is None:
                print(f"[FAIL] machine authority invalid: {rep.get('errors')}")
                if cfg.require_machine_authority:
                    ok = False
            else:
                print(f"[OK] machine authority: {ma.manifest.get('authority_name')} v={ma.manifest.get('authority_version')}")
                # Classic MAST structural pickles (vs archived MAST-U-like).
                try:
                    from .classic_mast_machine import (
                        CLASSIC_CIRCUIT_ORDER,
                        load_active_circuit_keys,
                    )

                    keys = load_active_circuit_keys(ma_dir)
                    prov_path = ma_dir / "FREEGSNKE_MACHINE_PROVENANCE.json"
                    machine_label = "unknown"
                    if prov_path.exists():
                        import json as _json

                        prov = _json.loads(prov_path.read_text(encoding="utf-8"))
                        machine_label = str(prov.get("machine") or prov.get("source") or "")
                    divertorish = [
                        k
                        for k in keys
                        if k in {"D1", "D2", "D3", "Dp", "D5", "D6", "D7", "PX"}
                    ]
                    if keys == list(CLASSIC_CIRCUIT_ORDER) and not divertorish:
                        print(
                            f"[OK] FreeGSNKE machine: classic MAST circuits "
                            f"{', '.join(keys)} ({machine_label or 'classic_MAST'})"
                        )
                        from .honest_limits import honest_limits_status_lines

                        for line in honest_limits_status_lines(ma_dir):
                            print(line)
                    elif divertorish:
                        print(
                            "[FAIL] FreeGSNKE machine still has MAST-U divertor/PX circuits "
                            f"{divertorish}; rebuild with scripts/build_classic_mast_machine.py"
                        )
                        if cfg.require_machine_authority:
                            ok = False
                    elif keys:
                        print(
                            f"[WARN] FreeGSNKE active_coils keys {keys} "
                            f"(expected classic {list(CLASSIC_CIRCUIT_ORDER)})"
                        )
                    else:
                        print("[WARN] active_coils.pickle missing or unreadable")
                except Exception as e:
                    print(f"[WARN] classic machine check skipped: {type(e).__name__}: {e}")

        # Coil map
        if cfg.coil_map_path:
            cmp = Path(cfg.coil_map_path)
            if not cmp.is_absolute():
                cmp = (Path.cwd() / cmp).resolve()
            if not cmp.exists():
                print(f"[FAIL] coil_map_path not found: {cmp}")
                ok = False
            else:
                cm = load_coil_map(cmp)
                crep = validate_coil_map(cm)
                if not crep.get("ok"):
                    print(f"[FAIL] coil_map invalid: {crep.get('errors')}")
                    ok = False
                else:
                    print(f"[OK] coil_map: {crep.get('n')} mappings")
        elif cfg.execute_freegsnke:
            print("[FAIL] coil_map_path required when execute_freegsnke=true")
            ok = False
        else:
            print("[WARN] coil_map_path not set")

        # Voltage map (required when execute_evolutive)
        if cfg.voltage_map_path:
            from .voltage_map import load_voltage_map, validate_voltage_map

            vmp = Path(cfg.voltage_map_path)
            if not vmp.is_absolute():
                vmp = (Path.cwd() / vmp).resolve()
            if not vmp.exists():
                print(f"[FAIL] voltage_map_path not found: {vmp}")
                ok = False
            else:
                from .voltage_map import voltage_map_drive_summary

                vm = load_voltage_map(vmp)
                vrep = validate_voltage_map(vm)
                if not vrep.get("ok"):
                    print(f"[FAIL] voltage_map invalid: {vrep.get('errors')}")
                    ok = False
                else:
                    drive = voltage_map_drive_summary(vm)
                    print(f"[OK] voltage_map: {drive['line']}")
        elif cfg.execute_evolutive:
            print("[FAIL] voltage_map_path required when execute_evolutive=true")
            ok = False
        else:
            print("[WARN] voltage_map_path not set")

        # Evolutive authority (required when execute_evolutive)
        if cfg.evolutive_authority_path:
            from .evolutive_authority import load_evolutive_authority

            eap = Path(cfg.evolutive_authority_path)
            if not eap.is_absolute():
                eap = (Path.cwd() / eap).resolve()
            if not eap.exists():
                print(f"[FAIL] evolutive_authority_path not found: {eap}")
                ok = False
            else:
                try:
                    ea = load_evolutive_authority(eap)
                    if ea.cover_window:
                        n_desc = (
                            f"cover_window max_steps={ea.max_steps}"
                            + (
                                f" (n_steps override={ea.n_steps})"
                                if ea.n_steps is not None
                                else ""
                            )
                        )
                    else:
                        n_desc = f"n_steps={ea.n_steps}"
                    print(
                        f"[OK] evolutive_authority: {n_desc} "
                        f"dt={ea.full_timestep_s}s linear_only={ea.linear_only} "
                        f"scale_paxis_with_ip={ea.scale_paxis_with_ip}"
                    )
                except Exception as e:
                    print(f"[FAIL] evolutive_authority invalid: {e}")
                    ok = False
        elif cfg.execute_evolutive:
            print("[FAIL] evolutive_authority_path required when execute_evolutive=true")
            ok = False
        else:
            print("[WARN] evolutive_authority_path not set")

        # ADR-004 profile trajectory policy (required when build_profile_trajectory)
        if cfg.build_profile_trajectory:
            from .profile_trajectory import load_profile_trajectory_policy

            ptp = Path(cfg.profile_trajectory_authority_path) if cfg.profile_trajectory_authority_path else None
            if ptp is None:
                print("[FAIL] profile_trajectory_authority_path required when build_profile_trajectory=true")
                ok = False
            else:
                if not ptp.is_absolute():
                    ptp = (Path.cwd() / ptp).resolve()
                if not ptp.exists():
                    print(f"[FAIL] profile_trajectory_authority_path not found: {ptp}")
                    ok = False
                else:
                    try:
                        pol = load_profile_trajectory_policy(ptp)
                        print(
                            f"[OK] profile_trajectory: enabled={pol.enabled} require={pol.require} "
                            f"fit_mode={pol.fit_mode} n_knots={pol.n_knots}"
                        )
                    except Exception as e:
                        print(f"[FAIL] profile_trajectory_authority invalid: {e}")
                        ok = False
        else:
            print("[INFO] build_profile_trajectory=false (ADR-004 stage off)")

        # ADR-004 Phase 2 planner (optional; hard-gated by coil_limits)
        if cfg.execute_planner:
            from .coil_limits import load_coil_limits, coil_limits_status_line
            from .planner import load_planner_authority

            for label, path_s, loader in (
                ("planner_authority", cfg.planner_authority_path, load_planner_authority),
                ("coil_limits_authority", cfg.coil_limits_authority_path, load_coil_limits),
            ):
                if not path_s:
                    print(f"[FAIL] {label} path required when execute_planner=true")
                    ok = False
                    continue
                pp = Path(path_s)
                if not pp.is_absolute():
                    pp = (Path.cwd() / pp).resolve()
                if not pp.exists():
                    print(f"[FAIL] {label} not found: {pp}")
                    ok = False
                    continue
                try:
                    auth = loader(pp)
                    if label == "coil_limits_authority":
                        print(coil_limits_status_line(auth))
                        if auth.awaiting:
                            print(
                                "[FAIL] coil_limits awaiting_authority — "
                                "populate cited Imax/Vmax or measured_peak_margin before execute_planner"
                            )
                            ok = False
                    else:
                        print(
                            f"[OK] planner_authority: enabled={auth.enabled} "
                            f"require={auth.require} out={auth.output_relpath}"
                        )
                        if not auth.enabled:
                            print(
                                "[FAIL] planner_authority.enabled=false while "
                                "execute_planner=true — enable authority or disable planner"
                            )
                            ok = False
                except Exception as e:
                    print(f"[FAIL] {label} invalid: {e}")
                    ok = False
            if cfg.circuit_dynamics_authority_path:
                from .circuit_dynamics_authority import load_circuit_dynamics_authority

                pp = Path(cfg.circuit_dynamics_authority_path)
                if not pp.is_absolute():
                    pp = (Path.cwd() / pp).resolve()
                try:
                    cd = load_circuit_dynamics_authority(pp)
                    print(
                        f"[OK] circuit_dynamics_authority: n={len(cd.circuits)} "
                        f"missing_policy={cd.missing_circuits_policy}"
                    )
                    if cd.awaiting:
                        print("[FAIL] circuit_dynamics_authority awaiting")
                        ok = False
                except Exception as e:
                    print(f"[FAIL] circuit_dynamics_authority invalid: {e}")
                    ok = False
        else:
            print("[INFO] execute_planner=false (ADR-004 Phase 2 off)")

        # Diagnostic calibration (optional; empty channels = awaiting)
        if cfg.diagnostic_calibration_path:
            from .diagnostic_calibration import (
                CalibrationError,
                load_diagnostic_calibration,
                validate_diagnostic_calibration,
                calibration_status_line,
            )

            calp = Path(cfg.diagnostic_calibration_path)
            if not calp.is_absolute():
                calp = (Path.cwd() / calp).resolve()
            if not calp.exists():
                print(f"[FAIL] diagnostic_calibration_path not found: {calp}")
                ok = False
            else:
                try:
                    cal = load_diagnostic_calibration(calp)
                    crep = validate_diagnostic_calibration(cal)
                    if not crep.get("ok"):
                        print(f"[FAIL] diagnostic_calibration invalid: {crep.get('errors')}")
                        ok = False
                    else:
                        print(
                            calibration_status_line(
                                path=cfg.diagnostic_calibration_path, cal=cal
                            )
                        )
                except CalibrationError as e:
                    print(f"[FAIL] diagnostic_calibration: {e}")
                    ok = False
        else:
            from .diagnostic_calibration import calibration_status_line

            print(calibration_status_line(path=None))

        # Passive resistivity (awaiting = empty FreeGSNKE passives; never invent resistivity)
        from .passive_resistivity import (
            PassiveResistivityError,
            load_passive_resistivity,
            passive_resistivity_status_line,
        )

        if cfg.passive_resistivity_path:
            prp = Path(cfg.passive_resistivity_path)
            if not prp.is_absolute():
                prp = (Path.cwd() / prp).resolve()
            if not prp.exists():
                print(f"[FAIL] passive_resistivity_path not found: {prp}")
                ok = False
            else:
                try:
                    pra = load_passive_resistivity(prp)
                    print(passive_resistivity_status_line(path=cfg.passive_resistivity_path, auth=pra))
                except PassiveResistivityError as e:
                    print(f"[FAIL] passive_resistivity: {e}")
                    ok = False
        else:
            print(passive_resistivity_status_line(path=None))

        if cfg.optional_groups:
            from .honest_limits import optional_group_audit_line

            print(
                f"[OK] optional_groups configured: {', '.join(cfg.optional_groups)} "
                "(best-effort audit download; missing is non-blocking)"
            )
            print(optional_group_audit_line(None, group=str(cfg.optional_groups[0])))
        else:
            print("[INFO] optional_groups empty (set e.g. pf_passive for audit download)")

        if cfg.rebuild_machine_authority:
            print(
                "[OK] rebuild_machine_authority=true "
                "(classic pickles refresh when wall/pf_active fingerprints change)"
            )
        else:
            print("[WARN] rebuild_machine_authority=false (machine pickles will not auto-sync)")

        # FreeGSNKE python
        if cfg.execute_freegsnke:
            from .freegsnke_runner import resolve_freegsnke_python

            exe = resolve_freegsnke_python(cfg.freegsnke_python, Path.cwd())
            fp = Path(exe)
            if cfg.freegsnke_python and not fp.exists():
                print(f"[FAIL] freegsnke_python not found: {cfg.freegsnke_python} (resolved: {fp})")
                ok = False
            else:
                try:
                    chk = subprocess.run(
                        [exe, "-c", "import freegsnke; print(getattr(freegsnke,'__version__','ok'))"],
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                    if chk.returncode == 0:
                        print(f"[OK] freegsnke in {exe}: {chk.stdout.strip()}")
                    else:
                        print(f"[FAIL] freegsnke not importable in {exe}: {chk.stderr.strip()[:200]}")
                        ok = False
                except Exception as e:
                    print(f"[FAIL] freegsnke check error: {e}")
                    ok = False

        if _has("xarray") and _has("pandas") and _has("zarr") and _has("numpy"):
            print("[OK] zarr stack installed (FAIR-MAST extract enabled)")
        else:
            need = bool(cfg.execute_freegsnke or cfg.execute_evolutive)
            msg = "[FAIL]" if need else "[WARN]"
            print(
                f"{msg} zarr stack missing (xarray/pandas/zarr/numpy). "
                "Install: pip install -e '.[zarr]'"
            )
            if need:
                print(
                    "[HINT] Shot-only run requires extract; zarr extras are required "
                    "when execute_freegsnke/execute_evolutive is true."
                )
                ok = False

        if cfg.enable_contract_metrics and cfg.diagnostic_contracts_path:
            cp = Path(cfg.diagnostic_contracts_path)
            if not cp.is_absolute():
                cp = (Path.cwd() / cp).resolve()
            if not cp.is_file():
                print(f"[FAIL] diagnostic_contracts_path missing: {cfg.diagnostic_contracts_path}")
                ok = False
            else:
                try:
                    from .diagnostic_contracts import load_contracts, validate_contracts

                    crep = validate_contracts(load_contracts(cp), require_files=False)
                    if crep.get("ok"):
                        print(f"[OK] diagnostic_contracts: {cp.name}")
                    else:
                        print(f"[FAIL] diagnostic_contracts invalid: {crep.get('errors')}")
                        ok = False
                except Exception as e:
                    print(f"[FAIL] diagnostic_contracts load error: {e}")
                    ok = False

        return 0 if ok else 2


    if args.cmd == "corpus-build":
        out = build_corpus(
            run_dirs=[Path(p) for p in args.runs],
            out_dir=Path(args.out),
            robustness_subdir=args.robustness_subdir,
        )
        print(str(out))
        return 0

    if args.cmd == "atlas-build":
        out = build_atlas(corpus_dir=Path(args.corpus), out_dir=Path(args.out) if args.out else None)
        print(str(out))
        return 0

    if args.cmd == "compare-run":
        out = compare_atlases(atlas_a=Path(args.A), atlas_b=Path(args.B), out_dir=Path(args.out))
        print(str(out))
        return 0

    if args.cmd == "regression-guard":
        out = regression_guard(
            delta_scorecards_path=Path(args.delta),
            out_path=Path(args.out),
            max_red_increase=args.max_red_increase,
            max_median_degradation_increase=args.max_median_degradation_increase,
        )
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0 if out.get("ok") else 6

    if args.cmd == "preview":
        from .execution_preview import build_execution_preview, format_execution_preview

        plan = build_execution_preview(cfg, int(args.shot), cwd=Path.cwd())
        print(format_execution_preview(plan))
        return 0

    if args.cmd == "cohort":
        from .cohort_validation import (
            CohortError,
            build_cohort_report,
            discover_cohort_runs,
            emit_cohort_thresholds,
            format_cohort_report,
            load_shot_metrics,
            write_cohort_report,
        )

        runs_dir = Path(args.runs_dir) if args.runs_dir else Path(cfg.runs_dir)
        entries = discover_cohort_runs(runs_dir)
        metrics = []
        skipped = []
        for e in entries:
            try:
                metrics.append(load_shot_metrics(e["run_dir"], shot=e["shot"]))
            except CohortError as ex:
                skipped.append({"shot": e["shot"], "reason": str(ex)})
        report = build_cohort_report(metrics, runs_dir=runs_dir, skipped=skipped)
        out_path = (
            Path(args.out) if args.out else runs_dir / "cohort_validation_report.json"
        )
        write_cohort_report(report, out_path)
        print(format_cohort_report(report))
        print(f"[OK] cohort report: {out_path}")
        if args.emit_thresholds:
            try:
                p = emit_cohort_thresholds(
                    report,
                    Path(args.emit_thresholds),
                    source_report=out_path,
                    min_shots=int(args.min_shots),
                    allow_small_cohort=bool(args.allow_small_cohort),
                )
            except CohortError as ex:
                print(f"[FAIL] {ex}")
                return 2
            print(f"[OK] cohort thresholds activated: {p} (the screen now cites this file)")
        return 0

    if args.cmd == "check":
        client = MastAppClient(base_url=cfg.mastapp_base_url)
        if not client.shot_exists(args.shot):
            print(f"[FAIL] Shot {args.shot} not available via MastApp REST at {cfg.mastapp_base_url}")
            return 3

        dl = BulkDownloader(
            s5cmd_path=cfg.s5cmd_path,
            level2_s3_prefix=cfg.level2_s3_prefix,
            layout_patterns=cfg.s3_layout_patterns,
            s3_endpoint_url=cfg.s3_endpoint_url,
            s3_no_sign_request=cfg.s3_no_sign_request,
            timeout_s=cfg.s5cmd_timeout_s,
        )
        avail = check_groups(shot=args.shot, groups=cfg.required_groups, discover=dl.discover_group_path)

        ok = True
        for g, v in avail.items():
            if v.exists:
                print(f"[OK] {g}: {v.s3_path}")
            else:
                print(f"[MISSING] {g}: {v.error}")
                ok = False
        return 0 if ok else 4

    if args.cmd == "window":
        from .util import write_json
        from .windowing import infer_time_window

        run_inputs = run_dir_for_shot(cfg, args.shot) / "inputs"
        if not run_inputs.exists():
            print(f"[FAIL] Missing run inputs folder: {run_inputs}. Run pipeline first.")
            return 5
        try:
            tw = infer_time_window(inputs_dir=run_inputs, formed_frac=cfg.formed_plasma_frac)
            write_json(run_inputs / "window.json", tw.__dict__)
            print(f"[OK] window: {tw.t_start} .. {tw.t_end} (source={tw.source}, signal={tw.signal_column})")
            return 0
        except Exception as e:
            print(f"[FAIL] window inference error: {e}")
            return 6

    if args.cmd == "windowqc":
        from .util import write_json
        from .windowing import infer_time_window
        from .window_quality import evaluate_time_window, format_diagnostics

        run_inputs = run_dir_for_shot(cfg, args.shot) / "inputs"
        if not run_inputs.exists():
            print(f"[FAIL] Missing run inputs folder: {run_inputs}. Run pipeline first.")
            return 7
        try:
            tw = infer_time_window(inputs_dir=run_inputs, formed_frac=cfg.formed_plasma_frac)
            write_json(run_inputs / "window.json", tw.__dict__)
            diag = evaluate_time_window(inputs_dir=run_inputs, tw=tw)
            write_json(run_inputs / "window_diagnostics.json", diag.__dict__)
            (run_inputs / "WINDOW_QC_REPORT.txt").write_text(format_diagnostics(diag))
            print(f"[OK] QC confidence={diag.confidence} flags={diag.flags}")
            return 0
        except Exception as e:
            print(f"[FAIL] windowqc error: {e}")
            return 8

    
    if args.cmd == "geom-template":
        try:
            out = write_geometry_templates(Path(args.machine))
            print("[OK] wrote geometry templates:")
            for k, v in out.items():
                print(f"  - {k}: {v}")
            return 0
        except Exception as e:
            print(f"[FAIL] geom-template error: {e}")
            return 30

    if args.cmd == "geom-validate":
        try:
            geom, rep = build_geometry_from_machine_dir(Path(args.machine))
            # Always print report summary
            print(f"[INFO] geometry status={rep.get('status')} source={rep.get('source')}")
            if geom is None:
                print("[FAIL] geometry not resolved/valid. See errors:")
                for er in rep.get("errors", []):
                    print(f"  - {er}")
                return 31
            print(f"[OK] geometry resolved: n_flux_loops={len(geom.flux_loops)} n_pickup_coils={len(geom.pickup_coils)}")
            return 0
        except Exception as e:
            print(f"[FAIL] geom-validate error: {e}")
            return 32

    if args.cmd == "geom-smoke":
        try:
            geom, rep = build_geometry_from_machine_dir(Path(args.machine))
            if geom is None:
                print(f"[FAIL] geometry not resolved/valid (status={rep.get('status')}).")
                for er in rep.get("errors", []):
                    print(f"  - {er}")
                return 33
            srep = smoke_test_geometry(geom)
            print(f"[INFO] smoke status={srep.get('status')}")
            if srep.get("errors"):
                print("[FAIL] smoke errors:")
                for er in srep["errors"]:
                    print(f"  - {er}")
                return 34
            print("[OK] smoke test passed.")
            return 0
        except Exception as e:
            print(f"[FAIL] geom-smoke error: {e}")
            return 35

    if args.cmd == "contracts-validate":
        try:
            contracts = load_contracts(Path(args.contracts), base_dir=Path(args.contracts).parent)
            rep = validate_contracts(contracts, require_files=bool(args.require_files))
            print(f"[INFO] contracts ok={rep.get('ok')} n={rep.get('n_contracts')}")
            if not rep.get("ok", False):
                for er in rep.get("errors", []):
                    print(f"  - {er}")
                return 40
            return 0
        except Exception as e:
            print(f"[FAIL] contracts-validate error: {e}")
            return 41
    
    if args.cmd == "coilmap-validate":
        try:
            cm = load_coil_map(Path(args.coil_map))
            rep = validate_coil_map(cm)
            print(f"[INFO] coil_map ok={rep.get('ok')} n={rep.get('n')}")
            if not rep.get("ok", False):
                for er in rep.get("errors", []):
                    print(f"  - {er}")
                return 42
            return 0
        except Exception as e:
            print(f"[FAIL] coilmap-validate error: {e}")
            return 43
    
    if args.cmd == "machine-validate":
        try:
            ma_root = Path(args.machine_authority)
            ma, rep = machine_authority_from_dir(ma_root)
            print(f"[INFO] machine_authority ok={rep.get('ok')} root={rep.get('root')}")
            if ma is None:
                for er in rep.get("errors", []):
                    print(f"  - {er}")
                return 44
            if args.snapshot_to:
                run_dir = Path(args.snapshot_to)
                snap = snapshot_machine_authority(ma, run_dir=run_dir)
                print(f"[OK] snapshot written to: {run_dir / 'machine_authority_snapshot'}")
                print(f"      authority={snap.get('authority_name')} version={snap.get('authority_version')}")
            return 0
        except Exception as e:
            print(f"[FAIL] machine-validate error: {e}")
            return 45
    
    if args.cmd == "reviewer-pack":
        try:
            run_dir = Path(args.run)
            out_dir = Path(args.out) if args.out else None
            rep = build_reviewer_pack(run_dir=run_dir, out_dir=out_dir)
            print(f"[OK] reviewer pack: {rep.get('out_dir')}")
            if rep.get("missing"):
                print("[WARN] missing items:")
                for m in rep["missing"]:
                    print(f"  - {m}")
            return 0

        except Exception as e:
            print(f"[FAIL] reviewer-pack error: {e}")
            return 46


    if args.cmd == "robustness-run":
        out_root = robustness_run(
            run_dir=Path(args.run),
            policy=str(args.policy),
            green=float(args.green),
            yellow=float(args.yellow),
            allow_sign_toggle=bool(args.allow_sign_toggle),
        )
        print(json.dumps({"ok": True, "robustness_dir": str(out_root)}, indent=2))
        return 0

    if args.cmd == "robustness-pack":
        out = build_robustness_reviewer_pack(
            run_dir=Path(args.run),
            out_dir=Path(args.out) if args.out else None,
        )
        print(json.dumps({"ok": True, "robustness_pack": str(out)}, indent=2))
        return 0

    if args.cmd == "consensus":
        from .util import write_json
        from .window_consensus import infer_consensus_window

        run_inputs = run_dir_for_shot(cfg, args.shot) / "inputs"
        if not run_inputs.exists():
            print(f"[FAIL] Missing run inputs folder: {run_inputs}. Run pipeline first.")
            return 9
        try:
            cw = infer_consensus_window(inputs_dir=run_inputs, formed_frac=cfg.formed_plasma_frac)
            write_json(run_inputs / "window_consensus.json", cw.__dict__)
            print(f"[OK] consensus: {cw.t_start} .. {cw.t_end} (frac_agree={cw.frac_sources_agree}, sources={cw.sources_used})")
            return 0
        except Exception as e:
            print(f"[FAIL] consensus error: {e}")
            return 10


    elif args.cmd == "physics-audit-run":
        run_dir = Path(args.run).resolve()
        cfg_pa = PhysicsAuditConfig(
            physics_green=float(args.green),
            physics_yellow=float(args.yellow),
            primary_metric=str(args.primary_metric),
            zero_timestamp_mode=True,
        )
        sc = run_physics_audit(run_dir, cfg_pa)
        # optional plots
        phys_dir = run_dir / "robustness_v4" / "physics_audit"
        if args.plots:
            make_physics_plots(phys_dir)
        print(f"[OK] physics audit tier: {sc.tier}  max_violation={sc.max_violation}")
        return 0

    elif args.cmd == "physics-audit-pack":
        run_dir = Path(args.run).resolve()
        pack_dir = build_physics_audit_pack(run_dir)
        print(f"[OK] physics audit pack: {pack_dir}")
        return 0

    elif args.cmd == "closure-atlas-build":
        corpus_dir = Path(args.corpus).resolve()
        out_dir = Path(args.out).resolve() if args.out is not None else None
        out = build_closure_atlas(corpus_dir, out=out_dir)
        print(f"[OK] closure atlas: {out}")
        return 0


    elif args.cmd == "forward-check-run":
        run_dir = Path(args.run).resolve()
        splits = generate_cv_splits(run_dir, max_splits=64)
        df = run_forward_checks(run_dir, splits, primary_metric=str(args.primary_metric))
        out_dir = run_dir / "robustness_v4" / "model_form"
        out_dir.mkdir(parents=True, exist_ok=True)
        df.to_csv(out_dir / "forward_checks.csv", index=False)
        (out_dir / "cv_splits.json").write_text(json.dumps({"schema_version":"v7.0.0","splits":[s.to_dict() for s in splits]}, indent=2, sort_keys=True))
        print(f"[OK] forward checks written: {out_dir}")
        return 0

    elif args.cmd == "model-form-run":
        run_dir = Path(args.run).resolve()
        cfg_mf = ModelFormConfig(
            mfe_green=float(args.green),
            mfe_yellow=float(args.yellow),
            primary_metric=str(args.primary_metric),
            max_splits=int(args.max_splits),
            zero_timestamp_mode=True,
        )
        sc = run_model_form_audit(run_dir, cfg_mf)
        print(f"[OK] model-form tier: {sc.tier}  worst_relative_degradation={sc.worst_relative_degradation}")
        return 0

    elif args.cmd == "consistency-pack":
        run_dir = Path(args.run).resolve()
        pack = build_consistency_triangle_pack(run_dir)
        print(f"[OK] consistency triangle pack: {pack}")
        return 0


    elif args.cmd == "replay-run":
        target = Path(args.target).resolve()
        rep = replay_run(target, mode=str(args.mode))
        print(f"[OK] replay ok={rep.ok} missing={rep.n_missing} mismatch={rep.n_mismatch} env_match={rep.env_match}")
        return 0 if rep.ok else 12

    elif args.cmd == "forensic-compare":
        A = Path(args.A).resolve()
        B = Path(args.B).resolve()
        out = Path(args.out).resolve() if args.out is not None else (Path.cwd() / "forensics")
        delta = forensic_compare(A, B, out_dir=out)
        print(f"[OK] forensic ok={delta.ok} divergence_class={delta.divergence_class} out={out}")
        return 0 if delta.ok else 13

    elif args.cmd == "nondeterminism-check":
        target = Path(args.target).resolve()
        rep = nondeterminism_check(target, n=int(args.n))
        print(f"[OK] nondeterminism ok={rep.ok} hashes={rep.run_hashes}")
        return 0 if rep.ok else 14

    if args.cmd == "certify":
        from .certify import certify_from_cli_args

        if cfg is None:
            cfg = AppConfig.load(Path(args.config))
        try:
            report = certify_from_cli_args(
                run=args.run,
                shot=args.shot,
                runs_dir=str(cfg.runs_dir),
                skip_replay=bool(args.skip_replay),
                skip_reviewer_pack=bool(args.skip_reviewer_pack),
            )
        except ValueError as e:
            print(f"[FAIL] {e}")
            return 2
        print(json.dumps(report, indent=2, sort_keys=True))
        print(f"[INFO] wrote {(Path(report['run_dir']) / 'CERTIFY_REPORT.json')}")
        return 0 if report.get("ok") else 15

    if args.cmd == "machine-rebuild":
        from .machine_sync import maybe_rebuild_classic_machine
        from .classic_mast_machine import validate_classic_tokamak
        from .util import shot_cache_dir

        if cfg is None:
            cfg = AppConfig.load(Path(args.config))
        cache = (
            Path(args.shot_cache)
            if args.shot_cache
            else shot_cache_dir(Path(cfg.cache_dir), int(args.shot))
        )
        out = Path(args.out) if args.out else (
            Path(cfg.machine_authority_dir) if cfg.machine_authority_dir else Path("machine_authority")
        )
        if not out.is_absolute():
            out = (Path.cwd() / out).resolve()
        # ADR-005: wire cited rho into the rebuild exactly like the pipeline
        # (pipeline.py machine_rebuild stage); awaiting/empty authority rebuilds
        # with empty passives, never invents rho.
        pr_comps = None
        if cfg.passive_resistivity_path:
            from .passive_resistivity import (
                PassiveResistivityError,
                load_passive_resistivity,
            )

            prp = Path(cfg.passive_resistivity_path)
            if not prp.is_absolute():
                prp = (Path.cwd() / prp).resolve()
                if not prp.exists():
                    prp = (Path(__file__).resolve().parents[2] / cfg.passive_resistivity_path).resolve()
            if not prp.exists():
                print(f"[FAIL] passive_resistivity_path not found: {prp}")
                return 16
            try:
                pra = load_passive_resistivity(prp)
            except PassiveResistivityError as e:
                print(f"[FAIL] passive_resistivity: {e}")
                return 16
            if not pra.awaiting:
                pr_comps = pra.components
        rep = maybe_rebuild_classic_machine(
            cache, out, shot=int(args.shot), force=bool(args.force),
            archive_mastu=False,
            passive_resistivity_components=pr_comps,
        )
        if args.validate_tokamak and rep.get("ok"):
            rep["tokamak_validation"] = validate_classic_tokamak(out)
        print(json.dumps(rep, indent=2, sort_keys=True))
        return 0 if rep.get("ok") else 16

    if args.cmd == "plan":
        from .planner_replan import PlannerReplanError, replan_shot

        cfg_path = Path(args.config)
        if not cfg_path.is_absolute():
            cfg_path = (Path.cwd() / cfg_path).resolve()
        # Prefer package/repo root (…/templates parent), not fragile cwd
        repo_root = Path(__file__).resolve().parents[2]
        try:
            rep = replan_shot(
                shot=int(args.shot),
                repo_root=repo_root,
                config_path=cfg_path,
            )
        except PlannerReplanError as e:
            print(f"[FAIL] plan: {e}")
            return 2
        except Exception as e:
            print(f"[FAIL] plan: {e}")
            return 1
        print(json.dumps(rep, indent=2, default=str))
        return 0 if rep.get("ok") else 1

    if args.cmd == "run":
        if (args.shot is None) == (args.shots is None):
            print("[FAIL] Provide exactly one of --shot N or --shots N1 N2 ...")
            return 2

        # CLI overrides (kept deterministic and explicit): these override config for this invocation only.
        if args.execute_freegsnke:
            object.__setattr__(cfg, "execute_freegsnke", True)
        if args.freegsnke_mode is not None:
            object.__setattr__(cfg, "freegsnke_run_mode", str(args.freegsnke_mode).lower())
        if args.freegsnke_python is not None:
            object.__setattr__(cfg, "freegsnke_python", str(args.freegsnke_python))

        if args.contracts is not None:
            object.__setattr__(cfg, "diagnostic_contracts_path", str(args.contracts))
        if args.coil_map is not None:
            object.__setattr__(cfg, "coil_map_path", str(args.coil_map))
        if args.enable_contract_metrics:
            object.__setattr__(cfg, "enable_contract_metrics", True)
        if getattr(args, "export_torax_geometry", False):
            object.__setattr__(cfg, "export_torax_geometry", True)
            if not cfg.torax_geometry_export_authority_path:
                object.__setattr__(
                    cfg,
                    "torax_geometry_export_authority_path",
                    "configs/torax_geometry_export_authority.json",
                )
        if getattr(args, "no_export_torax_geometry", False):
            object.__setattr__(cfg, "export_torax_geometry", False)
        if getattr(args, "compare_efit_archive", False):
            object.__setattr__(cfg, "compare_efit_archive", True)
            if not cfg.efit_compare_authority_path:
                object.__setattr__(
                    cfg,
                    "efit_compare_authority_path",
                    "configs/efit_compare_authority.json",
                )
            if "equilibrium" not in list(cfg.optional_groups or []):
                object.__setattr__(
                    cfg,
                    "optional_groups",
                    list(cfg.optional_groups or []) + ["equilibrium"],
                )
        if getattr(args, "no_compare_efit_archive", False):
            object.__setattr__(cfg, "compare_efit_archive", False)
        if getattr(args, "execute_gsfit", False):
            object.__setattr__(cfg, "execute_gsfit", True)
            if not cfg.gsfit_authority_path:
                object.__setattr__(
                    cfg,
                    "gsfit_authority_path",
                    "configs/gsfit_authority.json",
                )
        if getattr(args, "no_execute_gsfit", False):
            object.__setattr__(cfg, "execute_gsfit", False)

        status_line = contract_metrics_status_line(cfg)
        if status_line:
            print(status_line)
        from .contracts_status import diagnostic_calibration_status_line

        print(diagnostic_calibration_status_line(cfg, cwd=Path.cwd()))

        pipe = ShotPipeline(cfg=cfg, templates_dir=templates_dir)
        # Resolve machine dir: CLI --machine wins; else config.machine_authority_dir.
        if args.machine:
            machine_dir = Path(args.machine)
        elif cfg.machine_authority_dir:
            machine_dir = Path(cfg.machine_authority_dir)
            if not machine_dir.is_absolute():
                machine_dir = (Path.cwd() / machine_dir).resolve()
        else:
            print(
                "[FAIL] No machine directory: pass --machine or set machine_authority_dir in config"
            )
            return 2
        if not machine_dir.exists():
            print(f"[FAIL] Machine directory not found: {machine_dir}")
            return 2

        def _run_one(shot: int) -> int:
            try:
                run_dir = pipe.run(
                    shot=shot,
                    machine_dir=machine_dir,
                    tstart=args.tstart,
                    tend=args.tend,
                )
                print(f"[OK] Run folder: {run_dir}")
                # Surface run status as exit codes for shot-only automation:
                # success -> 0, degraded -> EXIT_DEGRADED (17), failed -> 11.
                try:
                    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
                    rc = run_exit_for_manifest(man)
                    if rc == EXIT_DEGRADED:
                        print(
                            f"[DEGRADED] Run completed with status=degraded "
                            f"degraded_notes={man.get('degraded_notes')}"
                        )
                        return rc
                    if rc != 0:
                        print(f"[FAIL] Run completed with status={man.get('status')} blocking_errors={man.get('blocking_errors')}")
                        return rc
                except Exception as e:
                    print(f"[FAIL] Could not read/validate manifest.json after run: {e}")
                    return 12
                return 0
            except Exception as e:
                # Print a full traceback to stdout/stderr (captured by launcher logs)
                tb = traceback.format_exc()
                print(f"[FAIL] run error: {e}")
                print("[TRACEBACK] ------------------------------")
                print(tb.rstrip())
                print("[TRACEBACK] ------------------------------")
                # Best-effort: if a run folder exists, also persist the traceback for sharing.
                try:
                    run_dir = run_dir_for_shot(cfg, shot)
                    run_dir.mkdir(parents=True, exist_ok=True)
                    out = run_dir / "EXCEPTION_TRACEBACK.txt"
                    out.write_text(tb, encoding="utf-8")
                    print(f"[INFO] Wrote traceback: {out}")
                except Exception:
                    pass
                # manifest should exist in run folder
                return 11

        if args.shots is not None:
            def _suitability(shot: int):
                if not bool(getattr(cfg, "enable_shot_suitability_gate", True)):
                    return True
                return assess_shot_suitability(cfg, int(shot))

            return run_shot_batch(
                [int(s) for s in args.shots],
                _run_one,
                runs_dir=Path(cfg.runs_dir),
                abort_on_failure=cfg.batch_abort_on_failure,
                suitability=_suitability,
            )
        shot_one = int(args.shot)
        if bool(getattr(cfg, "enable_shot_suitability_gate", True)):
            rep = assess_shot_suitability(cfg, shot_one)
            if not rep.suitable:
                print(format_unsuitable_message(rep))
                print(
                    "[HINT] Choose another shot (CLI: --shot N or --shots N1 N2 …). "
                    "Interactive launcher will ask again."
                )
                return EXIT_UNSUITABLE
            if rep.advisories:
                console_print(
                    f"[ADVISORY] Shot {shot_one}: "
                    + " | ".join(rep.advisories[:2]),
                    flush=True,
                )
        return _run_one(shot_one)

    return 1

if __name__ == "__main__":
    raise SystemExit(main())

