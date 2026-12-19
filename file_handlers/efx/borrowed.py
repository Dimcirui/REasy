"""local-mhws: play MH Wilds .efx through DD2's motion rules.

Wilds (5571972) has no motion family of its own. Its 279 item types are all in DD2 (5965310), 217 with the
same layout; the others gained fields in DD2. A Wilds effect is played as a deep copy lifted to DD2's
layouts: DD2's new switches stay off, Noise's per-frame decay coefficients stay 1 (no decay), and
TypeGpuPolygon's rotation pairs move to DD2's per-axis members. The game's shader packs are Wilds' own.
The timeline's tracks are pointed back at the document's containers and items afterwards.
"""

from __future__ import annotations

import copy
import functools
import json

from .model import Container, Effect, Item
lazy from .motion import vortexel

LENDERS = {5571972: 5965310}
# Resources only the borrower's programs read, bound as the lender binds the game textures it has no use for.
# When no atlas or GI input is available the Wilds shaders use the index of none and a disabled GI volume.
_BINDINGS = {5571972: {"FlowMapTex": "none", "LightIndexBuffer": "unlit", "ParticleLightingTexAtlasCB": "zero",
                       "DPGITransCB": "zero", "DPGITransGIDSRV": "none"}}
# The same for the particle lighting programs: with DPGITransCB zero they light from the sky probes, as DD2's do.
_LIGHTING = {5571972: {"zero": ["DPGITransCB"], "none": ["DPGITransGIDSRV", "BlueNoise32", "CubemapSRV"]}}
# No world-driven colour, dissolve or foliage overrides on the preview stage.
# These ByteAddressBuffers are separate from the mesh's actual MDF parameters.
_MESH_SCENE = {5571972: ("DynamicMat_BAB", "FoliageBAB_StaticParam", "FoliageBAB_DynamicParam")}
# Families that use the particle atlas instead of DD2's screen-space per-pixel pass.
_ATLASED = {5571972}
# The borrower's GPU draw programs, from the lender's names: Wilds has no SSR variants and no deferred-lit ones, so
# those draw as the plain program does (their lighting is the atlas', left out as for the CPU draws).
_GPU_PROGRAMS = {5571972: (("DeferredLighting_StochasticTransparent", "StochasticTransparent"),
                           ("DeferredLighting", "Shader"), ("_SSR", ""))}
