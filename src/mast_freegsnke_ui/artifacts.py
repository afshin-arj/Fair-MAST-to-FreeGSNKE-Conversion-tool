"""Read-only loaders over SHOT/<N>/ artifacts for the Dash UI."""
from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import zipfile
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


DOWNLOAD_EXTS = {".png", ".gif", ".csv", ".json", ".md", ".txt", ".npz", ".pkl"}
_IMAGE_EXTS = {".png", ".gif", ".jpg", ".jpeg", ".webp"}


def _safe_json(path: Path) -> Optional[Dict[str, Any]]:
    """Load JSON without holding a long lock (Windows replace vs UI poll).

    Prefer a single ``read_bytes`` so the file handle is released immediately;
    partial/torn reads during a rare non-atomic fallback write return None.
    """
    if not path.is_file():
        return None
    try:
        raw = path.read_bytes()
        obj = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def list_shot_dirs(runs_dir: Path) -> List[int]:
    """Return numeric SHOT/<N>/ folders (fast — no deep marker probes)."""
    runs_dir = Path(runs_dir)
    if not runs_dir.is_dir():
        return []
    shots: List[int] = []
    try:
        for name in os.listdir(runs_dir):
            if not name.isdigit():
                continue
            try:
                if (runs_dir / name).is_dir():
                    shots.append(int(name))
            except OSError:
                continue
    except OSError:
        return []
    return sorted(shots, reverse=True)


def run_dir_for(runs_dir: Path, shot: int) -> Path:
    return Path(runs_dir) / str(int(shot))


def load_progress(run_dir: Path) -> Optional[Dict[str, Any]]:
    return _safe_json(Path(run_dir) / "progress.json")


def load_manifest(run_dir: Path) -> Optional[Dict[str, Any]]:
    return _safe_json(Path(run_dir) / "manifest.json")


def load_summary(run_dir: Path) -> Optional[Dict[str, Any]]:
    return _safe_json(Path(run_dir) / "01_summary" / "SUMMARY.json")


def load_science_audit(run_dir: Path) -> Optional[Dict[str, Any]]:
    return _safe_json(Path(run_dir) / "01_summary" / "science_audit.json")


def load_metrics(run_dir: Path) -> Optional[Dict[str, Any]]:
    run_dir = Path(run_dir)
    for rel in (
        "03_reconstruction/metrics/reconstruction_metrics.json",
        "metrics/reconstruction_metrics.json",
    ):
        obj = _safe_json(run_dir / rel)
        if obj is not None:
            return obj
    return None


def load_efit_compare(run_dir: Path) -> Optional[Dict[str, Any]]:
    run_dir = Path(run_dir)
    for rel in ("04_efit_compare/COMPARE.json", "efit_compare/COMPARE.json"):
        obj = _safe_json(run_dir / rel)
        if obj is not None:
            return obj
    return None


def load_gsfit(run_dir: Path) -> Optional[Dict[str, Any]]:
    """ADR-006 GSFit live peer report under 08_gsfit/."""
    return _safe_json(Path(run_dir) / "08_gsfit" / "GSFIT.json")


def load_shape_scorecard(run_dir: Path) -> Optional[Dict[str, Any]]:
    return _safe_json(Path(run_dir) / "04_efit_compare" / "shape_scorecard.json")


def load_summary_markdown(run_dir: Path) -> Optional[str]:
    p = Path(run_dir) / "01_summary" / "SUMMARY.md"
    if not p.is_file():
        return None
    try:
        return p.read_text(encoding="utf-8")
    except OSError:
        return None


def _is_reparse_point(path: Path) -> bool:
    """True for symlinks / Windows junctions (directories we must not walk into recursively)."""
    try:
        if path.is_symlink():
            return True
        if os.name == "nt":
            st = path.lstat()
            return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return False
    return False


def _open_dir(folder: Path) -> Optional[Path]:
    """Return a listable directory, resolving a single junction hop when needed."""
    folder = Path(folder)
    try:
        if not folder.exists():
            return None
        if folder.is_dir():
            # Junctions are dirs — resolve once so listdir sees real files.
            try:
                return folder.resolve()
            except OSError:
                return folder
    except OSError:
        return None
    return None


def _list_images_flat(folder: Path, *, exts: Optional[set[str]] = None, limit: int = 48) -> List[Path]:
    """Fast image listing for a known plot folder (follows one junction hop)."""
    opened = _open_dir(folder)
    if opened is None:
        return []
    want = exts or {".png"}
    out: List[Path] = []
    try:
        names = sorted(os.listdir(opened))
    except OSError:
        return []
    for name in names:
        suf = Path(name).suffix.lower()
        if suf not in want:
            continue
        fp = opened / name
        try:
            if fp.is_file():
                out.append(fp)
        except OSError:
            continue
        if len(out) >= limit:
            break
    return out


def _collect_images(root: Path, patterns: Tuple[str, ...] = ("*.png", "*.gif"), *, max_depth: int = 2, limit: int = 64) -> List[Path]:
    """Shallow image collect; skips history/ and nested junctions."""
    opened = _open_dir(root)
    if opened is None:
        return []
    out: List[Path] = []
    root_depth = len(opened.parts)
    try:
        for dirpath, dirnames, filenames in os.walk(opened, topdown=True, followlinks=False):
            base = Path(dirpath)
            depth = len(base.parts) - root_depth
            if depth > max_depth:
                dirnames[:] = []
                continue
            keep: List[str] = []
            for name in dirnames:
                if name in {"history", ".git", "__pycache__", ".multitime_work", "data_cache"}:
                    continue
                child = base / name
                # Avoid descending into nested junctions (cycles / off-tree).
                if _is_reparse_point(child):
                    continue
                keep.append(name)
            dirnames[:] = keep
            for name in filenames:
                if not any(fnmatch(name, pat) for pat in patterns):
                    continue
                fp = base / name
                try:
                    if fp.is_file():
                        out.append(fp)
                except OSError:
                    continue
                if len(out) >= limit:
                    return sorted(out)
    except OSError:
        return []
    return sorted(out)


def _first_images(candidates: Sequence[Path], *, exts: set[str], limit: int = 48) -> List[Path]:
    for c in candidates:
        imgs = _list_images_flat(c, exts=exts, limit=limit)
        if imgs:
            return imgs
        # Fallback: shallow walk when plots live one level deeper than expected.
        pats = tuple(f"*{e}" for e in sorted(exts))
        imgs = _collect_images(c, pats, max_depth=2, limit=limit)
        if imgs:
            return imgs
    return []


def measured_plot_paths(run_dir: Path) -> List[Path]:
    run_dir = Path(run_dir)
    return _first_images(
        [
            run_dir / "02_measured_data" / "05_plots",
            run_dir / "experimental_data" / "05_plots",
            run_dir / "02_measured_data",
            run_dir / "experimental_data",
        ],
        exts={".png"},
        limit=32,
    )


def residual_plot_paths(run_dir: Path) -> List[Path]:
    run_dir = Path(run_dir)
    return _first_images(
        [
            run_dir / "report" / "key_plots",
            run_dir / "03_reconstruction" / "metrics" / "report" / "key_plots",
            run_dir / "metrics" / "report" / "key_plots",
        ],
        exts={".png"},
        limit=32,
    )


