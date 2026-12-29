"""Impedance of a track or a differential pair from its cross-section, by a two-dimensional field solution.

Closed formulas exist for a pair over a plane, but not for the usual ways of building one: with ground
poured beside it on the same layer, or between two planes at unequal distances. So the electrostatic
problem is solved directly with the method of moments: the surfaces of the conductors are cut into short
strips, each with an unknown charge, and the charges are found that put every conductor at its voltage.

The planes and the surface of the board enter through image charges, so only the tracks and the ground
beside them need strips. With C the capacitance per length and C0 the same without dielectric,

    Z = 1 / (c * sqrt(C * C0))            er_eff = C / C0

Copper has its real thickness. Losses and the solder mask are left out; the mask lowers an outer pair by a few
percent. Checked against a finite difference solution (tests/test_impedance.py). Lengths in mm.
"""
from __future__ import annotations

import math
from functools import lru_cache

_C = 299792458.0
_E0 = 8.8541878128e-12
_SERIES_END = 1e-5                      # image charges weaker than this are left out


def _primitive(u, a):
    """Integral of ln(u^2 + a^2) du."""
    if a == 0.0:
        return 0.0 if u == 0.0 else 2.0 * u * (math.log(abs(u)) - 1.0)
    return u * math.log(u * u + a * a) - 2.0 * u + 2.0 * a * math.atan(u / a)


def _spaced(first, last, count):
    """Points from first to last, closer together at both ends, where the charge crowds."""
    middle, half = (first + last) / 2, (last - first) / 2
    return [middle - half * math.cos(math.pi * index / count) for index in range(count + 1)]


def _sides(x0, x1, thickness, across, upright):
    """The surface of a rectangular conductor as strips (x0, y0, x1, y1), horizontal or vertical."""
    xs, ys = _spaced(x0, x1, across), _spaced(0.0, thickness, upright)
    strips = [(a, 0.0, b, 0.0) for a, b in zip(xs, xs[1:])]
    strips += [(a, thickness, b, thickness) for a, b in zip(xs, xs[1:])]
    strips += [(x0, a, x0, b) for a, b in zip(ys, ys[1:])]
    strips += [(x1, a, x1, b) for a, b in zip(ys, ys[1:])]
    return strips


def _solve(matrix, right):
    """Gaussian elimination with row exchange; the system is small and dense."""
    size = len(right)
    rows = [list(row) + [value] for row, value in zip(matrix, right)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(rows[row][column]))
        rows[column], rows[pivot] = rows[pivot], rows[column]
        lead = rows[column]
        inverse = 1.0 / lead[column]
        for row in range(column + 1, size):
            factor = rows[row][column] * inverse
            if factor:
                current = rows[row]
                for index in range(column, size + 1):
                    current[index] -= factor * lead[index]
    answer = [0.0] * size
    for row in range(size - 1, -1, -1):
        total = rows[row][size] - sum(rows[row][index] * answer[index] for index in range(row + 1, size))
        answer[row] = total / rows[row][row]
    return answer


def _images_outer(height, epsilon):
    """Image charges for conductors on the surface of a board over one plane: [(sign of the source's y, shift, weight)]."""
    k = (epsilon - 1.0) / (epsilon + 1.0)
    images = [(1.0, 0.0, -1.0)]
    if k:
        images.append((-1.0, 0.0, k))
    weight, order = 1.0 - k * k, 1
    while abs(weight) > _SERIES_END:
        images.append((-1.0, -2.0 * order * height, weight))
        if not k:
            break
        weight *= -k
        order += 1
    return images


def _images_inner(below, above, reach):
    """Image charges between two planes: a row of them, alternating, without end; far ones cancel in pairs."""
    period = 2.0 * (below + above)
    count = max(2, math.ceil(reach / period) + 6)
    images = []
    for order in range(-count, count + 1):
        images.append((1.0, order * period, -1.0))
        images.append((-1.0, order * period - 2.0 * below, 1.0))
    return images


