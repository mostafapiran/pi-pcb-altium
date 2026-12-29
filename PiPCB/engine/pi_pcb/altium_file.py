"""Read an Altium Designer board (.PcbDoc) into the same plain Board every check works on.

A .PcbDoc is a compound file (cfb.py). Nets, components, polygons, rules and the layer stack are property
texts such as ``|NAME=GND|VISIBLE=TRUE``; tracks, pads, vias, arcs, fills, regions and texts are short
binary records. Lengths are ten-thousandths of a mil and Y runs up; the Board gets millimetres, Y down and
the board's own origin as zero, so a position in a message is the one Altium's status bar shows.

Copper layers get KiCad's names in stack order ("F.Cu", "In1.Cu", ... "B.Cu"), which is what the checks
compare; Altium's names are kept beside them for the messages. Internal planes are drawn inverted in
Altium: their copper is worked out here from the split outlines, the holes and the plane rules.

Read with files of Altium Designer 10 to 24 and compared with KiCad's importer (tools/compare_altium.py).
"""
from __future__ import annotations

import math
import os
import re
import struct
from pathlib import Path

from . import geometry
from .altium_rules import Rules, Scopes, Subject, millimetres, number, overbar
from .board import Board, Footprint, Layer, NetClass, Pad, StackupItem, TextItem, Track, Via, Zone, ZoneFill, pad_outline
from .cfb import CompoundFile, CompoundFileError
from .kicad_file import BoardReadError

UNIT = 2.54e-6                                          # mm in one internal unit
_NONE = 0xFFFF                                          # no net, no polygon, no component
_TOP, _BOTTOM, _PLANE, _MULTI = 0x01000001, 0x0100FFFF, 0x01010000, 0x0103000F
_TOP_OVERLAY, _BOTTOM_OVERLAY, _KEEPOUT = 0x01030006, 0x01030007, 0x0103000D
_SILK = {_TOP_OVERLAY: "F.SilkS", _BOTTOM_OVERLAY: "B.SilkS"}
_LAYER_WORDS = {"TOP": _TOP, "BOTTOM": _BOTTOM, "MULTILAYER": _MULTI, "KEEPOUT": _KEEPOUT, "TOPOVERLAY": _TOP_OVERLAY, "BOTTOMOVERLAY": _BOTTOM_OVERLAY}
_KIND = {"RELIEF": 1, "DIRECT": 2, "NOCONNECT": 0}
_DIELECTRIC = {"1": "core", "2": "prepreg"}


def layer_code(old, new=0):
    """Altium's present layer number. Older records only have a byte: 1 top, 2-31 inner, 32 bottom, 39-54 planes."""
    if new >> 24 == 1:
        return new
    if old == 32:
        return _BOTTOM
    if old < 32:
        return 0x01000000 + old
    if 39 <= old <= 54:
        return _PLANE + old - 38
    if 57 <= old <= 72:
        return 0x01020000 + old - 56
    special = {33: 6, 34: 7, 35: 8, 36: 9, 37: 10, 38: 11, 55: 12, 56: 13, 73: 14, 74: 15}
    return 0x01030000 + special[old] if old in special else 0


def _layer_word(text):
    """The number of a layer named in a property text: TOP, MID3, PLANE1, BOTTOM, ..."""
    word = (text or "").upper().replace(" ", "")
    if word in _LAYER_WORDS:
        return _LAYER_WORDS[word]
    match = re.fullmatch(r"(MID|MIDLAYER|PLANE|INTERNALPLANE)(\d+)", word)
    if match:
        return (0x01000001 if match.group(1).startswith("MID") else _PLANE) + int(match.group(2))
    return 0


def property_texts(data, prefix=0):
    """The records of a property stream as dictionaries. ``prefix`` bytes stand before the length of each."""
    records, at = [], 0
    while at + prefix + 4 <= len(data):
        length = struct.unpack_from("<I", data, at + prefix)[0]
        records.append(properties(data[at + prefix + 4:at + prefix + 4 + length]))
        at += prefix + 4 + length
    return records


def properties(body):
    """``|NAME=GND|VISIBLE=TRUE`` as a dictionary. A value outside the old code page is repeated as UTF-8 under %UTF8%NAME."""
    fields, exact = {}, {}
    for piece in body.rstrip(b"\0\r\n").split(b"|"):
        key, sign, value = piece.partition(b"=")
        if not sign:
            continue
        name = key.decode("cp1252", errors="replace").upper()
        if name.startswith("%UTF8%"):
            exact[name[6:]] = value.decode("utf-8", errors="replace")
        else:
            fields[name] = value.decode("cp1252", errors="replace")
    fields.update(exact)
    return fields


def primitives(data, parts=1):
    """The binary records of a stream: for each one the list of its parts."""
    at, end = 0, len(data)
    while at + 5 <= end:
        at += 1                                         # the kind of record; a stream holds one kind only
        pieces = []
        for _ in range(parts):
            if at + 4 > end:
                return
            length = struct.unpack_from("<I", data, at)[0]
            pieces.append(data[at + 4:at + 4 + length])
            at += 4 + length
        yield pieces


def is_altium_board(path):
    return Path(path).suffix.lower() == ".pcbdoc"


