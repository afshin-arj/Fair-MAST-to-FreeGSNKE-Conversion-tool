"""Shot catalogue: UKAEA Open Data programme/objective role for a typed shot.

Covers the snapshot fetch/parse/validate script, the offline loader + lookup
(honest misses for gaps/out-of-range/broken snapshots), and the UI role strip.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from mast_freegsnke.shot_catalogue import ShotCatalogue, load_catalogue  # noqa: E402

SNAPSHOT = ROOT / "configs" / "shot_catalogue.json"

_FIXTURE_HTML = """
<html><body>
<table id="programme-table">
  <thead><tr>
    <th>Experiment date</th><th>Programme</th><th>Objective</th>
    <th>Shot Start</th><th>Shot End</th><th>Shot Count</th>
    <th>Analysed Data File Count</th><th>Image File Count</th>
  </tr></thead>
  <tbody>
    <tr>
      <td><a href="?ccfe-ta=1">2013-09-12</a></td>
      <td><a href="?ccfe-ta=1">RMPs at high and low collisionality</a></td>
      <td><a href="?ccfe-ta=1">1. Perform RMPs  2. NTM studies</a></td>
      <td><a href="?ccfe-ta=1">30180</a></td>
      <td><a href="?ccfe-ta=1">30210</a></td>
      <td><a href="?ccfe-ta=1">31</a></td>
      <td><a href="?ccfe-ta=1">100</a></td>
      <td><a href="?ccfe-ta=1">40</a></td>
    </tr>
    <tr>
      <td><a href="?ccfe-ta=2">2013-09-17</a></td>
      <td><a href="?ccfe-ta=2"></a></td>
      <td><a href="?ccfe-ta=2"></a></td>
      <td><a href="?ccfe-ta=2">30247</a></td>
      <td><a href="?ccfe-ta=2">30272</a></td>
      <td><a href="?ccfe-ta=2">26</a></td>
      <td><a href="?ccfe-ta=2">10</a></td>
      <td><a href="?ccfe-ta=2">5</a></td>
    </tr>
  </tbody>
