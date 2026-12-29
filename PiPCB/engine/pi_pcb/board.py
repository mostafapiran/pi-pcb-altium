"""The board as plain data. Every source (file, running KiCad, converter) ends up here.

Units are millimetres and degrees, Y runs down. Identifiers are KiCad's own UUIDs, so a finding
can be selected again in the editor.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import geometry

Point = Tuple[float, float]


@dataclass
class Layer:
    name: str                       # as KiCad writes it, for example "F.Cu" or "In1.Cu"
    kind: str = "signal"            # signal | power | mixed | jumper | user
    user_name: str = ""

    @property
    def is_copper(self):
        return self.name.endswith(".Cu")


@dataclass
class StackupItem:
    name: str
    kind: str                       # copper | core | prepreg | Top Solder Mask | ...
    thickness: Optional[float] = None
    material: str = ""
    epsilon_r: Optional[float] = None
    loss_tangent: Optional[float] = None


@dataclass
class NetClass:
    name: str
    clearance: Optional[float] = None
    track_width: Optional[float] = None
    via_diameter: Optional[float] = None
    via_drill: Optional[float] = None
    diff_pair_gap: Optional[float] = None
    diff_pair_width: Optional[float] = None
    priority: int = 2 ** 31


@dataclass
class Pad:
    reference: str
    number: str
    x: float
    y: float
    width: float
    height: float
    angle: float
    shape: str
    kind: str                       # smd | thru_hole | np_thru_hole | connect
    layers: Tuple[str, ...]         # copper layers only
    net: str = ""
    uuid: str = ""
    drill: Optional[Tuple[float, float]] = None
    drill_offset: Point = (0.0, 0.0)
    corner_ratio: float = 0.25
    pin_name: str = ""
    pin_type: str = ""              # KiCad's names: power_in, passive, ...; "+no_connect" and "+by_name" (read from the pin's name) may follow
    fab_property: str = ""          # pad_prop_heatsink, pad_prop_castellated, ...
    zone_connect: Optional[int] = None  # 0 none, 1 thermal relief, 2 solid, 3 thermal for plated holes
    mask_margin: Optional[float] = None
    clearance: Optional[float] = None
    outline: List[Point] = field(default_factory=list)          # one polygon around all of its copper
    pieces: List[List[Point]] = field(default_factory=list)     # the exact shapes of a custom pad
    part: Optional["Footprint"] = field(default=None, repr=False, compare=False)       # the footprint it belongs to

    @property
    def shapes(self):
        """The polygons that make up the pad's copper: one, except for custom pads."""
        return self.pieces or [self.outline]

    @property
    def identifier(self):
        return f"{self.reference}.{self.number}" if self.number else self.reference

    @property
    def is_plated_hole(self):
        return self.kind == "thru_hole" and self.drill is not None

    @property
    def area(self):
        return abs(geometry.polygon_area(self.outline)) if len(self.outline) > 2 else self.width * self.height

    @property
    def bounds(self):
        return geometry.bounds_of(self.outline)

    def contains(self, x, y):
        return any(geometry.point_in_polygon(x, y, shape) for shape in self.shapes)

    def distance_to_segment(self, a, b):
        """(distance, point on the segment, point on the pad)"""
        return min((geometry.segment_polygon_distance(a, b, shape) for shape in self.shapes), key=lambda found: found[0])

    def distance_to_pad(self, other):
        """(distance, point on this pad, point on the other pad)"""
        return min((geometry.polygon_distance(mine, theirs) for mine in self.shapes for theirs in other.shapes),
                   key=lambda found: found[0])


@dataclass
class TextItem:
    text: str
    x: float
    y: float
    layer: str
    height: float
    thickness: Optional[float]
    hidden: bool = False
    owner: str = ""                 # the footprint's reference; empty for board text
    kind: str = "user"              # reference | value | user
    uuid: str = ""


@dataclass
class Footprint:
    reference: str
    value: str
    library_id: str
    x: float
    y: float
    angle: float
    side: str                       # "F" | "B"
    uuid: str = ""
    description: str = ""
    keywords: str = ""
    attributes: Tuple[str, ...] = ()
    fields: Dict[str, str] = field(default_factory=dict)
    pads: List[Pad] = field(default_factory=list)
    courtyard: Optional[Tuple[float, float, float, float]] = None
    body: Optional[Tuple[float, float, float, float]] = None
    keepouts: List[List[Point]] = field(default_factory=list)
    zone_connect: Optional[int] = None
    dnp: bool = False
    source_id: str = ""             # the part's identity in the schematic, where the board keeps one

    @property
    def is_smd(self):
        kinds = {pad.kind for pad in self.pads}
        return "smd" in kinds and "thru_hole" not in kinds

    @property
    def bounds(self):
        """Courtyard, else body, else pads, else the origin."""
        if self.courtyard:
            return self.courtyard
        if self.body:
            return self.body
        if self.pads:
            boxes = [pad.bounds for pad in self.pads]
            return (min(box[0] for box in boxes), min(box[1] for box in boxes),
                    max(box[2] for box in boxes), max(box[3] for box in boxes))
        return self.x, self.y, self.x, self.y


