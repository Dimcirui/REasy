"""Document diagnostics. Does not allocate a device or play the effect."""
from __future__ import annotations

from .session import KINDS


def checked(document):
    from file_handlers.efx import materials
    from file_handlers.efx.codec import read_effect, write_effect
    from file_handlers.efx.structure import Structure
    from file_handlers.efx.validation import problems

    effect = document.effect
    locations, issues = {}, []
    for number, inner in enumerate(Structure(effect, document.rules, {}).effects):
        locations[id(inner)] = dict(effect=number)
        for kind in KINDS:
            for index, row in enumerate(getattr(inner, kind)):
                place = dict(effect=number, kind=kind, container=index, title=row.name)
                locations[id(row)] = place
                for at, item in enumerate(row.items):
                    loc = dict(**place, item=at, type=item.type)
                    locations[id(item)] = loc
                    extra = materials.extra_of(document.rules, item.type, materials.CURVE)
                    if extra:
                        parameters = len(item.extras.get(extra["name"], ()))
                        tracks = sum("name" not in prop for prop in item.extras.get("clip", ()))
                        if parameters != tracks:
                            issues.append(dict(level="warning", **loc,
                                               text=f"{tracks} material curves for {parameters} parameters"))
    issues.extend(dict(level=p.level, text=p.text, **locations.get(id(p.target), {})) for p in problems(effect))
    result = dict(version=effect.version, modified=document.modified, issues=issues)
    if not any(p["level"] == "error" for p in issues):
        data = write_effect(effect)
        try:
            stable = write_effect(read_effect(data, effect.version)) == data
            if not stable:
                issues.append(dict(level="error", text="Round trip changed the serialized bytes"))
        except Exception as error:
            stable = False
            issues.append(dict(level="error", text=f"Round trip failed: {error}"))
        result.update(bytes=len(data), roundtrip=stable)
    errors = sum(p["level"] == "error" for p in issues)
    return dict(**result, valid=not errors, errors=errors, warnings=len(issues) - errors)
