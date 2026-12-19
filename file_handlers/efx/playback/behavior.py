"""Shared data access for the opt-in PtBehavior previews."""


def property_values(properties):
    """Convert named script values to scalars and component tuples, keeping object/array member names."""
    result = {}
    for row in properties:
        if "members" in row:
            value = property_values(row["members"])
        else:
            parts = [v for k, v in row.items() if k not in ("type", "name", "typeName")]
            value = parts[0] if len(parts) == 1 else tuple(parts)
        result[row["name"]] = value
    return result


def collect(play, attr):
    result = []
    for run in play:
        for instance in getattr(run.emitter, attr):
            instance.update(run)
            result.extend(instance.rows.values())
    return result


def distance_fade(distance, start, end):
    """Approximate the distance or angular envelope in Wilds camera scripts."""
    if start == end:
        return float(distance <= start)
    return max(0., min(1., (end - distance) / (end - start)))