# Families without SSR variants of their material masters' programs either (VFX_ParticleMaterial_* has Polygon, no
# Polygon_SSR): material particles draw the plain program.
_UNREFLECTED = {5571972}
_PACKS = {5571972: (".260511277", ".250206180", "natives/stm/art/vfx/vsdf/vfxshaderlist.vsdflist.1")}
# The borrower's names for the lender's GPU buffers: Wilds' programs read the GpuEmitter block as Emitter, in the
# same layout.
_RENAMED = {5571972: {"Emitter": "GpuEmitter"}}
# Wilds TerrainSnap resolves the height and normal through one virtual page and a LOD array.
# A single flat page covers +/- 65536 m in XZ. vtLocator1.z carries its ground height,
# vtLocator1.w is zero (no relief). Shared height/normal texels come from DD2.
_TERRAIN = {5571972: {
    "size": 2704, "sectors": None,
    "words": [[0, -65536.0], [4, -65536.0], [8, 131072.0], [12, 1 / 131072.0],
              [36, 1.0], [40, 1.0], [64, 1.0], [68, 1.0], [72, 0.5], [80, 1.0], [84, 1.0], [88, 0.5]],
    "zero_pages": {"VirtualIndirectMap": "texture2d", "GroundLodMap": "texture2d-array"},
}}
# The borrower's GPU item records where they differ from the lender's: Wilds' Noise has no per-frame decay
# coefficients, so its four frequency pairs are packed one after another.
_WRITERS = {5571972: {
    # EmitCS and UpdateCS item 42. Index a pair of 64-byte matrix lists.
    "PointCloudEmitter": {"size": 16, "fields": [
        [0, "bit", "usePointCloudLocal", 0], [4, "u32", "@cloudOffset"],
        [8, "u32", "@points"], [12, "u32", "@previous"]]},
    "Listener": {"size": 84, "fields": [[0, "words", "@spawn"], [28, "f32", "@distance"],
                                        [32, "field", "actionType", 0, 15], [36, "floats", "@relative"]]},
    # Item 52. EmitCS_Phase1 copies the low bit to state bit 8.
    # CollectTrigger compares a squared change of velocity to the last word.
    "Trigger": {"size": 12, "fields": [[0, "bit", "triggerOnStart", 0], [4, "u32", "maxTriggerNum"],
                                       [8, "f32", "@threshold2"]]},
    "Noise": {"size": 32, "fields": [
        [at * 4, "half2", f"{name}.s", f"{name}.r"] for at, name in enumerate(
            ("lowFrequency", "lowFrequencyWidth", "highFrequency", "highFrequencyWidth"))]},
    # coprocess, item 49. Use the very same world frame as the CPU Repeat step.
    "RepeatArea": {"size": 32, "fields": [
        [0, "half2", "@turn[0]", "@turn[1]"], [4, "half2", "@turn[2]", "@turn[3]"],
        [8, "half2", "@extent[0]", "@extent[1]"], [12, "half2", "@extent[2]", "fadeoutStart"],
        [16, "floats", "@at"],
        [28, "field", "disableRepeatX", 0, 1], [28, "field", "disableRepeatY", 1, 1],
        [28, "field", "disableRepeatZ", 2, 1]]},
    # EmitCS_Phase1 item 48. Four offset/count pairs into the same byte
    # buffer as AssignCSV. Scale replaces velocity in the third pair.
    "DestinationCSV": {"size": 60, "device": list(range(28, 60, 4)), "fields": [
        [0, "field", "interpolateType", 0, 3], [0, "bit", "randomizeIndexOrder", 2],
        [0, "bit", "useTableRange", 3], [0, "bit", "resetRotation", 4], [0, "bit", "resetScale", 5],
        [4, "u32", "tableRange.s"], [8, "add", "tableRange.s", "tableRange.r"],
        [12, "u32", "interpolateFrame.s"], [16, "add", "interpolateFrame.s", "interpolateFrame.r"],
        [20, "u32", "interpolateDelayFrame.s"], [24, "add", "interpolateDelayFrame.s", "interpolateDelayFrame.r"],
        [28, "u32", "@positionList"], [32, "u32", "@positionList.rows"],
        [36, "u32", "@rotationList"], [40, "u32", "@rotationList.rows"],
        [44, "u32", "@scaleList"], [48, "u32", "@scaleList.rows"],
        [52, "u32", "@colorList"], [56, "u32", "@colorList.rows"]]},
    # EmitCS_Phase1 reads nine relative offsets from +16. Slot 0 (positions)
    # and 1 (times) are always present for a nonempty layout.
    "Layout": {"size": 52, "fields": [
        [0, "bit", "saveRotation", 0], [0, "bit", "saveScale", 1], [0, "bit", "saveLife", 2],
        [0, "bit", "saveVelocity", 3], [0, "bit", "saveGravity", 4], [0, "bit", "saveRibbon", 5],
        [4, "u32", "particleLength"], [8, "u32", "@base"], [12, "u32", "ribbonControlPointMaxNum"],
        [16, "words", "@offsets"]]},
    # vfxincludes, item 23. Emit reads the initial rate at +4. Update reads the
    # running rate at +0 and either the slot's counters or the emitter blend at +16.
    "PtVortexelWind": {"size": 24, "fields": [
        [0, "half2", "transitionRate.s", "transitionRate.r"],
        [4, "half2", "initialTransitionRate.s", "initialTransitionRate.r"],
        [8, "half2", "transitionThreshold", "maxSpeed"],
        [12, "pair", "transitionWaitFrame", "transitionBlendFrame"],
        [16, "f32", "@blend"],
        [20, "field", "isTransitionWaitFramePerParticle", 0, 1],
        [20, "field", "isMergeGravity", 1, 1]]},
}}


def lender(version: int) -> int:
    return LENDERS.get(version, version)


def borrowed(version: int) -> bool:
    return version in LENDERS