@dataclass
class Track:
    start: Point
    end: Point
    width: float
    layer: str
    net: str
    uuid: str = ""
    middle: Optional[Point] = None  # set for an arc

    _path: Optional[List[Point]] = field(default=None, repr=False, compare=False)
    _length: Optional[float] = field(default=None, repr=False, compare=False)

    def _measure(self):
        if self.middle is None:
            self._path, self._length = [self.start, self.end], geometry.distance(self.start, self.end)
        else:
            self._path, _, self._length = geometry.arc_through(self.start, self.middle, self.end)

    @property
    def path(self):
        if self._path is None:
            self._measure()
        return self._path

    @property
    def length(self):
        if self._length is None:
            self._measure()
        return self._length

    @property
    def segments(self):
        path = self.path
        return list(zip(path, path[1:]))

    @property
    def bounds(self):
        return geometry.grow(geometry.bounds_of(self.path), self.width / 2)


@dataclass
class Via:
    x: float
    y: float
    diameter: float
    drill: float
    layers: Tuple[str, ...]         # every copper layer the barrel passes
    net: str
    uuid: str = ""
    kind: str = "through"           # through | blind | micro
    filled: bool = False
    capped: bool = False

    @property
    def at(self):
        return self.x, self.y

    @property
    def ring(self):
        return (self.diameter - self.drill) / 2


@dataclass
class ZoneFill:
    layer: str
    points: List[float]             # flat x0, y0, x1, y1, ...

    @property
    def area(self):
        return abs(geometry.polygon_area(list(zip(self.points[0::2], self.points[1::2]))))


@dataclass
class Zone:
    net: str
    layers: Tuple[str, ...]
    uuid: str = ""
    name: str = ""
    outline: List[Point] = field(default_factory=list)
    fills: List[ZoneFill] = field(default_factory=list)
    connect: int = 1                # as Pad.zone_connect
    priority: int = 0
    minimum_width: float = 0.25
    kind: str = "zone"              # zone | teardrop | rule_area | graphic (a filled copper drawing)
    fill_enabled: bool = True
    forbids: Tuple[str, ...] = ()   # tracks | vias | pads | copperpour | footprints

    @property
    def is_rule_area(self):
        return self.kind == "rule_area"