</table>
</body></html>
"""


def test_fetch_script_parses_and_validates() -> None:
    import fetch_shot_catalogue as fsc

    cat = fsc.build_catalogue(_FIXTURE_HTML, source_url="https://example.test/", fetched_utc="2026-01-01T00:00:00Z")
    assert cat["n_rows"] == 2
    assert cat["shot_min"] == 30180
    assert cat["shot_max"] == 30272
    # Gap 30211-30246 must be recorded explicitly, not silently bridged.
    assert cat["gaps"] == [[30211, 30246]]
    e0 = cat["entries"][0]
    assert e0["programme"] == "RMPs at high and low collisionality"
    assert e0["shot_start"] == 30180 and e0["shot_end"] == 30210

    # Overlapping ranges are rejected (unambiguous lookup is a precondition).
    bad = _FIXTURE_HTML.replace(">30247<", ">30200<")
    with pytest.raises(ValueError, match="overlap"):
        fsc.build_catalogue(bad, source_url="x", fetched_utc="y")

    # A page without the table must fail, not write an empty snapshot.
    with pytest.raises(ValueError, match="no catalogue rows"):
        fsc.build_catalogue("<html><body><p>moved</p></body></html>", source_url="x", fetched_utc="y")


def test_loader_lookup_and_honest_misses(tmp_path: Path) -> None:
    import fetch_shot_catalogue as fsc

    cat = fsc.build_catalogue(_FIXTURE_HTML, source_url="https://example.test/", fetched_utc="2026-01-01T00:00:00Z")
    p = tmp_path / "shot_catalogue.json"
    p.write_text(json.dumps(cat), encoding="utf-8")

    c = load_catalogue(p)
    assert c.ok and c.status == "ok"
    assert c.n_rows == 2
    # In-range shot resolves to its own row.
    role = c.lookup(30201)
    assert role is not None
    assert role.programme == "RMPs at high and low collisionality"
    assert role.shot_start == 30180 and role.shot_end == 30210
    # Boundaries are inclusive.
    assert c.lookup(30180) is not None and c.lookup(30210) is not None
    # Gap shot: honest miss (no borrowing from neighbouring ranges).
    assert c.lookup(30220) is None
    # Outside span: honest miss.
    assert c.lookup(19031) is None and c.lookup(99999) is None
    # describe() is JSON-friendly and carries provenance.
    d = c.describe(30201)
    assert d is not None and d["shot"] == 30201
    assert d["source_url"] == "https://example.test/"
    assert c.describe(30220) is None
    # Garbage inputs never resolve.
    assert c.lookup(None) is None
    assert c.lookup("abc") is None


def test_loader_missing_and_invalid_snapshots(tmp_path: Path) -> None:
    missing = load_catalogue(tmp_path / "nope.json")
    assert missing.status == "missing" and not missing.ok
    assert missing.lookup(30201) is None
    assert "not found" in missing.error

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    inv = load_catalogue(bad)
    assert inv.status == "invalid" and inv.lookup(30201) is None

    wrong_schema = tmp_path / "schema.json"
    wrong_schema.write_text(json.dumps({"schema": "other/9", "entries": []}), encoding="utf-8")
    assert load_catalogue(wrong_schema).status == "invalid"

    overlap = tmp_path / "overlap.json"
    overlap.write_text(
        json.dumps(
            {
                "schema": "shot_catalogue/1",
                "entries": [
                    {"shot_start": 1, "shot_end": 10, "date": "d", "programme": "p", "objective": "o"},
                    {"shot_start": 5, "shot_end": 20, "date": "d", "programme": "p", "objective": "o"},
                ],
            }
        ),
        encoding="utf-8",
    )
    assert load_catalogue(overlap).status == "invalid"


@pytest.mark.skipif(not SNAPSHOT.is_file(), reason="shipped catalogue snapshot missing")
def test_shipped_snapshot_resolves_canonical_shot() -> None:
    c = load_catalogue(SNAPSHOT)
    assert c.ok, c.error
    assert c.n_rows >= 700
    assert c.shot_min == 19031 and c.shot_max == 30473
    role = c.lookup(30201)
    assert role is not None
    assert role.programme  # not empty for this known shot
    assert role.objective
    assert role.date == "2013-09-12"
    assert role.shot_start <= 30201 <= role.shot_end
    # A documented gap must resolve to nothing.
    if c.gaps:
        g = c.gaps[0]
        assert c.lookup(g[0]) is None


def test_ui_role_states() -> None:
    pytest.importorskip("dash")
    pytest.importorskip("dash_bootstrap_components")
    from mast_freegsnke_ui import panels

    empty = str(panels.shot_role(None))
    assert "shot-role" in empty and "Programme" not in empty

    typing = str(panels.shot_role({"status": "typing"}))
    assert "full shot number" in typing

    ok = panels.shot_role(
        {
            "status": "ok",
            "shot": 30201,
            "date": "2013-09-12",
            "programme": "RMPs",
            "objective": "1. Perform RMPs",
            "shot_start": 30180,
            "shot_end": 30210,
            "source_url": "https://opendata.ukaea.uk/mast-data/",
            "fetched_utc": "2026-01-01T00:00:00Z",
        }
    )
    s = str(ok)
    assert "RMPs" in s
    assert "1. Perform RMPs" in s
    assert "30180" in s and "30210" in s
    assert "opendata.ukaea.uk" in s

    miss = str(panels.shot_role({"status": "not_found", "shot": 19191, "span_label": "catalogue covers 19031-30473"}))
    assert "No catalogue entry" in miss and "19191" in miss

    unavail = str(panels.shot_role({"status": "unavailable", "error": "catalogue snapshot not found: x"}))
    assert "Catalogue unavailable" in unavail and "not found" in unavail


def test_app_wires_shot_role_callback(tmp_path: Path) -> None:
    pytest.importorskip("dash")
    pytest.importorskip("dash_bootstrap_components")
    from mast_freegsnke_ui.app import create_app
    from mast_freegsnke_ui.run_manager import RunManager

    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "default.json").write_text("{}", encoding="utf-8")
    # No catalogue snapshot in tmp repo root → app must still build (honest miss state).
    app = create_app(
        repo_root=tmp_path,
        runs_dir=tmp_path / "SHOT",
        config_path=tmp_path / "configs" / "default.json",
        run_manager=RunManager(),
    )
    layout = str(app.layout)
    assert 'id="shot-role"' in layout or "shot-role" in layout
    outs = " ".join(app.callback_map.keys())
    assert "shot-role" in outs