def _charge(strips, voltages, images, mirror, first_count):
    """Charge on the first strips when the conductors are at these voltages. ``mirror`` is -1 or +1 for a second half that
    carries the opposite or the same charge at -x, 0 when there is none."""
    factor = 1.0 / (4.0 * math.pi * _E0)
    matrix = []
    for x0, y0, x1, y1 in strips:
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        row = []
        for sx0, sy0, sx1, sy1 in strips:
            total = 0.0
            for side in ((1.0, 1.0), (-1.0, mirror)):
                if not side[1]:
                    continue
                left, right = side[0] * sx0, side[0] * sx1
                for sign, shift, weight in images:
                    if sy0 == sy1:              # a horizontal strip
                        away = y - (sign * sy0 + shift)
                        part = _primitive(right - x, away) - _primitive(left - x, away) if right > left else _primitive(left - x, away) - _primitive(right - x, away)
                    else:                       # a vertical one
                        low, high = sorted((sign * sy0 + shift, sign * sy1 + shift))
                        part = _primitive(high - y, left - x) - _primitive(low - y, left - x)
                    total += side[1] * weight * part
            row.append(factor * total)
        matrix.append(row)
    density = _solve(matrix, voltages)
    return sum(value * (abs(x1 - x0) + abs(y1 - y0)) for value, (x0, y0, x1, y1) in list(zip(density, strips))[:first_count])


@lru_cache(maxsize=512)
def cross_section(width, gap, ground_gap, thickness, below, epsilon, above=None, segments=10):
    """(impedance in ohm, effective permittivity) of a track, or of a pair when ``gap`` is given.

    width       of each track
    gap         between the tracks of a pair, None for a single track
    ground_gap  from the pair or track to ground copper on its own layer on both sides, None when there is none near
    below       insulation to the plane on one side
    above       insulation to the plane on the other side for an inner layer, None for an outer layer
    epsilon     relative permittivity of the insulation
    """
    if min(width, thickness, below) <= 0 or epsilon < 1 or (gap is not None and gap <= 0) or (ground_gap is not None and ground_gap <= 0) or (above is not None and above <= 0):
        raise ValueError("widths, gaps and heights must be positive and the permittivity at least 1")
    start = gap / 2 if gap is not None else -width / 2
    upright = 3
    strips = _sides(start, start + width, thickness, segments, upright)
    own = len(strips)
    voltages = [1.0] * own
    if ground_gap is not None:
        edge = start + width + ground_gap
        reach = max(4 * width, 6 * min(below, above or below), 6 * ground_gap)
        beside = [(edge, edge + reach)] if gap is not None else [(edge, edge + reach), (-edge - reach, -edge)]
        for x0, x1 in beside:
            strips += _sides(x0, x1, thickness, segments, upright)
        voltages += [0.0] * (len(strips) - own)
    mirror = -1.0 if gap is not None else 0.0
    if above is None:
        images, plain = _images_outer(below, epsilon), _images_outer(below, 1.0)
        capacitance = _charge(strips, voltages, images, mirror, own)
        empty = _charge(strips, voltages, plain, mirror, own) if epsilon > 1 else capacitance
        effective = capacitance / empty
    else:                                       # the copper is embedded: its thickness lies within the space between the planes
        images = _images_inner(below, above + thickness, 20 * (below + above))
        empty, effective = _charge(strips, voltages, images, mirror, own), epsilon
        capacitance = empty * epsilon
    single = 1.0 / (_C * math.sqrt(capacitance * empty))
    return (2.0 * single if gap is not None else single), effective


def pair_impedance(width_mm, gap_mm, height_mm, epsilon_r=4.3, copper_mm=0.035, ground_gap_mm=0.0, height_above_mm=0.0):
    """Differential impedance in ohm. 0 for ground_gap_mm or height_above_mm means there is none."""
    return cross_section(width_mm, gap_mm, ground_gap_mm or None, copper_mm, height_mm, epsilon_r, height_above_mm or None)[0]


def track_impedance(width_mm, height_mm, epsilon_r=4.3, copper_mm=0.035, ground_gap_mm=0.0, height_above_mm=0.0):
    """Impedance in ohm of a single track. 0 for ground_gap_mm or height_above_mm means there is none."""
    return cross_section(width_mm, None, ground_gap_mm or None, copper_mm, height_mm, epsilon_r, height_above_mm or None)[0]


def width_for(target, gap, ground_gap, thickness, below, epsilon, above=None):
    """The track width in mm that gives this impedance with everything else unchanged, or None outside 0.05 to 5 mm."""
    low, high = 0.05, 5.0
    value = lambda width: cross_section(round(width, 4), gap, ground_gap, thickness, below, epsilon, above, 6)[0]
    if value(low) < target or value(high) > target:
        return None
    for _ in range(14):
        middle = math.sqrt(low * high)
        if value(middle) > target:
            low = middle
        else:
            high = middle
    return math.sqrt(low * high)