@dataclass
class Board:
    name: str = ""
    source: str = ""                # file path, or "live: <name>"
    path: str = ""                  # the .kicad_pcb on disk when there is one
    thickness: float = 1.6
    file_version: str = ""
    generator: str = ""
    layers: List[Layer] = field(default_factory=list)
    stackup: List[StackupItem] = field(default_factory=list)
    footprints: List[Footprint] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)
    vias: List[Via] = field(default_factory=list)
    zones: List[Zone] = field(default_factory=list)
    texts: List[TextItem] = field(default_factory=list)
    edges: List[List[Point]] = field(default_factory=list)      # Edge.Cuts pieces as polylines
    title: Dict[str, str] = field(default_factory=dict)
    nets: List[str] = field(default_factory=list)
    net_classes: Dict[str, NetClass] = field(default_factory=dict)
    net_class_of: Dict[str, str] = field(default_factory=dict)
    rules: Dict[str, float] = field(default_factory=dict)       # the project's constraints
    has_project: bool = False
    mask_margin: float = 0.0
    warnings: List[str] = field(default_factory=list)
    editor: str = "kicad"           # the program the board was drawn in: kicad | altium
    origin: Point = (0.0, 0.0)      # where the zero of these coordinates lies in that program's own, in mm
    project: str = ""               # the project file its schematics were read from, for a board that has them apart
    declared_pairs: List[Tuple[str, str, str]] = field(default_factory=list)     # (name, positive net, negative net)

    _cache: Dict[str, object] = field(default_factory=dict, repr=False, compare=False)

    def cached(self, key, build):
        """Compute something once per board, however many checks ask for it."""
        if key not in self._cache:
            self._cache[key] = build()
        return self._cache[key]

    def cached_for(self, profile, key, build):
        """The same for something that also depends on the profile: worked out anew when the board is reviewed with another one."""
        held = self._cache.get(key)
        if held is None or held[0] is not profile:
            held = self._cache[key] = (profile, build())
        return held[1]

    # ---- layers -------------------------------------------------------------------------------

    @property
    def copper_layers(self):
        return self.cached("copper_layers", lambda: sorted(
            (layer.name for layer in self.layers if layer.is_copper), key=copper_order))

    def adjacent_layers(self, layer):
        """The copper layers directly above and below."""
        names = self.copper_layers
        if layer not in names:
            return []
        index = names.index(layer)
        return [names[other] for other in (index - 1, index + 1) if 0 <= other < len(names)]

    def is_outer(self, layer):
        return layer in ("F.Cu", "B.Cu")

    def layer_title(self, layer):
        """What the designer's own program calls a layer."""
        if self.editor == "kicad":
            return layer
        titles = self.cached("layer_titles", lambda: {item.name: item.user_name for item in self.layers if item.user_name})
        return titles.get(layer, layer)

    def shown_at(self, x, y):
        """A position as the designer's own program shows it: Altium counts Y upwards."""
        return (x, y) if self.editor == "kicad" else (x, -y)

    def copper_thickness(self, layer):
        """Finished copper in mm: from the stackup, else 35 um."""
        for item in self.stackup:
            if item.name == layer and item.thickness:
                return item.thickness
        return 0.035

    def dielectric_to(self, layer, other):
        """Insulation between two neighbouring copper layers in mm, or None when the stackup is missing."""
        names = [item.name for item in self.stackup]
        if layer not in names or other not in names:
            return None
        first, last = sorted((names.index(layer), names.index(other)))
        between = [item.thickness or 0.0 for item in self.stackup[first + 1:last]]
        return sum(between) or None

    # ---- lookups ------------------------------------------------------------------------------

    @property
    def pads(self):
        return self.cached("pads", lambda: [pad for footprint in self.footprints for pad in footprint.pads])

    @property
    def pads_by_net(self):
        return self.cached("pads_by_net", lambda: _group(self.pads))

    @property
    def tracks_by_net(self):
        return self.cached("tracks_by_net", lambda: _group(self.tracks))

    @property
    def vias_by_net(self):
        return self.cached("vias_by_net", lambda: _group(self.vias))

    @property
    def zones_by_net(self):
        return self.cached("zones_by_net", lambda: _group(
            [zone for zone in self.zones if zone.kind in ("zone", "graphic")]))

    @property
    def footprint_by_reference(self):
        return self.cached("footprint_by_reference", lambda: {item.reference: item for item in self.footprints})

    def class_of(self, net):
        name = self.net_class_of.get(net, "Default")
        return self.net_classes.get(name) or self.net_classes.get("Default") or NetClass("Default")

    def clearance_of(self, net):
        """The copper clearance the project asks for on a net (class value, never under the board minimum)."""
        default = self.net_classes.get("Default")
        value = self.class_of(net).clearance
        if value is None and default is not None:
            value = default.clearance
        return max(value if value is not None else 0.2, self.rules.get("min_clearance", 0.0))

    # ---- outline ------------------------------------------------------------------------------

    @property
    def outlines(self):
        """Closed loops of the board edge, the largest (the outer edge) first."""
        return self.cached("outlines", lambda: join_loops(self.edges)[0])

    @property
    def open_edges(self):
        return self.cached("open_edges", lambda: join_loops(self.edges)[1])

    @property
    def bounds(self):
        points = [point for edge in self.edges for point in edge]
        if not points:
            points = [(pad.x, pad.y) for pad in self.pads] or [(0.0, 0.0)]
        return geometry.bounds_of(points)

    @property
    def area(self):
        """Board area in mm2 without cutouts; the bounding box when the outline is not closed."""
        loops = self.outlines
        if not loops:
            x0, y0, x1, y1 = self.bounds
            return max(0.0, (x1 - x0) * (y1 - y0))
        outer, area = [], 0.0
        for loop in loops:
            inside = any(geometry.point_in_polygon(loop[0][0], loop[0][1], other) for other in outer)
            area += -abs(geometry.polygon_area(loop)) if inside else abs(geometry.polygon_area(loop))
            if not inside:
                outer.append(loop)
        return area

    @property
    def edge_grid(self):
        def build():
            grid = geometry.Grid(2.0)
            for edge in self.edges:
                for a, b in zip(edge, edge[1:]):
                    grid.add_segment(a, b, (a, b))
            return grid
        return self.cached("edge_grid", build)

    def distance_to_edge(self, x, y, reach=10.0):
        """(distance, point on the edge) to the nearest board edge within reach, or (None, None)."""
        best, where = None, None
        for a, b in self.edge_grid.query((x - reach, y - reach, x + reach, y + reach)):
            gap, px, py, _ = geometry.closest_on_segment(x, y, a[0], a[1], b[0], b[1])
            if gap <= reach and (best is None or gap < best):
                best, where = gap, (px, py)
        return best, where

    # ---- filled copper ------------------------------------------------------------------------

    def fill_of(self, layer, nets=None):
        """The filled zone copper of a layer, optionally of some nets only, as a point index."""
        nets = None if nets is None else frozenset(nets)

        def build():
            fill = geometry.RowFill(0.1)
            for zone in self.zones:
                if zone.is_rule_area or (nets is not None and zone.net not in nets):
                    continue
                for piece in zone.fills:
                    if piece.layer == layer:
                        fill.add(piece.points)
            return fill
        return self.cached(("fill", layer, nets), build)

    @property
    def has_unfilled_zones(self):
        return [zone for zone in self.zones if zone.kind == "zone" and zone.fill_enabled and not zone.fills]


