"""Build an actual MH Wilds Code node with read-only texture and sampler inputs."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def main():
    from PySide6.QtCore import QCoreApplication
    import check_material_project as base
    from file_handlers.sdf.shader_graph import ShaderGraphError
    from file_handlers.sdf.shader_graph_code import validate_code, parse_code_pins
    app = QCoreApplication([])
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    root = base.extract(args.game, args.work)
    v = base.Variant(root / base.VFX, root / base.VFX_MDF)
    v.add_texture("FX_MainMap")
    v.add_parameter("FX_Bias", "float")
    v.mp.ensure_material_interface_nodes(v.project)
    graph = v.project.graph
    tex = next(n for n in graph.nodes if n.kind == "material_texture" and n.properties["name"] == "FX_MainMap")
    bias = next(n for n in graph.nodes if n.kind == "material_parameter" and n.properties["name"] == "FX_Bias")
    uv = graph.add_node("texture_coordinates")
    props = dict(inputs=parse_code_pins("texture2d mapIn, sampler smp, float2 uv, float bias"),
                 outputs=parse_code_pins("float3 rgb"), body="rgb = mapIn.SampleBias(smp, uv, bias).rgb;")
    node = graph.add_node("code", properties=props)
    for source, pin, dest in ((tex, "texture_object", "mapIn"), (tex, "sampler_object", "smp"),
                              (uv, "value", "uv"), (bias, "value", "bias")):
        graph.connect(source.node_id, pin, node.node_id, dest)
    graph.connect(node.node_id, "rgb", v.surface.node_id, base.TARGET0_XYZ)
    folder = args.work / "code_resources" / "natives" / "stm"
    v.export(folder / "materialshader/variation/code.mmtr.240906211", folder / "code.mdf2.45")
    for bad in ({"outputs": parse_code_pins("texture2d bad")}, {"inputs": parse_code_pins("rw_texture2d bad")}):
        try:
            validate_code(props | bad)
        except ShaderGraphError:
            continue
        raise AssertionError(bad)
    print("Code SampleBias export OK. Resource outputs and writable inputs rejected.")


if __name__ == "__main__":
    main()
