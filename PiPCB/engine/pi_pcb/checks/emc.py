"""Ground, protection at connectors, and antennas."""
from __future__ import annotations

import math
import re

from .. import classify, geometry, knowledge
from ..engine import examples, number, register

EXTERNAL = re.compile(r"USB|HDMI|DisplayPort|(?:^|[_:\-])DP(?:$|[_\-])|D-?SUB|DB-?9|DE-?9|SIM[_\- ]?CARD|NANO-?SIM|MICRO-?SIM|(?:MICRO)?SD[_\- ]?(?:CARD|HC)|TF-?CARD", re.I)
SHIELD_PIN = re.compile(r"SHIELD|SHELL|MH|MP|EP|^S\d?$", re.I)


@register("EMC-01")
def surge_protection(context, run):
    board = context.board
    for connector in context.parts("connector"):
        text = f"{connector.library_id} {connector.value} {connector.description}"
        if not EXTERNAL.search(text) or re.search(r"PinHeader|PinSocket|Header_|M\.2|Card.?Edge", text, re.I):
            continue
        bare, late = [], None
        checked = 0
        for pad in connector.pads:
            net = pad.net
            if not net or context.info(net).role != "signal" or SHIELD_PIN.search(pad.pin_name or pad.number):
                continue
            others = [other for other in board.pads_by_net.get(net, ()) if other.reference != connector.reference]
            chips = [other for other in others if context.kind(other) in ("ic", "module", "transistor") and not _is_protector(other)]
            protectors = [other for other in others if _is_protector(other)]
            if not chips:
                continue                            # it ends in a resistor or a test point; follow-up nets are not traced
            checked += 1
            if not protectors:
                bare.append((net, pad))
                continue
            gap, protector = min((math.hypot(other.x - pad.x, other.y - pad.y), other.reference) for other in protectors)
            chip_gap, chip = min((math.hypot(other.x - pad.x, other.y - pad.y), other.reference) for other in chips)
            if gap > chip_gap + 1.0 and (late is None or gap > late[0]):
                late = (gap, protector, chip_gap, chip, net, pad)
        run.examined(checked)
        if bare:
            slow = all(re.search(r"CC\d?|SBU|_ID$|DET|SENSE|VCONN", net, re.I) for net, _ in bare)
            run.add("missing", severity="info" if slow else None, objects=[connector.reference], nets=sorted({net for net, _ in bare}), items=[pad.uuid for _, pad in bare],
                    places=[(connector.x, connector.y)], connector=connector.reference, examples=examples([net for net, _ in bare]))
        if late:
            gap, protector, chip_gap, chip, net, pad = late
            run.add("far", objects=[connector.reference, protector], nets=[net], items=[pad.uuid], places=[(pad.x, pad.y)], value=gap, limit=chip_gap,
                    connector=connector.reference, part=protector, net=net, protected=chip, other=number(chip_gap))


def _is_protector(pad):
    part = pad.part
    if part is None or len(part.pads) > 16:
        return False
    return classify.ESD_PART.search(f"{part.value} {part.library_id} {part.description} {part.keywords}") is not None


def ground_share(context, layer):
    area = context.board.area
    return min(1.0, context.ground_fill(layer).area() / area) if area > 0 else 0.0


@register("EMC-02")
def ground_plane(context, run):
    board = context.board
    if len(board.copper_layers) < 2:
        run.skip("single-layer")
        return
    if not context.zones_ready:
        run.undecided("zones-unfilled")
        return
    if not context.grounds:
        return
    run.examined(len(board.copper_layers))
    shares = {layer: ground_share(context, layer) for layer in board.copper_layers}
    layer, share = max(shares.items(), key=lambda pair: pair[1])
    limit = run.option("share", 0.5)
    demanding = any(info.critical for info in context.nets.values())
    if share <= 0.01:
        run.add("none", severity="warning" if demanding else "info")
    elif share < limit:
        run.add("thin", severity="warning" if demanding and share < 0.3 else "info", layer=layer, value=round(share * 100), limit=round(limit * 100), unit="%")