@functools.cache
def has_cpu_wind() -> bool:
    # Projects with pre-built extensions should keep their existing preview
    # until fastparticles is rebuilt. GPU wind does not require this extension.
    try:
        import fastparticles
    except ImportError:
        return False
    return bool(getattr(fastparticles, "VORTEXEL_WIND", False))


def own_packs(version: int, rules: dict | None) -> dict | None:
    """DD2's rules with every shader pack path moved to the borrowing game's files, and its GPU records,
    buffer names and draw bindings where the borrower's programs differ."""
    if rules is None or version not in _PACKS:
        return rules
    theirs, ours, listed = _PACKS[version]
    rules = json.loads(json.dumps(rules).replace(theirs, ours)) | {"borrower": version}
    renamed = _RENAMED.get(version, {})
    if "draw" in rules:
        rules["draw"]["list"], rules["draw"]["suffix"] = listed, ours
        rules["draw"]["bindings"] |= _BINDINGS.get(version, {})
        rules["draw"]["mesh"]["bindings"] |= dict.fromkeys(_MESH_SCENE.get(version, ()), "none")
        if version == 5571972:
            # The Wilds shader list is unversioned. Some stock variants
            # are still shipped only under the previous VSDF suffix.
            rules["draw"]["fallback_suffix"] = ".240906215"
            _wilds_forward(rules["draw"])
            _wilds_normals(rules["draw"]["mesh"])
            _wilds_flat(rules)
            _wilds_polygon(rules)
            _wilds_ribbon_updates(rules)
            _wilds_ribbons(rules["draw"])
            _wilds_post(rules)
            rules["apart"].append("Listener")
            rules["unplaced"] = [name for name in rules["unplaced"] if name != "PtLightningBranchAction"]
            # The SolidExp master family (PrimitiveSolidMaterialExpensive)
            # carries its own GBuffer and forward programs. It has no DD2
            # transparent PerPixelLighting or IgnoreDepth variants.
            state, material = rules["words"]["material"], rules["draw"]["material"]
            state["set_up"].append(22)
            state["solid_extra"] = 22
            rules["draw"]["bindings"].update(DPGIForwardCB="zero", DPGIGIDSRV2="none", DPGIGISSRV2="none",
                                               BlueNoise16="engine", SSSProfiles="catalog")
            for row in material["refused"]:
                if row[1] == "per-pixel material lighting":
                    row[0] = ["all", row[0], ["not", material["solid"]["test"]]]
            rules["draw"]["texture"]["flow"] = ("FlowMap", "texture", "FlowMapTex")
            # A cutout-capable UVS can still use the quad program (e.g. FlowMap).
            # Its vertex shader fetches two extra pairs of half2s after the UV
            # header. Use the same decision as the vertex count and cutout table.
            uv_forms = rules["vertex"]["columns"]["UVSequence"]["forms"]
            next(form for form in uv_forms if form[1] == 0)[0] = rules["draw"]["cut"]
            if has_cpu_wind():
                item = "PtVortexelWind"
                rules["apart"].remove(item)
                rules["steps"][item] = {
                    "model": "vortexel_wind", "salt": 1956593486,  # name_hash("PtVortexelWind")
                    "members": {"rate": "transitionRate", "initial": "initialTransitionRate",
                                "threshold": "transitionThreshold", "cap": "maxSpeed", "wait": "transitionWaitFrame",
                                "blend": "transitionBlendFrame", "per_particle": "isTransitionWaitFramePerParticle",
                                "merge": "isMergeGravity"}}
                rules["order"].insert(next(i for i, row in enumerate(rules["order"]) if row[0] == "mechanics"), [item])
            # CPU ribbon builders require a pair. Motion promotes the known
            # one-segment stretched case before applying these guards.
            for name, spec in rules["types"].items():
                if spec["model"] in ("ribbon_follow", "ribbon_chain", "ribbon_fixend"):
                    rules["unbuilt"].append([name, {spec["members"]["count"]: [0, 1]}])
        rules["draw"]["perpixel"]["drawn"] = version not in _ATLASED
        if version in _ATLASED:
            rules["draw"]["perpixel"]["atlas"] = True
        for compute in (rules["draw"]["lighting"]["compute"], rules["draw"]["gpu"]["lighting"]):
            for part, names in _LIGHTING.get(version, {}).items():
                compute[part] = [*compute[part], *names]
        for kind in rules["draw"]["gpu"]["types"].values():
            kind["names"] = [functools.reduce(lambda held, pair: held.replace(*pair), _GPU_PROGRAMS.get(version, ()),
                                              name) if name else name for name in kind["names"]]
        if version in _UNREFLECTED:
            rules["draw"]["material"]["program"]["ssr"] = [rules["draw"]["material"]["program"]["ssr"][0], ""]
        lighting = rules["draw"]["gpu"]["lighting"]
        lighting["run"] = [*lighting["run"], *(name for name, lent in renamed.items() if lent in lighting["run"])]
    if "writers" in rules:
        rules["writers"] |= _WRITERS.get(version, {})
        rules["device"]["renamed"] = renamed
        rules["device"]["terrain"] |= _TERRAIN.get(version, {})
        if version == 5571972:
            device = rules["device"]
            # SoA offsets are scaled by the padded particle count. Wilds'
            # UVSequence.textureBlend reads the previous UV and weight at 384..395.
            # EmitCS_Phase1Screen also stores a word at 396.
            device["structures"] = 400
            rules["fluid"].update(
                pack="natives/stm/systems/shader/gridfluid2d.sdf.250206176",
                post_pack="natives/stm/systems/shader/vfx/vfxfluidparticleemitter.sdf.250206176",
                particle_pack="natives/stm/systems/shader/vfx/coprocess/fluid2d/fluid2d.vsdf.250206180")
            # The non-MacCormack density pass also reads the scale texture
            # swapped by EmitDensity every frame.
            rules["fluid"]["passes"]["element_only"]["made"] = True
            device["listener"] = {"item": "Listener",
                                  "pack": "natives/stm/systems/shader/vfx/coprocess/listenercoprocessor.vsdf.250206180"}
            device["unbuilt"].remove("Listener")
            device["trigger"] = {"item": "Trigger", "limit": "maxTriggerNum",
                                 "pack": "natives/stm/systems/shader/vfx/coprocess/triggercoprocess.vsdf.250206180"}
            device["unified"]["tables"]["DestinationCSV"] = ["positionList", "rotationList", "scaleList", "colorList"]
            # Both DepthEmitter and DepthCollision test bit (CollisionStencil.y >> 5)
            # of item 11's word at +20. A single-channel texture always reads y=0.
            device["depth"].update(stencil=["CollisionStencil", 17, 8], surface=0)
            device["depth"]["programs"][3:5] = ["SendDepthCollisionHQSS", "SendDepthEmitterHQSS"]
            device["strides"].update(BindlessBuffer=16, Instances=80, InstanceWorldInfo=128)
            rules["unbuilt"] = [row for row in rules["unbuilt"]
                                if not (row[0] == "DepthOperator" and (
                                    row[1].startswith("ignoreStencilValue") or row[1] == "operator" and row[2] == [3, 4]))]
            # Wilds meshvfx dispatches one 32-thread group for every capacity.
            # It takes no MeshBoundingData. LOD 0 can be in a streaming payload.
            rules["mesh"]["streamed"] = True
            contour = device["contour"]
            contour.update(streamed=True, cluster_buffers=True, color_map="MeshContourSampleColorMap",
                           local_pose=True, expression="MeshEmitterExpression",
                           follow="useMeshLocal")
            rules["members"]["MeshEmitter"] = {name: name for _, _, name in mesh_emitter_slots()}
            contour["skinning"]["source_uv3"] = False
            contour["views"]["MeshContourSampleColorUVs"] = ["primary", "secondary"]
            writer = rules["writers"][contour["item"]]
            writer["fields"] = [row for row in writer["fields"] if row[0] not in (32, 36)] + [
                [16, "f32", "colorUVOffset.x"], [20, "f32", "colorUVOffset.y"],
                [32, "nonzero", "colorUTilingCount"], [36, "nonzero", "colorVTilingCount"]]
            mesh = device["meshes"]["TypeGpuMesh"]
            mesh["instance"] = ["UpdateInstanceId"]
            del mesh["program"], mesh["bounding"]
            device["wind"] = "PtVortexelWind"
            device["unbuilt"].remove(device["wind"])
            device["strides"]["gOutOfRangeVelocityInfos"] = 80
            device["repeat"] = "RepeatArea"
            device["unbuilt"].remove(device["repeat"])
            device["coprocessors"] = {
                "RepeatArea": {"pack": device["fields"]["VectorField"]["pack"],
                               "programs": [None, "UpdateRepeatArea"],
                               "overrides": {"TypeGpuRibbonFollow": [None, "UpdateRepeatAreaWithRibbonFollow"]}}}
            device["unified"]["layout"] = "Layout"
            device["coprocessors"]["Layout"] = {
                "pack": "natives/stm/systems/shader/vfx/layoutvfx.vsdf.250206180",
                "programs": [None, None], "overrides": {"TypeGpuRibbonFollow": ["ApplyRibbonLayout", None]}}
            vortexel.register(rules)
    return rules


