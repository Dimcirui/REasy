"""Checks for MMTR material projects on MH Wilds templates: what each pass declares, the template ID, and a project on
an exported master.

    .venv/Scripts/python.exe -I -B tests/mmtr/check_material_project.py --game <MonsterHunterWilds> --work <dir>
        [--only resources,template_id,round_trip,limits]

Reads the game's paks (vfx_transparent, base_equip_nomultiblend and an MDF material of each) into <work>/game, writes
the variants under <work>/out and prints PASS / FAIL per check; the exit code is the number of failed checks.

resources    vfx_transparent + 7 textures + 2 float4; FX_MainMap multiplies Target 0.xyz, FX_DissolveMap Target 0.w.
             Each pass declares (dx.resources, so PSV0) and binds (record SRV table) a new texture only where its code
             reads it; every other declaration equals the vanilla pass's. The vanilla MDF texture no pass reads
             (NoiseMap) stays in the exported MDF.
template_id  base_equip_nomultiblend + 1 texture + 1 float4: no shader compares the old template ID; every compare of it
             (icmp eq and icmp ne) now names the ID of the exported MDF material.
round_trip   the exported vfx master as the base of a new project: the unconnected slots come back, FX_MaskMap typed and
             multiplied into Target 2.xyz, one texture and one parameter added; the first export's edits stay as they
             were. The exported equip master likewise, with its template ID updated again.
Every export: each stage of each pass has texture registers t0..tn-1 without a gap (the game crashes on one).
limits       (not run by default) 7 textures + 16 float4, then 64 textures + 256 float4, all read by one pass.
"""
import argparse
import dataclasses
import glob
import os
import re
import sys
import time
from pathlib import Path
from uuid import uuid4

REASY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REASY))

VFX = "natives/stm/materialshader/variation/vfx_transparent.mmtr.240906211"
VFX_MDF = "natives/stm/art/vfx/mesh/common/other/null/11_cm_null_00.mdf2.45"
EQUIP = "natives/stm/materialshader/variation/base_equip_nomultiblend.mmtr.240906211"
EQUIP_MDF = "natives/stm/art/model/character/ch02/001/000/1/ch02_001_0001.mdf2.45"
NULL_TEXTURE = "systems/rendering/NullBlack.tex"
SEVEN = ("FX_MainMap", "FX_MaskMap", "FX_BlendMap", "FX_Distort1Map", "FX_Distort2Map", "FX_WeightMap",
         "FX_DissolveMap")
TARGET0_XYZ = "channel_pixel_output_sv_target0_xyz_float3_colour"
TARGET0_W = "channel_pixel_output_sv_target0_w_float_colour"
TARGET2_XYZ = "channel_pixel_output_sv_target2_xyz_float3_colour"

_NODE = re.compile(r"^!(\d+) = (?:distinct )?!\{(.*)\}$", re.M)
_ENTRY = re.compile(r'i32 (\d+), .*? undef, !"[^"]*", i32 (\d+), i32 (\d+),')
_HANDLE = re.compile(r"@dx\.op\.createHandle\(i32 57, i8 0, i32 (\d+),")
_BINDING = re.compile(r"@dx\.op\.createHandleFromBinding\(i32 217, %dx\.types\.ResBind \{ i32 (\d+), i32 (-?\d+), "
                      r"i32 (\d+), i8 0 \}")
_ICMP = re.compile(r"icmp (?:eq|ne) i32 %[\w.]+, (\d+)\b")
_STAGE_BIT = {"vertex": 0, "hull": 1, "domain": 2, "geometry": 3, "pixel": 4, "compute": 5}


def extract(game: Path, work: Path) -> Path:
    root = work / "game"
    wanted = [p for p in (VFX, VFX_MDF, EQUIP, EQUIP_MDF) if not (root / p).is_file()]
    if wanted:
        from file_handlers.pak.reader import CachedPakReader
        paks = sorted(glob.glob(str(game / "re_chunk_*.pak"))) + sorted(glob.glob(str(game / "dlc" / "re_dlc_*.pak")))
        missing = []
        CachedPakReader.from_paks(paks, game="mhwilds").extract_files_to(str(root), wanted, missing)
        if missing:
            raise SystemExit(f"not in the paks: {missing}")
    return root


def read_mdf(path):
    from file_handlers.mdf.mdf_file import MdfFile
    mdf = MdfFile()
    mdf.read(Path(path).read_bytes(), str(path))
    return mdf


