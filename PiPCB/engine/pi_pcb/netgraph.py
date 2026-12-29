"""The copper of one net as a graph: which pads are joined, how long is the way, where is it narrow?

Nodes are track ends, taps along tracks, vias, pads and filled zone areas. Edges carry length and
width. Zone copper joins what it touches; the length and width inside a zone are not modelled, and
paths that use one say so.
"""
from __future__ import annotations

import heapq
import math

from . import geometry

_TOUCH = 0.002
WIDE = 1e6                  # the width given to zone copper: never the bottleneck


class NetGraph:
    def __init__(self, board, net, with_zones=True):
        self.board, self.net = board, net
        self.pads = [pad for pad in board.pads_by_net.get(net, ()) if pad.layers]
        self.tracks = board.tracks_by_net.get(net, [])
        self.vias = board.vias_by_net.get(net, [])
        self.links = {}
        self._build(with_zones)

    def _link(self, a, b, length, width, layer="", item=""):
        if a == b:
            return
        self.links.setdefault(a, []).append((b, length, width, layer, item))
        self.links.setdefault(b, []).append((a, length, width, layer, item))

    @staticmethod
    def _node(layer, x, y):
        return layer, round(x, 3), round(y, 3)

    def _build(self, with_zones):
        ends = {}                               # layer -> {end point: half the width of the copper that ends there}
        for track in self.tracks:
            for point in (track.start, track.end):
                points = ends.setdefault(track.layer, {})
                key = (round(point[0], 3), round(point[1], 3))
                points[key] = max(points.get(key, 0.0), track.width / 2)
        for via in self.vias:
            for layer in via.layers:
                ends.setdefault(layer, {}).setdefault((round(via.x, 3), round(via.y, 3)), 0.0)
        track_grids, end_grids = {}, {}
        for index, track in enumerate(self.tracks):
            grid = track_grids.setdefault(track.layer, geometry.Grid(1.0))
            for a, b in track.segments:
                grid.add_segment(a, b, index, track.width / 2)
        for layer, points in ends.items():
            grid = end_grids[layer] = geometry.Grid(1.0)
            for point in points:
                grid.add((point[0], point[1], point[0], point[1]), point)
        taps = {}                               # track index -> [(way along the track, node, gap)]

        def tap(layer, x, y, node, allowance=0.0):
            """Join a node to every track of the layer whose copper reaches the point."""
            grid = track_grids.get(layer)
            if grid is None:
                return
            for index in set(grid.query((x - allowance, y - allowance, x + allowance, y + allowance))):
                track = self.tracks[index]
                gap, way = _along(track, x, y)
                if gap <= track.width / 2 + allowance + _TOUCH:
                    taps.setdefault(index, []).append((way, node, gap))

        for layer, points in ends.items():
            for point, half_width in points.items():
                tap(layer, point[0], point[1], (layer, *point), max(0.0, half_width - 0.005))
        for index, via in enumerate(self.vias):
            hub, radius = ("via", index), via.diameter / 2
            for layer in via.layers:
                self._link(hub, self._node(layer, via.x, via.y), 0.0, WIDE, layer, via.uuid)
                tap(layer, via.x, via.y, hub, radius)
        for index, pad in enumerate(self.pads):
            self._add_pad(index, pad, track_grids, end_grids, taps)
        for index, track in enumerate(self.tracks):
            self._add_track(track, taps.get(index, ()))
        self._join_pads()
        if with_zones:
            self._add_zones(ends)

    def _add_pad(self, index, pad, track_grids, end_grids, taps):
        hub = ("pad", index)
        self.links.setdefault(hub, [])
        box = geometry.grow(pad.bounds, _TOUCH)
        for layer in pad.layers:
            inside = set()
            if layer in end_grids:
                for point in end_grids[layer].query(box):
                    if pad.contains(point[0], point[1]) or geometry.distance(point, (pad.x, pad.y)) <= _TOUCH:
                        self._link(hub, (layer, *point), geometry.distance(point, (pad.x, pad.y)), WIDE, layer)
                        inside.add(point)
            if layer in track_grids:
                for number in set(track_grids[layer].query(box)):
                    track = self.tracks[number]
                    if {self._node(layer, *track.start)[1:], self._node(layer, *track.end)[1:]} & inside:
                        continue
                    for a, b in track.segments:
                        gap, on_track, _ = pad.distance_to_segment(a, b)
                        if gap <= track.width / 2:
                            rest = geometry.distance(on_track, (pad.x, pad.y))      # lengths are counted to the pad's centre
                            taps.setdefault(number, []).append((_along(track, *on_track)[1], hub, rest))
                            break
        for number, via in enumerate(self.vias):
            if math.hypot(via.x - pad.x, via.y - pad.y) > via.diameter + pad.width + pad.height or not set(via.layers) & set(pad.layers):
                continue
            if pad.distance_to_segment((via.x, via.y), (via.x, via.y))[0] <= via.diameter / 2:
                self._link(hub, ("via", number), 0.0, WIDE, pad.layers[0], via.uuid)

    def _join_pads(self):
        """Pads of one net whose copper overlaps, as in shells, thermal pads and doubled finger rows."""
        grid = geometry.Grid(2.0)
        for index, pad in enumerate(self.pads):
            for other in grid.query(pad.bounds):
                if set(pad.layers) & set(self.pads[other].layers) and pad.distance_to_pad(self.pads[other])[0] <= _TOUCH:
                    self._link(("pad", index), ("pad", other), 0.0, WIDE)
            grid.add(pad.bounds, index)

    def _add_track(self, track, taps):
        start, end = self._node(track.layer, *track.start), self._node(track.layer, *track.end)
        previous, at = start, 0.0
        for way, node, gap in sorted(taps, key=lambda item: (item[0], str(item[1]))):
            if node == start or node == end:
                continue
            if way <= _TOUCH:
                self._link(start, node, gap, track.width, track.layer, track.uuid)
            elif way >= track.length - _TOUCH:
                self._link(end, node, gap, track.width, track.layer, track.uuid)
            else:
                middle = ("tap", track.uuid or id(track), round(way, 3))
                if middle != previous:
                    self._link(previous, middle, way - at, track.width, track.layer, track.uuid)
                    previous, at = middle, way
                self._link(middle, node, gap if gap > _TOUCH else 0.0, track.width, track.layer, track.uuid)
        self._link(previous, end, track.length - at, track.width, track.layer, track.uuid)

    def _add_zones(self, ends):
        pieces = {}
        for zone in self.board.zones:
            if zone.is_rule_area or zone.net != self.net:
                continue
            for index, piece in enumerate(zone.fills):
                pieces.setdefault(piece.layer, []).append(((zone.uuid or id(zone), index), piece))
        for layer, areas in pieces.items():
            fills = []
            for key, piece in areas:
                area = self.board.cached(("piece", key), lambda piece=piece: _Area(piece))
                hub = ("zone", key)
                for pad_index, pad in enumerate(self.pads):
                    if layer in pad.layers and area.touches_pad(pad):
                        self._link(hub, ("pad", pad_index), 0.0, WIDE, layer)
                for via_index, via in enumerate(self.vias):
                    if layer in via.layers and area.touches_via(via):
                        self._link(hub, ("via", via_index), 0.0, WIDE, layer)
                for point in ends.get(layer, ()):
                    if area.contains(*point):
                        self._link(hub, (layer, *point), 0.0, WIDE, layer)
                for track in self.tracks:
                    way = area.meets_track(track) if track.layer == layer else None
                    if way is not None:             # the pour runs into the side of a track whose ends lie elsewhere
                        self._link(hub, self._node(layer, *track.start), way, track.width, layer, track.uuid)
                        self._link(hub, self._node(layer, *track.end), track.length - way, track.width, layer, track.uuid)
                for other_hub, other in fills:
                    if area.touches(other):
                        self._link(hub, other_hub, 0.0, WIDE, layer)
                fills.append((hub, area))

    # ---- questions ----------------------------------------------------------------------------

    def clusters(self):
        """Groups of pad indexes joined by copper; more than one group means open connections."""
        seen, groups = set(), []
        for index in range(len(self.pads)):
            node = ("pad", index)
            if node in seen:
                continue
            group, stack = [], [node]
            seen.add(node)
            while stack:
                current = stack.pop()
                if current[0] == "pad":
                    group.append(current[1])
                for link in self.links.get(current, ()):
                    if link[0] not in seen:
                        seen.add(link[0])
                        stack.append(link[0])
            groups.append(group)
        return groups

    def path(self, first, last):
        """(length, passes through a zone, layers used, vias) of the shortest way between two pads, or None."""
        start, goal = ("pad", self.pads.index(first)), ("pad", self.pads.index(last))
        best = {start: 0.0}
        origin = {}
        queue = [(0.0, 0, start)]
        order = 0
        while queue:
            length, _, node = heapq.heappop(queue)
            if node == goal:
                break
            if length > best.get(node, math.inf):
                continue
            for other, step, _width, layer, _item in self.links.get(node, ()):
                # zones are free to cross but only when no track does the job
                total = length + step + (1000.0 if other[0] == "zone" else 0.0)
                if total < best.get(other, math.inf) - 1e-9:
                    best[other] = total
                    origin[other] = (node, layer)
                    order += 1
                    heapq.heappush(queue, (total, order, other))
        if goal not in best:
            return None
        through_zone, layers, vias, node = False, [], 0, goal
        while node != start:
            node, layer = origin[node]
            through_zone = through_zone or node[0] == "zone"
            vias += node[0] == "via"
            if layer and layer not in layers:
                layers.append(layer)
        return best[goal] % 1000.0 if through_zone else best[goal], through_zone, layers, vias

    def widest_way(self, sources):
        """{pad index: width of the narrowest track on the best way from any source pad}. Zones count as wide."""
        best = {}
        queue = []
        order = 0
        for index in sources:
            best[("pad", index)] = WIDE
            queue.append((-WIDE, order, ("pad", index)))
            order += 1
        heapq.heapify(queue)
        while queue:
            width, _, node = heapq.heappop(queue)
            width = -width
            if width < best.get(node, 0.0):
                continue
            for other, _step, link_width, _layer, _item in self.links.get(node, ()):
                through = min(width, link_width)
                if through > best.get(other, 0.0):
                    best[other] = through
                    order += 1
                    heapq.heappush(queue, (-through, order, other))
        return {node[1]: width for node, width in best.items() if node[0] == "pad"}


    def current_capacity(self, sources, sinks, wanted, track_capacity, via_capacity):
        """How much current the copper takes from the source pads to the sink pads, counted up to ``wanted``.

        A maximum flow: tracks carry track_capacity(width, layer), via barrels via_capacity(via, joins a
        plane), pads and zones do not limit. It assumes the current shares itself in the best way, so a result below
        ``wanted`` is a real shortage. Returns (amperes, tracks, vias); the last two are
        {uuid: (its share of the wanted current, its capacity)} for the pieces of every cross-section of
        the net that carries less than ``wanted``. None when no copper joins sources and sinks.
        """
        flow = self._flow_network(sources, sinks, track_capacity, via_capacity)
        amperes, small = flow.solve(wanted)
        if amperes is None:
            return None
        return (amperes, {item: pair for (kind, item), pair in small.items() if kind == "track"},
                {item: pair for (kind, item), pair in small.items() if kind == "via"})

    def _flow_network(self, sources, sinks, track_capacity, via_capacity):
        flow = _Flow()
        capacities, layers_of = {}, {}
        order = {name: position for position, name in enumerate(self.links)}
        for name, links in self.links.items():
            for other, _length, width, layer, item in links:
                if order[name] > order[other]:
                    continue                                    # every link is stored from both ends
                capacity, label = math.inf, None
                if width < WIDE:
                    if (width, layer) not in capacities:
                        capacities[width, layer] = track_capacity(width, layer)
                    capacity, label = capacities[width, layer], ("track", item)
                ends = (name, other)
                hub = next((end for end in ends if end[0] == "via"), None)
                if hub is None:
                    flow.join(name, other, capacity, label)
                    continue
                shared = {layer}
                pad = next((end for end in ends if end[0] == "pad"), None)
                if pad is not None:                             # a pad meets the via on every layer they share
                    shared = set(self.vias[hub[1]].layers) & set(self.pads[pad[1]].layers) or {layer}
                for one in shared:
                    layers_of.setdefault(hub[1], set()).add(one)
                    first, second = ((*end, one) if end[0] == "via" else end for end in ends)
                    flow.join(first, second, capacity, label)
        for index, layers in layers_of.items():
            if len(layers) > 1:                                 # current that changes layer passes the barrel
                via = self.vias[index]
                on_plane = any(link[0][0] == "zone" for link in self.links[("via", index)])
                for layer in layers:
                    flow.join(("via", index, layer), ("barrel", index), via_capacity(via, on_plane), ("via", via.uuid))
        for index in sources:
            flow.join("source", ("pad", index), math.inf, None)
        for index in sinks:
            flow.join(("pad", index), "sink", math.inf, None)
        return flow