def _group(items):
    groups = {}
    for item in items:
        groups.setdefault(item.net, []).append(item)
    return groups


def copper_order(name):
    if name == "F.Cu":
        return 0
    if name == "B.Cu":
        return 10 ** 6
    match = re.fullmatch(r"In(\d+)\.Cu", name)
    return int(match.group(1)) if match else 10 ** 5


def natural_key(text):
    """U2 before U10."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def join_loops(edges, tolerance=0.01):
    """Join outline pieces end to end. Returns (closed loops, largest first; pieces left open)."""
    def key(point):
        return round(point[0] / tolerance), round(point[1] / tolerance)

    loops, pieces = [], []
    for edge in edges:
        if len(edge) > 2 and geometry.distance(edge[0], edge[-1]) <= tolerance:
            loops.append(list(edge[:-1]))
        elif len(edge) >= 2 and geometry.distance(edge[0], edge[-1]) > tolerance:
            pieces.append(list(edge))
    ends = {}
    for index, piece in enumerate(pieces):
        for point in (piece[0], piece[-1]):
            column, row = key(point)
            for near in ((column + dx, row + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                ends.setdefault(near, []).append(index)
    used, open_pieces = set(), []
    for index, piece in enumerate(pieces):
        if index in used:
            continue
        used.add(index)
        chain = list(piece)
        members = [index]
        closed = False
        while not closed:
            following = next((other for other in ends.get(key(chain[-1]), ()) if other not in used
                              and min(geometry.distance(chain[-1], pieces[other][0]),
                                      geometry.distance(chain[-1], pieces[other][-1])) <= tolerance), None)
            if following is None:
                break
            used.add(following)
            members.append(following)
            other = pieces[following]
            if geometry.distance(chain[-1], other[0]) > geometry.distance(chain[-1], other[-1]):
                other = other[::-1]
            chain.extend(other[1:])
            closed = geometry.distance(chain[0], chain[-1]) <= tolerance
        if closed and len(chain) > 3:
            loops.append(chain[:-1])
        else:
            open_pieces.extend(pieces[member] for member in members)
    loops.sort(key=lambda loop: -abs(geometry.polygon_area(loop)))
    return loops, open_pieces


def pad_outline(pad_x, pad_y, width, height, angle, shape, corner_ratio=0.25, offset=(0.0, 0.0)):
    """The pad's copper as a polygon in board coordinates."""
    if shape == "circle":
        local = geometry.circle_polygon(0.0, 0.0, width / 2)
    elif shape == "oval":
        if width >= height:
            local = geometry.capsule_polygon(-(width - height) / 2, 0.0, (width - height) / 2, 0.0, height / 2)
        else:
            local = geometry.capsule_polygon(0.0, -(height - width) / 2, 0.0, (height - width) / 2, width / 2)
    elif shape == "roundrect":
        local = geometry.rounded_rectangle(width, height, corner_ratio * min(width, height))
    else:
        local = geometry.rounded_rectangle(width, height, 0.0)
    result = []
    for x, y in local:
        turned = geometry.rotate(x + offset[0], y + offset[1], angle)
        result.append((pad_x + turned[0], pad_y + turned[1]))
    return result


def via_barrel_area(drill, plating=0.02):
    """Copper cross-section of a plated barrel in mm2. ``drill`` is the finished hole."""
    return math.pi * plating * (drill + plating)