def template_id(material) -> int:
    components = sum(max(1, int(f.component_count)) for f in material.parameters)
    return len(material.gpu_buffers) << 18 | len(material.textures) << 10 | components


def resource_path(path: Path) -> str:
    p = path.as_posix()
    rel = p[p.lower().index("/natives/stm/") + len("/natives/stm/"):]
    return rel[:rel.lower().index(".mmtr") + len(".mmtr")]


class Variant:
    """A material project on (mmtr, mdf material 0), edited and exported."""

    def __init__(self, mmtr: Path, mdf: Path, material: int = 0, game: str = "MHWilds"):
        from file_handlers.mmtr.mmtr_file import MmtrFile
        from file_handlers.mmtr.material_context import bind_material_instance
        from file_handlers.mmtr import material_project as mp
        self.mp, self.mmtr, self.mdf, self.material = mp, mmtr, mdf, material
        self.document = bind_material_instance(MmtrFile.from_path(mmtr, game=game).require_document(),
                                               read_mdf(mdf).materials[material])
        self.project = mp.new_material_project(self.document)
        self.project.prepare_semantics()
        graph = self.project.graph
        self.master = next(n for n in graph.nodes if n.kind == "re_engine_recovered_master_material")
        self.surface = next(n for n in graph.nodes if n.kind == "material_surface")

    def pin_routes(self, pin: str) -> set:
        record = next(r for r in self.master.properties["output_pins"] if r["pin"] == pin)
        return {tuple(int(x) if x.isdigit() else x for x in name.split(":")) for name in record.get("routes", ())}

    def add_texture(self, name):
        self.project.textures.append(self.mp.MaterialTextureDefinition(
            texture_id=uuid4().hex, name=name, role="color", dimension="texture2d", default_path=NULL_TEXTURE))

    def add_parameter(self, name, value_type="float4"):
        width = {"float": 1, "float2": 2, "float3": 3, "float4": 4}[value_type]
        self.project.parameters.append(self.mp.MaterialParameterDefinition(
            parameter_id=uuid4().hex, name=name, value_type=value_type, default=(0.0,) * width))

    def _texture(self, name):
        graph = self.project.graph
        node = next(n for n in graph.nodes if n.kind == "material_texture" and n.properties.get("name") == name)
        if node.properties.get("dimension") is None:
            # A slot no pass read comes back without a dimension; the texture inspector gives it one.
            index = next(i for i, d in enumerate(self.project.textures)
                         if d.texture_id == node.properties["texture_id"])
            self.project.textures[index] = dataclasses.replace(self.project.textures[index], dimension="texture2d",
                                                               role="color")
            node.properties["dimension"] = "texture2d"
        if not any(l.target_node == node.node_id and l.target_pin == "coordinates" for l in graph.links):
            uv = graph.add_node("texture_coordinates")
            graph.connect(uv.node_id, "value", node.node_id, "coordinates")
        return node

    def multiply(self, pin: str, *items: str):
        """The surface channel ``pin`` becomes the master's value times each ``TEXTURE.rgb`` / ``PARAMETER.xyz``, as a
        balanced product (a chain nests one bracket per node in the generated HLSL, and DXC stops at 256)."""
        self.mp.ensure_material_interface_nodes(self.project)
        graph = self.project.graph
        value_type = next(r for r in self.master.properties["output_pins"] if r["pin"] == pin)["value_type"]
        values = [(self.master.node_id, pin)]
        for item in items:
            name, _, components = item.partition(".")
            if any(n.kind == "material_texture" and n.properties.get("name") == name for n in graph.nodes):
                values.append((self._texture(name).node_id, components))
                continue
            parameter = next(n for n in graph.nodes
                             if n.kind == "material_parameter" and n.properties.get("name") == name)
            swizzle = graph.add_node("swizzle", properties={"source_type": parameter.properties["value_type"],
                                                            "mask": components})
            graph.connect(parameter.node_id, "value", swizzle.node_id, "value")
            values.append((swizzle.node_id, "result"))
        while len(values) > 1:
            paired = []
            for left, right in zip(values[::2], values[1::2]):
                node = graph.add_node("multiply", properties={"value_type": value_type})
                graph.connect(*left, node.node_id, "a")
                graph.connect(*right, node.node_id, "b")
                paired.append((node.node_id, "value"))
            values = paired + values[len(values) - len(values) % 2:]
        graph.connect(*values[0], self.surface.node_id, pin)

    def export(self, out_mmtr: Path, out_mdf: Path):
        from file_handlers.mmtr.material_variant import create_material_variant_artifacts, write_material_variant
        self.mp.ensure_material_interface_nodes(self.project)
        started = time.time()
        build = self.mp.build_material_project(self.project, self.document)
        out_mmtr.parent.mkdir(parents=True, exist_ok=True)
        out_mdf.parent.mkdir(parents=True, exist_ok=True)
        artifacts = create_material_variant_artifacts(
            self.document, build, self.project, mdf_source_data=self.mdf.read_bytes(), mdf_source_path=str(self.mdf),
            target_mmtr_path=str(out_mmtr), target_mdf_path=str(out_mdf), mmtr_resource_path=resource_path(out_mmtr),
            material_indices=(self.material,))
        write_material_variant(artifacts, target_mmtr_path=str(out_mmtr), target_mdf_path=str(out_mdf),
                               project_path=str(out_mdf) + ".reasy_material.json")
        print(f"   built {out_mmtr.name}: {len(build.replacements)} routes, {build.compiled_contracts} compiled, "
              f"{time.time() - started:.0f}s", flush=True)
        return out_mmtr, out_mdf


