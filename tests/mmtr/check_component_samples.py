"""local-mhws: how many texture samples a pass gains when several output pins read one texture.

    .venv\\Scripts\\python.exe -I -B tests\\mmtr\\check_component_samples.py --game <MHWilds dir> --work <dir> [--pins xyzw]

On vfx_transparent, each of Target 0's component pins named in --pins (x, y, z, w) is multiplied by FX_MainMap.r, one
texture node for all of them. Prints the samples each pixel shader gains in the passes that write every one of those
pins. Shared upstream nodes cost one sample a place the pass writes Target 0 (some passes write it in two branches);
the script fails while a pass gains one per pin.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_SAMPLE = re.compile(r"call [^@]*@dx\.op\.sample\w*\.")


def pixel_samples(mmtr: Path) -> dict[tuple[int, int], int]:
    from file_handlers.mmtr.mmtr_file import MmtrFile
    from file_handlers.mmtr.surface_meaning import shader_bytes
    from file_handlers.sdf.dxc import disassemble_dxil
    document = MmtrFile.from_path(mmtr, game="MHWilds").require_document()
    blocks, routes = {}, {}
    for target in document.sdf.targets:
        for program in target.programs:
            for shader in program.shaders:
                if shader.role != "pixel" or not shader.present or shader.binary_format != "dxbc-container":
                    continue
                key = (shader.offset, shader.size)
                if key not in blocks:
                    data = shader_bytes(shader)
                    blocks[key] = len(_SAMPLE.findall(disassemble_dxil(data))) if b"DXIL" in data else None
                if blocks[key] is not None:
                    routes[(target.index, program.program_index)] = blocks[key]
    return routes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--pins", default="xyzw")
    args = parser.parse_args()
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication([])  # noqa: F841
    import check_material_project as base
    root = base.extract(args.game, args.work)
    variant = base.Variant(root / base.VFX, root / base.VFX_MDF)
    variant.add_texture("FX_MainMap")
    pins = {name: f"channel_pixel_output_sv_target0_{name}_float_colour" for name in args.pins}
    for pin in pins.values():
        variant.multiply(pin, "FX_MainMap.r")
    shared = set.intersection(*({(target, program) for target, program, *_ in variant.pin_routes(pin)}
                                for pin in pins.values()))
    out = args.work / "component_samples" / "natives" / "stm"
    mmtr, _ = variant.export(out / "materialshader" / "variation" / "components.mmtr.240906211",
                             out / "components.mdf2.45")
    before, after = pixel_samples(root / base.VFX), pixel_samples(mmtr)
    gained = sorted({after[key] - before[key] for key in shared if key in before and key in after})
    print(f"pins {args.pins}: {len(shared)} passes write all of them; samples gained per pass: {gained}")
    return 0 if gained and max(gained) < len(pins) else 1


if __name__ == "__main__":
    sys.exit(main())
