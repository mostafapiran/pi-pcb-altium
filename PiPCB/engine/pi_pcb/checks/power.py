"""Supply rails: current, vias, decoupling, voltage spacing, regulators and heat."""
from __future__ import annotations

import math
import re

from .. import classify, formulas, geometry, knowledge, netgraph
from ..board import via_barrel_area
from ..engine import examples, number, register

SWITCH_NAME = re.compile(r"(?:^|[_.\-/(])(?:V?SW\d?|LX\d?|PH(?:ASE)?\d?|SWITCH|SWN)(?:$|[_.\-)\d])", re.I)
INPUT_NAME = re.compile(r"^(?:[AP]?V?(?:IN|SUP)|V?(?:BAT|BATT|BUS|SYS)|P?V(?:CC|DD|S|M)|SUPPLY)(?:_?(?:\d{1,2}|[AB]|IN|SW|PWR|BUCK))?$", re.I)


def _capacity(context, width, layer):
    return formulas.track_current(width, context.board.copper_thickness(layer), context.profile.temperature_rise_c,
                                  not context.board.is_outer(layer), context.profile.current_model)


def _source_pads(context, graph):
    """Pads where the supply comes onto the net: a regulator's output, else the part in series, else a connector."""
    driving = [index for index, pad in enumerate(graph.pads) if pad.pin_type.startswith("power_out") and not pad.pin_type.endswith("+by_name")]
    if not driving and not any(context.kind(pad) in ("inductor", "transistor") for pad in graph.pads):
        driving = [index for index, pad in enumerate(graph.pads) if pad.pin_type == "power_out+by_name"]    # else that pin may only watch the net
    if driving:
        return driving
    for kinds in (("inductor",), ("fuse", "ferrite", "transistor", "diode", "relay", "switch"), ("connector", "battery")):
        found = [index for index, pad in enumerate(graph.pads) if context.kind(pad) in kinds]
        if found:
            reference = graph.pads[found[0]].reference
            return [index for index in found if graph.pads[index].reference == reference]
    return []


_TAKES_NO_CURRENT = ("capacitor", "testpoint", "mounting_hole", "fiducial", "graphic", "led", "crystal")


def _load_pads(context, graph, sources):
    """Pads that may draw the net's current: supply pins, connectors, parts in series, low-ohm resistors."""
    feeding = {graph.pads[index].reference for index in sources}
    loads = []
    for index, pad in enumerate(graph.pads):
        kind = context.kind(pad)
        if pad.reference in feeding or kind in _TAKES_NO_CURRENT:
            continue
        footprint = pad.part
        if kind == "resistor":
            value = classify.ohms(footprint.value)
            if value is None or value > 1.0:                    # a pull-up or divider, not a shunt
                continue
        if kind in ("ic", "module") and not pad.pin_type.startswith("power") and classify.supply_pins_known(footprint):
            continue                                            # an enable or sense pin
        loads.append(index)
    return loads


def _via_rating(context, via, on_plane):
    """A in one via; planes at its ends take the heat out of the short barrel."""
    rating = formulas.via_current(via.drill, context.profile.via_plating_mm, context.profile.temperature_rise_c, context.profile.current_model)
    return rating * (knowledge.limit("ecss.short_way")["factor"] if on_plane else 1.0)


def _without_short_necks(small, by_uuid):
    """Leave out narrow pieces shorter than 2 mm in all: the wider copper at their ends takes the heat."""
    limit = knowledge.limit("ecss.short_way")
    waiting, kept = [by_uuid[uuid] for uuid in small if uuid in by_uuid], {}
    while waiting:
        group, queue = [], [waiting.pop()]
        while queue:                                            # pieces that follow each other, through vias as well
            track = queue.pop()
            group.append(track)
            joined = [other for other in waiting if min(geometry.distance(a, b) for a in (track.start, track.end) for b in (other.start, other.end)) <= max(track.width, other.width) / 2]
            waiting = [other for other in waiting if other not in joined]
            queue.extend(joined)
        short = sum(track.length for track in group) <= limit["max_length_mm"]
        if not short or any(small[track.uuid][0] > limit["factor"] * small[track.uuid][1] for track in group):
            kept.update({track.uuid: small[track.uuid] for track in group})
    return kept


