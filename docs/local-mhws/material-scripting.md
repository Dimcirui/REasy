# 用脚本搭材质工程（local-mhws）

在脚本里新建、连线、导出 REasy 材质工程时用到的接口。例子取自 `tests/mmtr/check_material_project.py` 的 `Variant`，以及
Monster-Hunter-Endfield 仓库 `tools/ef_vfx_v2/graph.py`（EF_VFX_V2）。

## 运行环境

- 用 `.venv\Scripts\python.exe -I -B`。导入 REasy 模块之前先建 `QCoreApplication([])`（要渲染就建 `QApplication`）。
- 构建会开子进程（`worker_pool`）。脚本的入口写在 `if __name__ == "__main__":` 下，否则子进程重新执行整个脚本，
  报 `BrokenProcessPool`。
- 在 `.venv` 的 Python 里起子进程时写 `python`，Windows 会先找到 `.venv\Scripts\python.exe`（按父进程所在目录查找）。
  `.venv` 带 numpy 与 Pillow，比图不必换用系统 Python。

## 工程

```python
from file_handlers.mmtr.mmtr_file import MmtrFile
from file_handlers.mmtr.material_context import bind_material_instance
from file_handlers.mmtr import material_project as mp

document = bind_material_instance(MmtrFile.from_path(mmtr, game="MHWilds").require_document(),
                                  mdf.materials[index])     # mdf: file_handlers.mdf.mdf_file.MdfFile
project = mp.new_material_project(document)
project.prepare_semantics()
graph = project.graph
master = next(n for n in graph.nodes if n.kind == "re_engine_recovered_master_material")
surface = next(n for n in graph.nodes if n.kind == "material_surface")
```

- `master` 的输出引脚是原版各通道的值，`surface` 的同名输入引脚是写回的值。引脚 ID 与标签在
  `master.properties["output_pins"]`（每项有 `pin`、`label`、`value_type`、`routes`）。同一个 pass 的 Target 0 可能拆成
  `x`、`y`、`z`、`w` 或 `xyz` + `w` 等几个引脚，看 `routes` 选。各 pass 拆法不同：VFX_Transparent 的
  EmissiveOnlyWithSSR（2:12）只读 `xyz` 与 `w`，只接 `x`、`y`、`z` 时这个 pass 读不到修改，两组都要接。
- 新参数、新贴图：`project.parameters.append(mp.MaterialParameterDefinition(uuid4().hex, name, "float4", (0.0,) * 4))`、
  `project.textures.append(mp.MaterialTextureDefinition(texture_id=uuid4().hex, name=name, role="color",
  dimension="texture2d", default_path=...))`，然后调用 `mp.ensure_material_interface_nodes(project)` 生成对应节点
  （`material_parameter`、`material_texture`，用 `properties["name"]` 找）。
- 以 REasy 的输出为底版再开工程时，没接线的贴图槽恢复后没有维度：把定义与节点的 `dimension` 设成 `texture2d`
  （见 `Variant._texture`）。

## 节点

`graph.add_node(kind, properties={...})`，`graph.connect(源节点 ID, 源引脚, 目标节点 ID, 目标引脚)`。

| kind | properties | 引脚 |
|---|---|---|
| `constant` | `value_type`、`values`（列表） | 出 `value` |
| `swizzle` | `source_type`、`mask` | 入 `value`，出 `result` |
| `multiply` 等算术 | `value_type` | 入 `a`、`b`，出 `value` |
| `texture_coordinates` | — | 出 `value` |
| `sample_texture` | `dimension`、`mode`（`bias` 时有 `mip_bias` 入口） | 入 `texture`、`sampler`、`coordinates`，出 `rgba` |
| `material_texture` | 由工程生成 | 出 `texture_object`、`sampler_object`；也可直接出分量（`r`、`rgb` 等），入 `coordinates` |
| `code` | `inputs`、`outputs`（`[{"type", "name"}]`）、`body`（HLSL 语句） | 引脚即 `inputs`、`outputs` 的 `name`。输入可接数值、`texture2d` 等只读纹理和 `sampler` 或 `comparison_sampler`。输出限数值，例如输入 `texture2d mapIn, sampler smp, float2 uv`，输出 `float4 rgba`，代码 `rgba = mapIn.Sample(smp, uv);` |
| `resource_dimensions` | `resource_type` | 入 `resource`、`mip`，出 `width`、`height` |
| `branch` | 见下节 | 入 `condition` 与两臂的输入，出两臂的结果 |
| `re_engine_where_available` | `value_type` | 入 `value`、`otherwise`：pass 有 `value` 的来源就用它，否则用 `otherwise` |
| `re_engine_surface_data` | 见「表面数据」 | 出 `value` |
| `re_engine_renderer_value` | 见「引擎值」 | 出 `value` |
| `aggregate_extract` | `value_layout`、`field_index` | 入 `aggregate`，出 `value` |

一条乘法链在生成的 HLSL 里每个节点嵌一层括号，DXC 在 256 层处报错；长链用平衡的树（`Variant.multiply`）。

## 分支

`branch` 节点的 properties 是两臂各自的材质函数，不能为空（`add_node("branch", properties={})` 报
`Invalid embedded material region: 'when_true'`）。用 `file_handlers.mmtr.material_branch.arm_branch_properties`：