def load_board(path):
    """Read a .PcbDoc file."""
    path = Path(path)
    if not path.exists():
        raise BoardReadError(f"No such board: {path}")
    data = path.read_bytes()
    if data[:5].lstrip()[:1] == b"|" or b"|RECORD=Board" in data[:400]:
        raise BoardReadError(f"{path.name} is an Altium ASCII file. Open it in Altium and save it as 'PCB Binary Files (*.PcbDoc)'.")
    try:
        board = _Reader(CompoundFile(data), str(path)).read()
    except CompoundFileError as error:
        raise BoardReadError(f"{path.name} is not a binary Altium board: {error}") from error
    except (struct.error, IndexError) as error:
        raise BoardReadError(f"{path.name} is damaged or of an unknown version ({type(error).__name__}: {error})") from error
    board.path = os.path.abspath(path)          # not resolved: a mapped drive keeps the letter its user knows
    board.name = path.stem
    return board


class _Reader:
    def __init__(self, container, source):
        self.container = container
        if "Board6/Data" not in container:
            raise CompoundFileError("it has no Board6 stream (a library, or a file older than Altium Designer 6)")
        self.board = Board(source=source, editor="altium", has_project=True)
        self.settings = {}
        for record in property_texts(container.read("Board6/Data")):
            self.settings.update(record)
        self.origin = tuple(round((millimetres(self.settings.get(key)) or 0.0) / UNIT) for key in ("ORIGINX", "ORIGINY"))
        self.board.origin = self.origin[0] * UNIT, self.origin[1] * UNIT
        self.nets = [overbar(record.get("NAME", "")) for record in self.records("Nets6")]
        self.names = {}                                 # layer number -> the name the checks use
        self.titles = {}                                # layer number -> Altium's own name
        self.poured = {}                                # polygon number -> its filled areas

    # ---- small helpers ------------------------------------------------------------------------

    def records(self, name, prefix=0):
        return property_texts(self.container.read(f"{name}/Data", b"\0"), prefix)

    def items(self, name, parts=1):
        return primitives(self.container.read(f"{name}/Data", b"\0"), parts)

    def place(self, x, y):
        """A position in internal units as mm from the board's origin, Y down."""
        return (x - self.origin[0]) * UNIT, (self.origin[1] - y) * UNIT

    def place_of(self, x_text, y_text):
        x, y = millimetres(x_text), millimetres(y_text)
        return (x or 0.0) - self.board.origin[0], self.board.origin[1] - (y or 0.0)

    def net(self, index):
        return self.nets[index] if index < len(self.nets) else ""

    def owner(self, index):
        return self.components[index] if index < len(self.components) else None

    def arc(self, center, radius, first, last, chord_error=0.01):
        """Points of an arc given as in Altium: counter-clockwise from one angle to the other, Y up."""
        sweep = (last - first) % 360.0 or 360.0
        parts = 2 if sweep > 359.0 else 1               # a full circle has no middle to fit an arc through
        points = []
        for part in range(parts):
            turns = [math.radians(first + sweep * (part + share) / parts) for share in (0.0, 0.5, 1.0)]
            corners = [(center[0] + radius * math.cos(turn), center[1] - radius * math.sin(turn)) for turn in turns]
            points += geometry.arc_through(*corners, chord_error)[0][1 if points else 0:]
        return points

    def outline(self, fields, chord_error=0.005):
        """The closed polygon in KIND0, VX0, VY0, CX0, ... of a board, a polygon pour or a split plane."""
        corners = []
        while f"VX{len(corners)}" in fields:
            index = len(corners)
            corners.append((fields.get(f"KIND{index}", "0"), self.place_of(fields[f"VX{index}"], fields.get(f"VY{index}"))))
        points = []
        for index, (kind, here) in enumerate(corners):
            points.append(here)
            radius = millimetres(fields.get(f"R{index}")) or 0.0
            if kind.strip() == "1" and radius > 0:
                center = self.place_of(fields.get(f"CX{index}"), fields.get(f"CY{index}"))
                path = self.arc(center, radius, number(fields.get(f"SA{index}"), 0.0), number(fields.get(f"EA{index}"), 0.0), chord_error)
                if geometry.distance(path[0], here) > geometry.distance(path[-1], here):
                    path = path[::-1]
                points += path[1:-1]
        clean = []
        for point in points:
            if not clean or geometry.distance(point, clean[-1]) > 1e-4:
                clean.append(point)
        while len(clean) > 1 and geometry.distance(clean[0], clean[-1]) <= 1e-4:
            clean.pop()
        return clean

    # ---- the whole board ----------------------------------------------------------------------

    def read(self):
        board = self.board
        header = self.container.read("FileHeader", b"")
        board.generator = "Altium Designer"
        board.file_version = header[4:].decode("latin-1", errors="replace").replace("\0", "").strip("\x13 ") or "PCB binary file"
        self.read_stack()
        self.read_names()
        self.read_components()
        self.read_outline()
        self.read_pads()
        self.read_vias()
        self.read_lines()
        self.read_areas()
        self.read_texts()
        self.read_bodies()
        self.read_polygons()
        self.read_planes()
        self.apply_rules()
        board.nets = [name for name in dict.fromkeys(self.nets) if name]
        board.footprints = [footprint for footprint in self.components + self.free if footprint.pads or footprint.reference]
        board.title = {"title": "", "date": self.settings.get("DATE", ""), "rev": "", "company": ""}
        return board

    # ---- layers -------------------------------------------------------------------------------

    def read_stack(self):
        """Copper layers from top to bottom and the insulation between them."""
        items = self.new_stack() or self.old_stack()
        copper = [item for item in items if item["copper"]]
        if len(copper) < 2:                             # a damaged or reduced file: the two outer layers always exist
            copper = [dict(code=_TOP, title="Top Layer", copper=True), dict(code=_BOTTOM, title="Bottom Layer", copper=True)]
            items = copper
        self.stack = [item["code"] for item in copper]
        for index, item in enumerate(copper):
            name = "F.Cu" if index == 0 else "B.Cu" if index == len(copper) - 1 else f"In{index}.Cu"
            self.names[item["code"]], self.titles[item["code"]] = name, item["title"]
            kind = "power" if item["code"] >> 16 == _PLANE >> 16 else "signal"
            self.board.layers.append(Layer(name, kind, item["title"]))
        for item in items:
            name = self.names.get(item["code"], item["title"])
            self.board.stackup.append(StackupItem(name, "copper" if item["copper"] else item.get("kind", "dielectric"), item.get("thickness"),
                                                  item.get("material", ""), item.get("epsilon"), item.get("loss")))
        thickness = sum(item.thickness or 0.0 for item in self.board.stackup)
        if thickness > 0.05:
            self.board.thickness = round(thickness, 4)
        for code, name in _SILK.items():
            self.board.layers.append(Layer(name, "user", self.titles.get(code, "")))
        self.board.layers.append(Layer("Edge.Cuts", "user"))

    def new_stack(self):
        """V9_STACK_LAYER<n>_...: written since Altium Designer 14, solder mask included."""
        settings, items = self.settings, []
        for index in range(400):
            head = f"V9_STACK_LAYER{index}_"
            if head + "LAYERID" not in settings:
                break
            code = int(number(settings[head + "LAYERID"], 0))
            copper = code in (_TOP, _BOTTOM) or code >> 16 in (_TOP >> 16, _PLANE >> 16)
            title = settings.get(head + "NAME", "")
            self.titles.setdefault(code, title)
            item = dict(code=code, title=title, copper=copper)
            if copper:
                item["thickness"] = millimetres(settings.get(head + "COPTHICK")) or None
            else:
                height = millimetres(settings.get(head + "DIELHEIGHT"))
                if not height:
                    continue                            # paste and overlay have no thickness that matters here
                kind = "Top Solder Mask" if code == 0x0103000A else "Bottom Solder Mask" if code == 0x0103000B else \
                    _DIELECTRIC.get(settings.get(head + "DIELTYPE", ""), "dielectric")
                item.update(kind=kind, thickness=height, material=settings.get(head + "DIELMATERIAL", ""), epsilon=number(settings.get(head + "DIELCONST")),
                            loss=number(settings.get(head + "DIELLOSSTANGENT")))
            items.append(item)
        return items

    def old_stack(self):
        """LAYER<n>NEXT=...: a chain from the top layer down; the insulation under a layer is stored with it."""
        settings, items, layer, seen = self.settings, [], 1, set()
        while layer and layer not in seen and f"LAYER{layer}NAME" in settings:
            seen.add(layer)
            head = f"LAYER{layer}"
            items.append(dict(code=layer_code(layer), title=settings[head + "NAME"], copper=True, thickness=millimetres(settings.get(head + "COPTHICK")) or None))
            following = int(number(settings.get(head + "NEXT"), 0))
            height = millimetres(settings.get(head + "DIELHEIGHT"))
            if following and height:
                items.append(dict(code=0, title=f"Dielectric {len(seen)}", copper=False, kind=_DIELECTRIC.get(settings.get(head + "DIELTYPE", ""), "dielectric"),
                                  thickness=height, material=settings.get(head + "DIELMATERIAL", ""), epsilon=number(settings.get(head + "DIELCONST"))))
            layer = following
        return items

    def copper_of(self, code):
        """The copper layers an object on this layer reaches."""
        if code == _MULTI:
            return tuple(self.names[layer] for layer in self.stack)
        return (self.names[code],) if code in self.names else ()

    # ---- names: components, classes, pairs ----------------------------------------------------

    def read_names(self):
        """Classes and differential pairs, which the rules refer to."""
        scopes = self.scopes = Scopes()
        kinds = {}
        for record in self.records("Classes6"):
            name, members, index = record.get("NAME", ""), set(), 0
            while f"M{index}" in record:
                members.add(overbar(record[f"M{index}"]))
                index += 1
            kinds.setdefault(record.get("KIND", ""), {})[name] = members
        self.net_classes = {name: members for name, members in kinds.get("0", {}).items() if not name.lower().startswith("all nets")}
        scopes.net_classes = {name.lower(): members for name, members in kinds.get("0", {}).items()}
        for name in list(scopes.net_classes):
            if name.startswith("all nets"):
                scopes.net_classes[name] = set(self.nets)
        scopes.component_classes = {name.lower(): members for name, members in kinds.get("1", {}).items()}
        scopes.pad_classes = {name.lower(): members for name, members in kinds.get("3", {}).items()}
        for record in self.records("DifferentialPairs6"):
            positive, negative = overbar(record.get("POSITIVENETNAME", "")), overbar(record.get("NEGATIVENETNAME", ""))
            if positive and negative:
                scopes.pairs[record.get("NAME", "").lower()] = (positive, negative)
                self.board.declared_pairs.append((record.get("NAME", ""), positive, negative))
        for name, members in kinds.get("6", {}).items():
            nets = {net for pair in members for net in scopes.pairs.get(pair.lower(), ())}
            if name.lower().startswith("all differential pairs"):
                nets = {net for pair in scopes.pairs.values() for net in pair}
            scopes.pair_classes[name.lower()] = nets
        self.rules = Rules(self.records("Rules6", 2), scopes)

    def read_components(self):
        self.components, self.free, self.shown = [], [], []
        for index, record in enumerate(self.records("Components6")):
            x, y = self.place_of(record.get("X"), record.get("Y"))
            unique = record.get("UNIQUEID") or f"component-{index}"
            library = record.get("SOURCEFOOTPRINTLIBRARY", "")
            fields = {"Library Ref": record.get("SOURCELIBREFERENCE", "")}
            footprint = Footprint(record.get("SOURCEDESIGNATOR", ""), "", f"{Path(library.replace(chr(92), '/')).stem}:{record.get('PATTERN', '')}", x, y,
                                  number(record.get("ROTATION"), 0.0), "B" if record.get("LAYER", "TOP").upper() == "BOTTOM" else "F", unique,
                                  record.get("SOURCEDESCRIPTION") or record.get("FOOTPRINTDESCRIPTION", ""), record.get("FOOTPRINTDESCRIPTION", ""),
                                  (), fields)
            footprint.source_id = record.get("SOURCEUNIQUEID", "")
            self.components.append(footprint)
            self.shown.append({"reference": record.get("NAMEON", "TRUE").upper() == "TRUE", "value": record.get("COMMENTON", "FALSE").upper() == "TRUE"})

    # ---- outline ------------------------------------------------------------------------------

    def read_outline(self):
        outline = self.outline(self.settings, 0.001)
        self.board_outline = outline
        if len(outline) >= 3:
            self.board.edges.append(outline + [outline[0]])

    # ---- pads and vias ------------------------------------------------------------------------

    def read_pads(self):
        loose = {}
        for index, parts in enumerate(self.items("Pads6", 6)):
            name, body, detail = parts[0], parts[4], parts[5]
            name = name[1:1 + name[0]].decode("cp1252", errors="replace") if name else ""
            net, component = struct.unpack_from("<H2xH", body, 3)
            x, y, top_x, top_y, _mid_x, _mid_y, bottom_x, bottom_y, hole = struct.unpack_from("<9i", body, 13)
            top_shape, _mid_shape, bottom_shape = body[49:52]
            angle = struct.unpack_from("<d", body, 52)[0]
            plated = body[60] != 0
            paste_mode, mask_mode = body[101], body[102]
            code = layer_code(body[0])
            layers = self.copper_of(code)
            under = code == _BOTTOM
            size, shape = ((bottom_x, bottom_y), bottom_shape) if under else ((top_x, top_y), top_shape)
            if not layers or min(size) < 0:
                continue
            width, height = size[0] * UNIT, size[1] * UNIT
            ratio, offset, drill = 0.25, (0.0, 0.0), None
            if hole > 0:
                drill = (hole * UNIT, hole * UNIT)
            if len(detail) >= 596:
                side = 31 if under else 0
                slot = struct.unpack_from("<i", detail, 263)[0]
                offset = struct.unpack_from("<i", detail, 275 + 4 * side)[0] * UNIT, -struct.unpack_from("<i", detail, 403 + 4 * side)[0] * UNIT
                if detail[532 + side] == 9:             # a rounded rectangle; the radius is a share of half the shorter side
                    shape, ratio = 9, detail[564 + side] / 200.0
                if detail[262] == 2 and hole > 0 and slot > hole:
                    turned = abs(math.sin(math.radians(struct.unpack_from("<d", detail, 267)[0]))) > 0.707
                    drill = (hole * UNIT, slot * UNIT) if turned else (slot * UNIT, hole * UNIT)
            kind = "smd" if not drill else "thru_hole" if plated else "np_thru_hole"
            if shape == 1:
                outline_shape = "circle" if abs(width - height) < 1e-6 else "oval"
            else:
                outline_shape = "roundrect" if shape == 9 else "chamfer" if shape == 3 else "rect"
            px, py = self.place(x, y)
            pad = Pad("", name, px, py, width, height, angle % 360.0, "roundrect" if outline_shape == "chamfer" else outline_shape, kind, layers, self.net(net),
                      f"pad-{index}", drill, offset, ratio, outline=pad_outline(px, py, width, height, angle, "rect" if outline_shape == "chamfer" else outline_shape, ratio, offset))
            if outline_shape == "chamfer":
                pad.outline = _octagon(px, py, width, height, angle, offset)
            if mask_mode == 2:
                pad.mask_margin = struct.unpack_from("<i", body, 90)[0] * UNIT
            if kind == "smd" and paste_mode == 2 and struct.unpack_from("<i", body, 86)[0] * UNIT <= -min(width, height) / 2:
                pad.kind = "connect"                    # no solder paste: a finger or a contact, not a solder joint
            owner = self.owner(component)
            if owner is None:
                loose[index] = pad
                continue
            pad.reference, pad.part = owner.reference, owner
            owner.pads.append(pad)
        for index, pad in loose.items():
            self.free.append(_free_pad(pad, index))
        for footprint in self.components:
            kinds = {pad.kind for pad in footprint.pads}
            footprint.attributes = ("through_hole",) if "thru_hole" in kinds else ("smd",) if kinds & {"smd", "connect"} else ()

    def read_vias(self):
        for index, (body,) in enumerate(self.items("Vias6")):
            net = struct.unpack_from("<H", body, 3)[0]
            x, y, diameter, hole = struct.unpack_from("<4i", body, 13)
            ends = [layer_code(code) for code in body[29:31]]
            rows = sorted(self.stack.index(code) for code in ends if code in self.stack)
            first, last = (rows[0], rows[-1]) if len(rows) == 2 else (0, len(self.stack) - 1)
            layers = tuple(self.names[code] for code in self.stack[first:last + 1])
            whole = len(layers) == len(self.stack)
            kind = "through" if whole else "micro" if last - first == 1 and hole * UNIT <= 0.15 else "blind"
            px, py = self.place(x, y)
            self.board.vias.append(Via(px, py, diameter * UNIT, hole * UNIT, layers, self.net(net), f"via-{index}", kind))

    # ---- tracks, arcs, fills, regions ---------------------------------------------------------

    def read_lines(self):
        """Tracks and arcs. Those that belong to a hatched polygon are its filling, not routing."""
        self.overlay = {}                               # component number -> points of its silkscreen
        self.hatch = {}                                 # polygon number -> [(layer, a, b, width)]
        self.plane_lines = {}                           # layer -> lines drawn on it: they take copper away
        for index, (body,) in enumerate(self.items("Tracks6")):
            net, polygon, component = struct.unpack_from("<3H", body, 3)
            x0, y0, x1, y1, width = struct.unpack_from("<5i", body, 13)
            code = layer_code(body[0], struct.unpack_from("<I", body, 41)[0] if len(body) >= 45 else 0)
            self.add_line(code, body[2] == 2, net, polygon, component, [self.place(x0, y0), self.place(x1, y1)], width * UNIT, f"track-{index}")
        for index, (body,) in enumerate(self.items("Arcs6")):
            net, polygon, component = struct.unpack_from("<3H", body, 3)
            x, y, radius = struct.unpack_from("<2iI", body, 13)
            first, last, width = struct.unpack_from("<2di", body, 25)
            code = layer_code(body[0], struct.unpack_from("<I", body, 52)[0] if len(body) >= 56 else 0)
            path = self.arc(self.place(x, y), radius * UNIT, first, last) if radius else []
            if path:
                self.add_line(code, body[2] == 2, net, polygon, component, path, width * UNIT, f"arc-{index}")

    def add_line(self, code, keepout, net, polygon, component, path, width, identifier):
        name = self.names.get(code)
        if name is None:
            if code in _SILK and component != _NONE:
                self.overlay.setdefault(component, []).extend(path)
            return
        if keepout:
            return                                      # a line nothing may cross, not copper
        if code >> 16 == _PLANE >> 16:
            self.plane_lines.setdefault(code, []).append((path, width))
            return
        if polygon != _NONE:
            self.hatch.setdefault(polygon, []).append((name, path, width))
            return
        net = self.net(net)
        if len(path) == 2:
            self.board.tracks.append(Track(path[0], path[1], width, name, net, identifier))
            return
        halves = (path,) if geometry.distance(path[0], path[-1]) > 1e-6 else (path[:len(path) // 2 + 1], path[len(path) // 2:])
        for half in halves:
            track = Track(half[0], half[-1], width, name, net, identifier, half[len(half) // 2])
            self.board.tracks.append(track)

    def read_areas(self):
        """Fills, and the regions that hold poured copper, copper shapes, cutouts and keepouts."""
        board = self.board
        for index, (body,) in enumerate(self.items("Fills6")):
            net, component = struct.unpack_from("<H2xH", body, 3)
            x0, y0, x1, y1 = struct.unpack_from("<4i", body, 13)
            angle = struct.unpack_from("<d", body, 29)[0]
            code = layer_code(body[0], struct.unpack_from("<I", body, 42)[0] if len(body) >= 46 else 0)
            (left, low), (right, high) = self.place(x0, y0), self.place(x1, y1)
            middle = ((left + right) / 2, (low + high) / 2)
            corners = [geometry.rotate(sx * (right - left) / 2, sy * (high - low) / 2, angle) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            corners = [(middle[0] + dx, middle[1] + dy) for dx, dy in corners]
            self.add_area(code, body[2] == 2, net, component, corners, [], f"fill-{index}")
        for index, (body,) in enumerate(self.items("Regions6")):
            net, polygon, component = struct.unpack_from("<3H", body, 3)
            holes, size = struct.unpack_from("<H2xI", body, 14)
            fields = properties(body[22:22 + size])
            at, loops = 22 + size, []
            for _ in range(1 + holes):
                count = struct.unpack_from("<I", body, at)[0]
                values = struct.unpack_from(f"<{2 * count}d", body, at + 4)
                loops.append([self.place(values[2 * step], values[2 * step + 1]) for step in range(count)])
                at += 4 + 16 * count
            if len(loops[0]) < 3:
                continue
            code = layer_code(body[0])
            named = _layer_word(fields.get("V7_LAYER"))
            code = named or code
            if fields.get("ISBOARDCUTOUT", "FALSE").upper() == "TRUE":
                board.edges.append(loops[0] + [loops[0][0]])
                continue
            if fields.get("KIND", "0") != "0":
                continue                                # a cutout of a polygon is already missing from its poured copper
            keepout = body[2] == 2 or fields.get("KEEPOUT", "FALSE").upper() == "TRUE" or code == _KEEPOUT
            if polygon != _NONE and not keepout:
                if code in self.names:
                    flat = geometry.joined_loops(loops[0], loops[1:])
                    self.poured.setdefault(polygon, []).append(ZoneFill(self.names[code], flat))
                continue
            self.add_area(code, keepout, net, component, loops[0], loops[1:], f"region-{index}")

    def add_area(self, code, keepout, net, component, outline, holes, identifier):
        layers = self.copper_of(code)
        if keepout:
            layers = layers or tuple(self.names[layer] for layer in self.stack)
            owner = self.owner(component)
            if owner is not None:
                owner.keepouts.append(outline)
            self.board.zones.append(Zone("", layers, identifier, outline=outline, kind="rule_area", forbids=("tracks", "vias", "copperpour")))
            return
        if not layers or code >> 16 == _PLANE >> 16:
            return
        owner, nets = self.owner(component), {self.net(net)}
        if owner is not None and not net < len(self.nets):
            if not owner.pads:
                x0, y0, x1, y1 = geometry.bounds_of(outline)        # a mark or a fiducial drawn as a shape: it is the part's only pad
                owner.pads.append(Pad(owner.reference, "", (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, 0.0, "custom", "smd", layers, "", identifier,
                                      outline=outline, pieces=[outline], part=owner))
                return
            nets = {pad.net for pad in owner.pads if pad.net and set(layers) & set(pad.layers)
                    and any(pad.distance_to_segment(a, b)[0] <= 0.01 for a, b in geometry.edges_of(outline))} or nets
        flat = geometry.joined_loops(outline, holes)
        for name in sorted(nets):                       # copper of a part takes the net of the pads it touches, as a net tie does
            self.board.zones.append(Zone(name, layers, identifier, outline=outline, fills=[ZoneFill(layer, flat) for layer in layers], connect=2, kind="graphic"))

    # ---- texts and bodies ---------------------------------------------------------------------

    def read_texts(self):
        wide = self.wide_strings()
        for index, parts in enumerate(self.items("Texts6", 2)):
            body, plain = parts
            if len(body) < 40:
                continue
            component = struct.unpack_from("<H", body, 7)[0]
            x, y, height = struct.unpack_from("<3i", body, 13)
            stroke = struct.unpack_from("<i", body, 36)[0]
            is_value, is_reference, font = False, False, 0
            text = plain[1:1 + plain[0]].decode("cp1252", errors="replace") if plain else ""
            if len(body) >= 119:
                is_value, is_reference, font = body[40] != 0, body[41] != 0, body[43]
                text = wide.get(struct.unpack_from("<I", body, 115)[0], text)
            owner = self.owner(component)
            if owner is not None:
                if is_reference and text and not text.startswith("."):
                    owner.reference = text
                    for pad in owner.pads:
                        pad.reference = text
                elif is_value and text and not text.startswith((".", "=")):
                    owner.value = text
            code = layer_code(body[0])
            if code not in _SILK:
                continue
            kind = "reference" if is_reference else "value" if is_value else "user"
            hidden = owner is not None and kind != "user" and not self.shown[component][kind]
            if text.startswith("."):
                text = (owner.reference if owner is not None and text.lower() == ".designator" else owner.value if owner is not None and text.lower() == ".comment" else text)
            px, py = self.place(x, y)
            self.board.texts.append(TextItem(text, px, py, _SILK[code], height * UNIT, stroke * UNIT if font == 0 and stroke > 0 else None, hidden,
                                             owner.reference if owner is not None else "", kind, f"text-{index}"))
        for footprint in self.components:
            footprint.value = footprint.value or footprint.fields.get("Library Ref", "")

    def wide_strings(self):
        """Texts beyond the old code page: number -> text. Two ways of storing them, before and after Altium Designer 14."""
        data = self.container.read("WideStrings6/Data", b"\0")
        table = {}
        if len(data) > 5 and data[4:5] == b"|":
            for key, value in properties(data[4:]).items():
                if key.startswith("ENCODEDTEXT"):
                    codes = [int(code) for code in value.split(",") if code.strip().isdigit()]
                    table[int(key[11:])] = "".join(map(chr, codes))
            return table
        at = 0
        while at + 8 <= len(data):
            index, length = struct.unpack_from("<2I", data, at)
            at += 8
            if length > 2:
                table[index] = data[at:at + length].decode("utf-16-le", errors="replace").rstrip("\0")
            at += length if length > 2 else length
        return table

    def read_bodies(self):
        """How far each part reaches: its 3D body where there is one, else its silkscreen."""
        bodies = {}
        for (body,) in self.items("ComponentBodies6"):
            component = struct.unpack_from("<H", body, 7)[0]
            if self.owner(component) is None or len(body) < 26:
                continue
            size = struct.unpack_from("<I", body, 18)[0]
            at = 22 + size
            if at + 4 > len(body):
                continue
            count = struct.unpack_from("<I", body, at)[0]
            if not 3 <= count <= (len(body) - at - 4) // 16:
                continue
            values = struct.unpack_from(f"<{2 * count}d", body, at + 4)
            bodies.setdefault(component, []).extend(self.place(values[2 * step], values[2 * step + 1]) for step in range(count))
        for index, footprint in enumerate(self.components):
            points = bodies.get(index) or self.overlay.get(index)
            if points:
                footprint.body = geometry.bounds_of(points)

    # ---- polygons and planes ------------------------------------------------------------------

    def read_polygons(self):
        self.splits = {}                                # plane layer -> [(net, outline)]
        for index, record in enumerate(self.records("Polygons6")):
            code = _layer_word(record.get("LAYER"))
            net = self.net(int(number(record.get("NET"), _NONE)))
            if code >> 16 == _PLANE >> 16:
                self.splits.setdefault(code, []).append((net, self.outline(record)))
                continue
            layers = self.copper_of(code)
            if not layers:
                continue
            fills = list(self.poured.get(index, ()))
            if index in self.hatch:
                fills += _covered(self.hatch[index])
            rule = self.rules.for_subject("PolygonConnect", Subject(net, "pad", "U1", "part", layers[0], self.titles.get(code, "")))
            name = record.get("NAME", "")
            if re.fullmatch(r"(?:\d+,)*\d*,?", name) and "," in name:
                name = "".join(chr(int(code)) for code in name.split(",") if code)
            self.board.zones.append(Zone(
                net, layers, f"polygon-{index}", name, self.outline(record), fills, _connect(rule), int(number(record.get("POURINDEX"), 0)),
                millimetres(record.get("NECKWIDTHTHRESHOLD")) or millimetres(record.get("TRACKWIDTH")) or 0.2, "zone",
                record.get("SHELVED", "FALSE").upper() != "TRUE"))

    def read_planes(self):
        """The copper of internal planes: the split outline less the gaps around foreign holes and the thermal reliefs."""
        for code in self.stack:
            if code >> 16 != _PLANE >> 16:
                continue
            name, title, number_ = self.names[code], self.titles.get(code, ""), code & 0xFFFF
            splits = self.splits.get(code)
            if not splits:                              # files from before split planes were stored as polygons
                net = self.settings.get(f"PLANE{number_}NETNAME", "").strip()
                pullback = millimetres(self.settings.get(f"PLANE{number_}PULLBACK")) or 0.508
                splits = [(net if net in self.nets else "", geometry.shrunk(self.board_outline, pullback))]
            holes = self.holes_through(name)
            for index, (net, outline) in enumerate(splits):
                if len(outline) < 3:
                    continue
                gaps, reliefs, connect = [], [], 2
                for hole_net, path, radius, subject, copper in holes:
                    subject.layer, subject.title = name, title
                    joined = bool(net) and hole_net == net
                    rule = self.rules.for_subject("PlaneConnect" if joined else "PlaneClearance", subject)
                    style = rule.fields.get("PLANECONNECTSTYLE", "Relief").upper().replace(" ", "") if joined and rule else "RELIEF"
                    if not joined or style == "NOCONNECT":
                        clearance = (rule.length("CLEARANCE") if rule and not joined else None) or 0.508
                        gaps += [(x, y, radius + clearance) for x, y in path]
                    elif style != "DIRECT":
                        if subject.kind == "pad":
                            connect = 1
                        reliefs += _relief(path[len(path) // 2], radius, copper, rule)
                flat = _plane_copper(outline, gaps, reliefs)
                zone = Zone(net, (name,), f"plane-{number_}-{index}", title, outline, [ZoneFill(name, flat)], connect, 0, 0.2, "zone")
                self.board.zones.append(zone)

    def holes_through(self, layer):
        """[(net, points along the hole, its radius, who it is for the rules, radius of its copper)] for all holes that pass a layer."""
        found = []
        for via in self.board.vias:
            if layer in via.layers:
                found.append((via.net, [via.at], via.drill / 2, Subject(via.net, "via"), via.diameter / 2))
        for footprint in self.components + self.free:
            for pad in footprint.pads:
                if not pad.drill:
                    continue
                across, along = pad.drill
                radius = min(across, along) / 2
                reach = max(across, along) / 2 - radius
                dx, dy = geometry.rotate(reach if across >= along else 0.0, 0.0 if across >= along else reach, pad.angle)
                steps = max(1, math.ceil(2 * reach / max(radius / 2, 0.05))) if reach > 0.001 else 0
                path = [(pad.x + dx * (2 * step / steps - 1), pad.y + dy * (2 * step / steps - 1)) for step in range(steps + 1)] if steps else [(pad.x, pad.y)]
                subject = Subject(pad.net, "pad", footprint.reference, footprint.library_id.split(":")[-1], pad=pad.number)
                found.append((pad.net if pad.kind == "thru_hole" else "", path, radius, subject, max(pad.width, pad.height) / 2))
        return found

    # ---- rules --------------------------------------------------------------------------------

    def apply_rules(self):
        """The rules as constraints and net classes, under the names the checks know from KiCad."""
        board, rules = self.board, self.rules
        board.rules = {name: round(value, 6) for name, value in rules.floors().items()}
        mask = rules.general("SolderMaskExpansion")
        board.mask_margin = (mask.length("EXPANSION") if mask else None) or 0.0
        keys = ("clearance", "track_width", "via_diameter", "via_drill", "diff_pair_gap", "diff_pair_width")
        asked = {net: rules.for_net(net) for net in self.nets if net}
        default = rules.for_net("")
        board.net_classes = {"Default": NetClass("Default", *(default.get(key) for key in keys))}
        for order, (name, members) in enumerate(self.net_classes.items()):
            values = [asked[net] for net in members if net in asked]
            if values:
                board.net_classes[name] = NetClass(name, *(min((value[key] for value in values if key in value), default=None) for key in keys), priority=order)
        for net in asked:
            holding = [name for name, members in self.net_classes.items() if net in members and name in board.net_classes]
            if holding:                                 # a net can be in several classes; the one with the fewest members says most about it
                board.net_class_of[net] = min(holding, key=lambda name: len(self.net_classes[name]))
        unread = rules.not_understood()
        if unread:
            board.warnings.append("rules-not-read: " + ", ".join(unread[:8]))


# ---- shapes -----------------------------------------------------------------------------------

def _octagon(x, y, width, height, angle, offset):
    """Altium's octagonal pad: the corners are cut by a quarter of the shorter side."""
    cut = min(width, height) / 4
    half_width, half_height = width / 2, height / 2
    corners = [(-half_width + cut, -half_height), (half_width - cut, -half_height), (half_width, -half_height + cut), (half_width, half_height - cut),
               (half_width - cut, half_height), (-half_width + cut, half_height), (-half_width, half_height - cut), (-half_width, -half_height + cut)]
    turned = [geometry.rotate(px + offset[0], py + offset[1], angle) for px, py in corners]
    return [(x + px, y + py) for px, py in turned]


def _free_pad(pad, index):
    """A pad that belongs to no component, as a part of its own named after what it is used for."""
    if pad.drill and (pad.kind == "np_thru_hole" or max(pad.drill) >= 2.0):
        library = "MountingHole"
    elif pad.kind == "smd" and not pad.net and pad.shape == "circle" and 0.7 <= pad.width <= 2.1:
        library = "Fiducial"
    elif pad.kind == "smd":
        library = "TestPoint"
    else:
        library = "FreePad"
    part = Footprint("Free", "", f"Free:{library}", pad.x, pad.y, pad.angle, "B" if pad.layers == ("B.Cu",) else "F", f"free-{index}",
                     attributes=("exclude_from_pos_files",), pads=[pad])
    pad.reference, pad.part = part.reference, part
    return part


def _connect(rule):
    return _KIND.get(rule.fields.get("CONNECTSTYLE", "Relief").upper().replace(" ", ""), 1) if rule else 1


def _covered(lines, pitch=0.05):
    """The copper of a hatched polygon, whose filling is drawn as tracks: covered stretches on evenly spaced rows."""
    layers = {}
    for layer, path, width in lines:
        layers.setdefault(layer, []).extend((a, b, width) for a, b in zip(path, path[1:]))
    fills = []
    for layer, pieces in layers.items():
        cover = geometry.RowFill(pitch)
        for a, b, width in pieces:
            cover.add_points(geometry.capsule_polygon(*a, *b, width / 2, 4))
        cover.area()                                    # joins the stretches of each row
        for rows in _connected_rows(cover):
            boxes = [[(x0, row * pitch), (x1, row * pitch), (x1, (row + 1) * pitch), (x0, (row + 1) * pitch)] for row, x0, x1 in rows]
            flat = [value for point in boxes[0] + [boxes[0][0]] for value in point]
            for box in boxes[1:]:                       # boxes of different rows never overlap, so slits without width may join them
                for point in box + [box[0], boxes[0][0]]:
                    flat.extend(point)
            fills.append(ZoneFill(layer, flat))
    return fills


def _connected_rows(cover):
    """Groups of (row, start, end) that touch their neighbours in the next row."""
    pieces = [(row, x0, x1) for row in sorted(cover.rows) for x0, x1 in zip(*cover.rows[row])]
    by_row = {}
    for index, (row, _x0, _x1) in enumerate(pieces):
        by_row.setdefault(row, []).append(index)
    leader = list(range(len(pieces)))

    def root(index):
        while leader[index] != index:
            leader[index] = leader[leader[index]]
            index = leader[index]
        return index

    for row, members in by_row.items():
        above = by_row.get(row + 1, [])
        first = 0
        for index in members:
            _row, x0, x1 = pieces[index]
            while first < len(above) and pieces[above[first]][2] < x0:
                first += 1
            step = first
            while step < len(above) and pieces[above[step]][1] <= x1:
                leader[root(index)] = root(above[step])
                step += 1
    groups = {}
    for index, piece in enumerate(pieces):
        groups.setdefault(root(index), []).append(piece)
    return list(groups.values())


def _relief(center, radius, copper, rule):
    """The gaps of a thermal relief around a hole that joins a plane: a ring cut by its spokes."""
    expansion = (rule.length("RELIEFEXPANSION") if rule else None) or 0.508
    gap = (rule.length("RELIEFAIRGAP") if rule else None) or 0.254
    spoke = (rule.length("RELIEFCONDUCTORWIDTH") if rule else None) or 0.254
    entries = int(number(rule.fields.get("RELIEFENTRIES"), 4)) if rule else 4
    inner = copper + 0.02                               # drawn from the rim of the pad on, where the checks look for it
    outer = max(inner + gap, radius + expansion + gap)
    half = math.asin(min(0.9, spoke / 2 / inner))
    entries = 2 if entries == 2 else 4
    pieces = []
    for index in range(entries):
        first, last = math.tau * index / entries + half, math.tau * (index + 1) / entries - half
        turns = [first + (last - first) * step / 5 for step in range(6)]
        pieces.append([(center[0] + outer * math.cos(turn), center[1] + outer * math.sin(turn)) for turn in turns]
                      + [(center[0] + inner * math.cos(turn), center[1] + inner * math.sin(turn)) for turn in reversed(turns)])
    return pieces


def _plane_copper(outline, gaps, reliefs):
    """The outline of a plane less round gaps and relief pieces, as one polygon."""
    edges = geometry.Grid(2.0)
    for a, b in geometry.edges_of(outline):
        edges.add_segment(a, b, (a, b))
    inside = geometry.RowFill(0.05)
    inside.add_points(outline)
    held = []
    for loop in geometry.circle_union(gaps, 20) + reliefs:
        box = geometry.bounds_of(loop)
        if not any(True for _ in edges.query(box)):
            if inside.contains(*loop[0]):
                held.append(loop)
            continue
        moved, touched = [], False
        for x, y in loop:                               # a gap that reaches over the edge ends at the edge
            if geometry.point_in_polygon(x, y, outline):
                moved.append((x, y))
                touched = True
                continue
            best = None
            for a, b in geometry.edges_of(outline):
                found = geometry.closest_on_segment(x, y, *a, *b)
                if best is None or found[0] < best[0]:
                    best = found
            moved.append((best[1], best[2]))
        if touched:
            held.append(moved)
    outline = outline if geometry.polygon_area(outline) >= 0 else outline[::-1]
    flat = [value for point in outline for value in point]
    for loop in held:
        turned = loop[::-1]                             # gaps turn against the outline, copper islands inside a ring of gaps with it
        flat.extend(outline[0])
        for point in turned:
            flat.extend(point)
        flat.extend(turned[0])
    flat.extend(outline[0])
    return flat
