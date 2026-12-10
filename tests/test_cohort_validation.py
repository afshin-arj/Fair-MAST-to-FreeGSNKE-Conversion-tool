"""Cohort validation study (Tier-2 #6): measured disagreement aggregation.

Unit tests for discovery, honest statistics, threshold activation gates, the
report-only screen check, plus CLI and suitability integration.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pytest

from mast_freegsnke.cohort_validation import (
    MIN_SHOTS_FOR_ACTIVATION,
    CohortError,
    assess_cohort_for_shot,
    build_cohort_report,
    discover_cohort_runs,
    emit_cohort_thresholds,
    format_cohort_report,
    load_cohort_thresholds,
    load_shot_metrics,
    write_cohort_report,
)

REPO = Path(__file__).resolve().parents[1]


def _write_scorecard(
    run: Path,
    *,
    deltas: Dict[str, float],
    lcfs: Optional[float],
    with_replay: bool = True,
    pentland: Optional[Dict[str, float]] = None,
    pentland_rows_only: bool = False,
) -> Path:
    rows = [
        {
            "quantity": q,
            "unit": "m",
            "efit_archive": 1.0,
            "freegsnke": 1.0 + d,
            "delta_freegsnke_minus_efit": d,
            "available": True,
        }
        for q, d in deltas.items()
    ]
    # a row with no FreeGSNKE value must never become a fake delta
    rows.append(
        {
            "quantity": "x_point_r",
            "unit": "m",
            "efit_archive": 0.5,
            "freegsnke": None,
            "delta_freegsnke_minus_efit": None,
            "available": True,
        }
    )
    payload: Dict[str, Any] = {
        "rows": rows,
        "lcfs_distance": {"mean_nn_symmetric_m": lcfs},
    }
    if pentland is not None:
        # FreeGSNKE-only reference-threshold metrics: no EFIT delta column
        rows.append(
            {
                "quantity": "lcfs_zeta_max",
                "unit": "m",
                "efit_archive": None,
                "freegsnke": pentland["zeta_max_m"],
                "delta_freegsnke_minus_efit": None,
                "available": True,
            }
        )
        rows.append(
            {
                "quantity": "lcfs_eta_domain_mismatch",
                "unit": "",
                "efit_archive": None,
                "freegsnke": pentland["eta_domain_mismatch"],
                "delta_freegsnke_minus_efit": None,
                "available": True,
            }
        )
        if not pentland_rows_only:
            payload["pentland_zeta_eta"] = {
                "zeta_max_m": pentland["zeta_max_m"],
                "eta_domain_mismatch": pentland["eta_domain_mismatch"],
                "reference": "Pentland et al. arXiv:2407.12432 Sec. 5",
            }
    out = run / "04_efit_compare"
    out.mkdir(parents=True, exist_ok=True)
    sc = out / "shape_scorecard.json"
    sc.write_text(json.dumps(payload), encoding="utf-8")
    if with_replay:
        (out / "forward_replay").mkdir(exist_ok=True)
        (out / "forward_replay" / "FORWARD_REPLAY.json").write_text(
            json.dumps({"t_s": 0.3, "status": "ok"}), encoding="utf-8"
        )
    return sc


def _metrics(tmp_path: Path):
    a = tmp_path / "SHOT" / "30201"
    b = tmp_path / "SHOT" / "30205"
    _write_scorecard(a, deltas={"q95": 0.1, "R_out_midplane": -0.26}, lcfs=0.153)
    _write_scorecard(b, deltas={"q95": -0.3, "R_out_midplane": -0.14}, lcfs=0.121)
    return [
        load_shot_metrics(a, shot=30201),
        load_shot_metrics(b, shot=30205),
    ]


# --------------------------------------------------------------------------
# Discovery + per-shot loading
# --------------------------------------------------------------------------


def test_discovery_finds_only_numeric_dirs_with_scorecards(tmp_path: Path) -> None:
    runs = tmp_path / "SHOT"
    for name in ("30205", "30201", "99999", "notes", "cohort_validation_report.json"):
        d = runs / name
        if name.endswith(".json"):
            d.write_text("{}", encoding="utf-8")
            continue
        if name == "99999":
            d.mkdir(parents=True)  # run without efit_compare -> not discovered
            continue
        _write_scorecard(d, deltas={"q95": 0.1}, lcfs=0.2)
    found = discover_cohort_runs(runs)
    assert [e["shot"] for e in found] == [30201, 30205]
    assert discover_cohort_runs(tmp_path / "nope") == []


def test_load_shot_metrics_is_honest_about_missing_rows(tmp_path: Path) -> None:
    run = tmp_path / "30201"
    sc = _write_scorecard(run, deltas={"q95": 0.1}, lcfs=0.153)
    m = load_shot_metrics(run, shot=30201)
    assert m["deltas"] == {"q95": 0.1}  # x_point_r delta is None -> absent, not 0
    assert m["lcfs_mean_nn_m"] == pytest.approx(0.153)
    assert m["t_s"] == pytest.approx(0.3)
    assert m["forward_replay_status"] == "ok"
    src = {s["path"]: s["sha256"] for s in m["sources"]}
    assert src["04_efit_compare/shape_scorecard.json"] == hashlib.sha256(
        sc.read_bytes()
    ).hexdigest()
    assert "04_efit_compare/forward_replay/FORWARD_REPLAY.json" in src


def test_load_shot_metrics_corrupt_scorecard_raises(tmp_path: Path) -> None:
    run = tmp_path / "30201"
    out = run / "04_efit_compare"
    out.mkdir(parents=True)
    (out / "shape_scorecard.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(CohortError, match="unreadable scorecard"):
        load_shot_metrics(run, shot=30201)


# --------------------------------------------------------------------------
# Aggregation statistics
# --------------------------------------------------------------------------


def test_report_statistics_are_exact(tmp_path: Path) -> None:
    m = _metrics(tmp_path)
    rep = build_cohort_report(m, runs_dir=tmp_path / "SHOT")
    assert rep["n_shots"] == 2
    assert rep["shots"] == [30201, 30205]

    q = rep["per_quantity"]["q95"]
    assert q["n"] == 2
    assert q["values_by_shot"] == {"30201": 0.1, "30205": -0.3}
    assert q["mean"] == pytest.approx(-0.1)
    assert q["median"] == pytest.approx(-0.1)
    assert q["rmse"] == pytest.approx(np.sqrt((0.1**2 + 0.3**2) / 2))
    assert q["max_abs"] == pytest.approx(0.3)
    assert q["p95_abs"] == pytest.approx(np.percentile([0.1, 0.3], 95))

    lcfs = rep["lcfs_mean_nn_m"]
    assert lcfs["n"] == 2
    assert lcfs["unit"] == "m"
    assert lcfs["values_by_shot"]["30201"] == pytest.approx(0.153)

    # rows without a FreeGSNKE value never enter the aggregation
    assert "x_point_r" not in rep["per_quantity"]


def test_report_proposes_thresholds_and_stamps_sources(tmp_path: Path) -> None:
    m = _metrics(tmp_path)
    rep = build_cohort_report(m, runs_dir=tmp_path / "SHOT")
    prop = rep["proposed_suitability_thresholds"]
    assert prop["status"] == "proposed_not_activated"
    assert prop["min_shots_for_activation"] == MIN_SHOTS_FOR_ACTIVATION
    assert "p95" in prop["derivation"]
    assert prop["thresholds"]["lcfs_mean_nn_m"] == pytest.approx(
        np.percentile([0.153, 0.121], 95)
    )
    assert prop["thresholds"]["q95"] == pytest.approx(np.percentile([0.1, 0.3], 95))
    assert len(rep["sources"]) == 4  # 2 scorecards + 2 forward replays
    for s in rep["sources"]:
        assert len(s["sha256"]) == 64


def test_report_without_lcfs_has_no_lcfs_threshold(tmp_path: Path) -> None:
    run = tmp_path / "SHOT" / "30201"
    _write_scorecard(run, deltas={"q95": 0.1}, lcfs=None, with_replay=False)
    rep = build_cohort_report([load_shot_metrics(run, shot=30201)], runs_dir=tmp_path / "SHOT")
    assert rep["lcfs_mean_nn_m"]["n"] == 0
    assert "lcfs_mean_nn_m" not in rep["proposed_suitability_thresholds"]["thresholds"]
    assert rep["per_quantity"]["q95"]["n"] == 1
    # Pentland metrics absent -> honest n=0 blocks, no invented thresholds
    assert rep["lcfs_zeta_max_m"]["n"] == 0
    assert rep["lcfs_eta_domain_mismatch"]["n"] == 0
    assert "lcfs_zeta_max_m" not in rep["proposed_suitability_thresholds"]["thresholds"]


def test_pentland_zeta_eta_aggregate_like_lcfs(tmp_path: Path) -> None:
    """Cohort aggregates the paper's boundary metrics (FreeGSNKE-only values)."""
    from mast_freegsnke.cohort_validation import ETA_KPI, ZETA_KPI

    runs = tmp_path / "SHOT"
    a = runs / "30201"
    b = runs / "30205"
    _write_scorecard(
        a, deltas={"q95": 0.1}, lcfs=0.153, pentland={"zeta_max_m": 0.1602, "eta_domain_mismatch": 0.0495}
    )
    _write_scorecard(
        b, deltas={"q95": -0.3}, lcfs=0.121, pentland={"zeta_max_m": 0.0405, "eta_domain_mismatch": 0.0188}
    )
    ma = load_shot_metrics(a, shot=30201)
    mb = load_shot_metrics(b, shot=30205)
    assert ma[ZETA_KPI] == pytest.approx(0.1602)
    assert ma[ETA_KPI] == pytest.approx(0.0495)
    assert mb[ZETA_KPI] == pytest.approx(0.0405)
    assert ma["units"][ZETA_KPI] == "m"
    assert ma["units"][ETA_KPI] == ""

    rep = build_cohort_report([ma, mb], runs_dir=runs)
    z = rep[ZETA_KPI]
    assert z["n"] == 2
    assert z["unit"] == "m"
    assert z["values_by_shot"] == {"30201": 0.1602, "30205": 0.0405}
    assert rep[ETA_KPI]["values_by_shot"]["30205"] == pytest.approx(0.0188)
    th = rep["proposed_suitability_thresholds"]["thresholds"]
    assert th[ZETA_KPI] == pytest.approx(np.percentile([0.1602, 0.0405], 95))
    assert th[ETA_KPI] == pytest.approx(np.percentile([0.0495, 0.0188], 95))

    txt = format_cohort_report(rep)
    txt.encode("ascii")
    assert ZETA_KPI in txt and ETA_KPI in txt


