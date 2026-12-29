"""Fast signals: pair length, coupling, return path, crystals and crosstalk."""
from __future__ import annotations

import math
import re

from .. import formulas, geometry, knowledge, netgraph, sections
from ..engine import examples, number, register

_LABELS = {"usb2": "USB 2.0", "usb3": "USB 3", "pcie": "PCI Express", "hdmi": "HDMI/DVI", "sata": "SATA", "displayport": "DisplayPort",
           "serdes": "SerDes", "mipi": "MIPI", "ddr": "DDR", "ethernet": "Ethernet", "lvds": "LVDS", "can": "CAN", "rs485": "RS-485",
           "clock": "clock", "rf": "RF", "net-class": "net class", "declared": "declared"}


def label(key):
    return _LABELS.get(key, key)


def pair_paths(context, pair):
    """(length of the positive half, of the negative half, from part, to part) between the two parts both halves join, or None."""
    board = context.board
    positive, negative = netgraph.graph_of(board, pair.positive, False), netgraph.graph_of(board, pair.negative, False)
    by_part = []
    for graph in (positive, negative):
        parts = {}
        for pad in graph.pads:
            parts.setdefault(pad.reference, []).append(pad)
        by_part.append(parts)
    shared = sorted(set(by_part[0]) & set(by_part[1]))
    best = None
    for index, first in enumerate(shared):
        for second in shared[index + 1:]:
            lengths = []
            for graph, parts in ((positive, by_part[0]), (negative, by_part[1])):
                found = [graph.path(a, b) for a in parts[first][:4] for b in parts[second][:4]]
                found = [way for way in found if way is not None and not way[1]]
                if not found:
                    break
                lengths.append(min(way[0] for way in found))
            if len(lengths) == 2 and (best is None or sum(lengths) > best[0] + best[1]):
                best = (lengths[0], lengths[1], first, second)
    return best


@register("SIG-01")
def pair_skew(context, run):
    table = knowledge.limit("pair.skew")["interfaces"]
    waiting = 0
    for pair in context.pairs:
        key = pair.interface.key if pair.interface else None
        if key not in table:
            continue
        found = pair_paths(context, pair)
        if found is None:
            waiting += 1
            continue
        run.examined()
        positive, negative, first, second = found
        skew = abs(positive - negative)
        limit = run.option(key, table[key]["max"])
        if skew > limit:
            longer = pair.positive if positive > negative else pair.negative
            tracks = context.board.tracks_by_net[longer]
            run.add("skew", objects=[first, second], nets=[pair.positive, pair.negative], items=[track.uuid for track in tracks], places=[tracks[0].start],
                    value=skew, limit=limit, pair=pair.name, interface=label(key), net=longer, ps=number(skew * formulas.delay_ps_per_mm(3.2), 1))
    if waiting and not run.result.examined:
        run.undecided("not-routed")


@register("SIG-02")
def pair_coupling(context, run):
    board = context.board
    least, shortest = run.option("coupled_percent", 60), run.option("length_mm", 10.0)
    for pair in context.pairs:
        if pair.interface is None or not pair.interface.fast:
            continue
        first, second = board.tracks_by_net.get(pair.positive, []), board.tracks_by_net.get(pair.negative, [])
        length = min(sum(track.length for track in first), sum(track.length for track in second)) if first and second else 0.0
        if length < shortest:
            continue
        run.examined()
        gap = board.class_of(pair.positive).diff_pair_gap or 0.2
        grid = geometry.Grid(1.0)
        for track in second:
            for a, b in track.segments:
                grid.add_segment(a, b, (track.layer, a, b, track.width), track.width)
        samples = close = 0
        for track in first:
            reach = max(2.5 * gap, 0.4)
            for x, y in _walk(track, 0.25):
                samples += 1
                box = geometry.grow((x, y, x, y), reach + track.width)
                if any(layer == track.layer and geometry.point_segment_distance(x, y, *a, *b) - (track.width + width) / 2 <= reach
                       for layer, a, b, width in grid.query(box)):
                    close += 1
        share = 100 * close / samples if samples else 100
        if share < least:
            run.add("apart", nets=[pair.positive, pair.negative], items=[track.uuid for track in first + second], places=[first[0].start], value=round(share),
                    limit=least, unit="%", pair=pair.name, interface=label(pair.interface.key), length=number(length, 1))