def antenna_region(footprint):
    """The part of a radio module that carries its antenna, as a polygon: its keepout, else the end without pads."""
    if footprint.keepouts:
        largest = max(footprint.keepouts, key=lambda outline: abs(geometry.polygon_area(outline)))
        return largest
    body = footprint.body or footprint.courtyard
    if not body or not footprint.pads:
        return None
    boxes = [pad.bounds for pad in footprint.pads]
    pads = (min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes))
    strips = [(pads[0] - body[0], (body[0], body[1], pads[0], body[3])), (body[2] - pads[2], (pads[2], body[1], body[2], body[3])),
              (pads[1] - body[1], (body[0], body[1], body[2], pads[1])), (body[3] - pads[3], (body[0], pads[3], body[2], body[3]))]
    depth, box = max(strips)
    if depth < 3.0:
        return None
    return [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]


@register("EMC-03")
def antenna(context, run):
    board = context.board
    space = knowledge.limit("espressif.antenna")["min"]
    for footprint in context.parts("module"):
        text = f"{footprint.library_id} {footprint.value}"
        if classify.EXTERNAL_ANTENNA.search(text):
            continue
        region = antenna_region(footprint)
        if region is None or not board.outlines:
            continue
        run.examined()
        outer = board.outlines[0]
        center = (sum(x for x, _ in region) / len(region), sum(y for _, y in region) / len(region))
        if geometry.point_in_polygon(center[0], center[1], outer):
            pads_center = (sum(pad.x for pad in footprint.pads) / len(footprint.pads), sum(pad.y for pad in footprint.pads) / len(footprint.pads))
            tip = max(region, key=lambda point: geometry.distance(point, pads_center))
            depth, _ = board.distance_to_edge(tip[0], tip[1], 60.0)
            if geometry.point_in_polygon(tip[0], tip[1], outer) and depth is not None and depth > run.option("edge_mm", 2.0):
                run.add("inside", severity="warning", objects=[footprint.reference], items=[footprint.uuid], places=[center], value=depth, limit=space,
                        part=footprint.reference)
        x0, y0, x1, y1 = geometry.bounds_of(region)
        samples = [(x0 + (x1 - x0) * (i + 0.5) / 6, y0 + (y1 - y0) * (j + 0.5) / 4) for i in range(6) for j in range(4)]
        samples = [point for point in samples if geometry.point_in_polygon(point[0], point[1], region)]
        for layer in board.copper_layers:
            fill = board.fill_of(layer)
            if sum(fill.contains(x, y) for x, y in samples) > 0.2 * len(samples):
                run.add("copper", layer=layer, objects=[footprint.reference], items=[footprint.uuid], places=[center], value=0.0, limit=space, part=footprint.reference)
                break


@register("EMC-04")
def stitching(context, run):
    board = context.board
    if not context.zones_ready:
        run.undecided("zones-unfilled")
        return
    layers = [layer for layer in board.copper_layers if ground_share(context, layer) > 0.05]
    if len(layers) < 2:
        return
    limit = run.option("max_mm", 15.0)
    ties = geometry.Grid(limit)
    points = [via.at for net in context.grounds for via in board.vias_by_net.get(net, ())]
    points += [(pad.x, pad.y) for net in context.grounds for pad in board.pads_by_net.get(net, ()) if pad.is_plated_hole]
    for point in points:
        ties.add((point[0], point[1], point[0], point[1]), point)
    fills = [context.ground_fill(layer) for layer in layers]
    x0, y0, x1, y1 = board.bounds
    step = max(2.0, math.sqrt((x1 - x0) * (y1 - y0) / 4000))
    worst = None
    y = y0 + step / 2
    while y < y1:
        x = x0 + step / 2
        while x < x1:
            if sum(fill.contains(x, y) for fill in fills) >= 2:
                run.examined()
                gap, reach = None, limit
                while gap is None and reach <= 8 * limit:
                    near = [math.hypot(px - x, py - y) for px, py in ties.query((x - reach, y - reach, x + reach, y + reach))]
                    gap = min(near) if near and min(near) <= reach else None
                    reach *= 2
                gap = gap if gap is not None else 8 * limit
                if worst is None or gap > worst[0]:
                    worst = (gap, (x, y))
            x += step
        y += step
    if worst and worst[0] > limit:
        run.add("sparse", places=[worst[1]], value=worst[0], limit=limit, layers=", ".join(map(board.layer_title, layers)))