def _shortage(context, net):
    """(current the copper takes, {track: (needed, capacity)}, {via: ...}) between a supply's source and its loads.

    None when no current is declared or the two ends are not known. The verdict assumes the best
    possible sharing between parallel ways, so what it reports is missing copper, not a guess.
    """
    def solve():
        current = context.info(net).current
        if not current or not context.board.tracks_by_net.get(net):
            return None
        graph = netgraph.graph_of(context.board, net)
        sources = _source_pads(context, graph)
        loads = _load_pads(context, graph, sources)
        if not sources or not loads:
            return None
        found = graph.current_capacity(sources, loads, current, lambda width, layer: _capacity(context, width, layer),
                                       lambda via, on_plane: _via_rating(context, via, on_plane))
        if found is None:
            return None
        return found[0], _without_short_necks(found[1], {track.uuid: track for track in graph.tracks}), found[2]
    return context.board.cached_for(context.profile, ("shortage", net), solve)


def _width_for(context, current, layer):
    try:
        return formulas.track_width(current, context.board.copper_thickness(layer), context.profile.temperature_rise_c,
                                    not context.board.is_outer(layer), context.profile.current_model)
    except ValueError:                                          # more than any practical track carries
        return None


@register("PWR-01")
def track_current(context, run):
    board, rise = context.board, context.profile.temperature_rise_c
    unknown = []
    for net in sorted(context.supplies):
        tracks = board.tracks_by_net.get(net, [])
        if not tracks:
            continue
        run.examined()
        current = context.info(net).current
        if current is None:
            narrowest = min(tracks, key=lambda track: _capacity(context, track.width, track.layer))
            unknown.append((net, narrowest, _capacity(context, narrowest.width, narrowest.layer)))
            continue
        found = _shortage(context, net)
        if found is None:                           # one end is unknown: even the widest track must carry the current then
            widest = max(tracks, key=lambda track: _capacity(context, track.width, track.layer))
            capacity = _capacity(context, widest.width, widest.layer)
            small = {} if board.zones_by_net.get(net) or capacity >= current else {widest.uuid: (current, capacity)}
        else:
            capacity, small, _ = found
        pieces = [track for track in tracks if track.uuid in small]
        if pieces:
            worst = max(pieces, key=lambda track: small[track.uuid][0] / small[track.uuid][1])
            run.add("narrow", layer=worst.layer, nets=[net], items=[track.uuid for track in pieces], places=[worst.start] + [track.start for track in pieces if track is not worst],
                    value=worst.width, limit=_width_for(context, small[worst.uuid][0], worst.layer), net=net, current=number(current), capacity=number(capacity), rise=number(rise))
    named = [item for item in unknown if not classify.is_unnamed(item[0])]
    unknown = named or unknown                      # the stretches behind a ferrite carry no more than the rail they come from
    if unknown:
        unknown.sort(key=lambda item: item[2])
        table = ", ".join(f"{net} {number(track.width)} mm ({number(capacity)} A)" for net, track, capacity in unknown[:10])
        run.add("unknown", severity="info", status="open", nets=[item[0] for item in unknown], items=[item[1].uuid for item in unknown],
                places=[item[1].start for item in unknown], count=len(unknown), rise=number(rise),
                table=table + (f" +{len(unknown) - 10}" if len(unknown) > 10 else ""))