def _declared_srvs(text):
    nodes = {int(m[1]): m[2] for m in _NODE.finditer(text)}
    named = re.search(r"^!dx\.resources = !\{!(\d+)\}", text, re.M)
    if not named:
        return []
    lists = [x.strip() for x in nodes[int(named[1])].split(",")]
    if lists[0] == "null":
        return []
    rows = []
    for ref in nodes[int(lists[0][1:])].split(","):
        entry = _ENTRY.match(nodes[int(ref.strip()[1:])])
        rows.append((int(entry[1]), int(entry[2]), int(entry[3])))
    return rows


def audit(mmtr: Path, game: str = "MHWilds") -> dict:
    """{(target, program, role): (declared SRV names, names it creates a handle for, record SRV table names,
    template-ID-like compare literals)} for every DXIL shader route."""
    from file_handlers.mmtr.mmtr_file import MmtrFile
    from file_handlers.mmtr.surface_meaning import shader_bytes
    from file_handlers.sdf.dxc import disassemble_dxil
    from file_handlers.sdf.shader_graph import ShaderContract
    document = MmtrFile.from_path(mmtr, game=game).require_document()
    blocks, routes = {}, {}
    for target in document.sdf.targets:
        for program in target.programs:
            for shader in program.shaders:
                if not shader.present or shader.binary_format != "dxbc-container" or shader.reflection is None:
                    continue
                key = (shader.offset, shader.size)
                if key not in blocks:
                    data = shader_bytes(shader)
                    if b"DXIL" not in data:
                        blocks[key] = None
                        continue
                    text = disassemble_dxil(data)
                    names = {(r.register_space, r.bind_point): r.name
                             for r in ShaderContract.from_shader(shader.reflection).resources if r.register_class == "t"}
                    declared = _declared_srvs(text)
                    used = {int(x) for x in _HANDLE.findall(text)}
                    for low, high, space in _BINDING.findall(text):
                        top = int(high) if int(high) >= 0 else 1 << 30
                        used |= {i for i, s, b in declared if s == int(space) and int(low) <= b <= top}
                    blocks[key] = (frozenset(names.get((s, b), f"t{b},space{s}") for i, s, b in declared),
                                   frozenset(names.get((s, b), f"t{b},space{s}") for i, s, b in declared if i in used),
                                   tuple(int(x) for x in _ICMP.findall(text) if int(x) >= 1024))
                if blocks[key] is None:
                    continue
                bit = _STAGE_BIT.get(shader.role, 0)
                table = frozenset(r.name for r, b in zip(program.shader_resources, program.bindings[2])
                                  if b.stage_mask >> bit & 1)
                routes[(target.index, program.program_index, shader.role)] = (*blocks[key][:2], table, blocks[key][2])
    return routes