def test_pentland_metrics_fall_back_to_rows(tmp_path: Path) -> None:
    """Older scorecards without the pentland block still feed the cohort."""
    from mast_freegsnke.cohort_validation import ZETA_KPI

    run = tmp_path / "SHOT" / "30201"
    _write_scorecard(
        run,
        deltas={"q95": 0.1},
        lcfs=0.153,
        pentland={"zeta_max_m": 0.07, "eta_domain_mismatch": 0.05},
        pentland_rows_only=True,
    )
    m = load_shot_metrics(run, shot=30201)
    assert m[ZETA_KPI] == pytest.approx(0.07)
    assert m["lcfs_eta_domain_mismatch"] == pytest.approx(0.05)


def test_skipped_runs_are_recorded_with_reason(tmp_path: Path) -> None:
    rep = build_cohort_report(
        _metrics(tmp_path),
        runs_dir=tmp_path / "SHOT",
        skipped=[{"shot": 99999, "reason": "unreadable scorecard: boom"}],
    )
    assert rep["skipped"][0]["shot"] == 99999
    assert any("99999" in line for line in format_cohort_report(rep).splitlines())


def test_report_is_deterministic_and_ascii(tmp_path: Path) -> None:
    m = _metrics(tmp_path)
    r1 = build_cohort_report(m, runs_dir=tmp_path / "SHOT")
    r2 = build_cohort_report(m, runs_dir=tmp_path / "SHOT")
    assert r1 == r2
    p1 = write_cohort_report(r1, tmp_path / "a.json")
    p2 = write_cohort_report(r2, tmp_path / "b.json")
    assert p1.read_bytes() == p2.read_bytes()

    text = format_cohort_report(r1)
    text.encode("ascii")  # cp1252 consoles must not crash
    assert "Cohort validation: k=2" in text
    assert "lcfs_mean_nn_m" in text