@register("PWR-02")
def supply_vias(context, run):
    board = context.board
    plating = context.profile.via_plating_mm
    for net in sorted(context.supplies | context.grounds):
        vias = [via for via in board.vias_by_net.get(net, ()) if via.kind == "through"]
        tracks = board.tracks_by_net.get(net, ())
        if not vias or not tracks:
            continue
        ends = geometry.Grid(2.0)
        for track in tracks:
            for point in (track.start, track.end):
                ends.add((point[0], point[1], point[0], point[1]), (point, track))
        declared = context.info(net).current if net in context.supplies else None
        shortage = _shortage(context, net) if declared else None
        small = shortage[2] if shortage else {}
        for cluster in _clusters(vias, 3.0):
            run.examined()
            place = cluster[0].at
            common = dict(nets=[net], items=[via.uuid for via in cluster], places=[via.at for via in cluster], net=net,
                          count=len(cluster), **context.position(place))
            if declared is not None:
                through = sum(small[via.uuid][0] for via in cluster if via.uuid in small)
                if through:
                    capacity = sum(small[via.uuid][1] for via in cluster if via.uuid in small)
                    needed = math.ceil(through / (capacity / sum(via.uuid in small for via in cluster)))
                    run.add("current", value=len(cluster), limit=max(len(cluster) + 1, needed), unit="vias",
                            current=number(through), capacity=number(capacity), **common)
                continue
            by_layer = {}
            for via in cluster:
                radius = via.diameter / 2
                for point, track in ends.query((via.x - radius, via.y - radius, via.x + radius, via.y + radius)):
                    if geometry.distance(point, via.at) <= radius and track.width > by_layer.get(track.layer, (0.0, None))[0]:
                        by_layer[track.layer] = (track.width, track)
            if len(by_layer) < 2:
                continue                            # the other side is a zone or a tap: nothing to compare with
            if any(board.fill_of(layer, {net}).contains(*cluster[0].at) for layer in cluster[0].layers):
                continue                            # poured copper joins here as well
            layers = sorted(by_layer, key=lambda layer: -by_layer[layer][0])[:2]
            width, _track = by_layer[layers[1]]     # the narrower of the two widest sides limits what can flow
            track_area = width * board.copper_thickness(layers[1])
            barrel = sum(via_barrel_area(via.drill, plating) for via in cluster)
            if width >= run.option("track_mm", 0.8) and barrel < 0.5 * track_area:
                run.add("bottleneck", severity="info", value=barrel / track_area * 100, limit=50, unit="%", track=number(width),
                        percent=round(barrel / track_area * 100), **common)


def _clusters(vias, reach):
    """Vias of one net that stand within reach of each other act in parallel."""
    waiting, groups = list(vias), []
    while waiting:
        group, queue = [], [waiting.pop()]
        while queue:
            current = queue.pop()
            group.append(current)
            near = [via for via in waiting if geometry.distance(via.at, current.at) <= reach]
            waiting = [via for via in waiting if geometry.distance(via.at, current.at) > reach]
            queue.extend(near)
        groups.append(group)
    return groups


# ---- decoupling -------------------------------------------------------------------------------

def bypass_capacitors(context, net, largest=11e-6):
    """Pads on this net of capacitors that stand between it and ground, up to a value; unread values count."""
    found = []
    for pad in context.board.pads_by_net.get(net, ()):
        if context.kind(pad) != "capacitor":
            continue
        footprint = pad.part
        nets = {other.net for other in footprint.pads}
        if len(nets) != 2 or not nets & context.grounds:
            continue
        value = classify.farads(footprint.value)
        if value is None or largest is None or value <= largest:
            found.append(pad)
    return found


def supply_pins(context, footprint):
    """{net: pads} of a chip's supply inputs: by electrical type, else by the role of the net."""
    typed = classify.supply_pins_known(footprint)
    pins = {}
    for pad in footprint.pads:
        if pad.net in context.supplies and (pad.pin_type.startswith("power_in") if typed else True):
            pins.setdefault(pad.net, []).append(pad)
    return pins


