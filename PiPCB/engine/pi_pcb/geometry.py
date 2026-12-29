"""Plane geometry used by the checks. Units are millimetres, Y runs down as in KiCad.

Everything here is pure Python so that the same code runs inside KiCad's plugin
environment, in a terminal and behind the MCP server without extra packages.
"""
from __future__ import annotations

import bisect
import math

EPSILON = 1e-9


def distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def rotate(x, y, degrees):
    """Rotate a point the way KiCad does: counter-clockwise on screen with Y down."""
    if not degrees:
        return x, y
    angle = math.radians(degrees)
    cosine, sine = math.cos(angle), math.sin(angle)
    return x * cosine + y * sine, -x * sine + y * cosine


def closest_on_segment(px, py, ax, ay, bx, by):
    """(distance, x, y, t) of the point of segment a-b nearest to p."""
    dx, dy = bx - ax, by - ay
    squared = dx * dx + dy * dy
    t = 0.0 if squared <= EPSILON else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / squared))
    x, y = ax + t * dx, ay + t * dy
    return math.hypot(px - x, py - y), x, y, t


def point_segment_distance(px, py, ax, ay, bx, by):
    return closest_on_segment(px, py, ax, ay, bx, by)[0]


def segments_intersect(a, b, c, d):
    """True when the closed segments a-b and c-d share a point."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1, d2 = side(c, d, a), side(c, d, b)
    d3, d4 = side(a, b, c), side(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return True

    def within(p, q, r):
        return (min(p[0], q[0]) - EPSILON <= r[0] <= max(p[0], q[0]) + EPSILON
                and min(p[1], q[1]) - EPSILON <= r[1] <= max(p[1], q[1]) + EPSILON)

    return ((abs(d1) <= EPSILON and within(c, d, a)) or (abs(d2) <= EPSILON and within(c, d, b))
            or (abs(d3) <= EPSILON and within(a, b, c)) or (abs(d4) <= EPSILON and within(a, b, d)))


def segments_cross(a, b, c, d):
    """True when the segments cross in their interiors (a shared end or a touch does not count)."""
    rx, ry = b[0] - a[0], b[1] - a[1]
    sx, sy = d[0] - c[0], d[1] - c[1]
    denominator = rx * sy - ry * sx
    if abs(denominator) <= EPSILON:
        return False
    qx, qy = c[0] - a[0], c[1] - a[1]
    t = (qx * sy - qy * sx) / denominator
    u = (qx * ry - qy * rx) / denominator
    limit = 1e-6
    return limit < t < 1 - limit and limit < u < 1 - limit


def segment_distance(a, b, c, d):
    """(distance, point on a-b, point on c-d) between two segments."""
    if segments_intersect(a, b, c, d):
        rx, ry = b[0] - a[0], b[1] - a[1]
        sx, sy = d[0] - c[0], d[1] - c[1]
        denominator = rx * sy - ry * sx
        if abs(denominator) > EPSILON:
            t = ((c[0] - a[0]) * sy - (c[1] - a[1]) * sx) / denominator
            t = max(0.0, min(1.0, t))
            crossing = (a[0] + t * rx, a[1] + t * ry)
            return 0.0, crossing, crossing
        return 0.0, a, a
    best = None
    for px, py, first in ((a[0], a[1], True), (b[0], b[1], True), (c[0], c[1], False), (d[0], d[1], False)):
        other = (c, d) if first else (a, b)
        gap, x, y, _ = closest_on_segment(px, py, other[0][0], other[0][1], other[1][0], other[1][1])
        if best is None or gap < best[0]:
            best = (gap, (px, py), (x, y)) if first else (gap, (x, y), (px, py))
    return best


def polygon_area(points):
    """Signed area of a closed polygon given as [(x, y), ...]."""
    total = 0.0
    previous = points[-1]
    for current in points:
        total += previous[0] * current[1] - current[0] * previous[1]
        previous = current
    return total / 2


def bounds_of(points):
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def grow(bounds, margin):
    return bounds[0] - margin, bounds[1] - margin, bounds[2] + margin, bounds[3] + margin


def bounds_overlap(first, second):
    return not (first[2] < second[0] or first[0] > second[2] or first[3] < second[1] or first[1] > second[3])


def point_in_polygon(x, y, points):
    """Even-odd test; a point exactly on an edge may fall on either side."""
    inside = False
    x0, y0 = points[-1]
    for x1, y1 in points:
        if (y1 > y) != (y0 > y) and x < (x0 - x1) * (y - y1) / (y0 - y1) + x1:
            inside = not inside
        x0, y0 = x1, y1
    return inside


def convex_hull(points):
    """The convex polygon around the points."""
    ordered = sorted(set(points))
    if len(ordered) < 3:
        return ordered

    def half(sequence):
        chain = []
        for point in sequence:
            while len(chain) >= 2 and ((chain[-1][0] - chain[-2][0]) * (point[1] - chain[-2][1])
                                       - (chain[-1][1] - chain[-2][1]) * (point[0] - chain[-2][0])) <= 0:
                chain.pop()
            chain.append(point)
        return chain[:-1]

    return half(ordered) + half(reversed(ordered))


def edges_of(points):
    previous = points[-1]
    for current in points:
        yield previous, current
        previous = current


def segment_polygon_distance(a, b, points):
    """(distance, point on a-b, point on the polygon); 0 when they touch or the segment is inside."""
    if point_in_polygon(a[0], a[1], points):
        return 0.0, a, a
    if point_in_polygon(b[0], b[1], points):
        return 0.0, b, b
    best = None
    for start, end in edges_of(points):
        found = segment_distance(a, b, start, end)
        if best is None or found[0] < best[0]:
            best = found
            if best[0] <= 0:
                break
    return best


def polygon_distance(first, second):
    """(distance, point on first, point on second); 0 when the polygons touch or overlap."""
    if point_in_polygon(first[0][0], first[0][1], second):
        return 0.0, first[0], first[0]
    if point_in_polygon(second[0][0], second[0][1], first):
        return 0.0, second[0], second[0]
    if not bounds_overlap(bounds_of(first), bounds_of(second)):
        return _apart(first, second)
    best = None
    for a, b in edges_of(first):
        for c, d in edges_of(second):
            found = segment_distance(a, b, c, d)
            if best is None or found[0] < best[0]:
                best = found
                if best[0] <= 0:
                    return best
    return best


def _apart(first, second):
    """Distance of polygons known not to overlap: it is reached at a corner of one of them."""
    best, here, there = math.inf, first[0], second[0]
    for corners, others, swapped in ((first, second, False), (second, first, True)):
        x0, y0 = others[-1]
        for x1, y1 in others:
            dx, dy = x1 - x0, y1 - y0
            squared = dx * dx + dy * dy
            for corner in corners:
                px, py = corner
                t = ((px - x0) * dx + (py - y0) * dy) / squared if squared > EPSILON else 0.0
                t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
                x, y = x0 + t * dx, y0 + t * dy
                gap = (px - x) * (px - x) + (py - y) * (py - y)
                if gap < best:
                    best = gap
                    here, there = ((x, y), corner) if swapped else (corner, (x, y))
            x0, y0 = x1, y1
    return math.sqrt(best), here, there


def circle_polygon(x, y, radius, steps=24):
    return [(x + radius * math.cos(math.tau * index / steps), y + radius * math.sin(math.tau * index / steps))
            for index in range(steps)]


def capsule_polygon(ax, ay, bx, by, radius, steps=6):
    """Outline of a round-ended bar: a track or an oval pad."""
    if math.hypot(bx - ax, by - ay) <= EPSILON:
        return circle_polygon(ax, ay, radius)
    heading = math.atan2(by - ay, bx - ax)
    points = []
    for index in range(steps + 1):
        angle = heading + math.pi / 2 + math.pi * index / steps
        points.append((ax + radius * math.cos(angle), ay + radius * math.sin(angle)))
    for index in range(steps + 1):
        angle = heading - math.pi / 2 + math.pi * index / steps
        points.append((bx + radius * math.cos(angle), by + radius * math.sin(angle)))
    return points


def circle_union(circles, steps=24):
    """Outlines around circles [(x, y, radius)] that may overlap, as closed loops.

    Loops around the circles have a positive polygon_area, loops around gaps they enclose a negative one.
    """
    circles = list(dict.fromkeys(circle for circle in circles if circle[2] > EPSILON))
    if not circles:
        return []
    grid = Grid(max(1.0, 2 * max(radius for _, _, radius in circles)))
    for index, (x, y, radius) in enumerate(circles):
        grid.add((x - radius, y - radius, x + radius, y + radius), index)
    loops, arcs = [], []
    for index, (x, y, radius) in enumerate(circles):
        covered, inside = [], False
        for other in grid.query((x - radius, y - radius, x + radius, y + radius)):
            if other == index:
                continue
            ox, oy, other_radius = circles[other]
            gap = math.hypot(ox - x, oy - y)
            if gap >= radius + other_radius - EPSILON:
                continue
            if gap + radius <= other_radius + EPSILON:
                inside = True
                break
            if gap + other_radius <= radius + EPSILON:
                continue
            heading = math.atan2(oy - y, ox - x)
            half = math.acos(max(-1.0, min(1.0, (gap * gap + radius * radius - other_radius * other_radius) / (2 * gap * radius))))
            start = (heading - half) % math.tau
            covered.append((start, min(start + 2 * half, math.tau)))
            if start + 2 * half > math.tau:             # it runs on through the angle zero
                covered.append((0.0, start + 2 * half - math.tau))
        if inside:
            continue
        if not covered:
            loops.append(circle_polygon(x, y, radius, steps))
            continue
        reach = 0.0
        for start, end in sorted(covered) + [(math.tau, math.tau)]:
            if start > reach + 1e-9:                # what lies between two covered stretches is on the outside
                count = max(1, math.ceil((start - reach) / math.tau * steps))
                arcs.append([(x + radius * math.cos(reach + (start - reach) * step / count),
                              y + radius * math.sin(reach + (start - reach) * step / count)) for step in range(count + 1)])
            reach = max(reach, end)
    starts = {}
    for number, arc in enumerate(arcs):
        starts.setdefault((round(arc[0][0], 3), round(arc[0][1], 3)), []).append(number)
    used = set()
    for number, arc in enumerate(arcs):
        if number in used:
            continue
        loop, current = [], number
        while current is not None and current not in used:
            used.add(current)
            loop.extend(arcs[current][:-1])
            end, following = arcs[current][-1], None
            column, row = round(end[0], 3), round(end[1], 3)
            for dx in (0, -0.001, 0.001):
                for dy in (0, -0.001, 0.001):
                    for candidate in starts.get((round(column + dx, 3), round(row + dy, 3)), ()):
                        gap = distance(arcs[candidate][0], end)
                        if candidate not in used and gap < 0.002 and (following is None or gap < following[0]):
                            following = (gap, candidate)
            current = following[1] if following else None
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def joined_loops(outline, holes):
    """One polygon, as [x0, y0, x1, y1, ...], for an outline with holes: each hole hangs on a slit without width.

    KiCad writes filled zones this way. A hole turns the other way round than the outline, so areas come out right.
    """
    outline = list(outline) if polygon_area(outline) >= 0 else list(outline)[::-1]
    flat = [value for point in outline for value in point]
    anchor = outline[0]
    slits = [hole if polygon_area(hole) < 0 else hole[::-1] for hole in holes if len(hole) >= 3]
    for hole in slits:
        flat.extend(anchor)
        for point in hole:
            flat.extend(point)
        flat.extend(hole[0])
    if slits:
        flat.extend(anchor)
    return flat


def shrunk(outline, margin):
    """The polygon with every edge moved inwards by margin, for outlines whose features are larger than the margin."""
    points = list(outline) if polygon_area(outline) >= 0 else list(outline)[::-1]
    lines = []
    for a, b in zip(points, points[1:] + points[:1]):
        length = distance(a, b)
        if length > EPSILON:
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            lines.append((a[0] - uy * margin, a[1] + ux * margin, ux, uy))
    result = []
    for (x0, y0, ux, uy), (x1, y1, vx, vy) in zip(lines[-1:] + lines[:-1], lines):
        turn = ux * vy - uy * vx
        if abs(turn) < 1e-6:
            result.append((x1, y1))
        else:
            way = ((x1 - x0) * vy - (y1 - y0) * vx) / turn
            result.append((x0 + ux * way, y0 + uy * way))
    return result


def rounded_rectangle(width, height, radius, steps=4):
    """Outline around the origin; radius 0 gives the four corners."""
    half_width, half_height = width / 2, height / 2
    radius = max(0.0, min(radius, half_width, half_height))
    if radius <= EPSILON:
        return [(-half_width, -half_height), (half_width, -half_height), (half_width, half_height), (-half_width, half_height)]
    points = []
    for center_x, center_y, start in ((half_width - radius, half_height - radius, 0.0),
                                      (-half_width + radius, half_height - radius, 90.0),
                                      (-half_width + radius, -half_height + radius, 180.0),
                                      (half_width - radius, -half_height + radius, 270.0)):
        for index in range(steps + 1):
            angle = math.radians(start + 90.0 * index / steps)
            points.append((center_x + radius * math.cos(angle), center_y + radius * math.sin(angle)))
    return points


def arc_through(start, middle, end, chord_error=0.01):
    """(polyline, radius, length) of the arc through three points."""
    (ax, ay), (bx, by), (cx, cy) = start, middle, end
    determinant = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(determinant) < 1e-12:
        return [start, end], math.inf, distance(start, end)
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / determinant
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / determinant
    radius = math.hypot(ax - ux, ay - uy)
    first = math.atan2(ay - uy, ax - ux)
    middle_turn = (math.atan2(by - uy, bx - ux) - first) % math.tau
    sweep = (math.atan2(cy - uy, cx - ux) - first) % math.tau
    if middle_turn > sweep:
        sweep -= math.tau
    step = 2 * math.acos(max(-1.0, min(1.0, 1 - min(chord_error, radius) / radius))) if radius > 0 else math.pi / 4
    count = max(2, int(math.ceil(abs(sweep) / max(step, 0.05))))
    points = [(ux + radius * math.cos(first + sweep * index / count), uy + radius * math.sin(first + sweep * index / count))
              for index in range(count + 1)]
    points[0], points[-1] = start, end
    return points, radius, abs(sweep) * radius


class Grid:
    """A bucket index for rectangles: which items may touch this box?"""

    def __init__(self, cell=2.0):
        self.cell = cell
        self.buckets = {}
        self.items = []

    def _cells(self, bounds):
        cell = self.cell
        for column in range(int(math.floor(bounds[0] / cell)), int(math.floor(bounds[2] / cell)) + 1):
            for row in range(int(math.floor(bounds[1] / cell)), int(math.floor(bounds[3] / cell)) + 1):
                yield column, row

    def add(self, bounds, item):
        index = len(self.items)
        self.items.append((bounds, item))
        for key in self._cells(bounds):
            self.buckets.setdefault(key, []).append(index)

    def add_segment(self, a, b, item, margin=0.0):
        """Index a long segment cell by cell instead of by its whole bounding box."""
        index = len(self.items)
        length = distance(a, b)
        self.items.append((grow((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), margin), item))
        steps = max(1, int(math.ceil(length / self.cell)))
        keys = set()
        for step in range(steps):
            t0, t1 = step / steps, (step + 1) / steps
            x0, y0 = a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0
            x1, y1 = a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1
            keys.update(self._cells(grow((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), margin)))
        for key in keys:
            self.buckets.setdefault(key, []).append(index)

    def query(self, bounds):
        """Items whose box overlaps the given box, each once."""
        seen = set()
        buckets = self.buckets
        for key in self._cells(bounds):
            for index in buckets.get(key, ()):
                if index not in seen:
                    seen.add(index)
                    box, item = self.items[index]
                    if bounds_overlap(box, bounds):
                        yield item


class RowFill:
    """Area covered by polygons, kept as covered X intervals on evenly spaced rows.

    A point query costs two binary searches, whatever the number of vertices, which makes it
    practical to ask "is there reference copper under this track?" thousands of times. The answer
    is exact along X and quantised to ``pitch`` along Y.
    """

    def __init__(self, pitch=0.1):
        self.pitch = pitch
        self.crossings = {}
        self.rows = {}
        self.polygons = 0

    def add(self, flat_points):
        """Add one closed polygon given as [x0, y0, x1, y1, ...]."""
        count = len(flat_points) // 2
        if count < 3:
            return
        pitch = self.pitch
        crossings = {}
        x0, y0 = flat_points[2 * count - 2], flat_points[2 * count - 1]
        for index in range(count):
            x1, y1 = flat_points[2 * index], flat_points[2 * index + 1]
            if y0 != y1:
                low, high = (y0, y1) if y0 < y1 else (y1, y0)
                first = math.ceil(low / pitch - 0.5)
                last = math.ceil(high / pitch - 0.5)
                if first < last:
                    slope = (x1 - x0) / (y1 - y0)
                    for row in range(first, last):
                        crossings.setdefault(row, []).append(x0 + ((row + 0.5) * pitch - y0) * slope)
            x0, y0 = x1, y1
        for row, values in crossings.items():
            values.sort()
            self.crossings.setdefault(row, []).extend(zip(values[0::2], values[1::2]))
        self.polygons += 1
        self.rows = {}

    def add_points(self, points):
        flat = []
        for x, y in points:
            flat.append(x)
            flat.append(y)
        self.add(flat)

    def _finish(self):
        for row, intervals in self.crossings.items():
            intervals.sort()
            starts, ends = [], []
            for start, end in intervals:
                if end - start <= EPSILON:
                    continue
                if ends and start <= ends[-1] + EPSILON:
                    if end > ends[-1]:
                        ends[-1] = end
                else:
                    starts.append(start)
                    ends.append(end)
            self.rows[row] = (starts, ends)

    def contains(self, x, y):
        if not self.rows and self.crossings:
            self._finish()
        intervals = self.rows.get(math.floor(y / self.pitch))
        if not intervals:
            return False
        index = bisect.bisect_right(intervals[0], x) - 1
        return index >= 0 and x <= intervals[1][index]

    def area(self):
        if not self.rows and self.crossings:
            self._finish()
        return sum(sum(ends) - sum(starts) for starts, ends in self.rows.values()) * self.pitch


def minimum_spanning_tree(points):
    """[(i, j, length)] of the tree that joins the points with the least total straight length."""
    count = len(points)
    if count < 2:
        return []
    inside = [False] * count
    best = [math.inf] * count
    parent = [0] * count
    inside[0] = True
    for index in range(1, count):
        best[index] = distance(points[0], points[index])
    edges = []
    for _ in range(count - 1):
        nearest, gap = -1, math.inf
        for index in range(count):
            if not inside[index] and best[index] < gap:
                nearest, gap = index, best[index]
        inside[nearest] = True
        edges.append((parent[nearest], nearest, gap))
        for index in range(count):
            if not inside[index]:
                candidate = distance(points[nearest], points[index])
                if candidate < best[index]:
                    best[index], parent[index] = candidate, nearest
    return edges