class _Flow:
    """Maximum flow between "source" and "sink" in an undirected network, and the cuts that hold it below a wanted value."""

    def __init__(self):
        self.number, self.around, self.edges = {}, [], []       # an edge is [a, b, capacity, flow from a to b, label]

    def _node(self, key):
        if key not in self.number:
            self.number[key] = len(self.around)
            self.around.append([])
        return self.number[key]

    def join(self, a, b, capacity, label):
        a, b = self._node(a), self._node(b)
        self.around[a].append(len(self.edges))
        self.around[b].append(len(self.edges))
        self.edges.append([a, b, capacity, 0.0, label])

    def _widest_way(self, start, goal):
        """(nodes that can still be reached, edge that leads to each, room left on the way)"""
        room = {start: math.inf}
        origin, queue = {}, [(-math.inf, start)]
        while queue:
            left, at = heapq.heappop(queue)
            left = -left
            if at == goal:
                break
            if left < room[at]:
                continue
            for index in self.around[at]:
                a, b, capacity, flow, _label = self.edges[index]
                other, spare = (b, capacity - flow) if at == a else (a, capacity + flow)
                through = min(left, spare)
                if through > 1e-6 and through > room.get(other, 0.0):
                    room[other] = through
                    origin[other] = index
                    heapq.heappush(queue, (-through, other))
        return room, origin

    def solve(self, wanted):
        """(flow that fits as drawn, {label: (share of wanted, capacity)}). Cuts that are too small are listed, then widened, until wanted fits."""
        start, goal = self._node("source"), self._node("sink")
        labelled = {}
        for index, edge in enumerate(self.edges):
            if edge[4] is not None:
                labelled.setdefault(edge[4], []).append(index)
        carried, as_drawn, small = 0.0, None, {}
        while carried < wanted:
            room, origin = self._widest_way(start, goal)
            if goal in origin:
                step, at = min(room[goal], wanted - carried), goal
                while at != start:
                    edge = self.edges[origin[at]]
                    if at == edge[1]:
                        edge[3] += step
                        at = edge[0]
                    else:
                        edge[3] -= step
                        at = edge[1]
                carried += step
                continue
            cut = [edge for edge in self.edges if (edge[0] in room) != (edge[1] in room)]
            if not cut:
                return None, {}                                 # no copper between the two ends
            as_drawn = carried if as_drawn is None else as_drawn
            total = sum(edge[2] for edge in cut)
            for edge in cut:
                share = edge[2] / total * wanted
                if edge[4] not in small or share > small[edge[4]][0]:
                    small[edge[4]] = (share, edge[2])
            for label in {edge[4] for edge in cut}:
                for index in labelled[label]:
                    self.edges[index][2] = math.inf
        return (carried if as_drawn is None else as_drawn), small