def _walk(track, step):
    """Points along a track, at most ``step`` apart, ends included."""
    for a, b in track.segments:
        count = max(1, int(math.ceil(geometry.distance(a, b) / step)))
        for index in range(count + 1):
            yield a[0] + (b[0] - a[0]) * index / count, a[1] + (b[1] - a[1]) * index / count


@register("SIG-03")
def return_path(context, run):
    """Walk along every critical track and ask whether the next copper layer has poured ground or supply there."""
    board = context.board
    critical = [net for net, info in context.nets.items() if info.critical and board.tracks_by_net.get(net)]
    if not critical:
        return
    if len(board.copper_layers) < 2:
        run.skip("single-layer")
        return
    if not context.zones_ready:
        run.undecided("zones-unfilled")
        return
    if not any(context.reference_fill(layer).crossings for layer in board.copper_layers):
        run.skip("no-plane")
        return
    step, ignore = 0.4, run.option("near_pads_mm", 1.2)
    longest_allowed, share_allowed = run.option("gap_mm", 2.0), run.option("share", 0.15)
    for net in sorted(critical):
        joints = [via.at for via in board.vias_by_net.get(net, ())] + [(pad.x, pad.y) for pad in board.pads_by_net.get(net, ())]
        total = bare = 0.0
        longest, where, items = 0.0, None, []
        for track in board.tracks_by_net[net]:
            beside = context.reference_layers(track.layer)
            fills = [context.reference_fill(layer) for layer in beside]
            total += track.length
            points = list(_walk(track, step))
            piece = track.length / max(1, len(points) - 1)
            stretch, start = 0.0, None
            for x, y in points:
                covered = any(fill.contains(x, y) for fill in fills) or any(math.hypot(x - px, y - py) <= ignore for px, py in joints)
                if covered:
                    stretch, start = 0.0, None
                    continue
                start = start or (x, y)
                stretch += piece
                bare += piece
                if track.uuid not in items:
                    items.append(track.uuid)
                if stretch > longest:
                    longest, where = stretch, ((start[0] + x) / 2, (start[1] + y) / 2)
        run.examined()
        if longest > longest_allowed and (bare > share_allowed * total or bare > 10.0):
            run.add("gap", severity="warning" if longest > 5.0 else "info", nets=[net], items=items, places=[where], value=bare, limit=longest_allowed,
                    net=net, reason=label(context.info(net).reason), length=number(total, 1), longest=number(longest, 1), **context.position(where))


@register("SIG-04")
def return_via(context, run):
    board = context.board
    if len(board.copper_layers) < 2:
        run.skip("single-layer")
        return
    limit = run.option("max_mm", knowledge.limit("ti.return_via")["max"])
    ties = geometry.Grid(5.0)
    count = 0
    for net in context.grounds:
        for via in board.vias_by_net.get(net, ()):
            ties.add((via.x, via.y, via.x, via.y), via.at)
            count += 1
        for pad in board.pads_by_net.get(net, ()):
            if pad.is_plated_hole:
                ties.add((pad.x, pad.y, pad.x, pad.y), (pad.x, pad.y))
                count += 1
    if not count:
        run.skip("no-plane")
        return
    for net, info in sorted(context.nets.items()):
        if not info.critical:
            continue
        far = []
        for via in board.vias_by_net.get(net, ()):
            run.examined()
            gap, reach = None, limit
            while gap is None and reach < 200:
                near = [math.hypot(x - via.x, y - via.y) for x, y in ties.query((via.x - reach, via.y - reach, via.x + reach, via.y + reach))]
                gap = min(near) if near and min(near) <= reach else None
                reach *= 2
            if gap is None or gap > limit:
                far.append((gap if gap is not None else reach, via))
        if far:
            gap, via = max(far, key=lambda item: item[0])
            run.add("far", nets=[net], items=[item.uuid for _, item in far], places=[item.at for _, item in far], value=gap, limit=limit, net=net,
                    reason=label(info.reason), **context.position(via.at))


