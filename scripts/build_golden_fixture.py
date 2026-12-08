"""Build tests/fixtures/golden_shot_30201_scorecard.json from the real local run.

Run explicitly by a developer (runtime never fetches; fixture is committed):
    python scripts/build_golden_fixture.py
"""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "SHOT" / "30201" / "04_efit_compare"
OUT = ROOT / "tests" / "fixtures" / "golden_shot_30201_scorecard.json"


def read_xy(path: Path) -> dict:
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    header = [h.strip().lower() for h in rows[0]]
    # find two coordinate columns (R/Z, ignore time)
    def col(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    ir, iz = col("r", "r_m"), col("z", "z_m")
    if ir is None or iz is None:
        if "time" in header and len(header) >= 3:
            ir, iz = 1, 2
        else:
            ir, iz = 0, 1
    rs, zs = [], []
    for row in rows[1:]:
        try:
            rs.append(float(row[ir]))
            zs.append(float(row[iz]))
        except (ValueError, IndexError):
            continue
    return {"r": rs, "z": zs}


def main() -> None:
    snapshot = json.loads((RUN / "efit_snapshot.json").read_text(encoding="utf-8"))
    scorecard = json.loads((RUN / "shape_scorecard.json").read_text(encoding="utf-8"))
    fg_shape = json.loads(
        (RUN / "forward_replay" / "freegsnke_forward_replay_shape.json").read_text(
            encoding="utf-8"
        )
    )
    efit_lcfs = read_xy(RUN / "efit_lcfs.csv")
    fg_lcfs = read_xy(RUN / "forward_replay" / "freegsnke_forward_replay_lcfs.csv")

    fixture = {
        "schema": "golden_shape_scorecard_fixture_v1",
        "provenance": {
            "shot": 30201,
            "source_run": "local SHOT/30201 (run artifacts are NOT committed)",
            "source_files": [
                "04_efit_compare/efit_snapshot.json",
                "04_efit_compare/shape_scorecard.json",
                "04_efit_compare/efit_lcfs.csv",
                "04_efit_compare/forward_replay/freegsnke_forward_replay_shape.json",
                "04_efit_compare/forward_replay/freegsnke_forward_replay_lcfs.csv",
            ],
            "archive": "FAIR-MAST Level-2 equilibrium (EFIT++ archive, Zarr)",
            "validation_reference": scorecard.get("validation_reference"),
            "extracted_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "builder": "scripts/build_golden_fixture.py",
            "tolerance_policy": (
                "Recompute-determinism only (rel 1e-9): the scorecard must reproduce these "
                "golden rows from the frozen inputs. Published physics tolerances from "
                "arXiv:2407.12432 are NOT transcribed here — do not invent them."
            ),
            "recorded_facts_note": (
                "Golden deltas (e.g. lcfs_mean_nn_symmetric=0.153 m) are recorded as facts "
                "from this run — not endorsed as adequate."
            ),
        },
        "inputs": {
            "efit_scalars": snapshot.get("scalars") or {},
            "t_efit_s": scorecard.get("t_efit_s"),
            "t_freegsnke_s": scorecard.get("t_freegsnke_s"),
            "time_align_note": scorecard.get("time_align_note"),
            "compare_mode": scorecard.get("compare_mode"),
            "psi_convention": scorecard.get("psi_convention"),
            "validation_reference": scorecard.get("validation_reference"),
            "efit_lcfs": efit_lcfs,
            "freegsnke_lcfs": fg_lcfs,
            "freegsnke_shape": fg_shape,
        },
        "expected": {
            "rows": scorecard.get("rows") or [],
            "lcfs_distance": scorecard.get("lcfs_distance") or {},
            "efit_midplane": scorecard.get("efit_midplane") or {},
            "n_rows_with_both": scorecard.get("n_rows_with_both"),
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(fixture, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    print(f"  efit_lcfs points: {len(efit_lcfs['r'])}, fg points: {len(fg_lcfs['r'])}")


if __name__ == "__main__":
    main()
