"""Shot catalogue: shot number -> UKAEA Open Data programme/objective role.

Authority is the declared snapshot ``configs/shot_catalogue.json`` written by
``scripts/fetch_shot_catalogue.py`` (source URL + fetch time recorded inside).
This module never fetches the web page at runtime — it only reads the snapshot.

Honesty rules (design law 4 — do not invent):
  * A shot inside a listed range resolves to that row's date/programme/objective.
  * A shot in a catalogue gap, outside the covered span, or when the snapshot is
    missing/invalid resolves to ``None`` — the UI says "no catalogue entry";
    it never guesses a role from neighbouring ranges.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = "shot_catalogue/1"
DEFAULT_RELATIVE_PATH = Path("configs") / "shot_catalogue.json"


@dataclass(frozen=True)
class ShotRole:
    """One catalogue row covering [shot_start, shot_end]."""

    shot_start: int
    shot_end: int
    date: str
    programme: str
    objective: str
    shot_count: Optional[int] = None
    analysed_files: Optional[int] = None
    image_files: Optional[int] = None


@dataclass
class ShotCatalogue:
    """Loaded snapshot plus load diagnostics (never raises to callers)."""

    roles: List[ShotRole] = field(default_factory=list)
    source_url: str = ""
    fetched_utc: str = ""
    n_rows: int = 0
    shot_min: Optional[int] = None
    shot_max: Optional[int] = None
    gaps: List[List[int]] = field(default_factory=list)
    status: str = "missing"  # ok | missing | invalid
    error: str = ""
    path: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def lookup(self, shot: Optional[int]) -> Optional[ShotRole]:
        """Resolve a shot number to its catalogue row; ``None`` when not covered."""
        if shot is None or not self.ok:
            return None
        try:
            n = int(shot)
        except (TypeError, ValueError):
            return None
        # Binary search over sorted, non-overlapping ranges.
        lo, hi = 0, len(self.roles) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            r = self.roles[mid]
            if n < r.shot_start:
                hi = mid - 1
            elif n > r.shot_end:
                lo = mid + 1
            else:
                return r
        return None

    def describe(self, shot: Optional[int]) -> Optional[Dict[str, Any]]:
        """JSON-friendly role dict for UI/provenance consumers, or ``None``."""
        r = self.lookup(shot)
        if r is None:
            return None
        return {
            "shot": int(shot),  # type: ignore[arg-type]
            "date": r.date,
            "programme": r.programme,
            "objective": r.objective,
            "shot_start": r.shot_start,
            "shot_end": r.shot_end,
            "source_url": self.source_url,
            "fetched_utc": self.fetched_utc,
        }


def _invalid(path: Path, error: str) -> ShotCatalogue:
    return ShotCatalogue(status="invalid", error=error, path=str(path))


def load_catalogue(path: Optional[Path] = None) -> ShotCatalogue:
    """Load the snapshot; never raises — status/error carry the diagnosis."""
    p = Path(path) if path is not None else DEFAULT_RELATIVE_PATH
    if not p.is_file():
        return ShotCatalogue(status="missing", error=f"catalogue snapshot not found: {p.as_posix()}", path=str(p))
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return _invalid(p, f"catalogue unreadable: {type(e).__name__}: {e}")
    if not isinstance(obj, dict):
        return _invalid(p, "catalogue root is not an object")
    if obj.get("schema") != SCHEMA:
        return _invalid(p, f"unexpected schema {obj.get('schema')!r} (want {SCHEMA!r})")
    raw_entries = obj.get("entries")
    if not isinstance(raw_entries, list) or not raw_entries:
        return _invalid(p, "catalogue entries missing or empty")

    roles: List[ShotRole] = []
    try:
        for e in raw_entries:
            start = int(e["shot_start"])
            end = int(e["shot_end"])
            if start > end:
                return _invalid(p, f"invalid range {start}-{end}")
            roles.append(
                ShotRole(
                    shot_start=start,
                    shot_end=end,
                    date=str(e.get("date") or ""),
                    programme=str(e.get("programme") or ""),
                    objective=str(e.get("objective") or ""),
                    shot_count=e.get("shot_count"),
                    analysed_files=e.get("analysed_files"),
                    image_files=e.get("image_files"),
                )
            )
    except (KeyError, TypeError, ValueError) as e:
        return _invalid(p, f"malformed entry: {type(e).__name__}: {e}")

    roles.sort(key=lambda r: (r.shot_start, r.shot_end))
    for a, b in zip(roles, roles[1:]):
        if b.shot_start <= a.shot_end:
            return _invalid(p, f"overlapping ranges {a.shot_start}-{a.shot_end} / {b.shot_start}-{b.shot_end}")

    gaps_raw = obj.get("gaps")
    gaps: List[List[int]] = []
    if isinstance(gaps_raw, list):
        for g in gaps_raw:
            try:
                gaps.append([int(g[0]), int(g[1])])
            except (TypeError, IndexError, ValueError):
                continue

    return ShotCatalogue(
        roles=roles,
        source_url=str(obj.get("source_url") or ""),
        fetched_utc=str(obj.get("fetched_utc") or ""),
        n_rows=int(obj.get("n_rows") or len(roles)),
        shot_min=int(obj["shot_min"]) if obj.get("shot_min") is not None else roles[0].shot_start,
        shot_max=int(obj["shot_max"]) if obj.get("shot_max") is not None else roles[-1].shot_end,
        gaps=gaps,
        status="ok",
        path=str(p),
    )
