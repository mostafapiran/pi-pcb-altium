"""Can the chosen manufacturer make this board, and at what price?"""
from __future__ import annotations

import math

from .. import geometry, knowledge
from ..engine import examples, number, register

SLACK = 0.0005              # mm: a value written as 0.15 may be stored as 0.1499999


def _severity(context, declared):
    """A limit nobody chose is a hint about the process to pick, not an error."""
    return declared if context.fab_declared else "warning" if declared == "error" else "info"


def _hole_ring(pad):
    """The narrowest copper beside a pad's hole, for round, oval and slotted holes."""
    across, along = pad.drill
    if pad.pieces:
        reach = min(geometry.point_segment_distance(pad.x, pad.y, *a, *b) for a, b in geometry.edges_of(pad.outline))
        return reach - max(across, along) / 2
    return min((pad.width - across) / 2 - abs(pad.drill_offset[0]), (pad.height - along) / 2 - abs(pad.drill_offset[1]))


def _is_castellated(pad):
    return "castellated" in pad.fab_property


@register("FAB-01")
def track_width(context, run):
    groups = {}
    for track in context.board.tracks:
        run.examined()
        limit = knowledge.fab_copper(context.fab, context.board.copper_thickness(track.layer))[0]
        if track.width < limit - SLACK:
            groups.setdefault((track.layer, round(track.width, 4), limit), []).append(track)
    for (layer, width, limit), tracks in sorted(groups.items(), key=lambda pair: pair[0][1]):
        run.add("narrow", severity=_severity(context, "error"), layer=layer, nets=sorted({track.net for track in tracks}),
                items=[track.uuid for track in tracks], places=[_middle(track) for track in tracks], value=width, limit=limit,
                count=len(tracks), fab=context.fab["name"])


