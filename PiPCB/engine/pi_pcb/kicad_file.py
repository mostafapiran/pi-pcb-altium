"""Read a KiCad board (.kicad_pcb, KiCad 6 to 10) and its project settings (.kicad_pro).

The same reader serves a file on disk and the text a running KiCad returns through its API,
so an open, unsaved board is reviewed by exactly the same code as a saved one.
"""
from __future__ import annotations

import fnmatch
import json
import math
import os
import re
from pathlib import Path

from . import geometry, sexpr
from .board import (Board, Footprint, Layer, NetClass, Pad, StackupItem, TextItem, Track, Via, Zone, ZoneFill,
                    copper_order, pad_outline)

_CONNECT = {"yes": 2, "full": 2, "no": 0, "none": 0, "thru_hole_only": 3, "thermal_reliefs": 1}


class BoardReadError(ValueError):
    """The input is not a board this reader understands."""


def load_board(path):
    """Read a .kicad_pcb file together with the .kicad_pro beside it."""
    path = Path(path)
    if path.suffix.lower() == ".kicad_pro":
        path = path.with_suffix(".kicad_pcb")
    if not path.exists():
        raise BoardReadError(f"No such board: {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    project = path.with_suffix(".kicad_pro")
    project_text = project.read_text(encoding="utf-8", errors="replace") if project.exists() else None
    board = board_from_text(text, project_text, source=str(path))
    board.path = os.path.abspath(path)          # not resolved: a mapped drive keeps the letter its user knows
    board.name = path.stem
    return board


def board_from_text(text, project_text=None, source=""):
    """Build a Board from file contents."""
    if not text.lstrip().startswith("(kicad_pcb"):
        raise BoardReadError("Not a KiCad board: the text does not start with (kicad_pcb")
    try:
        root = sexpr.parse(text)
    except sexpr.SexprError as error:
        raise BoardReadError(f"The board file is damaged: {error}") from error
    reader = _Reader(root, source)
    board = reader.read()
    _apply_project(board, project_text)
    for via in reader.undrilled:
        own, default = board.class_of(via.net).via_drill, board.net_classes["Default"].via_drill
        via.drill = own or default or via.diameter / 2          # half the diameter is what KiCad starts with
    return board


class _Reader:
    def __init__(self, root, source):
        self.root = root
        self.board = Board(source=source, name=os.path.splitext(os.path.basename(source))[0])
        self.numbered = {node[1]: node[2] for node in sexpr.children(root, "net")
                         if len(node) >= 3 and type(node[2]) is str}
        self.copper = []
        self.undrilled = []

    # ---- helpers ------------------------------------------------------------------------------

    def net_name(self, node):
        """``(net 12 "GND")``, ``(net 12)`` with a table (KiCad 9 and older) or ``(net "GND")`` (KiCad 10)."""
        found = sexpr.child(node, "net")
        if found is None or len(found) < 2:
            return sexpr.value(node, "net_name", "") or ""
        if len(found) >= 3 and type(found[2]) is str:
            return found[2]
        if self.numbered:
            return self.numbered.get(found[1], "")
        return found[1]

    def copper_names(self, names):
        result = []
        for name in names:
            if name == "*.Cu":
                result.extend(self.copper)
            elif name == "F&B.Cu":
                result.extend(("F.Cu", "B.Cu"))
            elif name == "*.In.Cu" or name == "In*.Cu":
                result.extend(self.copper[1:-1])
            elif name.endswith(".Cu"):
                result.append(name)
        return tuple(dict.fromkeys(result))

    @staticmethod
    def layer_names(node):
        found = sexpr.child(node, "layers") or sexpr.child(node, "layer")
        return [item for item in found[1:] if type(item) is str] if found else []

    @staticmethod
    def uuid_of(node):
        return sexpr.value(node, "uuid") or sexpr.value(node, "tstamp") or ""

    @staticmethod
    def points_of(node):
        """Points of a ``(pts ...)`` child, arcs included."""
        found = sexpr.child(node, "pts")
        points = []
        for item in (found or [])[1:]:
            if isinstance(item, sexpr.Points):
                points.extend(item.pairs())
            elif type(item) is list and item and item[0] == "xy":
                points.append((float(item[1]), float(item[2])))
            elif type(item) is list and item and item[0] == "arc":
                points.extend(geometry.arc_through(sexpr.point(item, "start"), sexpr.point(item, "mid"),
                                                   sexpr.point(item, "end"))[0])
        return points

    def shape_path(self, node, prefix, chord_error=0.01):
        """The polyline of a gr_* or fp_* graphic, or None. Arcs deviate from the true curve by at most chord_error."""
        kind = node[0][len(prefix):]
        if kind == "line":
            return [sexpr.point(node, "start"), sexpr.point(node, "end")]
        if kind == "arc":
            start, middle, end = (sexpr.point(node, name) for name in ("start", "mid", "end"))
            if middle is None:              # KiCad 5 arcs: centre, end and angle; no longer written
                return [start, end]
            return geometry.arc_through(start, middle, end, chord_error)[0]
        if kind == "rect":
            (x0, y0), (x1, y1) = sexpr.point(node, "start"), sexpr.point(node, "end")
            return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        if kind == "circle":
            center, edge = sexpr.point(node, "center"), sexpr.point(node, "end")
            radius = geometry.distance(center, edge)
            steps = 48 if radius <= chord_error else max(24, math.ceil(math.pi / math.acos(1 - chord_error / radius)))
            path = geometry.circle_polygon(center[0], center[1], radius, min(steps, 720))
            return path + [path[0]]
        if kind == "poly":
            path = self.points_of(node)
            return path + [path[0]] if path else None
        if kind == "curve":
            return self.points_of(node) or None
        return None

    # ---- sections -----------------------------------------------------------------------------

    def read(self):
        self.read_setup()
        for node in self.root[1:]:
            if type(node) is not list or not node:
                continue
            name = node[0]
            if name in ("segment", "arc"):
                self.read_track(node)
            elif name == "via":
                self.read_via(node)
            elif name in ("footprint", "module"):
                self.read_footprint(node)
            elif name == "zone":
                self.read_zone(node)
            elif name.startswith("gr_"):
                self.read_graphic(node)
        self.collect_nets()
        return self.board

    def read_setup(self):
        board, root = self.board, self.root
        board.file_version = sexpr.value(root, "version", "") or ""
        board.generator = " ".join(filter(None, (sexpr.value(root, "generator"), sexpr.value(root, "generator_version"))))
        general = sexpr.child(root, "general") or []
        board.thickness = sexpr.number(general, "thickness", 1.6) or 1.6
        for item in (sexpr.child(root, "layers") or [])[1:]:
            if type(item) is list and len(item) >= 3:
                board.layers.append(Layer(item[1], item[2], item[3] if len(item) > 3 and type(item[3]) is str else ""))
        self.copper = sorted((layer.name for layer in board.layers if layer.is_copper), key=copper_order)
        setup = sexpr.child(root, "setup") or []
        board.mask_margin = sexpr.number(setup, "pad_to_mask_clearance", 0.0) or 0.0
        for item in sexpr.children(sexpr.child(setup, "stackup") or [], "layer"):
            thickness = [float(piece[1]) for piece in sexpr.children(item, "thickness") if len(piece) > 1]
            board.stackup.append(StackupItem(
                name=item[1], kind=sexpr.value(item, "type", "") or "",
                thickness=sum(thickness) if thickness else None, material=sexpr.value(item, "material", "") or "",
                epsilon_r=sexpr.number(item, "epsilon_r"), loss_tangent=sexpr.number(item, "loss_tangent")))
        title = sexpr.child(root, "title_block") or []
        board.title = {name: sexpr.value(title, name, "") or "" for name in ("title", "date", "rev", "company")}

    def read_track(self, node):
        start, end = sexpr.point(node, "start"), sexpr.point(node, "end")
        if start is None or end is None:
            return
        self.board.tracks.append(Track(
            start, end, sexpr.number(node, "width", 0.0), sexpr.value(node, "layer", ""), self.net_name(node),
            self.uuid_of(node), sexpr.point(node, "mid") if node[0] == "arc" else None))

    def read_via(self, node):
        at = sexpr.point(node, "at")
        names = self.copper_names(self.layer_names(node)) or tuple(self.copper)
        kind = next((word for word in ("blind", "buried", "micro") if word in node[1:4]), "through")
        if len(names) >= 2 and all(name in self.copper for name in names):
            first, last = self.copper.index(names[0]), self.copper.index(names[-1])
            names = tuple(self.copper[min(first, last):max(first, last) + 1])
            if kind != "micro" and len(names) == len(self.copper):
                kind = "through"
        size = sexpr.number(node, "size")
        drill = sexpr.number(node, "drill")
        via = Via(at[0], at[1], size if size is not None else drill or 0.0, drill or 0.0, names, self.net_name(node), self.uuid_of(node),
                  kind, sexpr.flag(node, "filling"), sexpr.flag(node, "capping"))
        self.board.vias.append(via)
        if drill is None:                               # KiCad leaves the drill out when the net class decides it
            self.undrilled.append(via)

    def read_graphic(self, node):
        layer = sexpr.value(node, "layer", "") or ""
        if node[0] in ("gr_text", "gr_text_box"):
            self.read_text(node, node[1] if len(node) > 1 and type(node[1]) is str else "", layer, "", "user", (0.0, 0.0, 0.0))
        elif layer == "Edge.Cuts":
            path = self.shape_path(node, "gr_", 0.001)
            if path:
                self.board.edges.append(path)
        elif layer.endswith(".Cu"):
            path = self.shape_path(node, "gr_")
            if path:
                self.add_copper_drawing(node, path, layer, self.net_name(node))

    def add_copper_drawing(self, node, path, layer, net):
        """Copper drawn as a graphic conducts like any other: filled shapes as areas, lines as tracks."""
        stroke = sexpr.child(node, "stroke")
        width = sexpr.number(stroke if stroke is not None else node, "width", 0.0) or 0.0
        kind = node[0].split("_", 1)[1]
        filled = sexpr.value(node, "fill", "") in ("yes", "solid") or (kind == "poly" and sexpr.child(node, "fill") is None)
        if kind in ("rect", "poly", "circle") and filled:
            flat = [coordinate for point in path for coordinate in point]
            self.board.zones.append(Zone(net, (layer,), self.uuid_of(node), outline=path[:-1], fills=[ZoneFill(layer, flat)],
                                         connect=2, kind="graphic"))
        elif width > 0:
            for a, b in zip(path, path[1:]):
                self.board.tracks.append(Track(a, b, width, layer, net, self.uuid_of(node)))

    def read_text(self, node, text, layer, owner, kind, place):
        """Text sizes matter for legibility checks; the position is only used to show the finding."""
        effects = sexpr.child(node, "effects") or []
        font = sexpr.child(effects, "font") or []
        size = sexpr.point(font, "size")
        at = sexpr.point(node, "at") or sexpr.point(node, "start") or (0.0, 0.0)
        moved = geometry.rotate(at[0], at[1], place[2])
        hidden = sexpr.flag(node, "hide") or sexpr.flag(effects, "hide")
        self.board.texts.append(TextItem(
            text, place[0] + moved[0], place[1] + moved[1], layer, size[0] if size else 1.0,
            sexpr.number(font, "thickness"), hidden, owner, kind, self.uuid_of(node)))

    def read_zone(self, node, place=None):
        board = self.board
        keepout = sexpr.child(node, "keepout")
        attributes = sexpr.child(node, "attr") or []
        connect_node = sexpr.child(node, "connect_pads") or []
        word = connect_node[1] if len(connect_node) > 1 and type(connect_node[1]) is str else ""
        outline = []
        for polygon in sexpr.children(node, "polygon"):
            outline = self.points_of(polygon) or outline
        if place is not None and outline:
            moved = [geometry.rotate(x, y, place[2]) for x, y in outline]
            moved = [(place[0] + x, place[1] + y) for x, y in moved]
            origin = (place[0], place[1])
            center = lambda points: geometry.distance(points[0], origin)
            outline = moved if center(moved) <= center(outline) else outline     # older files store board coordinates
        fills = []
        for piece in sexpr.children(node, "filled_polygon"):
            flat = [coordinate for point in self.points_of(piece) for coordinate in point]
            if len(flat) >= 6:
                fills.append(ZoneFill(sexpr.value(piece, "layer", "") or self.layer_names(node)[0], flat))
        fill = sexpr.child(node, "fill")
        zone = Zone(
            net="" if keepout else self.net_name(node), layers=self.copper_names(self.layer_names(node)), uuid=self.uuid_of(node),
            name=sexpr.value(node, "name", "") or "", outline=outline, fills=fills, connect=_CONNECT.get(word, 1),
            priority=int(sexpr.number(node, "priority", 0) or 0), minimum_width=sexpr.number(node, "min_thickness", 0.25) or 0.25,
            kind="rule_area" if keepout is not None else "teardrop" if sexpr.child(attributes, "teardrop") is not None else "zone",
            fill_enabled=fill is not None and "yes" in fill[1:3],
            forbids=tuple(item[0] for item in (keepout or [])[1:] if type(item) is list and "not_allowed" in item[1:]))
        board.zones.append(zone)
        return zone

    def read_footprint(self, node):
        board = self.board
        at = sexpr.child(node, "at") or ["at", "0", "0"]
        x, y = float(at[1]), float(at[2])
        angle = float(at[3]) if len(at) > 3 and re.fullmatch(r"[-+.\deE]+", at[3]) else 0.0
        side = "B" if (sexpr.value(node, "layer", "F.Cu") or "F.Cu").startswith("B.") else "F"
        fields = {}
        attribute_node = sexpr.child(node, "attr") or []
        attributes = tuple(item for item in attribute_node[1:] if type(item) is str)
        footprint = Footprint("", "", node[1] if type(node[1]) is str else "", x, y, angle, side, self.uuid_of(node),
                              sexpr.value(node, "descr", "") or "", sexpr.value(node, "tags", "") or "", attributes,
                              dnp="dnp" in attributes)
        connect = sexpr.number(node, "zone_connect")
        footprint.zone_connect = int(connect) if connect is not None else None
        texts, courtyard, body, copper = [], [], [], []
        for item in node[2:]:
            if type(item) is not list or not item:
                continue
            name = item[0]
            if name == "property" and len(item) >= 3:
                fields[item[1]] = item[2]
                kind = {"Reference": "reference", "Value": "value"}.get(item[1], "user")
                texts.append((item, item[2], kind))
            elif name == "fp_text" and len(item) >= 3:
                if item[1] == "reference":
                    fields.setdefault("Reference", item[2])
                elif item[1] == "value":
                    fields.setdefault("Value", item[2])
                texts.append((item, item[2], item[1] if item[1] in ("reference", "value") else "user"))
            elif name == "pad":
                pad = self.read_pad(item, footprint)
                if pad is not None:
                    footprint.pads.append(pad)
            elif name == "zone":
                zone = self.read_zone(item, (x, y, angle))
                if zone.is_rule_area and zone.outline:
                    footprint.keepouts.append(zone.outline)
            elif name.startswith("fp_"):
                layer = sexpr.value(item, "layer", "") or ""
                if layer.endswith((".CrtYd", ".Fab", ".Cu")) or layer == "Edge.Cuts":
                    path = self.shape_path(item, "fp_", 0.001 if layer == "Edge.Cuts" else 0.01)
                    if path:
                        path = [geometry.rotate(px, py, angle) for px, py in path]
                        path = [(x + px, y + py) for px, py in path]
                        if layer == "Edge.Cuts":
                            board.edges.append(path)
                        elif layer.endswith(".Cu"):
                            copper.append((item, path, layer))
                        else:
                            (courtyard if layer.endswith(".CrtYd") else body).extend(path)
        footprint.reference = fields.get("Reference", "")
        footprint.value = fields.get("Value", "")
        footprint.fields = {key: text for key, text in fields.items() if key not in ("Reference", "Value", "Footprint")}
        footprint.courtyard = geometry.bounds_of(courtyard) if courtyard else None
        footprint.body = geometry.bounds_of(body) if body else None
        for pad in footprint.pads:
            pad.reference, pad.part = footprint.reference, footprint
        for item, path, layer in copper:        # it has no net of its own: it takes that of the pads it touches
            nets = {pad.net for pad in footprint.pads if pad.net and layer in pad.layers
                    and any(pad.distance_to_segment(a, b)[0] <= 0.01 for a, b in zip(path, path[1:]))}
            for net in nets:
                self.add_copper_drawing(item, path, layer, net)
        for item, text, kind in texts:
            layer = sexpr.value(item, "layer", "") or ""
            if layer.endswith((".SilkS", ".Silkscreen")):
                self.read_text(item, text, layer, footprint.reference, kind, (x, y, angle))
        board.footprints.append(footprint)

    def read_pad(self, node, footprint):
        if len(node) < 4:
            return None
        at = sexpr.child(node, "at") or ["at", "0", "0"]
        moved = geometry.rotate(float(at[1]), float(at[2]), footprint.angle)
        x, y = footprint.x + moved[0], footprint.y + moved[1]
        angle = float(at[3]) if len(at) > 3 and re.fullmatch(r"[-+.\deE]+", at[3]) else 0.0
        size = sexpr.point(node, "size") or (0.0, 0.0)
        layers = self.copper_names(self.layer_names(node))
        kind, shape = node[2], node[3]
        drill, offset = None, (0.0, 0.0)
        drill_node = sexpr.child(node, "drill")
        if drill_node is not None:
            numbers = [float(item) for item in drill_node[1:] if type(item) is str and re.fullmatch(r"[-+.\deE]+", item)]
            if numbers:
                drill = (numbers[0], numbers[1] if len(numbers) > 1 else numbers[0])
            offset = sexpr.point(drill_node, "offset") or offset
        if not layers and kind != "np_thru_hole":
            return None                     # a paste or mask aperture, not copper
        ratio = sexpr.number(node, "roundrect_rratio", 0.25)
        connect = sexpr.number(node, "zone_connect")
        clearance = sexpr.number(node, "clearance")
        pad = Pad("", node[1], x, y, size[0], size[1], angle, shape, kind, layers, self.net_name(node), self.uuid_of(node),
                  drill, offset, ratio if ratio is not None else 0.25, sexpr.value(node, "pinfunction", "") or "",
                  sexpr.value(node, "pintype", "") or "", sexpr.value(node, "property", "") or "",
                  int(connect) if connect is not None else None, sexpr.number(node, "solder_mask_margin"),
                  clearance if clearance else None)
        anchor = shape
        if shape == "custom":
            anchor = sexpr.value(sexpr.child(node, "options") or [], "anchor", "rect")
        pad.outline = pad_outline(x, y, size[0], size[1], angle, anchor, pad.corner_ratio, offset)
        if shape == "custom":
            self.add_custom_pieces(node, pad, angle)
        return pad

    def add_custom_pieces(self, node, pad, angle):
        """A custom pad is its anchor plus drawn shapes; its outline becomes the hull around all of them."""
        pieces = [pad.outline]
        for item in (sexpr.child(node, "primitives") or [])[1:]:
            if type(item) is not list or not item or not item[0].startswith("gr_"):
                continue
            path = self.shape_path(item, "gr_")
            if not path:
                continue
            width = sexpr.number(item, "width", 0.0) or 0.0
            path = [geometry.rotate(px, py, angle) for px, py in path]
            path = [(pad.x + px, pad.y + py) for px, py in path]
            if item[0] in ("gr_poly", "gr_rect", "gr_circle"):
                pieces.append(path[:-1])
            if width > 0:
                pieces.extend(geometry.capsule_polygon(*a, *b, width / 2) for a, b in zip(path, path[1:]))
        if len(pieces) > 1:
            pad.pieces = [piece for piece in pieces if len(piece) >= 3]
            pad.outline = geometry.convex_hull([point for piece in pad.pieces for point in piece])

    def collect_nets(self):
        names = dict.fromkeys(name for name in self.numbered.values() if name)
        for items in (self.board.tracks, self.board.vias, self.board.pads, self.board.zones):
            for item in items:
                if item.net:
                    names.setdefault(item.net)
        self.board.nets = list(names)


def _apply_project(board, project_text):
    """Net classes and constraints from the .kicad_pro."""
    board.net_classes = {"Default": NetClass("Default")}
    if not project_text:
        board.warnings.append("no-project-file")
        return
    try:
        project = json.loads(project_text)
    except ValueError:
        board.warnings.append("project-unreadable")
        return
    board.has_project = True
    rules = ((project.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    board.rules = {key: float(value) for key, value in rules.items()
                   if isinstance(value, (int, float)) and not isinstance(value, bool)}
    settings = project.get("net_settings") or {}
    for entry in settings.get("classes") or []:
        def read(key):
            value = entry.get(key)
            return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        name = entry.get("name") or "Default"
        priority = entry.get("priority")
        board.net_classes[name] = NetClass(
            name, read("clearance"), read("track_width"), read("via_diameter"), read("via_drill"), read("diff_pair_gap"),
            read("diff_pair_width"), int(priority) if isinstance(priority, (int, float)) else 2 ** 31)
    assignments = settings.get("netclass_assignments") or {}
    patterns = settings.get("netclass_patterns") or []
    for net in board.nets:
        names = []
        explicit = assignments.get(net)
        if explicit:
            names.extend(explicit if isinstance(explicit, list) else [explicit])
        for pattern in patterns:
            if _pattern_matches(net, pattern.get("pattern") or ""):
                names.append(pattern.get("netclass"))
        names = [name for name in names if name in board.net_classes and name != "Default"]
        if names:
            board.net_class_of[net] = min(names, key=lambda name: board.net_classes[name].priority)


def _pattern_matches(net, pattern):
    """KiCad matches a net class pattern as a wildcard or as a regular expression."""
    if not pattern:
        return False
    if net == pattern or fnmatch.fnmatchcase(net, pattern):
        return True
    try:
        return re.fullmatch(pattern, net) is not None
    except re.error:
        return False
