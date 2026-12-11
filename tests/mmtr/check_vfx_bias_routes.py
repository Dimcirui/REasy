"""MH Wilds VFX_Transparent. Inspect actual route coverage and SampleBias after export.

Run under REasy with -I -B tests/mmtr/check_vfx_bias_routes.py --game GAME --work NEW_DIR
Requires the Wilds PAKs. Does not write into the game or require any private assets.
"""
import argparse
from collections import Counter
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

XYZ = "channel_pixel_output_sv_target0_xyz_float3_colour"
PINS = {c: f"channel_pixel_output_sv_target0_{c}_float_colour" for c in "xyzw"}


def make(v, count, vector):
    for i in range(count):
        v.add_texture(f"FX_{i}")
    v.add_parameter("FX_Bias", "float")
    v.mp.ensure_material_interface_nodes(v.project)
    g = v.project.graph
    ids = {node.properties["name"]:node for node in g.nodes
           if node.kind in ("material_parameter", "material_texture")}
    uv = g.add_node("texture_coordinates")
    for i in range(count):
        sample = g.add_node("sample_texture", properties=dict(dimension="texture2d", mode="bias"))
        tex = ids[f"FX_{i}"]
        for node, src, pin in [(tex,"texture_object","texture"), (tex,"sampler_object","sampler"),
                               (uv,"value","coordinates"), (ids["FX_Bias"],"value","mip_bias")]:
            g.connect(node.node_id, src, sample.node_id, pin)
        if i:
            plus = g.add_node("add", properties={"value_type":"float4"})
            g.connect(*prev, plus.node_id, "a")
            g.connect(sample.node_id, "rgba", plus.node_id, "b")
            prev = plus.node_id, "value"
        else:
            prev = sample.node_id, "rgba"
    scale = g.add_node("constant", properties={"value_type":"float","values":[4.]})
    for mask in ("x", "y", "z", "w", "xyz"):
        if mask == "xyz" and not vector:
            continue
        swizzle = g.add_node("swizzle", properties={"source_type":"float4", "mask":mask if count>1 or mask=="xyz" else "x"})
        g.connect(*prev, swizzle.node_id, "value")
        if mask == "w" and count == 1:
            one = g.add_node("constant", properties={"value_type":"float","values":[1.]})
            g.connect(one.node_id, "value", v.surface.node_id, PINS[mask])
        else:
            mul = g.add_node("multiply", properties={"value_type":"float3" if mask=="xyz" else "float"})
            g.connect(swizzle.node_id, "result", mul.node_id, "a")
            g.connect(scale.node_id, "value", mul.node_id, "b")
            g.connect(mul.node_id, "value", v.surface.node_id, XYZ if mask=="xyz" else PINS[mask])


def main():
    from PySide6.QtCore import QCoreApplication
    import check_material_project as t
    from file_handlers.mmtr.mmtr_file import MmtrFile
    from file_handlers.mmtr.surface_meaning import shader_bytes
    from file_handlers.sdf.dxc import disassemble_dxil
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    app = QCoreApplication([])
    root = t.extract(args.game, args.work)
    for count, vector in ((1,False), (1,True), (7,True)):
        v = t.Variant(root / t.VFX, root / t.VFX_MDF)
        make(v, count, vector)
        label = f"bias_{count}_{int(vector)}"
        folder = args.work / label / "natives" / "stm"
        mmtr, _ = v.export(folder / "materialshader/variation/test.mmtr.240906211", folder / "test.mdf2.45")
        doc = MmtrFile.from_path(mmtr, game="MHWilds").require_document()
        ps = doc.sdf.targets[2].programs[12].shader("pixel")
        used = [p for p, pin in {**PINS,"xyz":XYZ}.items() if (2,12,"pixel") in v.pin_routes(pin)]
        seen, dist = {}, Counter()
        def samples(shader):
            return len(re.findall(r"call [^@\n]*@dx\.op\.sampleBias\.", disassemble_dxil(shader_bytes(shader))))
        for target in doc.sdf.targets:
            for program in target.programs:
                for sh in program.shaders:
                    if sh.role != "pixel" or not sh.present or sh.binary_format != "dxbc-container":
                        continue
                    k = sh.offset, sh.size
                    if k in seen or b"DXIL" not in shader_bytes(sh):
                        continue
                    seen[k] = samples(sh)
                    if seen[k]:
                        dist[seen[k]] += 1
        print(label,"2:12", used,"SampleBias",samples(ps), "unique shaders with SampleBias",dict(dist))
        assert "xyz" in used and "x" not in used
        assert samples(ps) == (count if vector else 0)
        assert dist and set(dist).issubset({count, 2*count})
    print("route and sample checks passed")


if __name__ == "__main__":
    main()