def _middle(track):
    path = track.path
    if len(path) > 2:
        return path[len(path) // 2]
    return (path[0][0] + path[1][0]) / 2, (path[0][1] + path[1][1]) / 2


@register("FAB-02")
def via_size(context, run):
    fab = context.fab
    if fab.get("via_drill") is None and fab.get("via_diameter") is None:
        run.skip("no-figure")
        return
    for variant, attribute, limit in (("drill", "drill", fab.get("via_drill")), ("diameter", "diameter", fab.get("via_diameter"))):
        if limit is None:
            continue
        groups = {}
        for via in context.board.vias:
            run.examined()
            if via.kind != "micro" and getattr(via, attribute) < limit - SLACK:
                groups.setdefault(round(getattr(via, attribute), 6), []).append(via)
        for value, vias in sorted(groups.items()):
            run.add(variant, severity=_severity(context, "error"), nets=sorted({via.net for via in vias}), items=[via.uuid for via in vias],
                    places=[via.at for via in vias], value=value, limit=limit, count=len(vias), fab=fab["name"])


@register("FAB-03")
def annular_ring(context, run):
    fab = context.fab
    limit = fab.get("via_ring")
    if limit is not None:
        groups = {}
        for via in context.board.vias:
            run.examined()
            if via.kind == "through" and via.ring < limit - SLACK:
                groups.setdefault((round(via.diameter, 4), round(via.drill, 4)), []).append(via)
        for (diameter, drill), vias in sorted(groups.items(), key=lambda pair: pair[0][0] - pair[0][1]):
            run.add("via", severity=_severity(context, "error"), nets=sorted({via.net for via in vias}), items=[via.uuid for via in vias],
                    places=[via.at for via in vias], value=(diameter - drill) / 2, limit=limit, count=len(vias),
                    diameter=number(diameter), drill=number(drill), fab=fab["name"])
    limit = fab.get("pad_ring")
    if limit is not None:
        thin, bare = [], []
        for pad in context.board.pads:
            if not pad.is_plated_hole or _is_castellated(pad):
                continue
            run.examined()
            ring = _hole_ring(pad)
            if ring <= 0.001:
                bare.append(pad)
            elif ring < limit - SLACK:
                thin.append((ring, pad))
        if bare:
            run.add("none", severity=_severity(context, "warning"), objects=[pad.identifier for pad in bare], items=[pad.uuid for pad in bare],
                    places=[(pad.x, pad.y) for pad in bare], count=len(bare), examples=examples([pad.identifier for pad in bare]))
        if thin:
            thin.sort(key=lambda pair: pair[0])
            run.add("pad", severity=_severity(context, "error"), objects=[pad.identifier for _, pad in thin], items=[pad.uuid for _, pad in thin],
                    places=[(pad.x, pad.y) for _, pad in thin], value=max(0.0, thin[-1][0]), limit=limit, count=len(thin), fab=fab["name"],
                    examples=examples([pad.identifier for _, pad in thin]))


@register("FAB-04")
def aspect_ratio(context, run):
    declared = context.fab.get("aspect_ratio")
    limit = run.option("max", declared or 10.0)
    groups = {}
    for via in context.board.vias:
        if via.kind == "through" and via.drill > 0:
            run.examined()
            groups.setdefault(round(via.drill, 3), []).append((via.at, via.uuid))
    for pad in context.board.pads:
        if pad.is_plated_hole:
            run.examined()
            groups.setdefault(round(min(pad.drill), 3), []).append(((pad.x, pad.y), pad.uuid))
    for drill, holes in sorted(groups.items()):
        if drill < 0.05:                        # not a drill but a placeholder in the file: FAB-02 reports it
            continue
        ratio = context.board.thickness / drill
        if ratio > limit + 0.05:
            run.add("deep", severity="warning" if declared else "info", items=[item for _, item in holes], places=[place for place, _ in holes],
                    value=ratio, limit=limit, unit="", count=len(holes), drill=number(drill), thickness=number(context.board.thickness))


def _holes(context):
    """Every drilled hole as (start, end, radius, is a via, label, uuid, net); a round hole starts where it ends."""
    holes, board = [], context.board
    for via in board.vias:
        holes.append((via.at, via.at, via.drill / 2, True, f"via {via.net}".strip(), via.uuid, via.net))
    for pad in board.pads:
        if not pad.drill:
            continue
        across, along = pad.drill
        radius = min(across, along) / 2
        dx, dy = across / 2 - radius, along / 2 - radius
        ax, ay = geometry.rotate(-dx, -dy, pad.angle)
        bx, by = geometry.rotate(dx, dy, pad.angle)
        holes.append(((pad.x + ax, pad.y + ay), (pad.x + bx, pad.y + by), radius, False, context.name_of(pad), pad.uuid, pad.net))
    return holes


@register("FAB-05")
def hole_spacing(context, run):
    limits = context.fab.get("hole_to_hole_via"), context.fab.get("hole_to_hole_pad")
    if limits == (None, None):
        run.skip("no-figure")
        return
    reach = max(limit for limit in limits if limit is not None)
    grid = geometry.Grid(2.0)
    close, same = {}, []
    for hole in _holes(context):
        start, end, radius, is_via, label, uuid, net = hole
        run.examined()
        box = geometry.grow((min(start[0], end[0]), min(start[1], end[1]), max(start[0], end[0]), max(start[1], end[1])), radius)
        for other in grid.query(geometry.grow(box, reach)):
            limit = limits[0] if is_via and other[3] else limits[1]
            if limit is None:
                continue
            gap, here, there = geometry.segment_distance(start, end, other[0], other[1])
            if gap < 0.001:                     # drilled twice in one place
                same.append((label, other[4], uuid, other[5], here))
                continue
            wall = gap - radius - other[2]
            if wall < limit - SLACK:
                close.setdefault(limit, []).append((wall, label, other[4], uuid, other[5], ((here[0] + there[0]) / 2, (here[1] + there[1]) / 2)))
        grid.add(box, hole)
    if same:
        run.add("same", severity="warning", objects=sorted({name for pair in same for name in pair[:2] if "." in name}),
                items=[item for pair in same for item in pair[2:4]], places=[pair[4] for pair in same], count=len(same),
                examples=examples([pair[0] for pair in same]))
    for limit, pairs in close.items():
        pairs.sort(key=lambda item: item[0])
        first = pairs[0]
        run.add("close", severity=_severity(context, "error"), objects=[first[1], first[2]], items=[item for pair in pairs for item in pair[3:5]],
                places=[pair[5] for pair in pairs], value=max(0.0, first[0]), limit=limit, count=len(pairs), fab=context.fab["name"], a=first[1], b=first[2])


@register("FAB-06")
def edge_clearance(context, run):
    board, fab = context.board, context.fab
    limit = fab.get("copper_to_edge")
    if limit is None:
        run.skip("no-figure")
        return
    if not board.edges:
        run.undecided("no-outline")
        return
    grid = board.edge_grid
    near, over = [], []
    for track in board.tracks:
        run.examined()
        reach = track.width / 2 + limit
        for a, b in track.segments:
            box = geometry.grow((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), reach)
            for c, d in grid.query(box):
                gap, here, _ = geometry.segment_distance(a, b, c, d)
                if gap - track.width / 2 < limit - SLACK:
                    near.append((gap - track.width / 2, track.net or "track", track.layer, track.uuid, here, track.net))
                    break
            else:
                continue
            break
    for via in board.vias:
        run.examined()
        gap, _ = board.distance_to_edge(via.x, via.y, via.diameter / 2 + limit)
        if gap is not None and gap - via.diameter / 2 < limit - SLACK:
            near.append((gap - via.diameter / 2, f"via {via.net}".strip(), "", via.uuid, via.at, via.net))
    for pad in board.pads:
        if not pad.layers:
            continue
        run.examined()
        found = [(pad.distance_to_segment(c, d)[0], c, d) for c, d in grid.query(geometry.grow(pad.bounds, limit))]
        if not found:
            continue
        gap = min(found)[0]
        if gap <= 0:
            over.append(pad)
        elif pad.kind == "connect":
            continue                            # an edge-connector finger is meant to run to the edge
        elif gap < limit - SLACK:
            near.append((gap, pad.identifier, pad.layers[0], pad.uuid, (pad.x, pad.y), pad.net))
    near.extend(_zones_near_edge(board, limit, run))
    if near:
        near.sort(key=lambda item: item[0])
        first = near[0]
        run.add("near", severity=_severity(context, "error"), layer=first[2], objects=[item[1] for item in near if "." in item[1]],
                nets=sorted({item[5] for item in near if item[5]}), items=[item[3] for item in near], places=[item[4] for item in near],
                value=max(0.0, first[0]), limit=limit, count=len(near), what=f"{first[1]} {board.layer_title(first[2])}".strip())
    if over:
        run.add("over", severity="info", objects=[pad.identifier for pad in over], items=[pad.uuid for pad in over],
                places=[(pad.x, pad.y) for pad in over], count=len(over), examples=examples([pad.identifier for pad in over]))


def _zones_near_edge(board, limit, run):
    """The closest point of every filled zone area to the edge, judged at the corners of the fill."""
    grid = board.edge_grid
    cells = set()
    for (column, row) in grid.buckets:
        cells.update((column + dx, row + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
    size = grid.cell
    found = []
    for zone in board.zones:
        if zone.is_rule_area:
            continue
        for piece in zone.fills:
            run.examined()
            best = None
            points = piece.points
            for index in range(0, len(points) - 1, 2):
                x, y = points[index], points[index + 1]
                if (math.floor(x / size), math.floor(y / size)) not in cells:
                    continue
                gap, _ = board.distance_to_edge(x, y, limit)
                if gap is not None and gap < limit - SLACK and (best is None or gap < best[0]):
                    best = (gap, (x, y))
            if best:
                found.append((best[0], f"zone {zone.net or zone.name}".strip(), piece.layer, zone.uuid, best[1], zone.net))
    return found


@register("FAB-07")
def silkscreen(context, run):
    height_limit, line_limit = context.fab.get("silk_height"), context.fab.get("silk_line")
    if height_limit is None and line_limit is None:
        run.skip("no-figure")
        return
    low, thin = [], []
    for text in context.board.texts:
        if text.hidden or not text.text.strip() or text.height < 0.05 or not text.layer.endswith((".SilkS", ".Silkscreen")):
            continue
        run.examined()
        if height_limit is not None and text.height < height_limit - SLACK:
            low.append(text)
        if line_limit is not None and text.thickness is not None and 0 < text.thickness < line_limit - SLACK:
            thin.append(text)
    for variant, texts, limit, measure in (("height", low, height_limit, lambda text: text.height),
                                           ("line", thin, line_limit, lambda text: text.thickness)):
        if texts:
            run.add(variant, objects=sorted({text.owner for text in texts if text.owner}), items=[text.uuid for text in texts],
                    places=[(text.x, text.y) for text in texts], value=min(measure(text) for text in texts), limit=limit, count=len(texts))


def pad_gaps(context):
    """[(gap, gap left for solder mask, part, x, y, pad uuid)] between neighbouring pads of each surface-mount part."""
    def build():
        gaps = []
        for footprint in context.board.footprints:
            if "allow_soldermask_bridges" in footprint.attributes or context.kind(footprint) in ("jumper", "graphic"):
                continue
            grid = geometry.Grid(2.0)
            for pad in footprint.pads:
                if pad.kind != "smd":
                    continue
                margin = pad.mask_margin if pad.mask_margin is not None else context.board.mask_margin
                for other, other_margin in grid.query(geometry.grow(pad.bounds, 0.4)):
                    if other.number == pad.number or not set(other.layers) & set(pad.layers):
                        continue
                    gap, here, there = pad.distance_to_pad(other)
                    gaps.append((gap, gap - margin - other_margin, footprint.reference, (here[0] + there[0]) / 2, (here[1] + there[1]) / 2, pad.uuid))
                grid.add(pad.bounds, (pad, margin))
        return gaps
    return context.board.cached("pad_gaps", build)


@register("FAB-08")
def mask_web(context, run):
    limit = context.fab.get("mask_web")
    if limit is None:
        run.skip("no-figure")
        return
    gaps = pad_gaps(context)
    run.examined(len(gaps))
    narrow = sorted((web, part, x, y, uuid) for gap, web, part, x, y, uuid in gaps if gap > 0 and web < limit - SLACK)
    if narrow:
        run.add("web", severity=_severity(context, "warning"), objects=sorted({item[1] for item in narrow}), items=[item[4] for item in narrow],
                places=[(item[2], item[3]) for item in narrow], value=max(0.0, narrow[0][0]), limit=limit, count=len(narrow),
                examples=examples([item[1] for item in narrow]))


@register("FAB-09")
def via_in_pad(context, run):
    grid = geometry.Grid(2.0)
    widest = run.option("exposed_pad_mm", 1.5)
    for pad in context.board.pads:
        if pad.kind == "smd" and context.kind(pad) not in ("testpoint", "jumper", "fiducial", "mounting_hole", "graphic"):
            if min(pad.width, pad.height) < widest and "heatsink" not in pad.fab_property:
                grid.add(pad.bounds, pad)
    found = []
    for via in context.board.vias:
        run.examined()
        if via.filled and via.capped or via.kind == "micro":
            continue
        for pad in grid.query((via.x, via.y, via.x, via.y)):
            if set(pad.layers) & {via.layers[0], via.layers[-1]} and pad.contains(via.x, via.y):
                found.append((via, pad))
                break
    if found:
        run.add("open", objects=[pad.identifier for _, pad in found], nets=sorted({via.net for via, _ in found}), items=[via.uuid for via, _ in found],
                places=[via.at for via, _ in found], count=len(found), examples=examples([pad.identifier for _, pad in found]))


def copper_share(board, layer):
    """Share of the board covered by copper on a layer, overlaps counted once."""
    def build():
        cover = geometry.RowFill(0.25)
        for zone in board.zones:
            for piece in zone.fills:
                if piece.layer == layer and not zone.is_rule_area:
                    cover.add(piece.points)
        for track in board.tracks:
            if track.layer == layer:
                for a, b in track.segments:
                    cover.add_points(geometry.capsule_polygon(*a, *b, track.width / 2, 3))
        for pad in board.pads:
            if layer in pad.layers:
                for shape in pad.shapes:
                    cover.add_points(shape)
        for via in board.vias:
            if layer in via.layers:
                cover.add_points(geometry.circle_polygon(via.x, via.y, via.diameter / 2, 12))
        return min(1.0, cover.area() / board.area) if board.area > 0 else 0.0
    return board.cached(f"share:{layer}", build)


@register("FAB-10")
def copper_balance(context, run):
    board = context.board
    layers = board.copper_layers
    if len(layers) < 2:
        run.skip("single-layer")
        return
    if not context.zones_ready:
        run.undecided("zones-unfilled")
        return
    limit = run.option("max_difference", 0.4)
    for index in range(len(layers) // 2):
        first, second = layers[index], layers[-1 - index]
        run.examined()
        shares = copper_share(board, first), copper_share(board, second)
        if abs(shares[0] - shares[1]) > limit:
            run.add("uneven", layer=first, value=abs(shares[0] - shares[1]) * 100, limit=limit * 100, unit="%", first=board.layer_title(first), second=board.layer_title(second),
                    first_percent=round(shares[0] * 100), second_percent=round(shares[1] * 100))


@register("FAB-11")
def acute_corners(context, run):
    board = context.board
    ends = {}
    for track in board.tracks:
        if track.length < max(track.width, 0.05):
            continue
        path = track.path
        for point, following in ((path[0], path[1]), (path[-1], path[-2])):
            heading = math.atan2(following[1] - point[1], following[0] - point[0])
            ends.setdefault((track.net, track.layer, round(point[0], 3), round(point[1], 3)), []).append((heading, track))
    joints = {(round(via.x, 3), round(via.y, 3)) for via in board.vias}
    pads = geometry.Grid(2.0)
    for pad in board.pads:
        pads.add(pad.bounds, pad)
    found = []
    for (net, layer, x, y), tracks in ends.items():
        if len(tracks) != 2:
            continue
        run.examined()
        turn = abs(tracks[0][0] - tracks[1][0]) % math.tau
        angle = math.degrees(min(turn, math.tau - turn))
        if angle < 89.0 and angle > 0.5 and (x, y) not in joints:
            if not any(layer in pad.layers and pad.contains(x, y) for pad in pads.query((x, y, x, y))):
                found.append((angle, net, layer, (x, y), tracks[0][1].uuid))
    if found:
        found.sort(key=lambda item: item[0])
        run.add("acute", nets=sorted({item[1] for item in found}), items=[item[4] for item in found], places=[item[3] for item in found],
                layer=found[0][2], value=round(found[0][0]), limit=90, unit="deg", count=len(found))


@register("FAB-12")
def small_vias(context, run):
    economic = context.fab.get("economic_via")
    vias = [via for via in context.board.vias if via.kind == "through"]
    if not economic or not vias:
        run.skip("no-figure" if not economic else "nothing-to-check")
        return
    run.examined(len(vias))
    drill, diameter = economic["drill"], economic["diameter"]
    small = [via for via in vias if via.drill < drill - SLACK or (via.drill < 0.3 - SLACK and via.diameter < diameter - SLACK)]
    if small:
        sizes = sorted({(round(via.diameter, 3), round(via.drill, 3)) for via in small})
        run.add("small", nets=sorted({via.net for via in small}), items=[via.uuid for via in small], places=[via.at for via in small],
                count=len(small), total=len(vias), drill=number(drill), diameter=number(diameter),
                sizes=examples([f"{number(size[0])}/{number(size[1])}" for size in sizes]))


@register("FAB-13")
def slots_and_holes(context, run):
    fab = context.fab
    slots, holes = {}, {}
    for pad in context.board.pads:
        if not pad.drill:
            continue
        across, along = pad.drill
        plated = pad.kind == "thru_hole"
        if abs(across - along) > 0.01:
            limit = fab.get("slot_plated") if plated else fab.get("slot_unplated")
            if limit is not None:
                run.examined()
                if min(across, along) < limit - SLACK:
                    (slots if plated else holes).setdefault((round(min(across, along), 3), limit), []).append(pad)
        elif not plated and fab.get("npth_drill") is not None:
            run.examined()
            if across < fab["npth_drill"] - SLACK:
                holes.setdefault((round(across, 3), fab["npth_drill"]), []).append(pad)
    for variant, groups in (("slot", slots), ("npth", holes)):
        for (value, limit), pads in sorted(groups.items()):
            run.add(variant, severity=_severity(context, "warning"), objects=[pad.identifier for pad in pads], items=[pad.uuid for pad in pads],
                    places=[(pad.x, pad.y) for pad in pads], value=value, limit=limit, count=len(pads), fab=fab["name"],
                    examples=examples([pad.identifier for pad in pads]))