# --------------------------------------------------------------------------
# Threshold activation gates
# --------------------------------------------------------------------------


def test_emit_refuses_cohort_below_activation_floor(tmp_path: Path) -> None:
    rep = build_cohort_report(_metrics(tmp_path), runs_dir=tmp_path / "SHOT")
    with pytest.raises(CohortError, match="k=2"):
        emit_cohort_thresholds(rep, tmp_path / "th.json", min_shots=10)


def test_emit_records_small_cohort_override_when_forced(tmp_path: Path) -> None:
    rep = build_cohort_report(_metrics(tmp_path), runs_dir=tmp_path / "SHOT")
    p = emit_cohort_thresholds(
        rep,
        tmp_path / "th.json",
        source_report=tmp_path / "rep.json",
        min_shots=10,
        allow_small_cohort=True,
    )
    obj = load_cohort_thresholds(p)
    assert obj["status"] == "active"
    assert obj["n_shots"] == 2
    assert obj["activation_override"] == {
        "reason": "allow_small_cohort_flag",
        "n_shots": 2,
        "min_shots": 10,
    }
    assert obj["thresholds"]["lcfs_mean_nn_m"] > 0.0


def test_emit_clean_activation_records_source_report_sha(tmp_path: Path) -> None:
    rep = build_cohort_report(_metrics(tmp_path), runs_dir=tmp_path / "SHOT")
    rep_path = write_cohort_report(rep, tmp_path / "rep.json")
    p = emit_cohort_thresholds(
        rep, tmp_path / "th.json", source_report=rep_path, min_shots=2
    )
    obj = load_cohort_thresholds(p)
    assert obj["activation_override"] is None
    assert obj["source_sha256"] == hashlib.sha256(rep_path.read_bytes()).hexdigest()
    assert obj["n_shots"] == 2


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"status": "proposed_not_activated"}, "status must be"),
        ({"status": "active", "thresholds": {}}, "non-empty"),
        ({"status": "active", "thresholds": {"q95": -1}}, "positive"),
        ({"status": "active", "thresholds": {"q95": "low"}}, "positive"),
    ],
)
def test_load_thresholds_rejects_malformed(tmp_path: Path, payload: Dict[str, Any], match: str) -> None:
    p = tmp_path / "th.json"
    base = {
        "authority_name": "cohort_thresholds",
        "status": "active",
        "thresholds": {"q95": 0.05},
        "source_sha256": "x" * 64,
    }
    base.update(payload)
    p.write_text(json.dumps(base), encoding="utf-8")
    with pytest.raises(CohortError, match=match):
        load_cohort_thresholds(p)