def _wilds_post(rules: dict) -> None:
    draw, gpu = rules["draw"], rules["draw"]["gpu"]
    # A regular RGB scene and a reduced scene are distinct inputs. As for
    # 2D particles, take the smaller image before the refractive draws.
    draw["flat"]["down"]["pack"] = "natives/stm/systems/shader/system.sdf.250206176"
    draw["down_item"] = "LuminanceBleed"
    rules["constant"]["update"]["LuminanceBleed"] = [
        ["float", "cbLumaBleed", 0, "bleed"], ["float", "cbLumaSlide", 0, "slide"],
        ["float", "cbLumaScale", 0, "colorScaler"], ["float", "cbLumaBias", 0, "colorBias"],
        ["float", "cbLumaTexelScale", 0, "texelScaler"]]
    # Sub 1 is the only LuminanceBleed mode in Wilds stock data. Other
    # modes still need their own sampling and ordering verified.
    for entry in draw["subs"]["refused"]:
        if entry[1] == ["word", "108", "3800000"]:
            entry[1] = ["word", "108", "3000000"]
    bleed = ["LuminanceBleed", ["in", "type", [1]], 13]
    draw["subs"]["order"].insert(0, bleed)
    gpu["subs"][:0] = [bleed, [None, ["all", ["bit", "f8", 2], ["bit", "f8", 27]], 22],
                       [None, ["bit", "f8", 2], 13]]
    gpu["bindings"].update(primSceneTex="scene", primDownSampleTex="down")
    gpu["unbuilt"] = [row for row in gpu["unbuilt"] if row[-1] not in ("LuminanceBleed", "Distortion")]
    gpu["refused"].append(["LuminanceBleed", ["any", ["kind", [22]], ["not", ["in", "type", [1]]]],
                           "LuminanceBleed: no supported program for this GPU primitive or sampling stage"])
    # The Wilds packs have no SSR set. Applying DD2's offset to Distortion
    # (29/30) would select the lighting atlas pass (33/34).
    gpu["ssr"][2:] = [0, 0]
    next(case for case in gpu["cases"] if case["when"] == [["vfx10", 2]])["blend_suffix"] = "_TextureBlend"