@register("SIG-05")
def crystal(context, run):
    board = context.board
    limit = run.option("max_mm", knowledge.limit("st.crystal")["max"])
    for footprint in context.parts("crystal"):
        nets = {pad.net for pad in footprint.pads if pad.net and pad.net not in context.grounds and pad.net not in context.supplies}
        if not nets or any(pad.net in context.supplies for pad in footprint.pads):
            continue                                # an oscillator with its own supply drives a line; it may stand further away
        run.examined()
        best = {}
        for pad in footprint.pads:
            for other in board.pads_by_net.get(pad.net, ()) if pad.net in nets else ():
                if context.kind(other) in ("ic", "module"):
                    gap = math.hypot(other.x - pad.x, other.y - pad.y)
                    if pad.net not in best or gap < best[pad.net][0]:
                        best[pad.net] = (gap, pad, other)
        if best:
            gap, pad, other = max(best.values(), key=lambda item: item[0])
            if gap > limit:
                run.add("distance", objects=[footprint.reference, other.reference], nets=sorted(nets), items=[footprint.uuid, other.uuid],
                        places=[(footprint.x, footprint.y)], value=gap, limit=limit, crystal=footprint.reference, part=other.reference)
        boxes = [pad.bounds for pad in footprint.pads]
        body = (min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes))
        own = {pad.net for pad in footprint.pads} | context.grounds
        side = "F.Cu" if footprint.side == "F" else "B.Cu"
        foreign = []
        for layer in [side] + board.adjacent_layers(side):
            if layer != side and context.ground_fill(layer).contains(footprint.x, footprint.y):
                continue                            # ground under the crystal shields it from what runs there
            from .power import copper_grid
            for kind, item, a, b in copper_grid(board, layer).query(body):
                if kind == "track" and item.net not in own and _crosses_box(a, b, body):
                    foreign.append(item)
        if foreign:
            run.add("foreign", severity="info", objects=[footprint.reference], nets=sorted({item.net for item in foreign}), items=[item.uuid for item in foreign],
                    places=[(footprint.x, footprint.y)], count=len(foreign), crystal=footprint.reference, examples=examples([item.net or "-" for item in foreign]))


def _crosses_box(a, b, box):
    corners = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])]
    return geometry.segment_polygon_distance(a, b, corners)[0] <= 0


@register("SIG-06")
def parallel_run(context, run):
    """The neighbour each critical net shares the longest close run with."""
    board = context.board
    from .power import copper_grid
    keepout = knowledge.limit("ti.high_speed_keepout")
    shortest = run.option("length_mm", 15.0)
    reported = set()
    for net, info in sorted(context.nets.items()):
        if not info.critical or info.reason == "rf":
            continue
        shared = {}
        run.examined(1 if board.tracks_by_net.get(net) else 0)
        for track in board.tracks_by_net.get(net, ()):
            if track.length < 1.0:
                continue
            grid = copper_grid(board, track.layer)
            for a, b in track.segments:
                length = geometry.distance(a, b)
                ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
                box = geometry.grow((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), keepout["periodic"] + track.width)
                for kind, other, c, d in grid.query(box):
                    if kind != "track" or other.net in (net, info.pair) or not other.net:
                        continue
                    theirs = context.info(other.net)
                    if theirs.role != "signal":
                        continue
                    if info.reason in ("usb2", "clock", "ethernet", "net-class", "declared"):
                        allowed = 2 * track.width       # three widths centre to centre
                    else:
                        allowed = keepout["periodic"] if theirs.reason == "clock" else keepout["other"]
                    span = geometry.distance(c, d)
                    if span < 0.5 or abs((d[0] - c[0]) * uy - (d[1] - c[1]) * ux) > 0.17 * span:
                        continue                        # more than about 10 degrees apart
                    s0, s1 = sorted(((c[0] - a[0]) * ux + (c[1] - a[1]) * uy, (d[0] - a[0]) * ux + (d[1] - a[1]) * uy))
                    overlap = min(length, s1) - max(0.0, s0)
                    gap = geometry.segment_distance(a, b, c, d)[0] - (track.width + other.width) / 2
                    if overlap > 0.2 and gap < allowed - 0.001:
                        entry = shared.setdefault((other.net, track.layer), [0.0, gap, allowed, a, []])
                        entry[0] += overlap
                        entry[1] = min(entry[1], gap)
                        entry[4].extend((track.uuid, other.uuid))
        if not shared:
            continue
        (other, layer), (length, gap, allowed, place, items) = max(shared.items(), key=lambda pair: pair[1][0])
        if length >= shortest and (other, net) not in reported:
            reported.add((net, other))
            run.add("parallel", layer=layer, nets=[net, other], items=sorted(set(items)), places=[place], value=length, limit=allowed, net=net,
                    reason=label(info.reason), other=other, gap=number(gap))