def efit_plot_paths(run_dir: Path) -> List[Path]:
    """EFIT compare plots — prefer flat curated files before nested SBS frames."""
    run_dir = Path(run_dir)
    out: List[Path] = []
    for rel in ("04_efit_compare/plots", "efit_compare/plots"):
        root = run_dir / rel
        if not root.is_dir():
            continue
        # Flat first (GIF, LCFS, psi) — cheap and what the UI ranks highest.
        flat = _list_images_flat(root, exts={".png", ".gif"}, limit=24)
        out.extend(flat)
        # Nested side_by_side_frames: cap tightly (gallery shows ≤8 anyway).
        frames = root / "side_by_side_frames"
        if frames.is_dir():
            nested = _list_images_flat(frames, exts={".png", ".gif"}, limit=8)
            out.extend(nested)
        if out:
            break
    seen: set[str] = set()
    uniq: List[Path] = []
    for p in out:
        key = str(p)
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def planner_plot_paths(run_dir: Path) -> List[Path]:
    run_dir = Path(run_dir)
    return _first_images(
        [run_dir / "07_planner"],
        exts={".png", ".gif"},
        limit=24,
    )


def planner_csv_paths(run_dir: Path) -> List[Path]:
    run_dir = Path(run_dir)
    d = _open_dir(run_dir / "07_planner")
    if d is None:
        return []
    out: List[Path] = []
    try:
        for name in sorted(os.listdir(d)):
            if name.lower().endswith(".csv"):
                out.append(d / name)
    except OSError:
        return []
    return out[:48]


def gif_paths(run_dir: Path) -> List[Path]:
    """Inverse / Forward / Evolutive GIFs only (EFIT & planner live on their own tabs)."""
    run_dir = Path(run_dir)
    out: List[Path] = []
    for rel in (
        "03_reconstruction/presentation",
        "03_reconstruction/evolutive",
        "03_reconstruction/evolutive_plan",
        "presentation",
        "evolutive",
    ):
        out.extend(_first_images([run_dir / rel], exts={".gif"}, limit=24))
    seen: set[str] = set()
    uniq: List[Path] = []
    for p in out:
        key = str(p)
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def residual_csv_paths(run_dir: Path) -> List[Path]:
    run_dir = Path(run_dir)
    for rel in ("03_reconstruction/metrics", "metrics"):
        d = run_dir / rel
        opened = _open_dir(d)
        if opened is None:
            continue
        try:
            return sorted(opened.glob("residual_*.csv"))
        except OSError:
            continue
    return []


def rel_posix(path: Path, run_dir: Path) -> str:
    """Relative POSIX path for URLs — prefer non-resolve relpath (junction-safe)."""
    path = Path(path)
    run_dir = Path(run_dir)
    try:
        return Path(os.path.relpath(str(path), str(run_dir))).as_posix()
    except ValueError:
        pass
    try:
        return path.resolve().relative_to(Path(run_dir).resolve()).as_posix()
    except (ValueError, OSError):
        return path.name


def safe_resolve_under(run_dir: Path, rel: str) -> Optional[Path]:
    """Resolve ``rel`` under ``run_dir``; reject path traversal."""
    run_dir = Path(run_dir).resolve()
    raw = (rel or "").replace("\\", "/").lstrip("/")
    if not raw or ".." in Path(raw).parts:
        return None
    candidate = (run_dir / raw).resolve()
    try:
        candidate.relative_to(run_dir)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def file_url(shot: int, rel: str, *, download: bool = False, bust: Optional[str] = None) -> str:
    from urllib.parse import quote

    parts = [f"/shot-file/{int(shot)}/{quote(rel.replace(chr(92), '/'), safe='/')}"]
    q: List[str] = []
    if download:
        q.append("download=1")
    if bust:
        q.append(f"v={quote(str(bust))}")
    if q:
        parts.append("?" + "&".join(q))
    return "".join(parts)


def file_url_for_path(shot: int, path: Path, run_dir: Path, *, download: bool = False) -> str:
    rel = rel_posix(path, run_dir)
    bust = None
    try:
        bust = str(int(Path(path).stat().st_mtime_ns))
    except OSError:
        pass
    return file_url(shot, rel, download=download, bust=bust)


def authority_snapshot(run_dir: Path) -> Dict[str, Any]:
    """Presence + short hashes for authorities (read-only; never invents metrology).

    Returns ``{items, matrix, blocking_hint}`` where ``matrix`` lists expected
    authority roles with status present|missing|awaiting for the Authorities tab.
    """
    run_dir = Path(run_dir)
    items: List[Dict[str, Any]] = []
    checks = [
        ("coil_map.resolved", "06_authorities/contracts/coil_map.resolved.json"),
        ("coil_map.resolved (legacy)", "contracts/coil_map.resolved.json"),
        ("voltage_map.sha256", "06_authorities/contracts/voltage_map.sha256.json"),
        ("voltage_map.sha256 (legacy)", "contracts/voltage_map.sha256.json"),
        ("diagnostic_contracts", "06_authorities/contracts/diagnostic_contracts.resolved.json"),
        ("diagnostic_contracts (legacy)", "contracts/diagnostic_contracts.resolved.json"),
        ("evolutive_authority", "inputs/evolutive_authority/evolutive_authority.json"),
        ("execution_authority", "inputs/execution_authority/execution_authority_bundle.json"),
        ("profile_trajectory", "inputs/profile_trajectory_authority/profile_trajectory.json"),
        ("profile_trajectory_policy", "inputs/profile_trajectory_authority/profile_trajectory_authority.json"),
        ("shape_targets", "inputs/shape_targets_authority/shape_targets.json"),
        ("shape_targets_authority", "inputs/shape_targets_authority/shape_targets_authority.json"),
        ("planner_authority", "inputs/planner_authority/planner_authority.json"),
        ("coil_limits_authority", "inputs/coil_limits_authority/coil_limits_authority.json"),
        ("circuit_dynamics_authority", "inputs/circuit_dynamics_authority/circuit_dynamics_authority.json"),
        ("diagnostic_calibration", "06_authorities/diagnostic_calibration/diagnostic_calibration.json"),
        ("diagnostic_calibration (legacy)", "inputs/diagnostic_calibration/diagnostic_calibration.json"),
        ("machine_authority_snapshot", "06_authorities/machine_authority_snapshot/authority_manifest.json"),
        ("machine_authority_snapshot (legacy)", "machine_authority_snapshot/authority_manifest.json"),
        ("provenance hashes", "06_authorities/provenance/file_hashes.json"),
        ("provenance hashes (legacy)", "provenance/file_hashes.json"),
    ]
    seen_roles: set[str] = set()
    present_by_role: Dict[str, Dict[str, Any]] = {}
    for label, rel in checks:
        role = label.split(" (")[0]
        if role in seen_roles:
            continue
        p = run_dir / rel
        if not p.is_file():
            continue
        seen_roles.add(role)
        entry: Dict[str, Any] = {
            "label": role,
            "path": rel.replace("\\", "/"),
            "present": True,
            "rel": rel.replace("\\", "/"),
            "status": "present",
        }
        obj = _safe_json(p)
        if obj:
            for key in ("sha256", "content_sha256", "authority_name", "authority_version", "version", "n_channels", "status", "fit_mode_used"):
                if key in obj and obj[key] is not None:
                    val = obj[key]
                    if key in ("sha256", "content_sha256") and isinstance(val, str) and len(val) > 16:
                        entry["detail"] = f"sha256={val[:16]}…"
                    elif key == "status":
                        entry.setdefault("detail", f"status={val}")
                        if val in ("skipped_insufficient_archive", "awaiting_authority"):
                            entry["status"] = "awaiting"
                        elif val == "ok":
                            entry["status"] = "present"
                    elif key == "fit_mode_used":
                        entry.setdefault("detail", f"fit={val}")
                    else:
                        entry.setdefault("detail", f"{key}={val}")
            if role == "profile_trajectory" and isinstance(obj.get("knots"), list):
                n = len(obj["knots"])
                prev = entry.get("detail") or ""
                entry["detail"] = (prev + f" knots={n}").strip()
            if role == "coil_limits_authority":
                pol = obj.get("limit_policy")
                mf = obj.get("margin_factor")
                if pol:
                    prev = entry.get("detail") or ""
                    entry["detail"] = (prev + f" policy={pol} margin={mf}").strip()
            if role == "circuit_dynamics_authority" and isinstance(obj.get("circuits"), dict):
                n = len(obj["circuits"])
                prev = entry.get("detail") or ""
                entry["detail"] = (prev + f" n_RL={n}").strip()
        items.append(entry)
        present_by_role[role] = entry

    # Expected matrix roles (expert traffic light) — missing ≠ invent.
    expected = (
        "machine_authority_snapshot",
        "coil_map.resolved",
        "voltage_map.sha256",
        "diagnostic_contracts",
        "evolutive_authority",
        "execution_authority",
        "profile_trajectory",
        "planner_authority",
        "coil_limits_authority",
        "circuit_dynamics_authority",
        "diagnostic_calibration",
        "provenance hashes",
    )
    matrix: List[Dict[str, Any]] = []
    for role in expected:
        if role in present_by_role:
            matrix.append(dict(present_by_role[role]))
            continue
        status = "missing"
        hint = "Populate declared JSON authority — do not invent metrology."
        if role == "diagnostic_calibration":
            status = "awaiting"
            hint = (
                "Optional until mirnov/saddle/omaha synthesis is required; "
                "populate configs/diagnostic_calibration.json with cited scale/sign/source."
            )
        elif role == "profile_trajectory":
            status = "awaiting"
            hint = (
                "ADR-004: built from FAIR-MAST equilibrium when wmhd/pprime exist; "
                "soft-skip → evolutive holds inverse IC (never invents coefficients)."
            )
        elif role == "coil_limits_authority":
            status = "awaiting"
            hint = (
                "ADR-004: cite fixed Imax/Vmax or measured_peak_margin policy "
                "(edit configs/coil_limits_authority.json)."
            )
        elif role == "circuit_dynamics_authority":
            status = "awaiting"
            hint = (
                "ADR-004: cite PF + Solenoid R/L in configs/circuit_dynamics_authority.json."
            )
        elif role == "planner_authority":
            status = "awaiting"
            hint = "Optional stage; default.json enables execute_planner when limits + R/L are cited."
        matrix.append(
            {
                "label": role,
                "path": None,
                "rel": None,
                "present": False,
                "status": status,
                "detail": hint,
            }
        )

    missing_hint = None
    man = load_manifest(run_dir) or {}
    blocking = list(man.get("blocking_errors") or [])
    prog = load_progress(run_dir) or {}
    blocking.extend(list(prog.get("blocking_errors") or []))
    auth_block = [
        b
        for b in blocking
        if any(
            tok in str(b).lower()
            for tok in (
                "authority",
                "coil_map",
                "voltage_map",
                "diagnostic_calibration",
                "contract",
                "profile_trajectory",
                "coil_limits",
                "planner",
            )
        )
    ]
    if auth_block:
        missing_hint = (
            "Blocking authority error — fix machine_authority/ or contracts; "
            "do not invent metrology. " + "; ".join(str(x) for x in auth_block[:3])
        )
    return {"items": items, "matrix": matrix, "blocking_hint": missing_hint}