class Checks:
    def __init__(self):
        self.failed = []

    def expect(self, name, ok, detail=""):
        print(f"   {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""), flush=True)
        if not ok:
            self.failed.append(name)


def register_holes(mmtr: Path, game: str = "MHWilds") -> list:
    """Programs with a stage whose texture registers are not t0..tn-1. MH Wilds copies a pass's texture descriptors by
    register up to the declared count, so a register skipped below a declared one is a null it dereferences
    (MonsterHunterWilds.exe+0xac4d713)."""
    from file_handlers.mmtr.mmtr_file import MmtrFile
    from file_handlers.sdf.models import STAGE_KEYS
    holes = []
    for target in MmtrFile.from_path(mmtr, game=game).require_document().sdf.targets:
        for program in target.programs:
            srvs = [b for group in program.bindings for b in group if b.resource_kind == "shader_resource"]
            for index, stage in enumerate(STAGE_KEYS):
                slots = sorted(b.bind_slots[index] for b in srvs if stage in b.active_stages)
                if slots != list(range(len(slots))):
                    holes.append(f"{program.program_index} {program.name} {stage} t{slots}")
    return holes


def check_registers(c: Checks, label, mmtr: Path):
    holes = register_holes(mmtr)
    c.expect(f"{label}: every pass's texture registers run from t0 without a gap", not holes,
             f"{len(holes)} stages, e.g. " + "; ".join(holes[:3]))


def declared_where(routes, name):
    return {key for key, (declared, *_rest) in routes.items() if name in declared}


def check_new_textures(c: Checks, label, base_routes, routes, expected: dict, absent=()):
    """``expected``: texture -> the pixel routes whose code reads it. Every other declaration equals the base's."""
    for name, wanted in expected.items():
        where = declared_where(routes, name)
        c.expect(f"{label}: {name} declared exactly in the {len(wanted)} routes whose code reads it",
                 where == wanted, f"declared in {len(where)}, {len(where - wanted)} extra, {len(wanted - where)} missing")
        read = {k for k, (_d, used, *_r) in routes.items() if name in used}
        bound = {k for k, (_d, _u, table, _l) in routes.items() if name in table}
        c.expect(f"{label}: {name} read and in the record SRV table wherever declared", read == where == bound,
                 f"read {len(read)}, bound {len(bound)}")
    for name in absent:
        c.expect(f"{label}: {name} (unconnected) declared nowhere", not declared_where(routes, name))
    differing = [k for k, (declared, *_r) in routes.items()
                 if k in base_routes and declared - set(expected) != base_routes[k][0]]
    c.expect(f"{label}: every other declaration equals the base's", not differing, f"{len(differing)} routes differ")


def check_resources(c, game, out):
    print("resources", flush=True)
    variant = Variant(game / VFX, game / VFX_MDF)
    for name in SEVEN:
        variant.add_texture(name)
    variant.add_parameter("FX_Main_ST")
    variant.add_parameter("FX_Mask_ST")
    variant.multiply(TARGET0_XYZ, "FX_MainMap.rgb")
    variant.multiply(TARGET0_W, "FX_DissolveMap.r")
    mmtr, mdf = variant.export(out / "vfx/natives/STM/MaterialShader/Variation/EFCheck.mmtr.240906211",
                               out / "vfx/natives/STM/Art/check/efcheck.mdf2.45")
    vanilla, routes = audit(game / VFX), audit(mmtr)
    check_registers(c, "vfx", mmtr)
    check_new_textures(c, "vfx", vanilla, routes, {"FX_MainMap": variant.pin_routes(TARGET0_XYZ),
                                                   "FX_DissolveMap": variant.pin_routes(TARGET0_W)},
                       absent=[n for n in SEVEN if n not in ("FX_MainMap", "FX_DissolveMap")])
    source = [t.tex_type for t in read_mdf(game / VFX_MDF).materials[0].textures]
    exported = [t.tex_type for t in read_mdf(mdf).materials[0].textures]
    c.expect("vfx: the MDF keeps every vanilla texture in order, the new ones appended",
             exported == source + list(SEVEN), str(exported))
    return variant, mmtr, mdf, routes


def check_template_id(c, game, out, base=None):
    print("template_id" if base is None else "template_id (on the exported master)", flush=True)
    mmtr, mdf = base or (game / EQUIP, game / EQUIP_MDF)
    old = template_id(read_mdf(mdf).materials[0])
    variant = Variant(mmtr, mdf)
    suffix = "" if base is None else "2"
    variant.add_texture("FX_CheckMap" + suffix)
    variant.add_parameter("FX_Check" + suffix)
    out_mmtr, out_mdf = variant.export(out / f"equip{suffix}/natives/STM/MaterialShader/Variation/EQCheck{suffix}.mmtr"
                                             ".240906211", out / f"equip{suffix}/natives/STM/Art/check/eqcheck.mdf2.45")
    new = template_id(read_mdf(out_mdf).materials[0])
    before = sum(l.count(old) for *_r, l in audit(mmtr).values())
    after = audit(out_mmtr)
    check_registers(c, "equip", out_mmtr)
    c.expect(f"equip: the base compares its template ID {old}", before > 0)
    c.expect(f"equip: no shader compares the old ID {old}", sum(l.count(old) for *_r, l in after.values()) == 0)
    c.expect(f"equip: every compare names the new ID {new}", sum(l.count(new) for *_r, l in after.values()) == before,
             f"{sum(l.count(new) for *_r, l in after.values())} of {before}")
    return out_mmtr, out_mdf


def check_round_trip(c, game, out, first, equip):
    print("round_trip", flush=True)
    variant0, mmtr, mdf, routes0 = first
    variant = Variant(mmtr, mdf)
    names = [t.name for t in variant.project.textures]
    exported = [t.tex_type for t in read_mdf(mdf).materials[0].textures]
    c.expect("vfx: the project on the exported master has every texture of its MDF", names == exported, str(names))
    c.expect("vfx: and every parameter",
             [p.name for p in variant.project.parameters] == [p.name for p in variant0.project.parameters])
    variant.add_texture("FX_ExtraMap")
    variant.add_parameter("FX_Extra")
    variant.multiply(TARGET2_XYZ, "FX_MaskMap.rgb")
    out_mmtr, out_mdf = variant.export(out / "round/natives/STM/MaterialShader/Variation/EFRound.mmtr.240906211",
                                       out / "round/natives/STM/Art/check/efround.mdf2.45")
    routes = audit(out_mmtr)
    check_registers(c, "round trip", out_mmtr)
    check_new_textures(c, "round trip", routes0, routes, {"FX_MaskMap": variant.pin_routes(TARGET2_XYZ)},
                       absent=["FX_ExtraMap", "FX_BlendMap"])
    material = read_mdf(out_mdf).materials[0]
    c.expect("round trip: the MDF keeps the first export's textures, FX_ExtraMap appended",
             [t.tex_type for t in material.textures] == exported + ["FX_ExtraMap"])
    c.expect("round trip: the MDF has the first export's parameters and FX_Extra",
             [str(f.name) for f in material.parameters] == [str(f.name) for f in read_mdf(mdf).materials[0].parameters]
             + ["FX_Extra"])
    if equip is not None:
        check_template_id(c, game, out, base=equip)


def check_limits(c, game, out):
    print("limits", flush=True)
    for textures, parameters in ((7, 16), (64, 256)):
        variant = Variant(game / VFX, game / VFX_MDF)
        items = []
        for i in range(textures):
            variant.add_texture(f"FX_T{i:03d}")
            items.append(f"FX_T{i:03d}.rgb")
        for i in range(parameters):
            variant.add_parameter(f"FX_P{i:03d}")
            items.append(f"FX_P{i:03d}.xyz")
        variant.multiply(TARGET0_XYZ, *items)
        try:
            mmtr, mdf = variant.export(out / f"limits/natives/STM/MaterialShader/Variation/EFL{textures}.mmtr.240906211",
                                       out / f"limits/natives/STM/Art/check/efl{textures}.mdf2.45")
        except variant.mp.MaterialBuildError as exc:
            c.expect(f"limits: {textures} textures + {parameters} float4 read by one pass", False,
                     f"{exc} {getattr(exc, 'technical_details', '')}"[:400])
            continue
        routes = audit(mmtr)
        check_registers(c, f"limits {textures}", mmtr)
        widest = max(len(declared) for declared, *_r in routes.values())
        c.expect(f"limits: {textures} textures + {parameters} float4 read by one pass "
                 f"(UserMaterial {read_mdf(mdf).materials[0].parameter_layout_size} bytes, widest pass {widest} SRVs)",
                 declared_where(routes, f"FX_T{textures - 1:03d}") == variant.pin_routes(TARGET0_XYZ))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--only", default="resources,template_id,round_trip")
    a = ap.parse_args()
    from PySide6.QtCore import QCoreApplication
    _app = QCoreApplication([])
    os.chdir(REASY)
    only = set(a.only.split(","))
    work = a.work.resolve()
    game = extract(a.game, work)
    out = work / "out"
    c = Checks()
    first = equip = None
    if only & {"resources", "round_trip"}:
        first = check_resources(c, game, out)
    if only & {"template_id", "round_trip"}:
        equip = check_template_id(c, game, out)
    if "round_trip" in only:
        check_round_trip(c, game, out, first, equip)
    if "limits" in only:
        check_limits(c, game, out)
    print(f"{len(c.failed)} failed" + (": " + "; ".join(c.failed) if c.failed else ""))
    return len(c.failed)


if __name__ == "__main__":
    sys.exit(main())