COAX = re.compile(r"U\.?FL|IPEX|MHF|(?:^|[^A-Z])SMA(?![A-Z])|MMCX|MCX|COAX|ANTENNA|(?:^|[:_ \-])ANT(?:$|[_ \-\d])", re.I)


@register("SIG-07")
def line_impedance(context, run):
    """Solve the cross-section of every fast pair and antenna line and compare it with what the interface asks for."""
    board = context.board
    limits = knowledge.limit("line.impedance")
    table, allowance = limits["interfaces"], limits["allowance"]
    shortest = run.option("length_mm", 8.0)
    lines = [(pair, pair.positive, pair.negative, table[pair.interface.key]) for pair in context.pairs
             if pair.interface and pair.interface.key in table and board.tracks_by_net.get(pair.positive) and board.tracks_by_net.get(pair.negative)]
    lines += [(None, net, None, limits["radio"]) for net, info in sorted(context.nets.items()) if info.reason == "rf" and board.tracks_by_net.get(net) and _reaches_antenna(context, net)]
    if not lines:
        return
    if not sections.has_stackup(board):
        run.undecided("no-stackup")
        return
    if not context.zones_ready:
        run.undecided("zones-unfilled")
        return
    groups = {}
    for pair, net, partner, wanted in lines:
        found = sections.along(context, net, partner)
        length = sum(found.values())
        if length < (shortest if pair else run.option("radio_mm", 4.0)):
            continue
        parts, value, _total = sections.typical(found)
        if not sections.is_plausible(value):
            continue
        run.examined()
        if wanted["low"] * (1 - allowance) <= value <= wanted["high"] * (1 + allowance):
            continue
        section = parts[0][0]
        tolerant = pair is not None and pair.interface.key in ("usb2", "ethernet") and length < 50.0        # short against the edges of these signals
        built = (section.layer, section.width, section.gap, section.below, section.above, section.ground_gap if section.sides == 2 else None)
        groups.setdefault((pair.interface.key if pair else None, tolerant, built), []).append((value, pair, net, partner, section, wanted))
    for (key, tolerant, _built), members in groups.items():             # pairs built alike miss alike: one finding for all of them
        value, _pair, _net, _partner, section, wanted = max(members, key=lambda item: abs(item[0] - wanted_middle(item[5])))
        better = section.width_for(wanted["target"])
        ground = number(section.ground_gap)
        beside = {"en": f", ground {ground} mm beside it", "fa": f" و زمین در {ground} میلی‌متری کنار آن"} if section.sides == 2 else {"en": "", "fa": ""}
        advice = {"en": f" With this spacing, tracks of about {number(better)} mm would give {wanted['target']} ohm.",
                  "fa": f" با همین فاصله‌ها، ترک حدود {number(better)} میلی‌متر به {wanted['target']} اهم می‌رسد."} if better else {"en": "", "fa": ""}
        nets = [name for item in members for name in item[2:4] if name]
        tracks = [track for name in nets for track in board.tracks_by_net[name]]
        common = dict(layer=section.layer, nets=nets, items=[track.uuid for track in tracks], places=[board.tracks_by_net[item[2]][0].start for item in members],
                      value=round(value), limit=wanted["target"], unit="ohm", width=number(section.width), height=number(section.below), beside=beside, advice=advice,
                      low=number(wanted["low"]), high=number(wanted["high"]))
        if key:
            run.add("pair", severity="info" if tolerant else None, pair=examples([item[1].name for item in members], 3), interface=label(key), gap=number(section.gap), **common)
        else:
            run.add("single", net=examples(nets, 3), target=wanted["target"], **common)


def wanted_middle(wanted):
    return (wanted["low"] + wanted["high"]) / 2


def _reaches_antenna(context, net):
    """RF lines are those that end at an antenna, its connector or its matching parts; control lines of an RF part are not."""
    return any(COAX.search(f"{pad.part.library_id} {pad.part.value} {pad.part.description}") for pad in context.board.pads_by_net.get(net, ()))