def calibration_await_rows(run_dir: Path) -> List[Dict[str, Any]]:
    """Channels / families awaiting diagnostic_calibration (from run reports — never invent)."""
    run_dir = Path(run_dir)
    rows: List[Dict[str, Any]] = []
    for rel in (
        "experimental_data_report.json",
        "02_measured_data/00_index/optional_diagnostics.json",
        "01_summary/science_audit.json",
    ):
        obj = _safe_json(run_dir / rel)
        if not obj:
            continue
        # experimental_data_report style
        for fam in ("mirnov", "saddle", "omaha", "magnetics"):
            node = obj.get(fam) if isinstance(obj, dict) else None
            if isinstance(node, dict):
                st = str(node.get("status") or node.get("calibration_status") or "")
                if "await" in st.lower() or "uncalibrat" in st.lower() or st == "awaiting_authority":
                    rows.append(
                        {
                            "family": fam,
                            "status": st or "awaiting_authority",
                            "source": rel,
                            "hint": "Populate configs/diagnostic_calibration.json (cited scale/sign/source).",
                        }
                    )
        audit_cal = obj.get("diagnostic_calibration") if isinstance(obj, dict) else None
        if isinstance(audit_cal, dict):
            st = str(audit_cal.get("status") or "")
            if st and st not in {"populated", "ok", "applied"}:
                rows.append(
                    {
                        "family": "diagnostic_calibration",
                        "status": st,
                        "source": rel,
                        "hint": audit_cal.get("note")
                        or "Awaiting cited calibration factors — do not invent V→T.",
                    }
                )
        warnings = obj.get("warnings") if isinstance(obj, dict) else None
        if isinstance(warnings, list):
            for w in warnings:
                ws = str(w)
                if "calibrat" in ws.lower() or "uncalibrat" in ws.lower() or "await" in ws.lower():
                    rows.append(
                        {
                            "family": "catalog",
                            "status": "warning",
                            "source": rel,
                            "hint": ws[:200],
                        }
                    )
    # De-dupe by family+status
    seen: set[str] = set()
    out: List[Dict[str, Any]] = []
    for r in rows:
        key = f"{r.get('family')}|{r.get('status')}|{r.get('hint')}"
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out[:24]


def file_to_data_uri(path: Path) -> Optional[str]:
    path = Path(path)
    if not path.is_file():
        return None
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        mime = "application/octet-stream"
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"


def load_evolutive_meta(run_dir: Path) -> Optional[Dict[str, Any]]:
    """Evolutive provenance (profile_source / trajectory hash) — never invent."""
    run_dir = Path(run_dir)
    for rel in (
        "03_reconstruction/evolutive/evolutive_meta.json",
        "evolutive/evolutive_meta.json",
    ):
        obj = _safe_json(run_dir / rel)
        if obj:
            return obj
    return None


def load_evolutive_ab_compare(run_dir: Path) -> Dict[str, Any]:
    """Measured-V vs plan-V evolutive comparison within one shot (UI read-only)."""
    from mast_freegsnke.evolutive_from_plan import load_evolutive_ab_compare as _cmp

    return _cmp(Path(run_dir))


def evolutive_ab_gif_paths(run_dir: Path) -> List[Path]:
    """GIFs for measured-V and plan-V evolutive in planner A/B deck."""
    run_dir = Path(run_dir)
    out: List[Path] = []
    for rel in (
        "03_reconstruction/evolutive",
        "03_reconstruction/evolutive_plan",
    ):
        out.extend(_first_images([run_dir / rel], exts={".gif"}, limit=4))
    return out[:8]


