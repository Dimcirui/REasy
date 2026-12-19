"""See docs/internals/efx-motion.md, Engine."""

from __future__ import annotations

import copy
import functools

lazy import numpy as np

lazy from file_handlers.engine_math import camera_view
lazy from file_handlers.layout_codec import load_table, merged

from ..borrowed import lender, own_packs
from ..errors import EfxFormatError
from ..rules import DATA_DIRECTORY
from ..schema import name_hash

_PARTS = ("constants", "doubles", "options", "steps", "types", "engine")


@functools.cache
def motion_rules(version: int) -> dict | None:
    table = load_table(DATA_DIRECTORY, "motion", EfxFormatError)
    family = table["versions"].get(str(lender(version)))
    return None if family is None else own_packs(version, merged(table["families"], family, _PARTS))


@functools.cache
def gpu_rules(version: int) -> dict | None:
    table = load_table(DATA_DIRECTORY, "gpu_motion", EfxFormatError)
    family = table["versions"].get(str(lender(version)))
    return None if family is None else own_packs(version, merged(table["families"], family, ()))


class Staged:
    def __init__(self, rules: dict, effect, camera: np.ndarray | None = None, device=None, resources=None,
                 mirror: bool = False, partners: dict | None = None, world: float | None = None, solid=None,
                 uvs=None, view=None, mesh=None, wind=(0.0, 0.0, 0.0), stable_slots=False, collision_stencil=0):
        self.rules, self.version, self.device, self.resources, self.uvs = rules, effect.version, device, resources, uvs
        # A borrowed effect plays in the lender's version, with the borrower's shader packs.
        own = rules.get("borrower", effect.version)
        self.gpu = gpu_rules(own)
        if (stable_slots or collision_stencil) and own == 5571972 and self.gpu is not None:
            # Keep the option with the packed emitter so Stage replay and the
            # timeline use the same allocation policy, without changing cached rules.
            device = self.gpu["device"]
            self.gpu = self.gpu | {"device": device | {"stable_slots": stable_slots,
                                                      "depth": device["depth"] | {"surface": collision_stencil}}}
        self.view, self.mesh = view, mesh
        self.wind = wind
        self.wind_field = None
        self.collider_field = None
        self.mirror, self.partners, self.world, self.solid = mirror, {} if partners is None else partners, world, solid
        self.parameters = {name_hash(parameter.name): (parameter.values.get("value", 0.0), tuple(
            parameter.values.get(f"color.{part}", 0) for part in "rgba")) for parameter in effect.extern_parameters}
        self.camera = None if camera is None else tuple(
            tuple(float(value) for value in np.asarray(matrix, np.float32).reshape(16))
            for matrix in (camera, camera_view(camera)))
        self.prioritized = any(item.type == rules["draw"]["priority"]["owner"] for emitter in effect.emitters
                               for item in emitter.items)

    @functools.cached_property
    def flat(self) -> Staged:
        staged, flat = copy.copy(self), self.rules["flat"]
        staged.rules = self.rules | flat | {"steps": {name: self.rules["steps"][name] for name in flat["shared"]}
                                            | flat["steps"]}
        return staged

    def with_parameters(self, held: dict[int, dict]) -> Staged:
        staged = copy.copy(self)
        staged.__dict__.pop("flat", None)
        staged.parameters = {key: (values.get("value", 0.0), tuple(values.get(f"color.{c}", 0) for c in "rgba"))
                             for key, values in held.items()}
        return staged