def _along(track, x, y):
    """(distance, way) of the point of a track nearest to (x, y); way is measured from the track's start."""
    best, way, done = math.inf, 0.0, 0.0
    segments = track.segments
    for a, b in segments:
        gap, _, _, t = geometry.closest_on_segment(x, y, a[0], a[1], b[0], b[1])
        step = geometry.distance(a, b)
        if gap < best:
            best, way = gap, done + t * step
        done += step
    return best, (way * track.length / done if done else 0.0)


class _Area:
    """One piece of poured copper, prepared for the question what it touches."""

    def __init__(self, piece):
        self.points = piece.points
        xs, ys = piece.points[0::2], piece.points[1::2]
        self.bounds = (min(xs), min(ys), max(xs), max(ys))
        self.fill = geometry.RowFill(0.05)
        self.fill.add(piece.points)
        self._edges = None

    def contains(self, x, y):
        return self.fill.contains(x, y)

    @property
    def edges(self):
        if self._edges is None:
            self._edges = geometry.Grid(1.0)
            corners = list(zip(self.points[0::2], self.points[1::2]))
            for a, b in geometry.edges_of(corners):
                self._edges.add_segment(a, b, (a, b))
        return self._edges

    def touches_pad(self, pad):
        if not geometry.bounds_overlap(self.bounds, geometry.grow(pad.bounds, 0.03)):
            return False
        if self.contains(pad.x, pad.y):
            return True
        for shape in pad.shapes:                    # a thermal spoke may meet the pad anywhere on its rim
            for (x0, y0), (x1, y1) in geometry.edges_of(shape):
                length = math.hypot(x1 - x0, y1 - y0)
                if length <= 0:
                    continue
                count = max(2, math.ceil(length / 0.1))
                nx, ny = 0.03 * (y1 - y0) / length, -0.03 * (x1 - x0) / length
                for index in range(count):
                    share = (index + 0.5) / count
                    x, y = x0 + (x1 - x0) * share, y0 + (y1 - y0) * share
                    if self.contains(x, y) or self.contains(x + nx, y + ny) or self.contains(x - nx, y - ny):
                        return True
        return False

    def meets_track(self, track):
        """How far along a track the pour first touches its side; None when it does not, or when an end lies in the pour."""
        if not geometry.bounds_overlap(self.bounds, track.bounds) or self.contains(*track.start) or self.contains(*track.end):
            return None
        way, half = 0.0, 0.45 * track.width
        for a, b in track.segments:
            length = geometry.distance(a, b)
            if length > 0:
                nx, ny = half * (b[1] - a[1]) / length, -half * (b[0] - a[0]) / length
                count = max(1, math.ceil(length / 0.1))
                for index in range(count):
                    share = (index + 0.5) / count
                    x, y = a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share
                    if self.contains(x, y) or self.contains(x + nx, y + ny) or self.contains(x - nx, y - ny):
                        return way + share * length
            way += length
        return None

    def touches_via(self, via):
        radius = via.diameter / 2
        if not geometry.bounds_overlap(self.bounds, (via.x - radius - 0.03, via.y - radius - 0.03, via.x + radius + 0.03, via.y + radius + 0.03)):
            return False
        if self.contains(via.x, via.y):
            return True
        return any(self.contains(via.x + radius * share * math.cos(angle), via.y + radius * share * math.sin(angle))
                   for share in (0.95, 1.05) for angle in (index * math.pi / 8 for index in range(16)))

    def touches(self, other):
        """Do two pieces share copper, or meet edge to edge as neighbouring polygons of one net do?"""
        if not geometry.bounds_overlap(geometry.grow(self.bounds, _TOUCH), other.bounds):
            return False
        for first, second in ((self, other), (other, self)):
            step = max(1, len(first.points) // 2 // 400) * 2
            if any(second.contains(first.points[index], first.points[index + 1]) for index in range(0, len(first.points) - 1, step)):
                return True
        smaller, larger = (self, other) if len(self.points) <= len(other.points) else (other, self)
        corners = list(zip(smaller.points[0::2], smaller.points[1::2]))
        for a, b in geometry.edges_of(corners):
            box = geometry.grow((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), _TOUCH)
            if geometry.bounds_overlap(box, larger.bounds) and any(geometry.segment_distance(a, b, c, d)[0] <= _TOUCH for c, d in larger.edges.query(box)):
                return True
        return False


def graph_of(board, net, with_zones=True):
    return board.cached(("graph", net, with_zones), lambda: NetGraph(board, net, with_zones))


def open_connections(board):
    """The missing connections of the whole board: [(net, pad, pad)], shortest straight lines between the islands."""
    def build():
        missing = []
        for net, pads in board.pads_by_net.items():
            if not net or len([pad for pad in pads if pad.layers]) < 2:
                continue
            graph = graph_of(board, net)
            groups = graph.clusters()
            if len(groups) < 2:
                continue
            joined, waiting = [groups[0]], groups[1:]
            while waiting:
                best = None
                for index, group in enumerate(waiting):
                    for done in joined:
                        for a in done:
                            for b in group:
                                gap = math.hypot(graph.pads[a].x - graph.pads[b].x, graph.pads[a].y - graph.pads[b].y)
                                if best is None or gap < best[0]:
                                    best = (gap, a, b, index)
                missing.append((net, graph.pads[best[1]], graph.pads[best[2]]))
                joined.append(waiting.pop(best[3]))
        return missing
    return board.cached("open_connections", build)


def crossings(lines):
    """Index pairs of lines [(net, pad, pad)] that cross; lines of one net and shared ends do not count."""
    grid = geometry.Grid(5.0)
    for index, (_net, a, b) in enumerate(lines):
        grid.add_segment((a.x, a.y), (b.x, b.y), index)
    found = []
    for index, (net, a, b) in enumerate(lines):
        box = (min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y))
        for other in grid.query(box):
            if other <= index or lines[other][0] == net:
                continue
            c, d = lines[other][1], lines[other][2]
            if geometry.segments_cross((a.x, a.y), (b.x, b.y), (c.x, c.y), (d.x, d.y)):
                found.append((index, other))
    return found