# --------------------------------------------------------------------------
# Screen-side check (report-only)
# --------------------------------------------------------------------------


def _thresholds_file(
    cfg_root: Path, *, thresholds: Optional[Dict[str, float]] = None, n_shots: int = 20
) -> Path:
    d = cfg_root / "configs"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "cohort_thresholds.json"
    p.write_text(
        json.dumps(
            {
                "authority_name": "cohort_thresholds",
                "authority_version": "1.0.0",
                "status": "active",
                "n_shots": n_shots,
                "shots": [30201, 30205],
                "thresholds": thresholds
                or {"lcfs_mean_nn_m": 0.1, "q95": 0.05},
                "derivation": "cohort p95 of |delta|",
                "basis": "measured disagreement from local runs",
                "activation_override": None,
                "source_sha256": "a" * 64,
            }
        ),
        encoding="utf-8",
    )
    return p


class _FakeCfg:
    def __init__(self, runs_dir: Path) -> None:
        self.runs_dir = runs_dir


def test_screen_check_is_not_activated_without_declared_file(tmp_path: Path) -> None:
    check, advs = assess_cohort_for_shot(
        _FakeCfg(tmp_path / "SHOT"), 30201, repo_root=tmp_path
    )
    assert check["status"] == "not_activated"
    assert "emit-thresholds" in check["note"]
    assert advs == []


def test_screen_check_reports_invalid_declared_file(tmp_path: Path) -> None:
    d = tmp_path / "configs"
    d.mkdir()
    (d / "cohort_thresholds.json").write_text("{broken", encoding="utf-8")
    check, advs = assess_cohort_for_shot(
        _FakeCfg(tmp_path / "SHOT"), 30201, repo_root=tmp_path
    )
    assert check["status"] == "invalid"
    assert "JSON" in check["error"]
    assert advs == []


def test_screen_check_is_unmeasured_before_any_run(tmp_path: Path) -> None:
    _thresholds_file(tmp_path)
    check, advs = assess_cohort_for_shot(
        _FakeCfg(tmp_path / "SHOT"), 30201, repo_root=tmp_path
    )
    assert check["status"] == "activated_no_measured_data"
    assert "UNMEASURED" in check["note"]
    assert advs == []