@register("PWR-03")
def decoupling(context, run):
    limits = knowledge.limit("decoupling.distance")
    limit, preferred = run.option("max_mm", limits["max"]), run.option("preferred_mm", limits["preferred"])
    for footprint in context.parts("ic", "module"):
        if len(footprint.pads) < 5 or footprint.dnp or classify.ESD_PART.search(footprint.value + " " + footprint.library_id):
            continue
        for net, pins in supply_pins(context, footprint).items():
            if len(context.board.pads_by_net.get(net, ())) < 2:
                continue
            run.examined()
            # a small part (a load switch, a sensor) is served by a ceramic of tens of uF as well; a processor is not
            caps = bypass_capacitors(context, net, 11e-6 if len(footprint.pads) >= 16 else 50e-6)
            if not caps:
                run.add("missing", severity="info" if len(pins) == 1 else "warning", objects=[footprint.reference], nets=[net],
                        items=[pin.uuid for pin in pins], places=[(pins[0].x, pins[0].y)], part=footprint.reference, net=net)
                continue
            worst = None
            for pin in pins:
                cap = min(caps, key=lambda item: math.hypot(item.x - pin.x, item.y - pin.y))
                gap = math.hypot(cap.x - pin.x, cap.y - pin.y)
                if worst is None or gap > worst[0]:
                    worst = (gap, pin, cap)
            gap, pin, cap = worst
            if gap > limit:
                run.add("far", objects=[footprint.reference, cap.reference], nets=[net], items=[pin.uuid, cap.uuid], places=[(pin.x, pin.y), (cap.x, cap.y)],
                        value=gap, limit=limit, part=footprint.reference, pin=pin.number, net=net, cap=cap.reference, preferred=number(preferred))


# ---- voltage ----------------------------------------------------------------------------------

def spacing_column(context, layer, is_pad=False):
    """The IPC-2221C column for copper on a layer under the profile's coating and altitude."""
    if not context.board.is_outer(layer):
        return "B1"
    high = context.profile.altitude_m > 3050
    if context.profile.coating == "conformal":
        return "A6" if is_pad else "B5"
    if is_pad:
        return "A8" if high else "A7"
    if context.profile.coating == "mask":
        return "B4"
    return "B3" if high else "B2"


def copper_grid(board, layer):
    """Tracks, vias and pads of one layer in a spatial index."""
    def build():
        grid = geometry.Grid(2.0)
        for track in board.tracks:
            if track.layer == layer:
                for a, b in track.segments:
                    grid.add_segment(a, b, ("track", track, a, b), track.width / 2)
        for via in board.vias:
            if layer in via.layers:
                radius = via.diameter / 2
                grid.add((via.x - radius, via.y - radius, via.x + radius, via.y + radius), ("via", via, via.at, via.at))
        for pad in board.pads:
            if layer in pad.layers:
                grid.add(pad.bounds, ("pad", pad, None, None))
        return grid
    return board.cached(f"copper:{layer}", build)


def _gap(first, second):
    """(distance between two pieces of copper, a point between them)"""
    kind, item, a, b = first
    other_kind, other, c, d = second
    if kind == "pad" and other_kind == "pad":
        gap, here, there = item.distance_to_pad(other)
    elif kind == "pad":
        gap, there, here = item.distance_to_segment(c, d)
        gap -= (other.width if other_kind == "track" else other.diameter) / 2
    elif other_kind == "pad":
        gap, here, there = other.distance_to_segment(a, b)
        gap -= (item.width if kind == "track" else item.diameter) / 2
    else:
        gap, here, there = geometry.segment_distance(a, b, c, d)
        gap -= (item.width if kind == "track" else item.diameter) / 2 + (other.width if other_kind == "track" else other.diameter) / 2
    return max(0.0, gap), ((here[0] + there[0]) / 2, (here[1] + there[1]) / 2)


_PHASE = re.compile(r"(?:^|[_.\-/])(?:L[123]|[UVW])\d?(?:$|[_.\-/])", re.I)


def _volts(value):
    return f"{value:.0f}" if value >= 100 else number(value)


def peak_voltage(info):
    """Peak voltage of a net against ground; the voltage of a mains net is given as RMS."""
    volts = abs(info.voltage or 0.0)
    return volts * math.sqrt(2) if info.mains else volts


