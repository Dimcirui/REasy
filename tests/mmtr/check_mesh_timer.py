"""Exercise MH Wilds TypeMesh material bytes, without game assets or a GPU."""
from pathlib import Path
from types import SimpleNamespace as NS
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from file_handlers.efx.playback.formula import Readings
from file_handlers.efx.playback.generator import Generator
from file_handlers.efx.playback.materials import Materials
from file_handlers.efx.playback.rules import playback_rules
from file_handlers.efx.schema import name_hash


def check(particle_clip, births):
    rules = playback_rules(5571972)
    formula, rule = rules["formula"], rules["parts"]["draw"]["material"]
    timer = name_hash("TIMER")
    solver = {"solverType": 0, "variables": [{"identifier": 2, "value": 0.0, "hashID": timer}],
              "tokens": [{"type": 4, "value": timer}]}
    entry = {"operator": 4, "type": 0, "hashID": 42, "index": 2, "isRangeResult": 0, "solver": solver}
    row = {"index": 0, "hash": 42, "type": 1, "saturate": 0, "value": [1., 1., 0., 0.]}
    fields = {"TypeMesh": {"parameters": [row]},
              "TypeMeshExpression": {"variadicParameterExpressions": [entry]}}
    parameter = NS(component_count=4, param_rel_offset=0, parameter=(1., 1., 0., 0.), ascii_hash=42)
    material = NS(header=NS(params_size=16), parameters=[parameter])
    m = Materials(fields, rule, len(births), rules["version"], material,
                  (particle_clip, False, False, True, False), dict.fromkeys(rule["legacy"].values(), False), formula)
    seeds = NS(seed=8, state=17)
    reads = Readings(formula, 8, Generator(17), {}, 0, True)
    frames = {}
    motion = NS(engine=NS(record=lambda i: {"frame": frames[i]}))
    for tick in range(12):
        m.solve(reads, tick == 0)
        m.start(tick == 0, 1/60, seeds)
        output = []
        for slot, birth in enumerate(births):
            if tick < birth:
                continue
            frames[slot] = tick - birth + int(birth != 0)
            m.update(slot, tick == birth, 0., 1/60, seeds, slot, motion)
            raw = m.state.compose([slot], [0], 0., None)
            output.append(struct.unpack_from("<f", raw, 8)[0])
        expected = [tick - b + 1 for b in births if b <= tick]
        assert output == expected, (tick, output, expected)
        if tick == 8:
            print("clip flag", particle_clip, "births", births, "frame 8 material", output)


if __name__ == "__main__":
    for flag in (False, True):
        for starts in ((0,), (0, 4, 8), (3,)):
            check(flag, starts)