def _wilds_ribbons(draw: dict) -> None:
    # The Wilds list has real holders for these flags on regular ribbons.
    # RibbonDefault / RibbonNoSoft write forward colour with blending and no
    # depth writes. Never feed those outputs into deferred normal/albedo MRTs.
    plain = ["all", draw["ribbons"]["kinds"], ["not", draw["material"]["ribbons"]], ["not", ["kind", [11]]]]
    subs = draw["subs"]
    draw["early_ribbon"] = ["all", plain, subs["plain"][1]]
    subs["plain"][1] = ["all", subs["plain"][1], ["not", plain]]
    draw["under"]["test"] = ["any", draw["under"]["test"], ["all", plain, ["bit", "10c", 6]]]
    for entry in subs["refused"]:
        if entry[1] == ["all", ["bit", "10c", 6], ["not", ["kind", [1, 10, 11]]]]:
            entry[1] = ["all", entry[1], ["not", plain]]


def mesh_emitter_slots() -> list[tuple[str, str, str]]:
    # Properties that only affect the current mesh transform or dispatch
    # record. Changing the mesh, parts or UV buffers would require rebinding.
    slots = [("float", "yNormalRange", "yNormalRange")]
    for axis in "xyz":
        slots += [("float", "localScale" + axis.upper(), "localScale." + axis),
                  ("rotation", "localRotation" + axis.upper(), "localRotation." + axis)]
    for key in ("color", "mask"):
        for uv, axis in zip("UV", "xy"):
            tile = key + uv + "TilingCount"
            slots += [("count", tile, tile), ("float", key + uv + "Offset", key + "UVOffset." + axis)]
    slots += [("float", name, name) for name in ("emissionThreshold", "emissionVertexColorThreshold")]
    return [(kind, "meshEmitter." + slot, field) for kind, slot, field in slots]


