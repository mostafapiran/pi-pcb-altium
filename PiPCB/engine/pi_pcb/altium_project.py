"""An Altium project (.PrjPcb): the board it holds, and what its schematics know about the parts.

A .PcbDoc stores pads and nets but not what a pin is for. KiCad boards do, and it is the best evidence of
which nets are supplies and which pads draw current, so the pin names, electrical types and part values are
taken from the project's .SchDoc files. Without them the review still runs and goes by names alone.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import altium_file, classify
from .cfb import CompoundFile, CompoundFileError
from .kicad_file import BoardReadError

# Altium's electrical types under the names KiCad gives them. A field that is zero is not written: no type means input.
_ELECTRICAL = ("input", "bidirectional", "output", "open_collector", "passive", "tri_state", "open_emitter", "power_in")
_SUPPLIES = re.compile(r"^(?:P?V?OUT\d*[A-D]?|VO\d?|OUTPUT\d?|VREG(?:OUT)?|LDO_?OUT)$", re.I)
_VALUE_FIELDS = ("value", "capacitance", "resistance", "inductance", "impedance")


@dataclass
class SchematicPart:
    unique_id: str
    designator: str = ""
    library: str = ""
    description: str = ""
    comment: str = ""
    fields: Dict[str, str] = field(default_factory=dict)
    pins: Dict[str, Tuple[str, str]] = field(default_factory=dict)         # number -> (name, electrical type)

    @property
    def value(self):
        """The part's value: its Value parameter, else its comment. "=Name" stands for the parameter of that name."""
        names = {name.lower(): text for name, text in self.fields.items()}
        for name in _VALUE_FIELDS:
            text = names.get(name, "").strip()
            if text and not text.startswith("=") and text != "*":
                return text
        if self.comment.startswith("="):
            return names.get(self.comment[1:].strip().lower(), "")
        return self.comment


@dataclass
class Project:
    path: Path
    documents: List[Path] = field(default_factory=list)
    variants: Dict[str, List[dict]] = field(default_factory=dict)

    def of_kind(self, suffix):
        return [document for document in self.documents if document.suffix.lower() == suffix]


def is_project(path):
    return Path(path).suffix.lower() == ".prjpcb"


def _text_of(path):
    data = Path(path).read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _on_disk(folder, name):
    """A document named in a project, wherever its letters differ in case (Altium runs on Windows only)."""
    place = Path(folder)
    for part in name.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            place = place.parent
            continue
        candidate = place / part
        if not candidate.exists() and place.is_dir():
            candidate = next((entry for entry in place.iterdir() if entry.name.lower() == part.lower()), candidate)
        place = candidate
    return place


def read_project(path):
    """The documents and variants listed in a .PrjPcb file."""
    path = Path(path)
    if not path.exists():
        raise BoardReadError(f"No such project: {path}")
    project, section, entries = Project(path), "", {}

    def close():
        if section.lower().startswith("document") and entries.get("documentpath"):
            name = entries["documentpath"]
            project.documents.append(Path(name) if re.match(r"^[A-Za-z]:[\\/]|^\\\\", name) else _on_disk(path.parent, name))
        elif section.lower().startswith("projectvariant") and entries.get("description"):
            changes = []
            for key, text in entries.items():
                if re.fullmatch(r"variation\d+", key):
                    changes.append({name.strip().lower(): value for name, _, value in (piece.partition("=") for piece in text.split("|"))})
            project.variants[entries["description"]] = changes

    for line in _text_of(path).splitlines():
        if line.startswith("[") and line.rstrip().endswith("]"):
            close()
            section, entries = line.strip().strip("[]"), {}
        elif "=" in line:
            key, _, value = line.partition("=")
            entries[key.strip().lower()] = value.strip()
    close()
    return project


def project_of(board_path) -> Optional[Path]:
    """The project that lists a board, looked for beside it and in the two folders above."""
    board_path = Path(board_path).resolve()
    folder = board_path.parent
    for _ in range(3):
        for candidate in sorted(folder.glob("*.[Pp][Rr][Jj][Pp][Cc][Bb]")):
            try:
                if any(document.resolve() == board_path for document in read_project(candidate).of_kind(".pcbdoc")):
                    return candidate
            except (OSError, BoardReadError):
                continue
        if folder.parent == folder:
            break
        folder = folder.parent
    return None


# ---- schematics -------------------------------------------------------------------------------

def _length(record, name):
    """A length of a schematic, in hundred-thousandths of its unit; a field that is zero is not written."""
    return int(record.get(name) or 0) * 100000 + int(record.get(name + "_FRAC") or 0)


def _place(record, x, y):
    return _length(record, x), _length(record, y)


def _pin_end(record):
    """Where a wire meets the pin: its length away from its place, turned by the lowest two bits of PINCONGLOMERATE."""
    x, y = _place(record, "LOCATION.X", "LOCATION.Y")
    length = _length(record, "PINLENGTH")
    dx, dy = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(record.get("PINCONGLOMERATE") or 0) & 3]
    return x + dx * length, y + dy * length


