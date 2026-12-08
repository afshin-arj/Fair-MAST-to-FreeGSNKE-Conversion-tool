#!/usr/bin/env python3
"""Snapshot the UKAEA Open Data MAST programme/objective catalogue.

Fetches https://opendata.ukaea.uk/mast-data/ and writes configs/shot_catalogue.json:
a declared, hashed lookup of shot number -> (date, programme, objective) used by the
UI to show what a shot was for when a number is typed or selected.

Design laws:
  * Source is cited (URL + fetch time + row count + shot span); nothing is invented.
  * Ranges are validated (start <= end, no overlaps) before writing; gaps are listed
    explicitly so the UI can honestly say "no catalogue entry" instead of guessing.
  * The pipeline/UI never fetches this page at runtime — the JSON snapshot is the
    authority. Re-run this script to refresh it.

Usage:
  python scripts/fetch_shot_catalogue.py --out configs/shot_catalogue.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SOURCE_URL = "https://opendata.ukaea.uk/mast-data/"
TABLE_ID = "programme-table"
SCHEMA = "shot_catalogue/1"
FETCH_TIMEOUT_S = 60


class _ProgrammeTableParser(HTMLParser):
    """Extract rows of the #programme-table table (date, programme, objective, ...)."""

    _CELLS = ("date", "programme", "objective", "shot_start", "shot_end",
              "shot_count", "analysed_files", "image_files")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_target_table = False
        self.in_tbody = False
        self.in_row = False
        self.in_cell = False
        self.current_cell: List[str] = []
        self.current_row: Dict[str, str] = {}
        self.cell_index = 0
        self.rows: List[Dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        ad = dict(attrs)
        if tag == "table" and ad.get("id") == TABLE_ID:
            self.in_target_table = True
            return
        if not self.in_target_table:
            return
        if tag == "tbody":
            self.in_tbody = True
        elif tag == "tr" and self.in_tbody:
            self.in_row = True
            self.current_row = {}
            self.cell_index = 0
        elif tag == "td" and self.in_row:
            self.in_cell = True
            self.current_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self.in_target_table:
            self.in_target_table = False
            self.in_tbody = False
            return
        if not self.in_target_table:
            return
        if tag == "tbody":
            self.in_tbody = False
        elif tag == "tr" and self.in_row:
            self.in_row = False
            if self.current_row:
                self.rows.append(self.current_row)
        elif tag == "td" and self.in_cell:
            self.in_cell = False
            key = self._CELLS[self.cell_index] if self.cell_index < len(self._CELLS) else f"extra_{self.cell_index}"
            self.current_row[key] = re.sub(r"\s+", " ", "".join(self.current_cell)).strip()
            self.cell_index += 1

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self.current_cell.append(data)


def _to_int(raw: str) -> Optional[int]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


def parse_table(html_text: str) -> List[Dict[str, object]]:
    """Parse programme-table rows into validated catalogue entries."""
    parser = _ProgrammeTableParser()
    parser.feed(html_text)
    entries: List[Dict[str, object]] = []
    for row in parser.rows:
        start = _to_int(row.get("shot_start", ""))
        end = _to_int(row.get("shot_end", ""))
        if start is None or end is None:
            continue  # header/blank row
        if start > end:
            raise ValueError(f"invalid range: shot_start={start} > shot_end={end}")
        entries.append(
            {
                "date": row.get("date", ""),
                "programme": row.get("programme", ""),
                "objective": row.get("objective", ""),
                "shot_start": start,
                "shot_end": end,
                "shot_count": _to_int(row.get("shot_count", "")),
                "analysed_files": _to_int(row.get("analysed_files", "")),
                "image_files": _to_int(row.get("image_files", "")),
            }
        )
    if not entries:
        raise ValueError("no catalogue rows parsed (page layout changed?)")
    return entries


def validate(entries: List[Dict[str, object]]) -> List[List[int]]:
    """Reject overlapping ranges; return explicit gaps between min and max shot."""
    ordered = sorted(entries, key=lambda e: (int(e["shot_start"]), int(e["shot_end"])))
    for a, b in zip(ordered, ordered[1:]):
        if int(b["shot_start"]) <= int(a["shot_end"]):
            raise ValueError(
                f"overlapping ranges: [{a['shot_start']}-{a['shot_end']}] and "
                f"[{b['shot_start']}-{b['shot_end']}]"
            )
    gaps: List[List[int]] = []
    prev_end = int(ordered[0]["shot_end"])
    for e in ordered[1:]:
        s = int(e["shot_start"])
        if s > prev_end + 1:
            gaps.append([prev_end + 1, s - 1])
        prev_end = max(prev_end, int(e["shot_end"]))
    return gaps


def build_catalogue(html_text: str, *, source_url: str, fetched_utc: str) -> Dict[str, object]:
    entries = parse_table(html_text)
    gaps = validate(entries)
    entries = sorted(entries, key=lambda e: (int(e["shot_start"]), int(e["shot_end"])))
    return {
        "schema": SCHEMA,
        "source_url": source_url,
        "fetched_utc": fetched_utc,
        "source_table_id": TABLE_ID,
        "n_rows": len(entries),
        "shot_min": int(entries[0]["shot_start"]),
        "shot_max": int(entries[-1]["shot_end"]),
        "gaps": gaps,
        "entries": entries,
    }


def fetch_html(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Fair-MAST-FreeGSNKE/shot-catalogue"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as resp:
        raw = resp.read()
    return raw.decode("utf-8", errors="replace")


def main() -> int:
    ap = argparse.ArgumentParser(description="Snapshot MAST programme/objective catalogue")
    ap.add_argument("--url", default=SOURCE_URL)
    ap.add_argument("--out", default="configs/shot_catalogue.json")
    ap.add_argument("--html-in", default=None, help="Parse a saved HTML file instead of fetching")
    ns = ap.parse_args()

    if ns.html_in:
        html_text = Path(ns.html_in).read_text(encoding="utf-8", errors="replace")
    else:
        try:
            html_text = fetch_html(ns.url)
        except Exception as e:  # network/HTTP failure must not write a partial snapshot
            print(f"[FAIL] fetch {ns.url}: {type(e).__name__}: {e}")
            return 1

    fetched_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        cat = build_catalogue(html_text, source_url=ns.url, fetched_utc=fetched_utc)
    except ValueError as e:
        print(f"[FAIL] parse/validate: {e}")
        return 1

    out = Path(ns.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(cat, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    out.write_text(payload, encoding="utf-8")
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    print(
        f"[OK] {out.as_posix()} rows={cat['n_rows']} "
        f"shots={cat['shot_min']}-{cat['shot_max']} gaps={len(cat['gaps'])} "
        f"sha256={digest[:16]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