```python
from file_handlers.mmtr.material_branch import arm_branch_properties

def sample(arm):   # 每个输入已有一个 function_input 节点、每个结果一个 function_output 节点，节点 ID 即引脚 ID
    s = arm.add_node("sample_texture", properties=dict(dimension="texture2d", mode="bias"))
    for pin, target in (("tex", "texture"), ("smp", "sampler"), ("uv", "coordinates"), ("bias", "mip_bias")):
        arm.connect(pin, "value", s.node_id, target)
    arm.connect(s.node_id, "rgba", "rgba", "value")

properties = arm_branch_properties(
    [("tex", "Texture", "texture2d"), ("smp", "Sampler", "sampler"), ("uv", "UV", "float2"), ("bias", "Mip Bias", "float")],
    [("rgba", "RGBA", "float4")], sample, None, name="Sample Main")   # None：这一臂返回 0
node = graph.add_node("branch", properties=properties)
```

两臂和 Code 节点的输入都可以是贴图与采样器，结果只能是数值。条件为假时不执行真臂里的采样。

## 表面数据

`file_handlers.mmtr.surface_data.document_surface_data(document, document.profile.shader_graph_profile)` 列出各 pass
交给像素着色器的数据，每项 `SurfaceDataOffer` 有 `key`、`label`、`value_type`、`purposes`（用途：（有它的 pass 数，有像素着色器
的 pass 数））与 `carried`（只在图读它时才传下来的 pass 数）。用它的 `key` 建节点：

```python
graph.add_node("re_engine_surface_data", properties=dict(datum="attribute:Texcoord1.xy", label="attribute:Texcoord1.xy",
                                                         value_type="float2"))
```

常见的 key：`coordinates`（UV0）、`position`、`space:*`、`attribute:*`（顶点属性，如第二套 UV）、`system:*`、
`derived:*`。不是每个 pass 都有：用 `re_engine_where_available` 给没有的 pass 另一个值。

## 引擎值

`file_handlers.mmtr.profiles.renderer_inputs.material_engine_inputs(document, document.profile.shader_graph_profile)`
列出 pass 能读的引擎常量缓冲字段与资源，每项的 `pin` 是一个字典（`label`、`value_layout` 等）。整个字典就是
`re_engine_renderer_value` 节点的 properties：

```python
engine = {item.pin["label"]: item.pin for item in material_engine_inputs(document, profile)}
value = graph.add_node("re_engine_renderer_value", properties=engine["EnvironmentInfo.userGlobalParams"])
```

结构体或数组字段要再接 `aggregate_extract`：`value_layout` 取同一个 `pin["value_layout"]`，`field_index` 是要取的成员序号
（见 `graph.py` 的 `Wiring.field`）。标签以 `material_engine_inputs` 实际列出的为准。

## 从原版材质搬一段计算

`file_handlers.mmtr.effect_lift.lift_effect(target_project, target_document, source_document, source_material,
effect_names, name=...)` 把源材质里由 `effect_names`（源材质参数名）驱动的那段计算找出来，做成一个材质函数；
`insert_effect(target_project, lift)` 把它插进目标工程，接上目标的通道并加上需要的参数与贴图，返回函数节点的 ID。
`lift.left_out` 列出没搬过去的 pass 与原因。编辑器里对应的是「提取效果」对话框（`effect_lift_dialog.py`）。

## 构建与导出

```python
from file_handlers.mmtr.material_variant import create_material_variant_artifacts, write_material_variant
mp.ensure_material_interface_nodes(project)
build = mp.build_material_project(project, document)
artifacts = create_material_variant_artifacts(
    document, build, project, mdf_source_data=mdf_bytes, mdf_source_path=mdf_path,
    target_mmtr_path=out_mmtr, target_mdf_path=out_mdf, mmtr_resource_path="MaterialShader/Variation/Name.mmtr",
    material_indices=(index,))
write_material_variant(artifacts, target_mmtr_path=out_mmtr, target_mdf_path=out_mdf,
                       project_path=out_mdf + ".reasy_material.json")
```

- `target_mmtr_path` 要在某个 `natives/stm/` 下。
- 导出后用 `tests/mmtr/check_material_project.py` 检查新贴图只在读它的 pass 声明、模板 ID 已更新、
  每个 pass 的贴图寄存器从 t0 连续。
- 新增贴图占空闲的 t 寄存器，pass 读到才声明。游戏按寄存器从 t0 拷贝贴图描述符，拷到声明数为止，中间空一个就闪退
  （MonsterHunterWilds.exe+0xac4d713）。构建时先给连进图的贴图分寄存器，再给没连的，母版贴图最后。
  编译后仍有空位的 pass 会按它实际声明的贴图重新分配，再编译一次。
- 同一 pass 里分 `x`、`y`、`z`、`w` 几个引脚写同一个输出时，连续几次写出的代码放在一起去重，上游的采样共用一次。
  写出之间隔着别的指令时不合并，采样各做一次。去重不跨基本块：采样在分支的臂里时（如 EF_VFX_V2 的各槽）每个引脚仍各做一次，
  见 issue #1。

## mdf2

`MdfFile.write()` 接受单分量参数写成一个数（`param.parameter = 0.5`），也接受 4 元组。