def voltage_between(context, net, other):
    """Highest voltage between two nets: difference of DC levels, or the peaks when mains is involved."""
    first, second = context.info(net), context.info(other) if other else classify.NetInfo("", "signal")
    if first.mains and second.mains:
        factor = math.sqrt(3) if _PHASE.search(classify.leaf(net)) and _PHASE.search(classify.leaf(other)) else 1.0
        return factor * max(peak_voltage(first), peak_voltage(second))
    if first.mains or second.mains:
        return peak_voltage(first) + peak_voltage(second)
    return abs((first.voltage or 0.0) - (second.voltage or 0.0))


@register("PWR-04")
def voltage_spacing(context, run):
    board = context.board
    mains = sorted(net for net, info in context.nets.items() if info.mains and board.pads_by_net.get(net))
    if mains:
        run.examined(len(mains))
        known = all(context.nets[net].voltage for net in mains)
        run.add("mains_known" if known else "mains", severity="safety", status="open", nets=mains,
                places=[(board.pads_by_net[net][0].x, board.pads_by_net[net][0].y) for net in mains], examples=examples(mains))
    high = sorted(((peak_voltage(info), net) for net, info in context.nets.items()
                   if peak_voltage(info) > 30 and info.role != "ground"), reverse=True)
    reported = set()
    for volts, net in high:
        run.examined()
        outer = spacing_column(context, "F.Cu")
        limit = formulas.spacing(volts, outer)
        allowed = board.clearance_of(net)
        if board.has_project and allowed < limit - 0.0005:
            run.add("rule", severity="warning", nets=[net], places=[(pad.x, pad.y) for pad in board.pads_by_net.get(net, ())[:1]], value=allowed, limit=limit,
                    net=net, voltage=_volts(volts), where=knowledge.limit("ipc2221c.spacing")["columns"][outer])
        for layer in board.copper_layers:
            closest = _closest_foreign(context, net, volts, layer)
            if closest and (layer, frozenset((net, closest[2]))) not in reported:
                gap, needed, other, place, items, difference = closest
                reported.add((layer, frozenset((net, other))))
                run.add("copper", layer=layer, nets=[net, other], items=items, places=[place], value=gap, limit=needed, net=net, voltage=_volts(difference), other=other or "-")


def _closest_foreign(context, net, volts, layer):
    """The worst breach of the spacing on one layer: copper of another potential nearer than the voltage allows."""
    board = context.board
    grid = copper_grid(board, layer)
    pieces = [("track", track, a, b) for track in board.tracks_by_net.get(net, ()) if track.layer == layer for a, b in track.segments]
    pieces += [("via", via, via.at, via.at) for via in board.vias_by_net.get(net, ()) if layer in via.layers]
    pieces += [("pad", pad, None, None) for pad in board.pads_by_net.get(net, ()) if layer in pad.layers]
    highest = max([voltage_between(context, net, other) for other, info in context.nets.items() if info.voltage is not None and other != net] + [volts])
    reach = max(formulas.spacing(highest, spacing_column(context, layer)), formulas.spacing(highest, spacing_column(context, layer, True)))
    worst = None
    for piece in pieces:
        item = piece[1]
        for other in grid.query(geometry.grow(item.bounds if piece[0] != "via" else (item.x, item.y, item.x, item.y), reach + (item.diameter / 2 if piece[0] == "via" else 0.0))):
            foreign = other[1].net
            if foreign == net or (piece[0] == "pad" == other[0] and other[1].reference == item.reference):
                continue                            # the pads of one part are as far apart as its maker drew them
            difference = voltage_between(context, net, foreign)
            if difference <= 30:
                continue
            needed = formulas.spacing(difference, spacing_column(context, layer, piece[0] == "pad" and other[0] == "pad"))
            gap, place = _gap(piece, other)
            if gap < needed - 0.0005 and (worst is None or gap / needed < worst[0] / worst[1]):
                worst = (gap, needed, foreign, place, [item.uuid, other[1].uuid], difference)
    for zone in board.zones:
        if zone.is_rule_area or zone.net == net or layer not in zone.layers or not any(fill.layer == layer for fill in zone.fills):
            continue
        difference = voltage_between(context, net, zone.net)
        if difference <= 30:
            continue
        needed = formulas.spacing(difference, spacing_column(context, layer))
        fill = board.fill_of(layer, {zone.net})
        for piece in pieces:
            found = _gap_to_fill(piece, fill, needed)
            if found and (worst is None or found[0] / needed < worst[0] / worst[1]):
                worst = (found[0], needed, zone.net, found[1], [piece[1].uuid, zone.uuid], difference)
    return worst


