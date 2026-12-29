"""Soldering, machine assembly, test access and mounting."""
from __future__ import annotations

import math
import re

from .. import classify, geometry, knowledge
from ..engine import examples, number, register

_NOT_PLACED = ("graphic", "mounting_hole", "testpoint", "fiducial", "jumper")
_SIDES = {"F": {"en": "Front", "fa": "رو"}, "B": {"en": "Back", "fa": "پشت"}}
_SCREWS = ((1.7, "M1.6", 3.2), (2.6, "M2", 4.0), (3.0, "M2.5", 5.0), (3.9, "M3", 6.0), (5.0, "M4", 8.0), (6.0, "M5", 10.0), (7.5, "M6", 12.0))


def placed_parts(context, side=None):
    """Surface-mount parts a machine places."""
    return [footprint for footprint in context.board.footprints
            if context.kind(footprint) not in _NOT_PLACED and footprint.is_smd and not footprint.dnp
            and (side is None or footprint.side == side)]


def poured_share(context, pad, layer, distance=0.15):
    """How much of a pad's rim touches poured copper of its own net: about 1 for a solid joint, less than half with thermal relief."""
    if not pad.net or not context.board.zones_by_net.get(pad.net):
        return 0.0
    fill = context.board.fill_of(layer, {pad.net})
    if not fill.crossings:
        return 0.0
    outline = pad.outline
    hits = total = 0
    for (x0, y0), (x1, y1) in geometry.edges_of(outline):
        length = math.hypot(x1 - x0, y1 - y0)
        if length <= 0:
            continue
        count = max(1, int(length / 0.2))
        nx, ny = (y1 - y0) / length, -(x1 - x0) / length
        middle = ((x0 + x1) / 2, (y0 + y1) / 2)
        if (middle[0] + nx * 0.01 - pad.x) ** 2 + (middle[1] + ny * 0.01 - pad.y) ** 2 < (middle[0] - pad.x) ** 2 + (middle[1] - pad.y) ** 2:
            nx, ny = -nx, -ny
        for index in range(count):
            share = (index + 0.5) / count
            total += 1
            hits += fill.contains(x0 + (x1 - x0) * share + nx * distance, y0 + (y1 - y0) * share + ny * distance)
    return hits / total if total else 0.0


@register("ASM-01")
def thermal_relief(context, run):
    if not context.zones_ready:
        run.undecided("zones-unfilled")
        return
    solid = []
    for footprint in context.board.footprints:
        if context.kind(footprint) in _NOT_PLACED or footprint.dnp:
            continue
        for pad in footprint.pads:
            if not pad.is_plated_hole or not pad.net or "heatsink" in pad.fab_property or max(pad.drill) < run.option("smallest_drill_mm", 0.6):
                continue                            # thermal vias inside a footprint are meant to be solid
            run.examined()
            if any(poured_share(context, pad, layer) > 0.9 for layer in pad.layers):
                solid.append(pad)
    if solid:
        run.add("solid", objects=[pad.identifier for pad in solid], nets=sorted({pad.net for pad in solid}), items=[pad.uuid for pad in solid],
                places=[(pad.x, pad.y) for pad in solid], count=len(solid), examples=examples([pad.identifier for pad in solid]))


@register("ASM-02")
def fiducials(context, run):
    if context.profile.assembly != "machine":
        run.skip("hand-assembly")
        return
    if context.profile.panel_rails:
        run.skip("rails")
        return
    wanted = knowledge.limit("fiducials")["min"]
    for side in ("F", "B"):
        parts = placed_parts(context, side)
        if len(parts) < run.option("parts", 10):
            continue
        run.examined(len(parts))
        marks = [footprint for footprint in context.parts("fiducial") if footprint.side == side]
        if len(marks) < wanted:
            run.add("none", objects=[mark.reference for mark in marks], side=_SIDES[side], count=len(parts), value=len(marks),
                    limit=wanted, unit="")


@register("ASM-03")
def edge_zone(context, run):
    if context.profile.assembly != "machine":
        run.skip("hand-assembly")
        return
    if context.profile.panel_rails:
        run.skip("rails")
        return
    board = context.board
    limit = knowledge.limit("ecss.edge_components")["should"]
    parts = placed_parts(context)
    if len(parts) < 10 or not board.edges:
        return
    run.examined(len(parts))
    x0, y0, x1, y1 = board.bounds
    near = {"left": [], "right": [], "top": [], "bottom": []}
    for footprint in parts:
        box = footprint.body or footprint.bounds
        for side, gap in (("left", box[0] - x0), ("right", x1 - box[2]), ("top", box[1] - y0), ("bottom", y1 - box[3])):
            if gap < limit:
                near[side].append(footprint)
    pairs = [near["left"] + near["right"], near["top"] + near["bottom"]]
    if all(pairs):
        fewest = min(pairs, key=len)
        run.add("edge", objects=[footprint.reference for footprint in fewest], items=[footprint.uuid for footprint in fewest],
                places=[(footprint.x, footprint.y) for footprint in fewest], count=len(fewest), limit=limit,
                examples=examples([footprint.reference for footprint in fewest]))


