# -*- coding: utf-8 -*-
"""Pure fixed-step support stations; caller supplies consistent length units."""
import math


def fixed_stations(length, offset, spacing):
    values = [float(value) for value in (length, offset, spacing)]
    if any(math.isnan(value) or math.isinf(value) for value in values):
        raise ValueError("Support layout requires finite dimensions.")
    length, offset, spacing = values
    if length <= 0 or offset < 0 or spacing <= 0:
        raise ValueError("Support length/spacing must be positive and offset nonnegative.")
    if length <= 2 * offset:
        return [length / 2]
    end = length - offset
    usable = end - offset
    count = int(math.floor(usable / spacing))
    if count > 100000:
        raise ValueError("Support spacing produces too many stations.")
    result = [offset + index * spacing for index in range(count + 1)]
    tolerance = max(1e-9, length * 1e-10)
    if end - result[-1] > tolerance:
        result.append(end)
    else:
        result[-1] = end
    return result