def _wilds_ribbon_updates(rules: dict) -> None:
    try:
        import fastparticles
    except ImportError:
        fastparticles = None
    updated = getattr(fastparticles, "RIBBON_UPDATES", False)
    if updated:
        rules["unbuilt"] = [row for row in rules["unbuilt"] if not (
            row[0] == "RepeatArea" and row[2:] in (["TypeRibbonFollow"], ["TypeRibbonFollowMaterial"]))]
    rules["apart"].append("TypeRibbonParticleMaterialExpression")
    for owner in ("TypeRibbonParticle", "TypeRibbonLightweight", "TypeRibbonFollow", "TypeRibbonLength",
                  "TypeRibbonFixEnd", "TypeRibbonChain", "TypeStrainRibbon"):
        name = owner + "Expression"
        members = rules["types"][owner]["members"]
        members.update(rate="blendTypeParams.colorRate", alpha="blendTypeParams.alphaRate",
                       intensity="blendTypeParams.intensity")
        rules["constant"]["update"][name] = [["when", ["mode", [1]], [
            ["of", owner, [["float", "cbAlphaRate", 0, "@alpha"], ["float", "cbEmissiveRate", 0, "@rate"],
                           ["float", "cbIntensity3D", 0, "@intensity"]]]]]]
    for name in ("TypeRibbonParticleExpression", "TypeRibbonLightweightExpression"):
        slots = rules["unread_slots"].pop(name, ())
        if not updated and (colors := [slot for slot in slots if slot.startswith("colorPlace.")]):
            rules["unread_slots"][name] = colors


def _wilds_polygon(rules: dict) -> None:
    # These are emitter-wide shader inputs, not the RGBA bytes stored at
    # particle birth. Reuse the same clip clock as ProceduralDistortionClip.
    constant = rules["constant"]
    members = rules["types"]["TypePolygon"]["members"]
    lanes = (("rate", "colorRate", "cbEmissiveRate"), ("alpha", "alphaRate", "cbAlphaRate"),
             ("intensity", "intensity", "cbIntensity3D"))
    rules["steps"]["TypePolygonClip"]["tracks"].update({key: prop for key, prop, _ in lanes})
    constant["update"]["TypePolygonClip"] = [["when", ["mode", [1]], [
        ["clip", "TypePolygon", "loop", "maxFrame", 60.0, [[prop, members[key]] for key, prop, _ in lanes]],
        ["of", "TypePolygon", [["float", target, 0, members[key]] for key, _, target in lanes]]]]]
    constant["update"]["TypePolygonExpression"] = [["when", ["mode", [1]], [
        ["of", "TypePolygon", [["float", target, 0, "@" + key] for key, _, target in lanes]]]]]


