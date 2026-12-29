"""Numbers that say how good a routing is, before and after a change.

The measures follow ideas well known from place-and-route: crossing count of the ratsnest, order
inversions of a bus, detour ratio and the RUDY estimate of congestion. A single score is avoided on
purpose: it hides what is wrong.
"""
from __future__ import annotations

import math
import re

from . import classify, geometry, netgraph
from .board import natural_key


def _round(value, digits=2):
    return round(value, digits) if value is not None and math.isfinite(value) else None


def net_length(board, net):
    return sum(track.length for track in board.tracks_by_net.get(net, ()))


def shortest_tree(board, net):
    """Length of the minimum spanning tree over the net's pads."""
    pads = [pad for pad in board.pads_by_net.get(net, ()) if pad.layers]
    points = list({(round(pad.x, 3), round(pad.y, 3)) for pad in pads})
    return sum(edge[2] for edge in geometry.minimum_spanning_tree(points)), len(points)


def ratsnest(board):
    """Open connections and how often their straight lines cross."""
    lines = netgraph.open_connections(board)
    pairs = netgraph.crossings(lines) if len(lines) <= 6000 else []
    involved = {}
    for first, second in pairs:
        for index in (first, second):
            for pad in lines[index][1:]:
                involved[pad.reference] = involved.get(pad.reference, 0) + 1
    return {"open_connections": len(lines), "crossings": len(pairs),
            "parts_with_most_crossings": sorted(involved.items(), key=lambda pair: -pair[1])[:8],
            "straight_length_mm": _round(sum(math.hypot(a.x - b.x, a.y - b.y) for _, a, b in lines), 1)}


def placement_crossings(board, limit=6000):
    """Crossings of all signal connections drawn straight, routed or not: a figure for the placement itself."""
    lines = []
    for net, pads in board.pads_by_net.items():
        if not net or classify.is_ground(net) or classify.is_supply_name(net):
            continue
        real = [pad for pad in pads if pad.layers]
        if not 2 <= len(real) <= 40:
            continue
        for a, b, _ in geometry.minimum_spanning_tree([(pad.x, pad.y) for pad in real]):
            lines.append((net, real[a], real[b]))
    return {"connections": len(lines), "crossings": len(netgraph.crossings(lines)) if len(lines) <= limit else None}


def net_table(board, table):
    """Length, detour and vias of every routed signal net."""
    rows = []
    for net, tracks in board.tracks_by_net.items():
        info = table.get(net)
        if not net or info is None or info.role != "signal":
            continue
        tree, pads = shortest_tree(board, net)
        length = sum(track.length for track in tracks)
        rows.append({"net": net, "pads": pads, "length_mm": _round(length), "shortest_mm": _round(tree), "detour": _round(length / tree) if tree > 0.5 else None,
                     "vias": len(board.vias_by_net.get(net, ())), "layers": sorted({track.layer for track in tracks}),
                     "critical": info.reason if info.critical else ""})
    return sorted(rows, key=lambda row: -(row["length_mm"] or 0))


def buses(board, table):
    """Nets that differ only in a number (DQ0..DQ7): length spread, vias and how many pairs arrive in swapped order."""
    groups = {}
    for net, info in table.items():
        if info.role != "signal" or info.pair:
            continue
        match = re.match(r"^(.*?[A-Za-z_\]\[.])(\d{1,2})(\D{0,3})$", net)
        if match and not classify.is_unnamed(net):
            groups.setdefault((match.group(1), match.group(3)), []).append((int(match.group(2)), net))
    result = []
    for (head, tail), members in groups.items():
        if len(members) < 4:
            continue
        members.sort()
        names = [net for _, net in members]
        lengths = [(net_length(board, net), net) for net in names if board.tracks_by_net.get(net)]
        entry = {"bus": f"{head}*{tail}", "nets": len(names), "routed": len(lengths)}
        if len(lengths) == len(names):
            shortest, longest = min(lengths), max(lengths)
            entry.update(shortest=[shortest[1], _round(shortest[0])], longest=[longest[1], _round(longest[0])], spread_mm=_round(longest[0] - shortest[0]),
                         vias=[min(len(board.vias_by_net.get(net, ())) for net in names), max(len(board.vias_by_net.get(net, ())) for net in names)])
        entry["order_inversions"] = _inversions(board, names)
        result.append(entry)
    return sorted(result, key=lambda entry: natural_key(entry["bus"]))