def load_profile_trajectory_info(run_dir: Path) -> Dict[str, Any]:
    """ADR-004 profile trajectory snapshot summary for UI (read-only).

    Returns keys: present, status, fit_mode, n_knots, sha256_short, profile_source,
    policy_rel, trajectory_rel, detail.
    """
    run_dir = Path(run_dir)
    traj_rel = "inputs/profile_trajectory_authority/profile_trajectory.json"
    pol_rel = "inputs/profile_trajectory_authority/profile_trajectory_authority.json"
    traj = _safe_json(run_dir / traj_rel)
    pol = _safe_json(run_dir / pol_rel)
    evo = load_evolutive_meta(run_dir) or {}
    policy = evo.get("profile_policy") if isinstance(evo.get("profile_policy"), dict) else {}

    out: Dict[str, Any] = {
        "present": bool(traj) or bool(pol),
        "status": None,
        "fit_mode": None,
        "basis_type": None,
        "n_knots": None,
        "sha256_short": None,
        "profile_source": evo.get("profile_source") or policy.get("profile_source"),
        "policy_rel": pol_rel if (run_dir / pol_rel).is_file() else None,
        "trajectory_rel": traj_rel if (run_dir / traj_rel).is_file() else None,
        "detail": None,
    }
    if isinstance(traj, dict):
        status = traj.get("status")
        out["status"] = status
        out["fit_mode"] = traj.get("fit_mode_used")
        out["basis_type"] = traj.get("basis_type")
        knots = traj.get("knots") or []
        out["n_knots"] = len(knots) if isinstance(knots, list) else None
        sha = traj.get("content_sha256")
        if isinstance(sha, str) and sha:
            out["sha256_short"] = sha[:16] + "…"
        if not out["profile_source"]:
            if status == "ok":
                out["profile_source"] = "profile_trajectory_authority"
            elif status:
                out["profile_source"] = f"ic_hold ({status})"
        out["detail"] = (
            f"status={status} fit={out['fit_mode']} basis={out['basis_type']} "
            f"knots={out['n_knots']}"
            + (f" sha={out['sha256_short']}" if out["sha256_short"] else "")
        )
    elif isinstance(policy, dict) and policy.get("profile_trajectory"):
        out["profile_source"] = "profile_trajectory_authority"
        out["fit_mode"] = policy.get("profile_trajectory_fit_mode")
        sha = policy.get("profile_trajectory_sha256")
        if isinstance(sha, str) and sha:
            out["sha256_short"] = sha[:16] + "…"
        out["status"] = "ok"
        out["detail"] = "from evolutive_meta (trajectory file may be archived)"
    elif evo.get("profile_source"):
        out["profile_source"] = evo.get("profile_source")
        out["detail"] = "from evolutive_meta"
    elif not out["present"]:
        out["profile_source"] = None
        out["detail"] = "No profile_trajectory snapshot (evolutive holds inverse IC if run)."
    return out