def _wilds_flat(rules: dict) -> None:
    flat, draw = rules["flat"], rules["draw"]["flat"]
    # The 2D executor consumes IgnoreSettings through the shared emitter words.
    # Position sorting has no depth to distinguish screen-space instances.
    flat["apart"].extend(("PtSort", "IgnoreSettings"))
    flat["shared"].extend(("AngularVelocity2DDelayFrame", "Velocity2DDelayFrame", "ScaleAnimDelayFrame",
                           "RotateAnimDelayFrame", "Transform2DModifierDelayFrame", "PtLife"))
    flat["types"]["TypeNoDraw"] = rules["types"]["TypeNoDraw"]
    shift = rules["steps"]["PtTransform3DClip"]
    flat["steps"]["PtTransform2DClip"] = shift | {
        "needs": "PtTransform2D",
        "tracks": shift["tracks"] | dict(position_z=None, rotation_x="localRotation", rotation_y=None,
                                          rotation_z=None, scale_z=None)}
    flat["order"].insert(1, ["PtTransform2DClip"])
    # Preview the default GUI target in the normal 2D pass. Do not interpret
    # other UI cameras, segments or render-target IDs as main-scene passes.
    overlay = ["all", draw["gui"][0], ["in", "executor_a8", [0]], ["in", "executor_b0", [0]],
               ["in", "executor_b8", [0]]]
    draw["gui"][0] = ["all", draw["gui"][0], ["not", overlay]]
    flat["draw2d"]["segments"].insert(0, [overlay, 20])
    flat["draw2d"]["preview_overlay"] = True


def _wilds_normals(mesh: dict) -> None:
    # Wave's PreTransformStaticVFXCS consumes UserMaterial and InstanceWorldInfo.
    # ForwardStaticVfx would apply the displacement a second time.
    normals = mesh["normals"]
    normals["files"] = {"systems/shader/computeskinning.sdf": "systems/shader/computeskinning.sdf.250206176"}
    wave = ["all", ["in", mesh["shading"], [16]], normals["test"][1],
            ["not", ["field", "usePrimitiveMeshInstances"]]]
    mesh["slots"]["transparent"]["unlit"].insert(0, [wave, 7])
    mesh["pipelines"]["16"]["7"] = {
        flags: [name.replace("ForwardStatic", "ForwardPreTransform") for name in names]
        for flags, names in mesh["pipelines"]["16"]["0"].items()}
    for row in mesh["refused"]:
        if row[2] in ("recomputed normals in the transparent layer", "recomputed normals without instance rows"):
            row[1] = ["all", row[1], ["not", wave]]


def _wilds_forward(draw: dict) -> None:
    # MaterialShadingType.Forward (17), e.g. VFX_RoughTransparent_D. The CPU
    # stage table already assigns it to segment 8, just after the colour copy.
    mesh, gpu = draw["mesh"], draw["gpu_mesh"]
    mesh["bindings"].update(DPGIForwardCB="zero", DPGIGIDSRV3="none", DPGIGISSRV3="none",
                            DPGITransCB="zero", DPGITransGIDSRV="none",
                            SolidGBufferNormalRoughnessSRV="normals", BlurredSolid="rough", RE_SceneColorTex="copy")
    mesh["rough"] = "natives/stm/systems/shader/roughtransparent.sdf.250206176"
    mesh["segments"]["transparent"]["8"] = gpu["segments"]["transparent"]["8"] = "forward"
    mesh["own_depth"] = [8]
    # These materials read the surface normal from target 1 of their own
    # PrePass. Forward tests EQUAL against the depth that pass has written.
    programs = mesh["pipelines"]["16"]["0"]
    mesh["surface_pass"] = {program: program.replace("ForwardStatic", "PrePassStatic")
                            for names in programs.values() for program in names}
    mesh["pipelines"]["17"] = dict.fromkeys(("0", "1", "4"), programs)
    forward = ["in", mesh["shading"], [17]]
    # Forward carries its own scene lighting. These masters expose no
    # particle-atlas or per-pixel particle-lighting pass (slots 14 / 12).
    for test in ("lit", "perpixel"):
        mesh[test][1] = ["all", ["not", forward], mesh[test][1]]
    gpu["layers"].insert(0, [forward, "transparent"])
    gpu["stages"]["transparent"].insert(0, [forward, 8])
    gpu["slots"]["transparent"].insert(0, [forward, 0, 1])
    for test, _reason in gpu["refused"]:
        if test == ["not", ["in", mesh["shading"], [0, 9, 16]]]:
            test[1][2].append(17)