def test_screen_check_cites_cohort_when_measured_disagreement_exceeds(
    tmp_path: Path,
) -> None:
    _thresholds_file(tmp_path, thresholds={"lcfs_mean_nn_m": 0.1, "q95": 0.05})
    runs = tmp_path / "SHOT"
    _write_scorecard(
        runs / "30201", deltas={"q95": 0.2}, lcfs=0.153, with_replay=False
    )
    check, advs = assess_cohort_for_shot(_FakeCfg(runs), 30201, repo_root=tmp_path)
    assert check["status"] == "measured"
    assert check["cohort_n_shots"] == 20
    assert check["thresholds_source_sha256"] == "a" * 64
    exceeded = {e["quantity"] for e in check["exceeds"]}
    assert exceeded == {"lcfs_mean_nn_m", "q95"}
    assert check["unmeasured"] == []
    assert len(advs) == 2
    assert advs[0]["code"] == "cohort_disagreement_exceeds"
    assert advs[0]["severity"] == "warn"
    assert "aaaaaaaa" in advs[0]["message"]  # cited source sha prefix
    assert "k=20" in advs[0]["message"]
    # ASCII-safe message (cp1252 consoles)
    advs[0]["message"].encode("ascii")


def test_screen_check_clean_when_within_thresholds(tmp_path: Path) -> None:
    _thresholds_file(tmp_path, thresholds={"lcfs_mean_nn_m": 0.5, "q95": 0.5})
    runs = tmp_path / "SHOT"
    _write_scorecard(runs / "30201", deltas={"q95": 0.2}, lcfs=0.153, with_replay=False)
    check, advs = assess_cohort_for_shot(_FakeCfg(runs), 30201, repo_root=tmp_path)
    assert check["status"] == "measured"
    assert check["exceeds"] == []
    assert advs == []
    # quantities outside the declared thresholds are honestly unmeasured
    assert "R_out_midplane" not in check["measured"]


def test_screen_check_measures_pentland_thresholds(tmp_path: Path) -> None:
    _thresholds_file(tmp_path, thresholds={"lcfs_zeta_max_m": 0.1})
    runs = tmp_path / "SHOT"
    _write_scorecard(
        runs / "30201",
        deltas={"q95": 0.1},
        lcfs=0.153,
        with_replay=False,
        pentland={"zeta_max_m": 0.1602, "eta_domain_mismatch": 0.0495},
    )
    check, advs = assess_cohort_for_shot(_FakeCfg(runs), 30201, repo_root=tmp_path)
    assert check["status"] == "measured"
    assert check["measured"]["lcfs_zeta_max_m"] == pytest.approx(0.1602)
    assert [e["quantity"] for e in check["exceeds"]] == ["lcfs_zeta_max_m"]
    assert "lcfs_zeta_max_m" in advs[0]["message"]
    advs[0]["message"].encode("ascii")


# --------------------------------------------------------------------------
# Suitability integration (report-only: never flips suitable)
# --------------------------------------------------------------------------


def _suit_cfg(tmp_path: Path) -> Any:
    from mast_freegsnke.config import AppConfig

    return AppConfig(
        mastapp_base_url="https://example.invalid/json",
        required_groups=["pf_active", "magnetics", "wall"],
        optional_groups=[],
        level2_s3_prefix="s3://bucket/shots",
        s5cmd_path="s5cmd",
        s3_endpoint_url=None,
        s3_no_sign_request=True,
        s5cmd_timeout_s=5,
        runs_dir=tmp_path / "SHOT",
        cache_dir=tmp_path / "data_cache",
        formed_plasma_frac=0.8,
        s3_layout_patterns=["{prefix}/{shot}.zarr/{group}"],
        allow_missing_geometry=True,
        execute_freegsnke=False,
        freegsnke_run_mode="none",
        freegsnke_python=None,
        diagnostic_contracts_path=None,
        diagnostic_calibration_path=None,
        coil_map_path=None,
        voltage_map_path=None,
        evolutive_authority_path=None,
        passive_resistivity_path=None,
        enable_contract_metrics=False,
        enable_experimental_data=False,
        experimental_data_plots=False,
        experimental_data_include_l1=False,
        experimental_data_include_l3=False,
        execute_evolutive=False,
        machine_authority_dir=None,
        require_machine_authority=False,
        rebuild_machine_authority=False,
        provenance_hash_data=False,
        allow_cache_reuse=True,
        batch_abort_on_failure=False,
        enable_shot_suitability_gate=True,
    )