def _gap_to_fill(piece, fill, needed):
    """(distance, place) from a piece of copper to poured copper when it is under the needed distance."""
    kind, item, a, b = piece
    if kind == "pad":
        samples = [(x, y, 0.0) for (x, y) in item.outline]
    else:
        half = (item.width if kind == "track" else item.diameter) / 2
        steps = max(1, int(geometry.distance(a, b) / 1.0))
        samples = [(a[0] + (b[0] - a[0]) * step / steps, a[1] + (b[1] - a[1]) * step / steps, half) for step in range(steps + 1)]
    best = None
    for x, y, half in samples:
        for index in range(16):
            dx, dy = math.cos(index * math.pi / 8), math.sin(index * math.pi / 8)
            reach = half + needed * 0.95
            if not fill.contains(x + dx * reach, y + dy * reach):
                continue
            low, high = 0.0, needed * 0.95
            for _ in range(8):
                middle = (low + high) / 2
                if fill.contains(x + dx * (half + middle), y + dy * (half + middle)):
                    high = middle
                else:
                    low = middle
            if best is None or high < best[0]:
                best = (high, (x + dx * (half + high), y + dy * (half + high)))
    return best


# ---- switching regulators ---------------------------------------------------------------------

def switching_nodes(context):
    """[(chip pad, inductor pad, net)] where a chip drives an inductor directly."""
    board = context.board
    found = []
    for footprint in context.parts("ic", "transistor"):
        for pad in footprint.pads:
            net = pad.net
            if not net or net in context.grounds:
                continue
            pads = board.pads_by_net.get(net, ())
            coils = [other for other in pads if context.kind(other) == "inductor"]
            if not coils or len(pads) > 14:
                continue
            named = SWITCH_NAME.search(classify.leaf(net)) or SWITCH_NAME.search(pad.pin_name)
            coil = min(coils, key=lambda other: math.hypot(other.x - pad.x, other.y - pad.y))
            behind = {other.net for other in coil.part.pads} - {net}
            described = classify.REGULATOR.search(f"{footprint.value} {footprint.description} {footprint.library_id}")
            if named or (described and behind & context.supplies and net not in context.supplies and not bypass_capacitors(context, net, None)):
                found.append((pad, coil, net))
    unique = {}
    for pad, coil, net in found:
        gap = math.hypot(pad.x - coil.x, pad.y - coil.y)
        key = (pad.reference, net)
        if key not in unique or gap < unique[key][0]:
            unique[key] = (gap, pad, coil, net)
    return [value for _, value in sorted(unique.items())]