@register("ASM-04")
def uneven_pads(context, run):
    board = context.board
    if not context.zones_ready:
        run.undecided("zones-unfilled")
        return
    tracks = geometry.Grid(1.0)
    for track in board.tracks:
        for point in (track.start, track.end):
            tracks.add((point[0], point[1], point[0], point[1]), (point, track))
    uneven = []
    for footprint in context.parts("resistor", "capacitor", "inductor", "ferrite", "diode", "led"):
        pads = [pad for pad in footprint.pads if pad.kind == "smd"]
        if len(pads) != 2 or footprint.dnp or max(pad.area for pad in pads) > 1.2 or math.hypot(pads[0].x - pads[1].x, pads[0].y - pads[1].y) > 2.0:
            continue
        run.examined()
        weights = []
        for pad in pads:
            layer = pad.layers[0]
            across = min(pad.width, pad.height) if pad.shape != "custom" else math.sqrt(pad.area)
            pour = poured_share(context, pad, layer, 0.1)
            width = sum(track.width for point, track in tracks.query(pad.bounds) if track.layer == layer and track.net == pad.net and pad.contains(*point))
            weights.append((max(pour * 4, width / max(pad.width, pad.height, across)), pour))
        light, heavy = sorted(weights)
        if heavy[1] > 0.85 and light[0] < 0.45 or (heavy[0] > 0.9 and light[0] < 0.25):
            uneven.append(footprint)
    if uneven:
        run.add("uneven", objects=[footprint.reference for footprint in uneven], items=[footprint.uuid for footprint in uneven],
                places=[(footprint.x, footprint.y) for footprint in uneven], count=len(uneven), examples=examples([footprint.reference for footprint in uneven]))


@register("ASM-05")
def test_access(context, run):
    board = context.board
    hidden, total = [], 0
    for net in sorted(context.supplies | context.grounds):
        pads = board.pads_by_net.get(net, ())
        if len(pads) < 4 or classify.is_unnamed(net):
            continue
        total += 1
        if not any(pad.kind == "thru_hole" or context.kind(pad) in ("testpoint", "connector") for pad in pads):
            hidden.append(net)
    run.examined(total)
    if hidden:
        run.add("none", nets=hidden, count=len(hidden), total=total, examples=examples(hidden),
                places=[(board.pads_by_net[net][0].x, board.pads_by_net[net][0].y) for net in hidden])


@register("ASM-06")
def second_side(context, run):
    front, back = placed_parts(context, "F"), placed_parts(context, "B")
    total = len(front) + len(back)
    if total < 10:
        return
    run.examined(total)
    fewer, side = (back, "B") if len(back) <= len(front) else (front, "F")
    if 0 < len(fewer) <= max(3, 0.1 * total):
        run.add("few", objects=[footprint.reference for footprint in fewer], items=[footprint.uuid for footprint in fewer],
                places=[(footprint.x, footprint.y) for footprint in fewer], count=len(fewer), total=total, side=_SIDES[side],
                examples=examples([footprint.reference for footprint in fewer]))


@register("ASM-07")
def screw_heads(context, run):
    from .power import copper_grid
    board = context.board
    margin = knowledge.limit("ecss.screw_track")["shall"]
    holes = []
    for footprint in context.parts("mounting_hole"):
        drilled = [pad for pad in footprint.pads if pad.drill]
        if drilled:
            holes.append((footprint, max(drilled, key=lambda pad: min(pad.drill))))
    for footprint, hole in holes:
        drill = min(hole.drill)
        screw = next((entry for entry in _SCREWS if drill <= entry[0]), None)
        if drill < 1.6 or screw is None:
            continue
        run.examined()
        needed = (screw[2] - drill) / 2 + margin
        reach = drill / 2 + needed
        worst = None
        for layer in ("F.Cu", "B.Cu"):
            if layer not in board.copper_layers:
                continue
            for kind, item, a, b in copper_grid(board, layer).query((hole.x - reach, hole.y - reach, hole.x + reach, hole.y + reach)):
                if kind != "track" or item.net in context.grounds or item.net == hole.net and hole.net:
                    continue
                gap = geometry.point_segment_distance(hole.x, hole.y, *a, *b) - item.width / 2 - drill / 2
                if gap < needed - 0.005 and (worst is None or gap < worst[0]):
                    worst = (gap, item, layer)
        if worst:
            gap, item, layer = worst
            run.add("close", layer=layer, objects=[footprint.reference], nets=[item.net], items=[item.uuid, footprint.uuid], places=[(hole.x, hole.y)],
                    value=max(0.0, gap), limit=needed, hole=context.name_of(footprint), net=item.net or "track", screw=screw[1])


@register("ASM-08")
def packages(context, run):
    groups = {}
    for footprint in context.parts("resistor", "capacitor"):
        size = classify.chip_size(footprint.library_id)
        value = footprint.value.strip()
        if size and value and value not in ("~", "DNP", "NC") and not footprint.dnp:
            run.examined()
            groups.setdefault((context.kind(footprint), value.lower()), {}).setdefault(size, []).append(footprint)
    mixed = []
    for (kind, _), sizes in groups.items():
        if len(sizes) > 1:
            value = next(iter(sizes.values()))[0].value
            mixed.append((value, "/".join(sorted(sizes)), [footprint for parts in sizes.values() for footprint in parts]))
    if mixed:
        mixed.sort(key=lambda item: item[0])
        run.add("packages", objects=[footprint.reference for _, _, parts in mixed for footprint in parts], count=len(mixed),
                items=[footprint.uuid for _, _, parts in mixed for footprint in parts],
                table=", ".join(f"{value} ({sizes})" for value, sizes, _ in mixed[:8]) + (f" +{len(mixed) - 8}" if len(mixed) > 8 else ""))
