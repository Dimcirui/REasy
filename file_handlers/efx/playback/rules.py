"""See docs/internals/efx-playback.md, Rules."""

from __future__ import annotations

import functools

lazy from file_handlers.layout_codec import load_table, merged

from ..borrowed import borrowed, has_cpu_wind, lender, mesh_emitter_slots, topped_up
from ..errors import EfxFormatError
from ..rules import DATA_DIRECTORY

_PARTS = ("options", "player", "seed", "spawn", "life", "formula", "sequence", "parts", "launch", "draws", "gpu",
          "chain", "notes", "fluids")
_BOUNDED = {"Spawn": ("burst", "interval", "delay"), "Life": ("appear", "keep", "vanish", "hold")}


@functools.cache
def playback_rules(version: int) -> dict:
    table = load_table(DATA_DIRECTORY, "playback", EfxFormatError)
    own = merged(table["families"], table["versions"][str(version)], _PARTS)
    if borrowed(version):
        own = topped_up(own, merged(table["families"], table["versions"][str(lender(version))], _PARTS))
    if version == 5571972:
        own["branch"] = own["branch"] | {"positioned": "ignoreParticleRotation"}
        own["collider"] = own["collider"] | {"bolt": "PtLightningColliderAction"}
        # Primitive master expressions set bit 11, while mesh expressions
        # set bit 7. Keep the borrowed DD2 tables untouched.
        draw = own["parts"]["draw"]
        own["parts"] = own["parts"] | {"draw": draw | {
            "primitive": draw["primitive"] | {"expressed": ["110", 11]}}}
        passes = dict(own["formula"]["passes"])
        from ..motion.turbulence import EMITTER, SLOTS
        passes[EMITTER + "Expression"] = {"owner": EMITTER, "slots": [
            ["float", "vortexelWindEmitter." + slot, key, 0, "item"] for slot, key in SLOTS.items()]}
        passes["MeshEmitterExpression"] = {"owner": "MeshEmitter", "slots": [
            [kind, slot, key, 0, "item"] for kind, slot, key in mesh_emitter_slots()]}
        passes["TypeRibbonParticleMaterialExpression"] = passes["TypeRibbonFollowMaterialExpression"] | {
            "owner": "TypeRibbonParticleMaterial"}
        for key, prefix in (("TypeRibbonParticleExpression", "ribbonBase"),
                            ("TypeRibbonLightweightExpression", "typeRibbonLightweight")):
            blend = [[kind, prefix + ".alphaRate" if prop == "alpha" else slot, prop, *rest]
                     for kind, slot, prop, *rest in passes["TypeRibbonFollowExpression"]["slots"]
                     if kind == "float" and prop in ("rate", "alpha", "intensity")]
            passes[key] = passes[key] | {"slots": passes[key]["slots"] + blend}
        # Wilds reads the composed transform delta at the point of evaluation.
        # Spawn is evaluated before compose, Life and UV normally after it.
        variables = own["formula"]["variables"] | {"EM_SPEED": "emitter_speed"}
        own["formula"] = own["formula"] | {"passes": passes, "variables": variables}
        # EmitCS_Phase1WithVortexel stores one random scalar and two zero counters
        # after Noise, before the RGB life envelopes, even for a zero rate range.
        own["chain"] = own["chain"] | {
            "PtVortexelWind": {"part": "saved", "terms": [[1]]},
            "PtVortexelPhysics": {"part": "local", "terms": [[9], [3, "reverseRandom"]]},
            "PtVortexelPhysicsSimple": {"part": "local", "terms": [[2]]},
            "PtVortexelSnap": {"part": "local", "terms": []}}
        own["limits"] = [rule | {"device": True} if rule["item"] == "PtVortexelSnap" else rule
                         for rule in own["limits"]]
        if has_cpu_wind():
            wind = {"owner": "PtVortexelWind", "slots": [
                ["float", "ptVortexelWind.transitionRate", "rate", 0, "item"],
                ["float", "ptVortexelWind.transitionRateRange", "rate", 1, "item"],
                ["float", "ptVortexelWind.transitionThreshold", "threshold", 0, "item"],
                ["float", "ptVortexelWind.maxSpeed", "cap", 0, "item"]]}
            passes = own["formula"]["passes"] | {"PtVortexelWindExpression": wind}
            own["formula"] = own["formula"] | {"passes": passes}
    # Borrow the binary layout without losing the actual game for expression semantics.
    return own | {"version": lender(version), "formula": own["formula"] | {"effect_version": version}}


@functools.cache
def bounded(version: int, kind: str) -> frozenset[str]:
    if kind not in _BOUNDED:
        return frozenset()
    part = playback_rules(version)[kind.lower()]
    pairs = _BOUNDED[kind] + (("loops",) if "bounds" in part else ())
    return frozenset(name for pair in pairs for name in part[pair])