def load_planner_info(run_dir: Path, *, include_gifs: bool = True) -> Dict[str, Any]:
    """ADR-004 Phase 2 / Path B6 planner products for UI (read-only; never invents limits)."""
    import hashlib

    run_dir = Path(run_dir)
    plan_rel = "07_planner/PLANNER.json"
    resid_rel = "07_planner/planning_residual_vs_measured_V.csv"

    def _first_plot(*candidates: str) -> Optional[str]:
        for rel in candidates:
            if (run_dir / rel).is_file():
                return rel
        return None

    # Prefer small-multiples; fall back to legacy overlay residuals for older runs.
    plot_rel = _first_plot(
        "07_planner/planning_voltage_by_circuit.png",
        "07_planner/planning_voltage_residual.png",
    )
    plot_i_rel = _first_plot(
        "07_planner/planning_current_by_circuit.png",
        "07_planner/planning_current_residual.png",
    )
    plot_v_delta_rel = _first_plot("07_planner/planning_voltage_delta.png")
    plot_i_delta_rel = _first_plot("07_planner/planning_current_delta.png")
    plotly_rel = _first_plot("07_planner/planning_iv_interactive.html")
    limits_rel = "inputs/coil_limits_authority/coil_limits_authority.json"
    auth_rel = "inputs/planner_authority/planner_authority.json"
    dyn_rel = "inputs/circuit_dynamics_authority/circuit_dynamics_authority.json"
    plasma_rel = "07_planner/plasma_scalars.json"
    picard_rel = "07_planner/picard.json"
    meta = _safe_json(run_dir / plan_rel)
    limits = _safe_json(run_dir / limits_rel)
    auth = _safe_json(run_dir / auth_rel)
    dyn = _safe_json(run_dir / dyn_rel)
    plasma = _safe_json(run_dir / plasma_rel)
    picard_obj = _safe_json(run_dir / picard_rel)

    def _sha_short(rel: str) -> Optional[str]:
        path = run_dir / rel
        if not path.is_file():
            return None
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        except Exception:
            return None

    out: Dict[str, Any] = {
        "present": bool(meta),
        "status": None,
        "n_knots": None,
        "residual_rms_mean_V": None,
        "residual_rms_mean_measured_V": None,
        "n_voltage_violations_raw": None,
        "citation": None,
        "limit_policy": None,
        "margin_factor": None,
        "rl_circuits": None,
        "plan_rel": plan_rel if (run_dir / plan_rel).is_file() else None,
        "resid_rel": resid_rel if (run_dir / resid_rel).is_file() else None,
        "plot_rel": plot_rel,
        "plot_i_rel": plot_i_rel,
        "plot_v_delta_rel": plot_v_delta_rel,
        "plot_i_delta_rel": plot_i_delta_rel,
        "plotly_rel": plotly_rel,
        "limits_rel": limits_rel if (run_dir / limits_rel).is_file() else None,
        "auth_rel": auth_rel if (run_dir / auth_rel).is_file() else None,
        "dyn_rel": dyn_rel if (run_dir / dyn_rel).is_file() else None,
        "plasma_rel": plasma_rel if (run_dir / plasma_rel).is_file() else None,
        "picard_rel": picard_rel if (run_dir / picard_rel).is_file() else None,
        "limits_status": None,
        "detail": None,
        "authority_hashes": {
            "planner_authority": _sha_short(auth_rel),
            "coil_limits": _sha_short(limits_rel),
            "circuit_dynamics": _sha_short(dyn_rel),
            "plasma_scalars_authority": _sha_short(
                "inputs/plasma_scalars_authority/plasma_scalars_authority.json"
            ),
            "PLANNER.json": _sha_short(plan_rel),
        },
        "picard_history": [],
        "plasma_inventory": {},
        "gif_rels": [],
        "limitations": [],
        "edit_hint": (
            "To change Vmax/Imax headroom or PF R/L before the next run, edit "
            "configs/coil_limits_authority.json (margin_factor) and "
            "configs/circuit_dynamics_authority.json — no new shot-only prompts."
        ),
    }
    if isinstance(plasma, dict):
        inv = plasma.get("inventory") if isinstance(plasma.get("inventory"), dict) else {}
        out["plasma_inventory"] = inv
        pb = plasma.get("psi_bry") if isinstance(plasma.get("psi_bry"), dict) else {}
        out["plasma_psi_bry"] = pb
        if pb:
            out["psi_bry_cost"] = pb.get("used")
            out["psi_bry_mode"] = pb.get("mode")
            out["psi_bry_status"] = pb.get("status")
            out["psi_bry_attempts"] = pb.get("attempts") or []
            out["ejima_status"] = pb.get("ejima_status") or inv.get("ejima_status")
    if isinstance(picard_obj, dict):
        out["picard_history"] = list(picard_obj.get("history") or [])[:12]
        out["picard_note_file"] = picard_obj.get("note")
    if isinstance(limits, dict):
        out["limits_status"] = limits.get("status")
        out["citation"] = limits.get("citation")
        out["limit_policy"] = limits.get("limit_policy")
        out["margin_factor"] = limits.get("margin_factor")
        if isinstance(limits.get("resolution"), dict):
            out["limit_policy"] = limits["resolution"].get("policy") or out["limit_policy"]
    if isinstance(dyn, dict) and isinstance(dyn.get("circuits"), dict):
        out["rl_circuits"] = {
            k: {"R_ohm": v.get("R_ohm"), "L_henry": v.get("L_henry")}
            for k, v in dyn["circuits"].items()
            if isinstance(v, dict)
        }
    if isinstance(meta, dict):
        out["status"] = meta.get("status")
        out["n_knots"] = meta.get("n_knots")
        out["residual_rms_mean_V"] = meta.get("residual_rms_mean_V")
        out["residual_rms_mean_measured_V"] = meta.get("residual_rms_mean_measured_V")
        out["residual_rms_mean_deferred_ohmic_V"] = meta.get(
            "residual_rms_mean_deferred_ohmic_V"
        )
        out["mean_i_track_rms_A"] = meta.get("mean_i_track_rms_A")
        out["mean_rms_plan_minus_dyn_V"] = meta.get("mean_rms_plan_minus_dyn_V")
        out["voltage_model_gap_overall"] = meta.get("voltage_model_gap_overall") or (
            (meta.get("voltage_model_gap") or {}).get("overall_status")
            if isinstance(meta.get("voltage_model_gap"), dict)
            else None
        )
        gap_blk = meta.get("voltage_model_gap") if isinstance(meta.get("voltage_model_gap"), dict) else {}
        out["n_same_sign_model_gap"] = gap_blk.get("n_same_sign_model_gap")
        out["n_voltage_violations_raw"] = meta.get("n_voltage_violations_raw")
        out["method"] = meta.get("method") or "gspulse_python"
        out["method_version"] = meta.get("method_version")
        out["picard"] = meta.get("picard")
        out["picard_mode"] = meta.get("picard_mode")
        out["picard_status"] = meta.get("picard_status")
        out["psi_bry_cost"] = meta.get("psi_bry_cost")
        out["psi_bry_mode"] = meta.get("psi_bry_mode")
        out["psi_bry_status"] = meta.get("psi_bry_status")
        out["isoflux_cost"] = meta.get("isoflux_cost")
        out["isoflux_mode"] = meta.get("isoflux_mode")
        out["isoflux_status"] = meta.get("isoflux_status")
        iso_res = meta.get("isoflux_residuals") if isinstance(meta.get("isoflux_residuals"), dict) else {}
        out["isoflux_note"] = iso_res.get("note") or meta.get("isoflux_note")
        pic_rep = meta.get("picard_report") if isinstance(meta.get("picard_report"), dict) else {}
        if isinstance(picard_obj, dict) and not out.get("picard_status"):
            out["picard_status"] = picard_obj.get("status")
        out["picard_note"] = (
            pic_rep.get("note")
            or (picard_obj.get("note") if isinstance(picard_obj, dict) else None)
        )
        out["planner_bridge_fallback"] = meta.get("planner_bridge_fallback")
        out["limitations"] = list(meta.get("limitations") or [])[:8]
        planned = iso_res.get("planned") if isinstance(iso_res.get("planned"), dict) else {}
        out["isoflux_rms_mean"] = planned.get("isoflux_rms_mean")
        out["xpoint_B_rms_mean"] = planned.get("xpoint_B_rms_mean")
        out["psi_bry_rms_mean"] = planned.get("psi_bry_rms_mean")
        out["qp_solver"] = meta.get("qp_solver")
        out["require_isoflux"] = meta.get("require_isoflux")
        out["require_picard"] = meta.get("require_picard")
        out["circuit_dynamics_mutuals"] = meta.get("circuit_dynamics_mutuals")
        out["gspulse_reference"] = meta.get("gspulse_reference")
        st_av = meta.get("shape_targets_available") if isinstance(meta.get("shape_targets_available"), dict) else {}
        out["shape_targets_present"] = bool(st_av.get("present"))
        out["shape_targets_status"] = st_av.get("status")
        out["shape_targets_found_scalars"] = st_av.get("found_scalars")
        out["shape_targets_n_lcfs"] = st_av.get("n_knots_with_lcfs_control_points")
        if not out["citation"]:
            out["citation"] = meta.get("coil_limits_citation")
        out["detail"] = (
            f"method={out.get('method')} v{out.get('method_version') or '?'} "
            f"picard={out.get('picard')} mode={out.get('picard_mode')} "
            f"status={out.get('picard_status')} "
            f"isoflux={out.get('isoflux_cost')} "
            f"isoflux_status={out.get('isoflux_status')} "
            f"isoflux_mode={out.get('isoflux_mode')} "
            f"psi_bry={out.get('psi_bry_cost')} "
            f"psi_bry_mode={out.get('psi_bry_mode')} "
            f"status={out['status']} knots={out['n_knots']} "
            f"rms_V={out['residual_rms_mean_V']} "
            f"rms_meas_V={out['residual_rms_mean_measured_V']} "
            f"V_viol={out['n_voltage_violations_raw']} "
            f"margin={out['margin_factor']} "
            f"mutuals={out.get('circuit_dynamics_mutuals')}"
        )
    elif isinstance(auth, dict) and not out["present"]:
        out["detail"] = (
            f"planner_authority snapshotted enabled={auth.get('enabled')} "
            f"limits_policy={out.get('limit_policy')} margin={out.get('margin_factor')} "
            "(no PLANNER.json — check blocking_errors / cascade skip; default.json already enables execute_planner)"
        )
    elif out["limits_status"]:
        out["detail"] = (
            f"coil_limits status={out['limits_status']} "
            f"policy={out.get('limit_policy')} margin={out.get('margin_factor')} "
            "(planner not run)"
        )
    else:
        out["detail"] = (
            "No planner products — check blocking_errors and coil limits + R/L "
            "(default.json already has execute_planner=true)."
        )
    # Shape targets file even when PLANNER.json lacks the block
    shape_rel = "07_planner/shape_targets.json"
    shape_alt = "inputs/shape_targets_authority/shape_targets.json"
    out["shape_rel"] = None
    if (run_dir / shape_rel).is_file():
        out["shape_rel"] = shape_rel
    elif (run_dir / shape_alt).is_file():
        out["shape_rel"] = shape_alt
    if out["shape_rel"] and out.get("shape_targets_present") is None:
        st_obj = _safe_json(run_dir / out["shape_rel"])
        if isinstance(st_obj, dict):
            out["shape_targets_present"] = bool(st_obj.get("present"))
            out["shape_targets_status"] = st_obj.get("status")
            out["shape_targets_found_scalars"] = st_obj.get("found_scalars")
            out["shape_targets_n_lcfs"] = st_obj.get("n_knots_with_lcfs_control_points")
    # Residual CSV rows for Planner tab table
    out["residual_rows"] = []
    if out.get("resid_rel"):
        try:
            import csv

            with (run_dir / str(out["resid_rel"])).open(encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                for i, row in enumerate(reader):
                    if i >= 32:
                        break
                    out["residual_rows"].append(dict(row))
        except Exception:
            out["residual_rows"] = []
    gap_file = _safe_json(run_dir / "07_planner" / "voltage_model_gap.json")
    if isinstance(gap_file, dict):
        if out.get("voltage_model_gap_overall") is None:
            out["voltage_model_gap_overall"] = gap_file.get("overall_status")
        if out.get("n_same_sign_model_gap") is None:
            out["n_same_sign_model_gap"] = gap_file.get("n_same_sign_model_gap")
    try:
        if include_gifs:
            gifs = gif_paths(run_dir)[:6]
            out["gif_rels"] = []
            for g in gifs:
                try:
                    out["gif_rels"].append(str(g.relative_to(run_dir)).replace("\\", "/"))
                except ValueError:
                    pass
        else:
            out["gif_rels"] = []
    except Exception:
        out["gif_rels"] = []
    return out


def load_torax_export_info(run_dir: Path) -> Dict[str, Any]:
    """ADR-001 GEQDSK export status for Overview / fingerprint (never invents metrology)."""
    run_dir = Path(run_dir)
    out: Dict[str, Any] = {
        "present": False,
        "ok": False,
        "status": "missing",
        "path": None,
        "bytes": None,
        "sha256_short": None,
        "rcentr_m": None,
        "note": None,
        "stage_note": None,
    }
    candidates = [
        run_dir / "downstream" / "torax" / "geqdsk_t0.eqdsk",
        run_dir / "05_downstream" / "torax" / "geqdsk_t0.eqdsk",
    ]
    geq: Optional[Path] = None
    for p in candidates:
        if p.is_file():
            geq = p
            break
    man = None
    for parent in (
        run_dir / "downstream" / "torax",
        run_dir / "05_downstream" / "torax",
    ):
        mp = parent / "export_manifest.json"
        if mp.is_file():
            man = _safe_json(mp)
            break
    progress = load_progress(run_dir) or {}
    stage_note = None
    stage_ok = None
    for s in progress.get("stage_log") or []:
        if isinstance(s, dict) and s.get("stage") == "torax_geometry_export":
            stage_note = s.get("note")
            stage_ok = bool(s.get("ok"))
            break
    out["stage_note"] = stage_note
    if geq is not None:
        try:
            sz = int(geq.stat().st_size)
        except OSError:
            sz = 0
        out["present"] = True
        out["path"] = str(geq.relative_to(run_dir)).replace("\\", "/")
        out["bytes"] = sz
        if isinstance(man, dict):
            sha = str(man.get("sha256") or "")
            out["sha256_short"] = sha[:16] if sha else None
            out["rcentr_m"] = man.get("rcentr_m")
            out["note"] = man.get("note")
            out["ok"] = bool(man.get("ok")) and sz > 0
        else:
            out["ok"] = sz > 0
        out["status"] = "ok" if out["ok"] else "empty"
    elif stage_note and "false" in str(stage_note).lower():
        out["status"] = "off"
        out["note"] = str(stage_note)
    elif stage_ok is False:
        out["status"] = "failed"
        out["note"] = str(stage_note or "torax_geometry_export failed")
    else:
        for b in list(progress.get("blocking_errors") or []):
            if "torax_geometry_export" in str(b).lower():
                out["status"] = "failed"
                out["note"] = str(b)[:180]
                break
    return out


def overview_kpis(run_dir: Path) -> Dict[str, Any]:
    """Compact KPI dict for the overview strip."""
    run_dir = Path(run_dir)
    summary = load_summary(run_dir) or {}
    man = load_manifest(run_dir) or {}
    progress = load_progress(run_dir) or {}
    audit = load_science_audit(run_dir) or summary.get("science_audit") or {}
    metrics = load_metrics(run_dir) or {}
    efit = load_efit_compare(run_dir) or {}
    ptraj = load_profile_trajectory_info(run_dir)
    planner = load_planner_info(run_dir, include_gifs=False)
    torax = load_torax_export_info(run_dir)
    window = summary.get("window") or man.get("time_window") or {}
    blocking = list(summary.get("blocking_errors") or man.get("blocking_errors") or progress.get("blocking_errors") or [])
    evo = audit.get("evolutive_ip") if isinstance(audit, dict) else {}
    evo_kpis = audit.get("evolutive_science_kpis") if isinstance(audit, dict) else {}
    fwd = audit.get("forward_gate") if isinstance(audit, dict) else {}
    if not isinstance(evo_kpis, dict):
        evo_kpis = {}
    if not isinstance(fwd, dict):
        fwd = {}
    evo_status = evo.get("status") if isinstance(evo, dict) else None
    if evo_kpis.get("ip_status"):
        evo_status = evo_kpis.get("ip_status")
    evo_n_passive = evo_kpis.get("n_passive")
    if evo_n_passive is None and isinstance(evo, dict):
        evo_n_passive = evo.get("n_passive")
    evo_early = evo_kpis.get("early_stop")
    if evo_early is None and isinstance(evo, dict):
        evo_early = evo.get("early_stop")
    evo_drift = evo_kpis.get("max_drift_m")
    if evo_drift is None and isinstance(audit, dict):
        ax = audit.get("evolutive_raxis_drift") or {}
        if isinstance(ax, dict):
            evo_drift = ax.get("max_drift_m")
    clamp_taut = evo_status == "clamp_tautology"
    ip_free = bool(evo_kpis.get("ip_free_evolution") or (isinstance(evo, dict) and evo.get("ip_free_evolution")))
    status = summary.get("status") or man.get("status") or progress.get("status") or "unknown"
    stage_status = None
    planner_stage = None
    efit_stage_note = None
    for s in progress.get("stage_log") or man.get("stage_log") or []:
        if not isinstance(s, dict):
            continue
        if s.get("stage") == "profile_trajectory":
            stage_status = s.get("status") or s.get("note")
        if s.get("stage") == "planner":
            planner_stage = s.get("note") or ("ok" if s.get("ok") else "failed")
        if s.get("stage") == "efit_compare":
            efit_stage_note = s.get("note")
    if planner_stage and "skipped_blocking" in str(planner_stage).lower():
        planner_stage = "cascade_skip"
    efit_display: Any = efit.get("ok")
    if efit_stage_note and "skipped_blocking" in str(efit_stage_note).lower():
        efit_display = "cascade_skip"
    return {
        "shot": summary.get("shot") or man.get("shot") or run_dir.name,
        "status": status,
        "t_start": window.get("t_start"),
        "t_end": window.get("t_end"),
        "n_scored": metrics.get("n_scored"),
        "metrics_ok": metrics.get("ok"),
        "efit_ok": efit_display,
        "evolutive_ok": evo.get("ok") if isinstance(evo, dict) else None,
        "evolutive_rms_A": evo.get("rms_A") if isinstance(evo, dict) else None,
        "evolutive_ip_status": evo_status,
        "evolutive_n_passive": evo_n_passive,
        "evolutive_early_stop": evo_early,
        "evolutive_max_drift_m": evo_drift,
        "evolutive_clamp_tautology": clamp_taut,
        "evolutive_ip_free_evolution": ip_free,
        "forward_not_dn_peer": fwd.get("not_inverse_dn_peer", True),
        "forward_n_converged": fwd.get("n_converged"),
        "forward_n_times": fwd.get("n_times"),
        "forward_window_currents": fwd.get("window_currents"),
        "forward_demo_mode": bool(fwd.get("demo_mode")),
        "forward_science_role": fwd.get("science_role"),
        "profile_source": ptraj.get("profile_source"),
        "profile_traj_status": ptraj.get("status") or stage_status,
        "profile_fit_mode": ptraj.get("fit_mode"),
        "profile_n_knots": ptraj.get("n_knots"),
        "profile_sha256_short": ptraj.get("sha256_short"),
        "profile_traj_rel": ptraj.get("trajectory_rel"),
        "planner_status": planner.get("status") or planner_stage,
        "planner_n_knots": planner.get("n_knots"),
        "planner_rms_V": planner.get("residual_rms_mean_measured_V")
        if planner.get("residual_rms_mean_measured_V") is not None
        else planner.get("residual_rms_mean_V"),
        "planner_i_track_rms_A": planner.get("mean_i_track_rms_A"),
        "planner_plan_minus_dyn_V": planner.get("mean_rms_plan_minus_dyn_V"),
        "planner_voltage_gap": planner.get("voltage_model_gap_overall"),
        "planner_v_violations": planner.get("n_voltage_violations_raw"),
        "planner_present": bool(planner.get("present")),
        "torax_status": torax.get("status"),
        "torax_ok": torax.get("ok"),
        "torax_path": torax.get("path"),
        "torax_bytes": torax.get("bytes"),
        "torax_sha256_short": torax.get("sha256_short"),
        "torax_note": torax.get("note") or torax.get("stage_note"),
        "blocking_n": len(blocking),
        "blocking": blocking[:8],
        "modes": summary.get("modes") or {},
        "n_stages": len(progress.get("stage_log") or man.get("stage_log") or []),
    }


_COMPARE_NUMERIC_KEYS = (
    "t_start",
    "t_end",
    "window_dt",
    "n_scored",
    "evolutive_rms_A",
    "evolutive_max_drift_m",
    "evolutive_n_passive",
    "forward_n_converged",
    "planner_rms_V",
    "planner_i_track_rms_A",
    "planner_plan_minus_dyn_V",
    "planner_n_knots",
    "planner_v_violations",
    "blocking_n",
)


def _kpi_delta(a: Any, b: Any) -> Any:
    """B − A for numeric KPIs; None when either side is missing/non-numeric.

    Booleans are excluded (``float(True) == 1.0`` would invent a fake delta).
    """
    try:
        if a is None or b is None:
            return None
        if isinstance(a, bool) or isinstance(b, bool):
            return None
        return float(b) - float(a)
    except (TypeError, ValueError):
        return None


def _window_duration_s(kpis: Dict[str, Any]) -> Optional[float]:
    """Formed-plasma window length [s] from t_end − t_start when both finite."""
    try:
        t0 = kpis.get("t_start")
        t1 = kpis.get("t_end")
        if t0 is None or t1 is None:
            return None
        return float(t1) - float(t0)
    except (TypeError, ValueError):
        return None


def compare_scorecard(
    run_a: Optional[Path],
    run_b: Optional[Path],
    *,
    shot_a: Optional[int] = None,
    shot_b: Optional[int] = None,
) -> Dict[str, Any]:
    """Paired KPIs for browse-only shot A vs B (no invented metrology).

    Returns ``{shot_a, shot_b, a, b, rows}`` where each row is
    ``{key, label, a, b, delta}``. Missing run dirs yield empty KPI dicts.
    """
    a_present = run_a is not None and Path(run_a).is_dir()
    b_present = run_b is not None and Path(run_b).is_dir()
    ka = overview_kpis(Path(run_a)) if a_present else {}
    kb = overview_kpis(Path(run_b)) if b_present else {}
    if shot_a is not None and a_present:
        ka = {**ka, "shot": int(shot_a)}
    if shot_b is not None and b_present:
        kb = {**kb, "shot": int(shot_b)}
    if a_present:
        ka = {**ka, "window_dt": _window_duration_s(ka)}
    if b_present:
        kb = {**kb, "window_dt": _window_duration_s(kb)}

    labels = (
        ("status", "Status"),
        ("t_start", "Window t_start [s]"),
        ("t_end", "Window t_end [s]"),
        ("window_dt", "Window Δt [s]"),
        ("n_scored", "Contracts scored"),
        ("metrics_ok", "Metrics ok"),
        ("forward_n_converged", "Forward converged"),
        ("forward_not_dn_peer", "Forward ≠ Inverse DN"),
        ("evolutive_ip_status", "Evolutive status"),
        ("evolutive_n_passive", "Evolutive n_passive"),
        ("evolutive_early_stop", "Evolutive early_stop"),
        ("evolutive_max_drift_m", "Evolutive max Raxis drift [m]"),
        ("evolutive_ok", "Evolutive Ip ok"),
        ("evolutive_rms_A", "Evolutive Ip RMS [A] (meaningful if unclamped)"),
        ("profile_source", "Profile source"),
        ("profile_fit_mode", "Profile fit mode"),
        ("profile_n_knots", "Profile knots"),
        ("planner_status", "Planner status"),
        ("planner_i_track_rms_A", "Planner I-track RMS [A]"),
        ("planner_plan_minus_dyn_V", "Planner plan−dyn RMS [V]"),
        ("planner_voltage_gap", "Planner V gap status"),
        ("planner_rms_V", "Planner ΔV RMS [V] (annex)"),
        ("planner_n_knots", "Planner knots"),
        ("planner_v_violations", "Planner V violations"),
        ("efit_ok", "EFIT archive ok"),
        ("blocking_n", "Blocking errors"),
    )
    rows: List[Dict[str, Any]] = []
    for key, label in labels:
        va = ka.get(key)
        vb = kb.get(key)
        delta = _kpi_delta(va, vb) if key in _COMPARE_NUMERIC_KEYS else None
        rows.append({"key": key, "label": label, "a": va, "b": vb, "delta": delta})

    # Modes as a compact string row (no numeric delta).
    def _modes_txt(k: Dict[str, Any]) -> Optional[str]:
        modes = k.get("modes") or {}
        if not isinstance(modes, dict) or not modes:
            return None
        return ", ".join(f"{mk}={mv}" for mk, mv in modes.items())

    rows.insert(
        1,
        {
            "key": "modes",
            "label": "Modes",
            "a": _modes_txt(ka),
            "b": _modes_txt(kb),
            "delta": None,
        },
    )
    return {
        "shot_a": int(shot_a) if shot_a is not None else (ka.get("shot") if a_present else None),
        "shot_b": int(shot_b) if shot_b is not None else (kb.get("shot") if b_present else None),
        "a_present": a_present,
        "b_present": b_present,
        "a": ka,
        "b": kb,
        "rows": rows,
    }


def pair_paths_by_name(paths_a: List[Path], paths_b: List[Path]) -> List[Dict[str, Optional[Path]]]:
    """Align two path lists by basename for side-by-side display (A-only / B-only allowed)."""
    map_a = {p.name: p for p in paths_a}
    map_b = {p.name: p for p in paths_b}
    names = sorted(set(map_a) | set(map_b))
    return [{"name": n, "a": map_a.get(n), "b": map_b.get(n)} for n in names]


def overview_text(run_dir: Path) -> str:
    """Human-readable overview from SUMMARY.json / manifest / science_audit."""
    k = overview_kpis(run_dir)
    lines = [
        f"Shot: {k['shot']}",
        f"Status: {k['status']}",
        (
            f"Window: [{k['t_start']}, {k['t_end']}] s"
            if k["t_start"] is not None or k["t_end"] is not None
            else "Window: (unknown)"
        ),
    ]
    modes = k.get("modes") or {}
    if modes:
        lines.append("Modes: " + ", ".join(f"{a}={b}" for a, b in modes.items()))
    if k.get("n_scored") is not None:
        lines.append(f"Contracts scored: {k['n_scored']} (ok={k.get('metrics_ok')})")
    if k.get("efit_ok") is not None:
        lines.append(f"EFIT archive compare ok={k['efit_ok']}")
    if k.get("evolutive_ok") is not None or k.get("evolutive_ip_status"):
        if k.get("evolutive_clamp_tautology"):
            lines.append(
                f"Evolutive: clamp_tautology n_passive={k.get('evolutive_n_passive')} "
                f"early_stop={k.get('evolutive_early_stop')} "
                f"max_Raxis_drift_m={k.get('evolutive_max_drift_m')} "
                f"(Ip RMS under clamp is not fidelity)"
            )
        elif k.get("evolutive_ip_free_evolution"):
            lines.append(
                f"Evolutive Ip free evolution: ok={k.get('evolutive_ok')} "
                f"rms_A={k.get('evolutive_rms_A')} early_stop={k.get('evolutive_early_stop')}"
            )
        else:
            lines.append(
                f"Evolutive: status={k.get('evolutive_ip_status')} ok={k['evolutive_ok']} "
                f"rms_A={k.get('evolutive_rms_A')}"
            )
    if k.get("forward_n_converged") is not None or k.get("forward_not_dn_peer"):
        lines.append(
            f"Forward gate: converged={k.get('forward_n_converged')}/{k.get('forward_n_times')} "
            f"not_inverse_dn_peer={k.get('forward_not_dn_peer', True)} "
            f"window={k.get('forward_window_currents')}"
        )
    if k.get("profile_source") or k.get("profile_traj_status"):
        lines.append(
            "Profile trajectory: "
            f"source={k.get('profile_source')} status={k.get('profile_traj_status')} "
            f"fit={k.get('profile_fit_mode')} knots={k.get('profile_n_knots')}"
            + (f" sha={k.get('profile_sha256_short')}" if k.get("profile_sha256_short") else "")
        )
    if k.get("planner_status") or k.get("planner_present"):
        lines.append(
            "Planner: "
            f"status={k.get('planner_status')} knots={k.get('planner_n_knots')} "
            f"rms_V={k.get('planner_rms_V')}"
        )
    if k["blocking"]:
        lines.append("Blocking errors:")
        for e in k["blocking"]:
            lines.append(f"  - {e}")
    else:
        lines.append("Blocking errors: (none)")
    md = Path(run_dir) / "01_summary" / "SUMMARY.md"
    if md.is_file():
        lines.append("")
        lines.append(f"(Full write-up: {md.as_posix()})")
    return "\n".join(lines)


def metrics_table_rows(metrics: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not metrics:
        return []
    per = metrics.get("per_contract") or {}
    rows: List[Dict[str, Any]] = []
    if isinstance(per, dict):
        for name, stats in per.items():
            if not isinstance(stats, dict):
                continue
            rows.append(
                {
                    "contract": name,
                    "rms": stats.get("rms"),
                    "mae": stats.get("mae"),
                    "max_abs": stats.get("max_abs"),
                    "n": stats.get("n"),
                }
            )
    return rows


_PREFERRED_DOWNLOADS = (
    "00_START_HERE.txt",
    "01_summary/SUMMARY.md",
    "01_summary/SUMMARY.json",
    "01_summary/science_audit.json",
    "manifest.json",
    "progress.json",
    "03_reconstruction/metrics/reconstruction_metrics.json",
    "04_efit_compare/COMPARE.json",
    "04_efit_compare/COMPARE.md",
    "04_efit_compare/shape_scorecard.json",
    "04_efit_compare/shape_scorecard.csv",
    "08_gsfit/GSFIT.json",
    "08_gsfit/GSFIT.md",
    "inputs/profile_trajectory_authority/profile_trajectory.json",
    "inputs/profile_trajectory_authority/profile_trajectory_authority.json",
    "03_reconstruction/evolutive/evolutive_meta.json",
    "03_reconstruction/evolutive_plan/evolutive_from_plan_meta.json",
    "07_planner/PLANNER.json",
    "07_planner/PLANNER.md",
    "07_planner/shape_targets.json",
    "07_planner/planning_residual_vs_measured_V.csv",
    "07_planner/planning_residual_timeseries.csv",
    "07_planner/planning_voltage_by_circuit.png",
    "07_planner/planning_current_by_circuit.png",
    "07_planner/planning_voltage_delta.png",
    "07_planner/planning_current_delta.png",
    "07_planner/planning_voltage_residual.png",
    "07_planner/planning_current_residual.png",
    "07_planner/isoflux_residual.json",
    "07_planner/picard.json",
    "07_planner/plasma_scalars.json",
    "07_planner/planned_currents.csv",
    "07_planner/planned_voltages.csv",
    "07_planner/planning_iv_interactive.html",
    "04_efit_compare/plots/freegsnke_efit_side_by_side.gif",
    "04_efit_compare/plots/side_by_side_meta.json",
    "inputs/shape_targets_authority/shape_targets.json",
)


def catalog_quick(run_dir: Path) -> List[Dict[str, Any]]:
    """Known summary/metrics files only — no tree walks (safe for Overview)."""
    run_dir = Path(run_dir)
    items: List[Dict[str, Any]] = []
    for rel in _PREFERRED_DOWNLOADS:
        p = run_dir / rel
        try:
            if not p.is_file():
                continue
            items.append(
                {
                    "rel": rel.replace("\\", "/"),
                    "name": p.name,
                    "kind": p.suffix.lstrip(".").lower() or "file",
                    "bytes": p.stat().st_size,
                    "group": "summary",
                }
            )
        except OSError:
            continue
    return items


def catalog_downloadables(run_dir: Path) -> List[Dict[str, Any]]:
    """Flat catalog of user-facing downloadable artifacts under a run."""
    run_dir = Path(run_dir)
    if not run_dir.is_dir():
        return []
    items = catalog_quick(run_dir)
    seen = {it["rel"] for it in items}
    groups = [
        ("plots", measured_plot_paths(run_dir) + residual_plot_paths(run_dir) + efit_plot_paths(run_dir) + planner_plot_paths(run_dir)),
        ("gifs", gif_paths(run_dir)),
        ("csv", residual_csv_paths(run_dir) + planner_csv_paths(run_dir)),
    ]
    for rel_dir in ("02_measured_data", "04_efit_compare", "03_reconstruction/metrics", "07_planner"):
        d = _open_dir(run_dir / rel_dir)
        if d is None:
            continue
        try:
            for name in os.listdir(d):
                if not name.lower().endswith(".csv"):
                    continue
                groups.append(("csv", [d / name]))
        except OSError:
            continue

    for group, paths in groups:
        for p in paths:
            try:
                if not p.is_file():
                    continue
            except OSError:
                continue
            suf = p.suffix.lower()
            if group == "gifs" and suf != ".gif":
                continue
            if group == "plots" and suf not in _IMAGE_EXTS:
                continue
            if group == "csv" and suf != ".csv":
                continue
            if suf not in DOWNLOAD_EXTS and group not in {"plots", "gifs", "csv"}:
                continue
            rel = rel_posix(p, run_dir)
            if rel in seen or rel.startswith(".."):
                continue
            # Only serve paths that safe_resolve_under accepts.
            if safe_resolve_under(run_dir, rel) is None:
                continue
            seen.add(rel)
            try:
                nbytes = p.stat().st_size
            except OSError:
                nbytes = 0
            items.append(
                {
                    "rel": rel,
                    "name": p.name,
                    "kind": suf.lstrip(".") or "file",
                    "bytes": nbytes,
                    "group": group,
                }
            )
    return items


def build_run_zip_bytes(
    run_dir: Path,
    *,
    include_groups: Optional[Sequence[str]] = None,
    max_files: int = 400,
) -> bytes:
    """Zip selected downloadable artifacts for local save."""
    run_dir = Path(run_dir)
    wanted = set(include_groups) if include_groups else None
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in catalog_downloadables(run_dir):
            if wanted is not None and item["group"] not in wanted:
                continue
            if n >= max_files:
                break
            path = safe_resolve_under(run_dir, item["rel"])
            if path is None:
                continue
            zf.write(path, arcname=f"{run_dir.name}/{item['rel']}")
            n += 1
    return buf.getvalue()


def results_fingerprint(run_dir: Optional[Path]) -> str:
    """Stable-ish fingerprint so UI refreshes results only when content changes."""
    if run_dir is None or not Path(run_dir).is_dir():
        return ""
    run_dir = Path(run_dir)
    parts: List[str] = [run_dir.name]
    for rel in (
        "progress.json",
        "manifest.json",
        "01_summary/SUMMARY.json",
        "01_summary/SUMMARY.md",
        "07_planner/PLANNER.json",
        "04_efit_compare/COMPARE.json",
        "04_efit_compare/shape_scorecard.json",
        "04_efit_compare/plots/side_by_side_meta.json",
        "08_gsfit/GSFIT.json",
        "03_reconstruction/metrics/reconstruction_metrics.json",
        "03_reconstruction/evolutive/evolutive_meta.json",
        "03_reconstruction/evolutive_plan/evolutive_from_plan_meta.json",
        "downstream/torax/export_manifest.json",
        "downstream/torax/geqdsk_t0.eqdsk",
        "05_downstream/torax/export_manifest.json",
        "05_downstream/torax/geqdsk_t0.eqdsk",
    ):
        p = run_dir / rel
        try:
            if p.is_file():
                st = p.stat()
                parts.append(f"{rel}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append(rel)
    # Directory mtimes catch plot/GIF-only updates that leave JSON unchanged.
    for drel in (
        "03_reconstruction/presentation",
        "03_reconstruction/evolutive",
        "04_efit_compare/plots",
        "07_planner",
        "downstream/torax",
        "05_downstream/torax",
    ):
        d = run_dir / drel
        try:
            if d.is_dir():
                st = d.stat()
                parts.append(f"{drel}/:{st.st_mtime_ns}")
        except OSError:
            parts.append(drel)
    return "|".join(parts)