def schematic_parts(path):
    """The parts of a .SchDoc with their pins. An ASCII or damaged file gives none."""
    data = Path(path).read_bytes()
    try:
        stream = CompoundFile(data).read("FileHeader", b"\0")
    except CompoundFileError:
        return []
    records, at = [], 0
    while at + 4 <= len(stream):
        head = struct.unpack_from("<I", stream, at)[0]
        length, binary = head & 0xFFFFFF, head >> 24
        records.append({} if binary else altium_file.properties(stream[at + 4:at + 4 + length]))
        at += 4 + length
    marked = {_place(record, "LOCATION.X", "LOCATION.Y") for record in records if record.get("RECORD") == "22"}      # the crosses "No ERC"
    parts = {}
    for index, record in enumerate(records):
        if record.get("RECORD") == "1":
            parts[index - 1] = SchematicPart(record.get("UNIQUEID", ""), library=record.get("LIBREFERENCE", ""), description=record.get("COMPONENTDESCRIPTION", ""))
    for record in records:
        kind = record.get("RECORD")
        if kind not in ("2", "34", "41"):
            continue
        part = parts.get(int(record.get("OWNERINDEX") or 0))
        if part is None:
            continue
        if kind == "2":
            code = record.get("ELECTRICAL", "0")
            electrical = _ELECTRICAL[int(code)] if code.isdigit() and int(code) < len(_ELECTRICAL) else "passive"
            name = record.get("NAME", "").replace("\\", "")
            if electrical == "power_in" and _SUPPLIES.match(name):
                electrical = "power_out+by_name"        # Altium has one type for both ends of a supply
            if marked and _pin_end(record) in marked:
                electrical += "+no_connect"             # left open on purpose
            part.pins[record.get("DESIGNATOR", "")] = (name, electrical)
        elif kind == "34":
            part.designator = record.get("TEXT", "")
        elif record.get("NAME", "").lower() == "comment":
            part.comment = record.get("TEXT", "")
        elif record.get("NAME"):
            part.fields[record["NAME"]] = record.get("TEXT", "")
    return list(parts.values())


def _by_name(name, regulator):
    """The type of a supply pin in a library that leaves the types of all pins at their default. VOUT is a supply on a regulator only."""
    if regulator and _SUPPLIES.match(name):
        return "power_out+by_name"
    return "power_in+by_name" if classify.SUPPLY_PIN.match(name) else None


def attach(board, parts):
    """Give the pads of a board the names and types of their pins. Returns how many parts were found in the schematics."""
    by_id, by_name = {}, {}
    for part in parts:                                  # a chip drawn in several sections is several parts with one designator
        for table, key in ((by_id, part.unique_id), (by_name, part.designator)):
            if key:
                table.setdefault(key, []).append(part)
    found = 0
    for footprint in board.footprints:
        last = footprint.source_id.replace("/", "\\").rsplit("\\", 1)[-1]
        same = by_id.get(last) or by_name.get(footprint.reference)
        if not same:
            continue
        sections = by_name.get(same[0].designator, same) if same[0].designator else same
        found += 1
        pins = {}
        for part in sections:
            pins.update(part.pins)
        if not any(electrical.startswith("power") for _, electrical in pins.values()) and classify.component_kind(footprint) in ("ic", "module"):
            regulator = classify.REGULATOR.search(f"{footprint.value} {same[0].description} {same[0].library}") is not None
            pins = {number: (name, electrical if electrical.endswith("+no_connect") else _by_name(name, regulator) or electrical) for number, (name, electrical) in pins.items()}
        for pad in footprint.pads:
            if pad.number in pins:
                pad.pin_name, pad.pin_type = pins[pad.number]
        part = same[0]
        footprint.description = part.description or footprint.description
        footprint.fields = {**part.fields, **{name: text for name, text in footprint.fields.items() if text}}
        kind = classify.component_kind(footprint)
        read = {"capacitor": classify.farads, "resistor": classify.ohms}.get(kind)
        value = part.value
        if value and (not footprint.value or (read is not None and read(value) is not None)):
            footprint.value = value
    return found


def apply_variant(board, project, name):
    """Mark the parts a variant leaves out as not placed."""
    changes = next((entries for title, entries in project.variants.items() if title.lower() == name.lower()), None)
    if changes is None:
        known = ", ".join(project.variants) or "none"
        raise BoardReadError(f"The project has no variant {name!r}. Its variants: {known}")
    omitted = {change.get("designator") for change in changes if change.get("kind") == "1"}
    identities = {change.get("uniqueid") for change in changes if change.get("kind") == "1" and change.get("uniqueid")}
    for footprint in board.footprints:
        if footprint.reference in omitted or footprint.source_id in identities:
            footprint.dnp = True
    board.title["variant"] = name


def load(path, variant=None):
    """Read the board of a .PrjPcb, or a .PcbDoc with the schematics of the project it belongs to."""
    path = Path(path)
    if is_project(path):
        project = read_project(path)
        boards = [document for document in project.of_kind(".pcbdoc") if document.exists()]
        if not boards:
            raise BoardReadError(f"{path.name} lists no board that is on this disk")
        if len(boards) > 1:
            raise BoardReadError(f"{path.name} holds {len(boards)} boards. Name one of them: {', '.join(str(board) for board in boards)}")
        board = altium_file.load_board(boards[0])
    else:
        board = altium_file.load_board(path)
        found = project_of(path)
        project = read_project(found) if found else None
    if project is None:
        board.warnings.append("no-schematics")
        if variant:
            raise BoardReadError(f"{path.name} belongs to no project here, so it has no variant {variant!r}")
        return board
    parts = [part for document in project.of_kind(".schdoc") if document.exists() for part in schematic_parts(document)]
    board.project = str(project.path)
    if not attach(board, parts):
        board.warnings.append("no-schematics")
    if variant:
        apply_variant(board, project, variant)
    return board
