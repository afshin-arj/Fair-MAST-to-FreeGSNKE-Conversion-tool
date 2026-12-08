"""Pre-flight programme screen: shot-catalogue role -> FreeGSNKE suitability advisories.

Answers "should the user even attempt this shot?" *before* any download or
solve, using the declared ``configs/shot_catalogue.json`` snapshot (programme,
objective, analysed-file counts — never fetched at runtime).

Philosophy
----------
- **Report-only.** Advisories never flip ``suitable`` — data availability
  remains the blocking gate in ``shot_suitability`` (law 3: block only on
  certain facts). A commissioning-labelled shot that somehow has full Level-2
  data still runs; the operator simply knew beforehand.
- **Declared rules.** Every classification is a keyword/regex in the tables
  below — auditable, no magic. Matched keywords are echoed in each advisory
  so a reviewer can see *why* a tier was assigned (law 6).
- **Honest unknowns.** Catalogue gaps / out-of-range shots get
  ``unknown_provenance`` instead of a guessed verdict (law 4); a missing
  snapshot yields ``status=unavailable`` with no advisories at all.
- **0 analysed files** (UKAEA's own count for the experiment) is a strong
  data-absence signal and is surfaced as a warning, not a silent pass.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .shot_catalogue import ShotCatalogue, load_catalogue

# Repo-root snapshot (CWD-independent; falls back to the module default path).
def _snapshot_path() -> Optional[Path]:
    cand = Path(__file__).resolve().parents[2] / "configs" / "shot_catalogue.json"
    if cand.is_file():
        return cand
    return None


# (code, severity, scope, keywords) — case-insensitive substring rules.
# scope="programme": matched against the programme title ONLY (warn-tier rules —
#   objectives mix multiple day activities and would over-trigger).
# scope="any": programme + objective (info-tier rules — softer claims).
_KEYWORD_RULES: Tuple[Tuple[str, str, str, Tuple[str, ...]], ...] = (
    (
        "plasma_unlikely",
        "warn",
        "programme",
        (
            "commissioning",
            "comissioning",  # sic — catalogue typo (shot 19058)
            "commission",
            "tf test",
            "sliding joint",
            "laser",
            "gdc",
            "glow discharge",
            "valve calibration",
            "cyano-ester",
            "cyanate ester",
            "test shot",
        ),
    ),
    (
        "wall_conditioning",
        "info",
        "any",
        (
            "conditioning",
            "boronisation",
            "boronization",
            "boronising",
            "boronizing",
        ),
    ),
    (
        "diagnostic_calibration",
        "info",
        "any",
        (
            "calibration",
            "callibration",
            "rmann",
            "rayliegh",
            "beam into gas",
            "beam-into-gas",
        ),
    ),
    (
        "external_3d_fields",
        "info",
        "any",
        (
            "error field",
            "error-field",
            "ef correction",
            "elm coil",
            "elm control",
            "elm mitigation",
        ),
    ),
)

# Regex rules (word boundaries where substring matching would over-trigger).
_REGEX_RULES: Tuple[Tuple[str, str, str, Tuple[re.Pattern, ...]], ...] = (
    (
        "disruption_focus",
        "warn",
        "programme",
        (re.compile(r"\bdisrupt", re.I), re.compile(r"\bIRE\b"), re.compile(r"\bVDE\b")),
    ),
    (
        "external_3d_fields",
        "info",
        "any",
        (re.compile(r"\bRMP\b", re.I), re.compile(r"\bECC\b", re.I)),
    ),
)

# Tier priority (first match wins); None entry => plausible.
_TIER_ORDER: Tuple[Optional[str], ...] = (
    "unknown_provenance",
    "plasma_unlikely",
    "disruption_focus",
    "wall_conditioning",
    "diagnostic_calibration",
    "external_3d_fields",
    None,  # plausible_physics_shot
)

_MESSAGES = {
    "plasma_unlikely": (
        "Programme/objective suggests non-plasma operations (matched {kw}) — a "
        "FreeGSNKE equilibrium solve is likely inapplicable to this shot."
    ),
    "disruption_focus": (
        "Programme focuses on disruptions/IREs (matched {kw}) — expect short or "
        "quenching Ip windows; a formed-plasma analysis window may be absent."
    ),
    "wall_conditioning": (
        "Wall-conditioning/boronisation campaign (matched {kw}) — low-Ip "
        "conditioning plasmas; equilibrium quality may be marginal."
    ),
    "diagnostic_calibration": (
        "Calibration campaign (matched {kw}) — plasma content varies by shot; "
        "confirm a formed-plasma window before trusting an equilibrium."
    ),
    "external_3d_fields": (
        "External 3D fields in programme (matched {kw}) — the axisymmetric "
        "Grad-Shafranov assumption may be imperfect for these shots."
    ),
    "no_analysed_files": (
        "UKAEA Open Data lists 0 analysed files for this experiment — Level-2 "
        "data is likely absent for its shots."
    ),
    "unknown_provenance": (
        "No catalogue entry for this shot — programme unknown; suitability "
        "cannot be pre-assessed here (data-availability checks still apply)."
    ),
}


@dataclass
class ProgrammeScreen:
    """Advisory screen result for one shot (never raises to callers)."""

    shot: int
    status: str = "ok"  # ok | no_entry | unavailable
    tier: str = "unknown"  # see _TIER_ORDER (+ "plausible_physics_shot")
    advisories: List[Dict[str, str]] = field(default_factory=list)
    entry: Optional[Dict[str, Any]] = None

    @property
    def has_warnings(self) -> bool:
        return any(a.get("severity") == "warn" for a in self.advisories)

    def messages(self) -> List[str]:
        """Plain-string form for ShotSuitability.advisories consumers."""
        return [f"{a['code']}: {a['message']}" for a in self.advisories]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "shot": int(self.shot),
            "status": self.status,
            "tier": self.tier,
            "advisories": [dict(a) for a in self.advisories],
            "entry": dict(self.entry) if self.entry else None,
        }


def _add(
    out: List[Dict[str, str]], code: str, severity: str, matched: List[str]
) -> None:
    if any(a["code"] == code for a in out):
        return
    out.append(
        {
            "code": code,
            "severity": severity,
            "message": _MESSAGES[code].format(kw=", ".join(f"'{m}'" for m in matched[:4])),
        }
    )


def screen_shot(
    shot: Optional[int],
    catalogue: Optional[ShotCatalogue] = None,
    *,
    snapshot_path: Optional[Path] = None,
) -> ProgrammeScreen:
    """Classify a shot's programme for FreeGSNKE pre-flight advisories.

    Pure offline: consults only the declared catalogue snapshot.
    """
    try:
        n = int(shot)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ProgrammeScreen(
            shot=0,
            status="unavailable",
            tier="unknown",
        )

    cat = catalogue if catalogue is not None else load_catalogue(
        snapshot_path if snapshot_path is not None else _snapshot_path()
    )
    if not cat.ok:
        return ProgrammeScreen(shot=n, status="unavailable", tier="unknown")

    role = cat.lookup(n)
    if role is None:
        adv = [
            {
                "code": "unknown_provenance",
                "severity": "warn",
                "message": _MESSAGES["unknown_provenance"],
            }
        ]
        return ProgrammeScreen(shot=n, status="no_entry", tier="unknown_provenance", advisories=adv)

    prog_text = str(role.programme or "")
    full_text = f"{prog_text} {role.objective}"

    def _scope_text(scope: str) -> str:
        return prog_text if scope == "programme" else full_text

    found: List[Dict[str, str]] = []
    matched_by_code: Dict[str, List[str]] = {}

    for code, severity, scope, keywords in _KEYWORD_RULES:
        hay = _scope_text(scope)
        hits = [k for k in keywords if k.lower() in hay.lower()]
        if hits:
            matched_by_code.setdefault(code, []).extend(hits)
            _add(found, code, severity, hits)

    for code, severity, scope, patterns in _REGEX_RULES:
        hay = _scope_text(scope)
        hits: List[str] = []
        for pat in patterns:
            for m in pat.finditer(hay):
                hits.append(m.group(0))
        if hits:
            matched_by_code.setdefault(code, []).extend(hits)
            _add(found, code, severity, hits)

    if role.analysed_files == 0:
        _add(found, "no_analysed_files", "warn", ["analysed_files=0"])

    tier = next(
        (c for c in _TIER_ORDER if c is not None and any(a["code"] == c for a in found)),
        "plausible_physics_shot",
    )
    entry = {
        "date": role.date,
        "programme": role.programme,
        "objective": role.objective,
        "shot_start": role.shot_start,
        "shot_end": role.shot_end,
        "analysed_files": role.analysed_files,
        "image_files": role.image_files,
    }
    return ProgrammeScreen(shot=n, status="ok", tier=tier, advisories=found, entry=entry)