def _inversions(board, names):
    """Kendall distance between the order in which a bus leaves one part and reaches the other; 0 lies flat as a ribbon."""
    parts = {}
    for net in names:
        for pad in board.pads_by_net.get(net, ()):
            parts.setdefault(pad.reference, {})[net] = pad
    full = sorted((reference for reference, pads in parts.items() if len(pads) == len(names)),
                  key=lambda reference: -len(board.footprint_by_reference[reference].pads))
    if len(full) < 2:
        return None
    first, second = parts[full[0]], parts[full[1]]
    center = lambda pads: (sum(pad.x for pad in pads.values()) / len(pads), sum(pad.y for pad in pads.values()) / len(pads))
    (ax, ay), (bx, by) = center(first), center(second)
    length = math.hypot(bx - ax, by - ay)
    if length < 1.0:
        return None
    nx, ny = -(by - ay) / length, (bx - ax) / length            # the direction across the bundle
    order = [(first[net].x * nx + first[net].y * ny, second[net].x * nx + second[net].y * ny) for net in names]
    count = sum(1 for i in range(len(order)) for j in range(i + 1, len(order))
                if (order[i][0] - order[j][0]) * (order[i][1] - order[j][1]) < -1e-6)
    return {"between": full[:2], "inversions": count, "of": len(order) * (len(order) - 1) // 2}


def congestion(board, table, cells=24):
    """RUDY: every net spreads its expected wire evenly over its bounding box. Values are the share of one layer it would fill."""
    x0, y0, x1, y1 = board.bounds
    size = max(1.0, max(x1 - x0, y1 - y0) / cells)
    columns, rows = max(1, math.ceil((x1 - x0) / size)), max(1, math.ceil((y1 - y0) / size))
    grid = [[0.0] * columns for _ in range(rows)]
    for net, pads in board.pads_by_net.items():
        info = table.get(net)
        real = [pad for pad in pads if pad.layers]
        if not net or info is None or info.role != "signal" or len(real) < 2:
            continue
        box = (min(pad.x for pad in real), min(pad.y for pad in real), max(pad.x for pad in real), max(pad.y for pad in real))
        width, height = max(box[2] - box[0], 0.5), max(box[3] - box[1], 0.5)
        net_class = board.class_of(net)
        pitch = (net_class.track_width or 0.2) + board.clearance_of(net)
        density = (width + height) * pitch / (width * height)
        for row in range(max(0, int((box[1] - y0) / size)), min(rows, int((box[1] + height - y0) / size) + 1)):
            for column in range(max(0, int((box[0] - x0) / size)), min(columns, int((box[0] + width - x0) / size) + 1)):
                left, top = x0 + column * size, y0 + row * size
                across = min(left + size, box[0] + width) - max(left, box[0])
                down = min(top + size, box[1] + height) - max(top, box[1])
                if across > 0 and down > 0:
                    grid[row][column] += density * across * down / (size * size)
    layers = max(1, len([layer for layer in board.copper_layers if layer in ("F.Cu", "B.Cu")
                         or any(track.layer == layer for track in board.tracks)]))
    peak = max((value, column, row) for row, line in enumerate(grid) for column, value in enumerate(line))
    return {"cell_mm": _round(size), "origin": [_round(x0), _round(y0)], "grid": [[round(value / layers, 3) for value in line] for line in grid],
            "signal_layers": layers, "peak": _round(peak[0] / layers), "peak_at": [_round(x0 + (peak[1] + 0.5) * size), _round(y0 + (peak[2] + 0.5) * size)]}


def summary(board, profile):
    """Everything above, for a report or an agent."""
    table = classify.net_table(board, profile)
    rows = net_table(board, table)
    routed = [row for row in rows if row["detour"]]
    return {
        "ratsnest": ratsnest(board),
        "placement": placement_crossings(board),
        "tracks": {"segments": len(board.tracks), "length_mm": _round(sum(track.length for track in board.tracks), 1), "vias": len(board.vias)},
        "signal_nets": {"routed": len(rows), "mean_detour": _round(sum(row["length_mm"] for row in routed) / sum(row["shortest_mm"] for row in routed))
                        if routed else None, "vias": sum(row["vias"] for row in rows)},
        "worst_detours": sorted((row for row in routed if row["length_mm"] > 15), key=lambda row: -row["detour"])[:10],
        "buses": buses(board, table),
        "congestion": congestion(board, table),
    }