@register("PWR-05")
def switching_loop(context, run):
    node_limit, input_limit = run.option("node_mm", 10.0), run.option("input_mm", 5.0)
    seen = set()
    for gap, pad, coil, net in switching_nodes(context):
        run.examined()
        if gap > node_limit:
            run.add("node", objects=[pad.reference, coil.reference], nets=[net], items=[pad.uuid, coil.uuid], places=[(pad.x, pad.y), (coil.x, coil.y)],
                    value=gap, limit=node_limit, part=pad.reference, inductor=coil.reference, net=net)
        if pad.reference in seen:
            continue
        seen.add(pad.reference)
        footprint = pad.part
        output = {other.net for other in coil.part.pads} - {net}
        # its input by name; pins such as VDD_SPI feed the logic, and a chip none of whose pins says "input" is left alone
        inputs = [(net_in, pin) for net_in, pins in supply_pins(context, footprint).items() if net_in not in output for pin in pins
                  if pin.pin_name in ("", pin.number) or any(INPUT_NAME.match(name.strip()) for name in pin.pin_name.split("/"))]
        best = None
        for net_in, pin in inputs:
            for cap in bypass_capacitors(context, net_in, None):
                distance = math.hypot(cap.x - pin.x, cap.y - pin.y)
                if best is None or distance < best[0]:
                    best = (distance, pin, cap, net_in)
        if best and best[0] > input_limit:
            distance, pin, cap, net_in = best
            run.add("input", objects=[pad.reference, cap.reference], nets=[net_in], items=[pin.uuid, cap.uuid], places=[(pin.x, pin.y), (cap.x, cap.y)],
                    value=distance, limit=input_limit, part=pad.reference, cap=cap.reference, pin=pin.number, net=net_in)


# ---- heat -------------------------------------------------------------------------------------

_MEMORY = re.compile(r"EEPROM|FRAM|SRAM|(?:SERIAL|NOR|NAND|SPI|QSPI)[_ ]FLASH|FLASH[_ ]MEM|(?:^|[^A-Z0-9])(?:AT|M|CAT|BR|FM|MB85RC)?24[ACFL]{0,2}\d{2}|(?:^|[^A-Z0-9])(?:W|MX|GD|AT|SST|IS|S|EN|P)25[A-Z]{1,2}\d", re.I)


def exposed_pad(footprint):
    """The large pad under a chip that carries its heat, or None."""
    pads = [pad for pad in footprint.pads if pad.kind == "smd" and pad.net]
    if len(pads) < 5:
        return None
    areas = sorted(pad.area for pad in pads)
    largest = max(pads, key=lambda pad: pad.area)
    median = areas[len(areas) // 2]
    if min(largest.width, largest.height) < 1.4 or largest.area < 3 * median:
        return None
    others = [pad for pad in pads if pad is not largest]
    x0, x1 = min(pad.x for pad in others), max(pad.x for pad in others)
    y0, y1 = min(pad.y for pad in others), max(pad.y for pad in others)
    central = x0 - 0.1 <= largest.x <= x1 + 0.1 and y0 - 0.1 <= largest.y <= y1 + 0.1
    return largest if central or "heatsink" in largest.fab_property else None


@register("PWR-06")
def thermal_vias(context, run):
    board = context.board
    if len(board.copper_layers) < 2:
        run.skip("single-layer")
        return
    grid = geometry.Grid(2.0)
    for via in board.vias:
        grid.add((via.x, via.y, via.x, via.y), (via.x, via.y, via.net))
    for other in board.pads:                        # vias drawn as pads: in the part itself or as separate stitching parts
        if other.is_plated_hole:
            grid.add((other.x, other.y, other.x, other.y), (other.x, other.y, other.net))
    pitch = knowledge.limit("ti.thermal_vias")["pitch"]
    for footprint in context.parts("ic", "transistor", "module", "diode"):
        pad = exposed_pad(footprint)
        if pad is None or footprint.dnp or _MEMORY.search(f"{footprint.value} {footprint.library_id} {footprint.description}"):
            continue                                    # a memory makes no heat worth a via
        run.examined()
        inside = {(round(x, 3), round(y, 3)) for x, y, net in grid.query(pad.bounds) if net == pad.net and pad.contains(x, y)}
        wanted = max(1, int(pad.width / pitch)) * max(1, int(pad.height / pitch))
        common = dict(objects=[footprint.reference], nets=[pad.net], items=[pad.uuid], places=[(pad.x, pad.y)], value=len(inside), limit=wanted, unit="vias",
                      part=footprint.reference, width=number(pad.width), height=number(pad.height))
        if not inside:
            run.add("none", **common)
        elif len(inside) < 0.4 * wanted:
            run.add("few", severity="info", **common)