def topped_up(own: dict, lent: dict) -> dict:
    """The borrower's playback rules, with the parts and options only the lender's family has."""
    out = dict(own)
    for key, value in lent.items():
        if key not in out:
            out[key] = value
        elif isinstance(value, dict) and isinstance(out[key], dict):
            out[key] = {**{name: part for name, part in value.items() if name not in out[key]}, **out[key]}
            # A flag list the lender extends (UVSequence's attribute bits gained "rotate"): the lifted items
            # carry the lender's fields, so its draw code reads the longer list.
            out[key] |= {name: part for name, part in value.items() if isinstance(part, list)
                         and isinstance(own_part := out[key][name], list) and own_part
                         and len(own_part) < len(part) and part[:len(own_part)] == own_part}
    return out


@functools.cache
def _defaults(version: int, kind: str) -> dict:
    from .rules import effect_rules
    codec = effect_rules(lender(version)).items.get(kind)
    if codec is None:
        return {}
    layout = codec.record
    return {name: value for name, value in layout.decode(bytes(layout.size), 0).items() if name not in codec.derived}


def _lifted_fields(version: int, kind: str, fields: dict) -> dict:
    defaults = _defaults(version, kind)
    out = {**defaults, **fields}
    if kind == "Noise":
        out.update({name: 1.0 for name in defaults if name.endswith("Coef.s") and name not in fields})
    if kind == "TypeGpuPolygon" and "rotation" in fields:
        for axis, (value, spread) in zip("XYZ", out.pop("rotation")):
            out[f"rotation{axis}.s"], out[f"rotation{axis}.r"] = value, spread
    if kind == "EffectShader":
        # Wilds' program slots: Default, NoSoft, prepass, Shadow, TranslucentShadow, PerpixelLighting(Outdoor), -.
        # DD2 puts its SSR pair at 2-3 and the rest two later; Wilds has no SSR programs, so the pair is the plain one.
        for name in [name for name in fields if name.startswith("shaderHashTbl.")]:
            table = tuple(fields[name])
            if len(table) + 2 == len(defaults[name]):
                out[name] = (*table[:2], *table[:2], *table[2:])
    return out


def _lift(effect: Effect, version: int) -> None:
    for group in (effect.actions, effect.fields, effect.emitters):
        for container in group:
            for item in container.items:
                item.fields = _lifted_fields(version, item.type, item.fields)
                for value in item.extras.values():
                    if isinstance(value, Effect) and value.version == version:
                        _lift(value, version)
    effect.version = lender(version)


def lifted(effect: Effect) -> tuple[Effect, dict[int, object]]:
    """A copy of the effect in the lender's layouts, and the map from its containers and items back."""
    memo: dict[int, object] = {}
    copied = copy.deepcopy(effect, memo)
    back = {id(made): original for original, made in _originals(effect, memo)}
    _lift(copied, effect.version)
    return copied, back


def lifted_files(version: int, load, back: dict[int, object]):
    """Adapt external PlayEfx documents for this playback, never the library's cached originals."""
    cache = {}

    def resolve(path: str):
        key = path.replace("\\", "/").casefold()
        if key not in cache:
            original = load(path)
            if original is None or original.version != version:
                cache[key] = None
            else:
                cache[key], external = lifted(original)
                back.update(external)
        return cache[key]

    return resolve


def _originals(effect: Effect, memo: dict[int, object]):
    for group in (effect.actions, effect.fields, effect.emitters):
        for container in group:
            yield container, memo[id(container)]
            for item in container.items:
                yield item, memo[id(item)]
                for value in item.extras.values():
                    if isinstance(value, Effect):
                        yield value, memo[id(value)]
                        yield from _originals(value, memo)
    yield effect, memo[id(effect)]


def restored(tracks, back: dict[int, object]) -> None:
    """Point the timeline's tracks and launches at the document's own objects again."""
    from .playback.timeline import tracked

    def mapped(value):
        return back.get(id(value), value) if isinstance(value, (Container, Item, Effect)) else value

    for track in tracked(tracks):
        track.container = mapped(track.container)
        for launch in track.launches():
            launch.item, launch.action = mapped(launch.item), mapped(launch.action)
            launch.plays[:] = [(mapped(effect), nested, flag) for effect, nested, flag in launch.plays]
