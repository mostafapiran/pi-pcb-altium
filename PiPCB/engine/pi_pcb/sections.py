"""The cross-section around a track, read off the board: its partner, the ground beside it, the planes above and below."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from . import geometry, impedance

_PARALLEL = 0.17                        # sine of about 10 degrees
_USUAL_EPSILON = 4.3                    # FR-4, where the stackup names no permittivity


@dataclass(frozen=True)
class Section:
    """One way a line is built. Lengths in mm."""
    layer: str
    width: float
    gap: Optional[float]                # to the other half of a pair
    ground_gap: Optional[float]         # to ground poured on the same layer
    sides: int                          # on how many sides that ground stands: 0, 1 or 2
    below: float                        # insulation to the nearer plane
    above: Optional[float]              # insulation to the plane on the other side; None on an outer layer
    epsilon: float
    thickness: float

    def impedance(self):
        bare = impedance.cross_section(self.width, self.gap, None, self.thickness, self.below, self.epsilon, self.above)[0]
        if not self.sides:
            return bare
        both = impedance.cross_section(self.width, self.gap, self.ground_gap, self.thickness, self.below, self.epsilon, self.above)[0]
        return both if self.sides == 2 else (both + bare) / 2

    def width_for(self, target):
        """The width that would give this impedance with the same gaps, or None when no usual width does."""
        beside = self.ground_gap if self.sides == 2 else None
        return impedance.width_for(target, self.gap, beside, self.thickness, self.below, self.epsilon, self.above)


def has_stackup(board):
    """Does the file say how far the copper layers are apart?"""
    layers = board.copper_layers
    return len(layers) >= 2 and all(insulation(board, first, second) for first, second in zip(layers, layers[1:]))


def insulation(board, layer, other):
    """(distance in mm, relative permittivity) between two copper layers, or None when the stackup does not say."""
    names = [item.name for item in board.stackup]
    if layer not in names or other not in names:
        return None
    first, last = sorted((names.index(layer), names.index(other)))
    between = board.stackup[first + 1:last]
    distance = sum(item.thickness or 0.0 for item in between)
    filling = [(item.thickness, item.epsilon_r or _USUAL_EPSILON) for item in between if item.thickness and item.kind != "copper"]
    if distance <= 0 or not filling:
        return None
    return distance, sum(thickness * epsilon for thickness, epsilon in filling) / sum(thickness for thickness, _ in filling)


def _plane(context, layer, step, x, y):
    """(distance, permittivity) to the nearest poured plane at a point, going up (-1) or down (+1) through the layers."""
    board, names = context.board, context.board.copper_layers
    index = names.index(layer) + step
    while 0 <= index < len(names):
        if context.reference_fill(names[index]).contains(x, y):
            return insulation(board, layer, names[index])
        index += step
    return None


def _ground_beside(fill, x, y, nx, ny, start, limit):
    """How far from the edge of a track poured ground begins in one direction, or None within the limit."""
    gap = 0.05
    while gap <= limit:
        if fill.contains(x + nx * (start + gap), y + ny * (start + gap)):
            return gap
        gap += 0.05
    return None


def along(context, net, partner=None, step=0.5):
    """{Section: length in mm} of a net where it runs over a plane, and beside its partner when it has one."""
    board = context.board
    found = {}
    halves = geometry.Grid(1.0)
    for track in board.tracks_by_net.get(partner, ()) if partner else ():
        for a, b in track.segments:
            halves.add_segment(a, b, (track.layer, a, b, track.width), track.width / 2)
    for track in board.tracks_by_net.get(net, ()):
        if track.layer not in board.copper_layers:
            continue
        ground = context.reference_fill(track.layer)
        outer = board.is_outer(track.layer)
        for a, b in track.segments:
            length = geometry.distance(a, b)
            if length < 0.05:
                continue
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            count = max(1, round(length / step))
            for index in range(count):
                share = (index + 0.5) / count
                x, y = a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share
                planes = [plane for plane in (_plane(context, track.layer, -1, x, y), _plane(context, track.layer, 1, x, y)) if plane]
                if not planes:
                    continue                    # no return path here: SIG-03 speaks of that
                planes.sort()
                below, epsilon = planes[0]
                above = None if outer else planes[1][0] if len(planes) > 1 else 10 * below
                if len(planes) > 1:
                    epsilon = (planes[0][1] + planes[1][1]) / 2
                nx, ny, gap, other = -uy, ux, None, track.width
                if partner:
                    near = _partner(halves, track, x, y, ux, uy)
                    if near is None:
                        continue
                    gap, nx, ny, other = near
                limit = min(1.5, max(0.6, 2.5 * below))
                ground_gaps = [_ground_beside(ground, x, y, -nx, -ny, track.width / 2, limit)]
                away = track.width / 2 + (gap + other if partner else 0.0)
                ground_gaps.append(_ground_beside(ground, x, y, nx, ny, away, limit))
                near_ground = [value for value in ground_gaps if value is not None]
                section = Section(track.layer, round(track.width, 3), round(gap, 2) if gap is not None else None,
                                  round(sum(near_ground) / len(near_ground), 1) or 0.05 if near_ground else None, len(near_ground),
                                  round(below, 3), round(above, 3) if above else None, round(epsilon, 2), round(board.copper_thickness(track.layer), 4))
                found[section] = found.get(section, 0.0) + length / count
    return found


def _partner(halves, track, x, y, ux, uy):
    """(gap, direction to it, its width) of the other half of a pair at a point, when it runs alongside."""
    reach = min(1.5, 5 * track.width) + track.width
    best = None
    for layer, a, b, width in halves.query((x - reach, y - reach, x + reach, y + reach)):
        length = geometry.distance(a, b)
        if layer != track.layer or length < 0.05 or abs((b[0] - a[0]) * uy - (b[1] - a[1]) * ux) > _PARALLEL * length:
            continue
        distance, px, py, share = geometry.closest_on_segment(x, y, *a, *b)
        gap = distance - (track.width + width) / 2
        if not 0.02 < gap <= min(1.5, 5 * track.width) or not 0.0 < share < 1.0:
            continue
        if best is None or gap < best[0]:
            best = (gap, (px - x) / distance, (py - y) / distance, width)
    return best


def typical(found, share=0.8, most=5):
    """The sections that make up most of a line's length, the commonest first, and the impedance averaged over them."""
    total = sum(found.values())
    chosen, covered = [], 0.0
    for section, length in sorted(found.items(), key=lambda item: -item[1]):
        chosen.append((section, length))
        covered += length
        if covered >= share * total or len(chosen) >= most:
            break
    average = sum(section.impedance() * length for section, length in chosen) / covered
    return chosen, average, total


def is_plausible(value):
    return value is not None and math.isfinite(value) and 5 < value < 400
