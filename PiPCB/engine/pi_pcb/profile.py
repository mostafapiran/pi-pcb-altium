"""What the reviewer has to be told: manufacturer, currents, voltages, accepted deviations.

The profile is a small JSON file named ``pi-pcb.json`` beside the board. Without it the review still
runs; checks that need a missing fact then answer "open" instead of guessing a verdict.

    {
      "schema": "pi-pcb/profile/1",
      "fab": "jlcpcb-2layer",
      "language": "fa",
      "temperature_rise_c": 10,
      "nets": {
        "+12V": {"current": 2.5, "voltage": 12},
        "/motor/*": {"current": 1.0},
        "AC_L": {"voltage": 230, "mains": true}
      },
      "waivers": [
        {"check": "ASM-02", "reason": "Hand assembled prototype", "approved_by": "N. K.", "until": "2027-03-01"},
        {"check": "FAB-07", "objects": ["J1"], "reason": "Edge connector"}
      ]
    }
"""
from __future__ import annotations

import datetime
import fnmatch
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import knowledge

SCHEMA = "pi-pcb/profile/1"
FILE_NAME = "pi-pcb.json"


class ProfileError(ValueError):
    """The profile cannot be used as written."""


@dataclass
class Waiver:
    check: str
    reason: str
    objects: List[str] = field(default_factory=list)
    approved_by: str = ""
    until: str = ""

    def covers(self, finding, today=None):
        if not fnmatch.fnmatchcase(finding.check, self.check):
            return False
        if self.until and (today or datetime.date.today()).isoformat() > self.until:
            return False
        if not self.objects:
            return True
        names = set(finding.objects) | set(finding.nets)
        return any(fnmatch.fnmatchcase(name, pattern) for name in names for pattern in self.objects)


@dataclass
class Profile:
    fab: str = ""                       # a key of knowledge.fabs(); empty: chosen from the layer count
    language: str = "en"
    temperature_rise_c: float = 10.0
    current_model: str = "ipc-2152"     # ipc-2152 | ipc-2152-vacuum | ipc-2221
    altitude_m: float = 0.0
    coating: str = "mask"               # mask | none | conformal
    pollution_degree: int = 2
    via_plating_mm: float = 0.02
    assembly: str = "machine"           # machine | hand | none
    panel_rails: bool = False           # the panel supplies conveyor rails and fiducials
    nets: Dict[str, dict] = field(default_factory=dict)
    options: Dict[str, dict] = field(default_factory=dict)      # per check: {"PWR-03": {"max_mm": 4}}
    disabled: List[str] = field(default_factory=list)
    waivers: List[Waiver] = field(default_factory=list)
    source: str = ""

    def match_nets(self, names):
        """Declarations per net. An exact name wins over a pattern; patterns apply in file order."""
        found = {}
        for pattern, declared in self.nets.items():
            if any(letter in pattern for letter in "*?["):
                for name in names:
                    if fnmatch.fnmatchcase(name, pattern):
                        found.setdefault(name, {}).update(declared)
        for name, declared in self.nets.items():
            if name in names:
                found.setdefault(name, {}).update(declared)
        return found

    def unmatched_nets(self, names):
        known = set(names)
        return [pattern for pattern in self.nets
                if pattern not in known and not any(fnmatch.fnmatchcase(name, pattern) for name in known)]

    def option(self, check, name, default):
        return self.options.get(check, {}).get(name, default)

    def fab_for(self, board):
        """(manufacturer limits, was it chosen by the user?)"""
        table = knowledge.fabs()
        if self.fab:
            if self.fab not in table:
                raise ProfileError(f"Unknown manufacturer profile {self.fab!r}. Known: {', '.join(sorted(table))}")
            return table[self.fab], True
        return table["generic-2layer" if len(board.copper_layers) <= 2 else "generic-multilayer"], False


def from_dict(data, source=""):
    if not isinstance(data, dict):
        raise ProfileError("The profile must be a JSON object")
    schema = data.get("schema", SCHEMA)
    if schema != SCHEMA:
        raise ProfileError(f"Unsupported profile schema {schema!r}; this version reads {SCHEMA!r}")
    known = {item for item in Profile.__dataclass_fields__ if item != "source"} | {"schema", "note"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ProfileError(f"Unknown profile keys: {', '.join(unknown)}")
    values = {key: value for key, value in data.items() if key in known and key not in ("schema", "note", "waivers")}
    waivers = []
    for entry in data.get("waivers", []):
        if not entry.get("check") or not str(entry.get("reason", "")).strip():
            raise ProfileError("Every waiver needs a check and a reason")
        waivers.append(Waiver(entry["check"], entry["reason"], list(entry.get("objects", [])),
                              entry.get("approved_by", ""), entry.get("until", "")))
    profile = Profile(**values, waivers=waivers, source=source)
    if profile.language not in ("en", "fa"):
        raise ProfileError("language must be 'en' or 'fa'")
    if profile.current_model not in ("ipc-2152", "ipc-2152-vacuum", "ipc-2221"):
        raise ProfileError("current_model must be ipc-2152, ipc-2152-vacuum or ipc-2221")
    if not 1 <= float(profile.temperature_rise_c) <= 100:
        raise ProfileError("temperature_rise_c must be between 1 and 100")
    for name, declared in profile.nets.items():
        if not isinstance(declared, dict):
            raise ProfileError(f"nets[{name!r}] must be an object such as {{\"current\": 1.5}}")
        for key in ("current", "voltage"):
            if declared.get(key) is not None and not isinstance(declared[key], (int, float)):
                raise ProfileError(f"nets[{name!r}].{key} must be a number")
    return profile


def load(path):
    path = Path(path)
    try:
        return from_dict(json.loads(path.read_text(encoding="utf-8-sig")), str(path))      # -sig: Notepad and PowerShell write a BOM
    except json.JSONDecodeError as error:
        raise ProfileError(f"{path} is not valid JSON: {error}") from error


def beside(board_path) -> Optional[Path]:
    """The profile that belongs to a board, when there is one."""
    if not board_path:
        return None
    candidate = Path(board_path).parent / FILE_NAME
    return candidate if candidate.exists() else None


def template(board, table):
    """A starting profile for a board: every supply net listed with the facts still missing."""
    nets = {}
    for name, info in table.items():
        if info.role == "supply":
            nets[name] = {"voltage": info.voltage, "current": info.current}
    return {
        "schema": SCHEMA,
        "note": "Fill in the currents (A) and voltages (V). null means unknown and is ignored.",
        "fab": "",
        "language": "en",
        "temperature_rise_c": 10,
        "nets": nets,
        "waivers": [],
    }