def _cache_all(cfg: Any, tmp_path: Path, shot: int) -> None:
    shot_dir = tmp_path / "data_cache" / f"shot_{shot}"
    for g in cfg.required_groups:
        d = shot_dir / f"{g}.zarr"
        d.mkdir(parents=True)
        (d / "zarr.json").write_text("{}", encoding="utf-8")


def test_suitability_carries_cohort_check_without_flipping_verdict(
    tmp_path: Path,
) -> None:
    from mast_freegsnke.shot_suitability import assess_shot_suitability

    cfg = _suit_cfg(tmp_path)
    _cache_all(cfg, tmp_path, 30201)
    rep = assess_shot_suitability(cfg, 30201, repo_root=tmp_path)
    assert rep.suitable is True  # cohort check never flips the verdict
    assert rep.checks["cohort_validation"]["status"] == "not_activated"
    assert not any("cohort_disagreement_exceeds" in a for a in rep.advisories)


def test_suitability_advises_with_cohort_citation_when_threshold_exceeded(
    tmp_path: Path,
) -> None:
    from mast_freegsnke.shot_suitability import assess_shot_suitability

    cfg = _suit_cfg(tmp_path)
    _cache_all(cfg, tmp_path, 30201)
    _thresholds_file(tmp_path, thresholds={"lcfs_mean_nn_m": 0.1})
    _write_scorecard(
        tmp_path / "SHOT" / "30201",
        deltas={"q95": 0.2},
        lcfs=0.153,
        with_replay=False,
    )
    rep = assess_shot_suitability(cfg, 30201, repo_root=tmp_path)
    assert rep.suitable is True  # advisory, not a gate
    chk = rep.checks["cohort_validation"]
    assert chk["status"] == "measured"
    assert chk["exceeds"][0]["quantity"] == "lcfs_mean_nn_m"
    adv = [a for a in rep.advisories if "cohort_disagreement_exceeds" in a]
    assert len(adv) == 1
    assert "cohort report" in adv[0]
    adv[0].encode("ascii")  # cp1252 consoles


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def test_cli_cohort_writes_report_and_prints_table(tmp_path: Path, capsys: Any) -> None:
    from mast_freegsnke.cli import main

    runs = tmp_path / "SHOT"
    _write_scorecard(runs / "30201", deltas={"q95": 0.1}, lcfs=0.153)
    _write_scorecard(runs / "30205", deltas={"q95": -0.3}, lcfs=0.121)
    out = tmp_path / "report.json"
    rc = main(
        [
            "cohort",
            "--runs-dir",
            str(runs),
            "--out",
            str(out),
            "--config",
            str(REPO / "configs" / "default.json"),
        ]
    )
    captured = capsys.readouterr().out
    assert rc == 0
    assert out.is_file()
    assert "Cohort validation: k=2" in captured
    assert "[OK] cohort report" in captured
    captured.encode("ascii")
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert rep["n_shots"] == 2


def test_cli_cohort_emit_refuses_then_allows_with_override(
    tmp_path: Path, capsys: Any
) -> None:
    from mast_freegsnke.cli import main

    runs = tmp_path / "SHOT"
    _write_scorecard(runs / "30201", deltas={"q95": 0.1}, lcfs=0.153)
    _write_scorecard(runs / "30205", deltas={"q95": -0.3}, lcfs=0.121)
    out = tmp_path / "report.json"
    th = tmp_path / "cohort_thresholds.json"
    base = [
        "cohort",
        "--runs-dir",
        str(runs),
        "--out",
        str(out),
        "--emit-thresholds",
        str(th),
        "--config",
        str(REPO / "configs" / "default.json"),
    ]
    rc = main(base)
    captured = capsys.readouterr().out
    assert rc == 2  # k=2 below default floor of 10
    assert "[FAIL]" in captured
    assert not th.exists()

    rc = main(base + ["--allow-small-cohort"])
    captured = capsys.readouterr().out
    assert rc == 0
    assert "[OK] cohort thresholds activated" in captured
    obj = load_cohort_thresholds(th)
    assert obj["activation_override"]["min_shots"] == 10
    assert obj["source_sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
