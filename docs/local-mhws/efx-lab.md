# Wilds EFX 离线对照

REasy 解析和保存 `.efx.5571972`。播放时 `borrowed.lifted` 在副本上按属性名补齐 DD2 布局，结束后把轨道重新指向编辑文档。两作的属性序号经常不同。给 Wilds 添加差异时应限定版本，并检查播放前后原文件能否按字节往返。

## CPU 粒子数值

从仓库根目录用带有本地扩展的 Python 3.15 运行。普通编辑、预览和 MCP 都不需要参考程序。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 tests/efx/check_wilds_reference.py --out results.json
.\.venv\Scripts\python.exe -B -X utf8 tests/efx/check_wilds_reference.py --case water --seed 17
```

## 带状几何取景

REasy Stage 的 Fit 与 MCP 的自动相机都会从 `fastparticles` 已生成的 CPU ribbon、trail 顶点提取范围。宽度在顶点程序里展开的 ribbon 还计入偏移量。原先粒子中心可能只移动几厘米，整条带子却延伸数米。例如 `11_evc1006_50_000_013` 第 44 号在帧 5/9/16、640×360、yaw 20、pitch −30、`fit="all"` 下不再贴着相机被裁掉。取景点与模拟统计分开，三个帧的粒子数仍为 1。手动指定 `position` 可固定近景。

## Wilds 粒子材质 SolidExp

Wilds 的 `via.render.MaterialShadingType` 新增 `PrimitiveSolidMaterialExpensive`，值为 22。沿用 DD2 的 20、21 判断会把它当作透明粒子，尝试选择不存在的 `RibbonPerPixelLighting` 等程序。现在按实体粒子材质处理。`material.enableDrawInGBuffer` 打开时选择实际的 `RibbonGBuffer` 或 `Billboard3DGBuffer`，支持实例变体。关闭时走材质自己的前向程序，补齐可选颜色目标、蓝噪声和 SSSProfiles，外部 DPGI 关闭。`PrimitiveMaterial` 20 的 Chroma 程序仍走透明路径。该修正针对有 MDF 的粒子，不提供通用粒子光照图集。

抽取全部 357 个含上述粒子材质的原版 EFX，1,289 条相关轨道中 1,244 条为 22，45 条为 20。样本 0 前 12 帧中产生粒子的 1,061 条均得到存在于各自 MMTR 中的程序。以前被 `per-pixel material lighting` 拒绝的 158 条中，106 条在该窗口内有粒子。`tests/efx/check_solid.py` 额外检查 6 个材质程序和 `11_em0046_00_200` 第 4 号的实际图像。默认 GBuffer 和关闭后得到的前向图都能看见粒子，将 `EmissiveParam` 改为 `[1,0,0,1]` 后由浅蓝变红。这些结果仅验证离线着色路径。

- `--driver` 或 `EFX_REFERENCE_DRIVER` 指向本机 RE-MotionVfxStudio 的 `tools/Re4Native`。只在隔离子进程中使用该项目已有的离线驱动。需要它支持的本地样本，文件大小 546013600，时间戳 `0x6aceca63`。本机安装版本不同。保留驱动的构建检查，游戏可以全程关闭。
- `--root` 或 `MHWILDS_EXTRACT` 指向解出的 `natives/STM/Art/VFX`。仅使用本机可信原版样本。`EFX_GAME_DIR` 和 `EFX_FILE_LIST` 分别指向 Wilds 本地目录和资源清单，供 REasy 从 PAK 获取 UVS。测试不复制、分发或修改原始资源。
- 解析时可传 `emitter_offsets=[]` 收集各顶层记录的真实文件偏移。测试对同一个根层 3D 发射器、同一个初始随机种子运行两边。独立参考程序没有后续玩家随机流，测试只为目标发射器注入相同输入。编辑器的随机逻辑不变。
- 第 0 帧 `dt=0`，之后每帧 `1/60` 秒。按帧号和槽位严格对应。REasy 提前自然结束时，剩余帧必须在参考侧也无存活粒子。每帧比较存活槽位集合和 14 组数值，输出最大绝对误差、首个超差帧和粒子槽。两个空结果也会报错。
- `UVSequence.sequenceNo` 的随机上界不包含在内。按实际选中序列取得图案数，填给参考侧的简化 UVS 表。选中多个不同长度的序列时拒绝测试。`water` 的 UVS 有 7 组，每组 64 格，使用驱动默认的 4 组 16 格会错误提前结束生命。生命周期透明度取 `particle.alpha`，与 REasy 提交绘制时一致。
- `Timeline(observe=...)` 在当前播放更新之后、记录绘制快照之前调用 `observe(frame, play)`。需要的值应当场复制。GPU 位置等 `resolved` 完成后再从 `shots` 取得。不要跨播放持有槽位引用。

2026-12-19，15 个原版 CPU Billboard3D 发射器（10 个静止挂点、5 个移动挂点），各用种子 0、17、12345。总共 5,880 个时间步、13,636 个非空粒子槽帧，14 组数值的最大误差均为 0。涉及延迟、随机数、发射形状、速度与重力、噪声、EM_SPEED、生命周期、旋转、缩放和 UV 序列。只比较各样本实际经过的分支。未覆盖全部形状和公式、外部状态、脚本、GPU 模拟或最终颜色。参考驱动的独立绘制不能当成原生画面。

## MCP 播放与场景

`efx_simulate` 可传下面的参数。`only` 只筛选输出，其余发射器仍参与播放。`every` 只决定返回哪些样本，峰值、峰值首次出现的帧号和首末非空帧均按所有帧计算。`life_alpha_mean` 是粒子生命透明度的平均字节值，`alpha_mean` 是运动记录中的 `alphaRate`。GPU 位置回读只提供点数和范围。`reached_limit` 表示时间线截断，不能据此推断无限循环。

```json
{
  "name": "fx", "frames": 60, "sample": 0, "every": 5, "only": [2],
  "check_draws": true,
  "scene": {
    "camera": {"position": [0, 0, 10], "pitch": 0, "yaw": 0, "near": 0.05, "far": 500, "size": [640, 360]},
    "ground": 0,
    "owner": {"0": [0, 0, 0], "10": [0, 1, 0]},
    "mirror": false
  }
}
```

Wilds 默认使用上面的相机和平面，挂点默认静止。`camera: false` 或 `ground: null` 分别关闭相机和地面。挂点支持逐帧平移或 4×4 行向量变换，平移在最后一行，使用编辑器的 `OwnerPath` 插值。`status.draw_checked` 表示该轨道实际检查了绘制条件，`not_drawn` 是生成绘制命令时的拒绝原因。没有拒绝也不能证明像素可见。`limits` 是时间线对发射和寿命推算的限制，设备播放可以覆盖其中一部分。`scene_missing` 给出缺少对应场景输入的属性。

Wilds 的 TerrainSnap 程序另外读取 `VirtualIndirectMap` 和数组 `GroundLodMap`。为平面构造单页、零 LOD 的常量地形，`vtLocator1.z` 取地面高度，`vtLocator1.w` 为零。有效范围 XZ 各 ±65536 米。`11_it05_025_jimen` #3 在地面 −2、0、2 米时，所有粒子的高度分别为 −2.1、−0.1、1.9 米。`11_it09_074` #8 无偏移，恰好落在平面上。没有导入游戏地图。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 tests/efx/check_metrics.py -v
.\.venv\Scripts\python.exe -B -X utf8 tests/efx/survey_wilds.py --check-draws --out weapon.jsonl
```

调查脚本默认匹配 PAK 清单的 `/weapon/`，每个效果从头跑 12 帧。`--contains` 可换用其它目录，`--frames` 调整时长。输出逐轨道 JSONL 和同名汇总 JSON。只统计顶层非 root 轨道，`gpu` 指带 `TypeGpu*` 的发射器。短时段没有粒子可能是因为延迟、挂点静止或缺少事件输入。

## PtVortexelWind 的 GPU 实验

Wilds 的 Stage 有 Scene 按钮，Wind 的 X、Y、Z 是全局风速，单位米每秒。Reset global wind 将全局风归零，局部风源独立开关。MCP 可用 `"scene":{"wind":[6,0,0]}`。默认值为 [0,0,0]，保留属性、随机数和合并重力等选项。设为 null 可检查缺少输入时哪些 GPU 发射器无法构建。所有值仅在预览中使用。

依据本机 `vfxincludes.vsdf.250206180` 的 EmitCS_Phase1WithVortexel 和 UpdateCS_Phase1WithVortexel。模拟和绘制重放都使用这组程序。`cbTurbulenceVoxelSize=0` 时程序读取 `cbTurbulenceGlobalVelocity`，不采样局部体素。这是没有局部风源时的路径。存在局部风源时会切换到程序化场，见下文。

| 偏移 | 格式 | PtVortexelWind 的输入 |
| --- | --- | --- |
| 0 | half2 | transitionRate.s 和 .r |
| 4 | half2 | initialTransitionRate.s 和 .r |
| 8 | half2 | transitionThreshold 和 maxSpeed |
| 12 | uint16 × 2 | transitionWaitFrame 和 transitionBlendFrame |
| 16 | float | 发射器等待结束后，按混合时长线性从 0 走到 1。程序内再平方 |
| 20 | uint | 位 0 切换为逐粒子计时，位 1 合并重力 |

第 23 号记录还为每个粒子保留 8 字节，存放随机标量以及两个计数器。发射时在 Noise 后、RGB 生命周期前消耗一次随机数。缺少这一步会出现成功生成 GPU 缓冲但没有实际更新的情况。

`tests/efx/check_wind.py` 用固定单粒子实测速度、方向、初速度、限速、阈值、等待和混合。对 441 个 Weapon 文件用一致的相机、地面、样本 0 和前 12 帧做统计，701 个 GPU 发射器中，未构建从 574 降至 26，至少一帧有粒子的从 105 增为 617。恢复的 548 个发射器均使用均匀风。绘制可见性仍需逐例检查。

## 隔离发射器和保存图像

Stage 的 Solo 保留选中发射器和它的子效果，其他发射器继续模拟。`efx_render` 的 `only` 支持一个或多个顶层编号或唯一名称。例如下列参数可检查 `11_it01_902` 第 7 号发射器。

```json
{
  "name": "fx", "frames": [2, 5, 9], "out": "E:/Temp/efx-wind",
  "only": [7], "sample": 0, "fit": "all", "width": 640, "height": 360,
  "scene": {"wind": [3, 0, 0], "ground": 0, "mirror": false}
}
```

可指定 `scene.owner` 和 `actions`，格式同模拟。渲染用 `position`、`yaw`、`pitch` 指定相机，设置位置会关掉自动取景。默认 `fit=frame` 每帧取景，`all` 对请求的帧一起取景，并考虑 `FadeByDepth.nearEnd`。做对照时复制第一组 `images[i].camera` 的三个字段，避免重新取景影响结果。相机也会影响深度相关的模拟。

`tracks` 报告构建状态，`images` 的每帧分别报告粒子数、各类绘制命令数、拒绝原因、缺失纹理、错误和像素统计。提前结束会明确返回错误。`pixels_off_border` 统计至少一个 RGB 分量与边缘中位数相差超过 2 的像素。整屏覆盖、接近背景色或带标记的图像要另外查看。`11_it01_902` 第 2 帧在 [0,0,1.5] 朝 −Z 观测时有 50 个粒子和一条 GPU 绘制命令，但仍在淡出区内，自动后退后能看到。测试命令为 `.\.venv\Scripts\python.exe -B -X utf8 tests/efx/check_render.py -v`。

## TypeGpuMesh 和 TypeGpuMeshTrail

Wilds 的 `meshvfx` 使用单一的 `UpdateInstanceId`，每次派发一组 32 线程。DD2 的三种容量和额外包围盒缓冲仅保留在 DD2 分支。按 LOD 0 的子网格编号读取实际流，缺失的外置流会明确报错。拖尾的顶点变形和索引也使用该流。普通模拟即使未开 `check_draws`，仍会完成网格构造，按 64 帧分批读回。

- `11_it00_902` #1 毛发和 `11_em0022_00_310` #23 碎石，前者一个分组，后者四个分组、240 个粒子。后者连续 80 帧开启和关闭绘制检查时位置完全一致。
- `11_em0082_00_005` #7 按距离拉伸，`11_em0151_00_211` #1 按时间拉伸。静止时没有可见像素。设 `"scene":{"owner":{"0":[-2,0,0],"20":[2,1,0]}}` 后，3、10、19 帧可见。
- `11_em5223_000`、`11_em5223_001` #1 的材质读取 `DynamicMat_BAB` 和两项 `FoliageBAB`。离线 Stage 使用零资源，不施加场景动态材质或植被覆盖，实际 MDF 和粒子参数仍生效。`prepared_programs[].scene_defaults` 列出本次新绑定程序使用的空资源。两项样本均在 20、55、105 帧可见。

`tests/efx/check_gpu_mesh.py` 包括流缺失和像素检查。仍不支持可变形网格、多流混合的拖尾和未实现的独立碰撞程序。调查脚本可用 `--contains /effecteditor/ --item TypeGpuMesh --item TypeGpuMeshTrail` 选择含有任一指定属性的文件，仍会模拟每个选中文件里的所有发射器。

## GPU RepeatArea

第 49 号记录 32 字节。0 处是半精度四元数，8 处是三个半精度半宽和 `fadeoutStart`，16 处是中心坐标的三个 float，28 处低三位分别禁用 X、Y、Z 轴。复用 CPU Repeat 步骤逐帧计算的发射器旋转、中心和各轴长度。按属性顺序派发 `UpdateRepeatArea`，跟随拖尾使用带 `WithRibbonFollow` 后缀的版本。GPU 属性必须放在 Type 项之前。

`tests/efx/check_repeat.py` 覆盖五种 GPU Type，另测固定单粒子、轴开关和挂点平移旋转。6 m/s 匀速时，半宽 0.25 m 的 X 轴在第 3 帧从 +0.2 回到 −0.2。转动 90° 后在第 4 帧按 Y 的 0.35 m 半宽回绕。

## Forward 材质

`via.render.MaterialShadingType.Forward` 为 17。CPU 和 GPU 网格在第 8 段、拷贝颜色后绘制。先用原版 `PrePassStaticVfx` 或对应实例变体在独立深度副本和临时颜色目标上绘制，再用 `ForwardStaticVfx` 测试深度相等。`SolidGBufferNormalRoughnessSRV` 读取预绘制的目标 1（R10G10B10A2），可采样的场景深度保持不变。`BlueNoise32` 来自 `systems/rendering/bluenoise.tex` 的 32×32 数组。`RE_SceneColorTex` 使用场景色副本。`BlurredSolid` 按 DD2 的绘制顺序执行 Wilds `roughtransparent.sdf` 的 `DownsampleSPD`，对第 1–4 级分别执行横向与纵向模糊，再合并到一张 5 级纹理。检查 `prepared_programs[].phase`、`blurred_solid_levels`、`scene_color_copy` 和 `scene_defaults`。场景 DPGI 仍关闭。

本机 PAK 中 408 条顶层 17 类网格轨（235 CPU、173 GPU）在延时播放或补入宿主后均生成绘制数据，5 份模板都能匹配所需的预处理和前向程序。此项核对只检查程序选择。实际渲染可以用 `11_em0113_51_100` 的 #2 做实验。固定第 14 帧、640×360、棋盘格、yaw 5、pitch −48，`scene.ground=-0.25` 并启用 `ground_depth`。将 `TypeMesh` 的 `Bokeh` 改为 [0,0] 或 [2,2]，相对原值分别改变 1,181 和 1,161 个像素，重复原值差异 0。改回单层场景副本时两组差异都为 0。这个材质的 `RoughnessParam` 调整表面粗糙度，背景模糊受 `Bokeh`、物体间距与 `Transparency` 共同影响。

`11_em0155_00_101` #31 与 `11_evc2040_65_002` #0 分别覆盖 CPU 和 GPU。`11_em0159_00_306` #20 在第 37 帧保持相机不变，背景从默认深色改成 [140,153,164]，原先偏离背景超过 4 的 121 个表面像素均有变化。此时高光更接近亮背景，不宜要求对比度随背景亮度升高。`pixels_changed` 表示与边缘中位数有任意差异的像素数，`max_border_delta` 是最大分量差。被隔离的发射器若整段都没有绘制命令，`efx_render` 立即返回原因，避免等到超时或读取旧帧。

`11_evc2013_50_017` #2 的 `BaseAlpha_Emit_RoughTransparent_Flow` 在预绘制时读取子场景 R 通道邻近采样点，计算法线扰动。用 `11_gm650_000_01_ss` 做实验输入，第 105、134、184 帧相对清黑有 814、218、59 个像素改变，重复对照和第 81、90 帧均为零。此前单步绘制读取空背景，测试区域全黑，接入或断开都没有像素变化。

## 恢复 GPU Layout

`Layout` 是已经保存的初始粒子状态。第 50 号记录前 16 字节为开关、数量、共享资源起始偏移和每粒子保留的拖尾控制点宽度。后续九个字节偏移依次对应位置、时间、旋转、缩放、寿命、速度、重力、拖尾点数和点坐标。偏移量相对位置数据起点，数组按属性排列。旋转到拖尾的开关占位 0 至 5。速度以米每帧写入，`EmitCS_Phase1` 自行乘 60。`TypeGpuRibbonFollow` 在发射后使用 `ApplyRibbonLayout` 恢复历史点。

`tests/efx/check_layout.py` 验证了五种 GPU 类型、原始二进制、单粒子位置、速度、剩余寿命和未知状态。原版中有 8 条 GPU Layout 带未识别寿命状态。保留三个原始 32 位数，程序按自身分支跳过未知状态。`11_evc0103_50_029` #24 的缩放和速度存在非有限数，初次统计时拒绝了这一轨道。单点 CPU 拖尾的后续处理见下文。

对带 Layout 的 1,358 个 PAK 文件按前 6 帧检查，第一轮 1,351 个成功，修正后单独复测其余 7 个均成功。1,662 条 GPU Layout 中，1,410 条有粒子，1,558 条完成绘制条件检查，20 条未构建，其中 18 条仍依赖 Vortexel 物理或投射，1 条缺宿主网格，1 条数据非有限。

## Vortexel 静态碰撞与贴地

Wilds 的 `coprocess.vsdf` 在 `EmitCS_Phase1` 和 `UpdateCS_Phase1` 后执行，贴地程序来自 `vortexelsnapcoprocess.vsdf`。`scene.ground` 控制静态地面高度，`null` 关闭静态平面。`collideBrickTree` 关掉时静态地面无效。动态碰撞体见下文 `VortexelCollider`，同发射器刚体之间的接触见 `interactParticle` 一节。`limits.lives` 记录独立时间线的限制，设备可实际回读贴地后的存活粒子。

| 属性 | 项号 | 字节数 | 逐粒子字节数 | 执行方式 |
| --- | --- | --- | --- | --- |
| `PtVortexelPhysics` | 45 | 52 | 36 | 球、盒、卡片、四面体、胶囊各有旋转反馈变体。发射消耗 9 个随机数，`reverseRandom` 再加 3 个 |
| `PtVortexelPhysicsSimple` | 46 | 16 | 4 | 发射保存两个随机量，更新选择 CCD 和法线朝向变体 |
| `PtVortexelSnap` | 51 | 20 | 0 | 在发射或更新时按射线测试。轴向用八面体编码，角度上下限存余弦值。刚体形状也影响法线对齐程序 |

每个砖块有 8³ 个采样点，步长为 7。`gVoxels` 每个字节最低位表示距离的符号，高 7 位编码距离的绝对值。平面在两个采样点中间，同一高度层共享砖块。预览体素为 1 m，XZ 范围 ±224 m，Y 范围为地面上下 17.5 m。场景尺寸、体素大小和角度变换为离线选择。缺少地形细节，极浅接触时有量化误差。

`tests/efx/check_vortexel.py` 使用相同粒子验证 5 种形状、满反弹、冻结、击杀、空场景、平移地面和贴地时机。向下 6 m/s、起点 0.35 m、半径 0.05 m 时，第 7 帧无地面为 −0.35 m，简化满反弹为 0.3505 m。贴地的 `rayHitOffset` 为 −0.1 m 时，地面抬高 0.12 m，粒子从 0.10 m 移到 0.22 m。`11_em0156_00_006` #4、`11_em0156_00_051` #12 和 `11_em0162_00_002` #11 在第 15 帧均有像素输出。实验只验证离线响应。

## 材质时间与缺失曲线

Wilds 的 `TypeMeshExpression` 默认读取发射器 `TIMER`。依据是本机 Endfield 转换项目持续发射刀光的实机反馈和 `efx-skill/01-format.md` 的修订记录。这次未启动游戏。可在模拟和渲染时传 `scene.mesh_timer="particle"` 对照早先的逐粒子假设，结果会标注实验模式。此开关不会改写 EFX。原有的整条发射器 Clip 和其他粒子材质行为保持独立。

`tests/mmtr/check_mesh_timer.py` 在第 0、4、8 帧发射三颗粒子。第 8 帧默认 TIMER 读出 `[9,9,9]`，实验模式读出 `[9,5,1]`。设置 `enableParticleMaterialClip=1` 并使用独立的 `TypeMeshClip`，从帧 0 开始的线性曲线读出 `[8,4,0]`。因此持续发射、每粒子随年龄溶解时可优先试 Clip。

`11_em0157_00_100` #3、`_102` #15、`_109` #13 的材质列了 3 个参数却只有 2 条曲线。按表中顺序用前两对，保留孤立参数并在 `approximations` 报告。流体共享渲染目标或运动模糊需要场景纹理时只拒绝拥有它的轨道，见 `11_pl_pfluid_000` #1 和 `11_em0159_00_001` #5。

## CPU 均匀风与风表达式

重编 `native/fastparticles.cpp` 后，`fastparticles.VORTEXEL_WIND` 为 1。沿用旧扩展时保留原先的 CPU 预览并标注未模拟。`PtVortexelWind` 在 CPU 的 `mechanics` 前运行，统一适用 `scene.wind` 和编辑器的 Wind 输入。单位是 m/s，写入粒子前按 60 Hz 换算，局部速度会通过变换矩阵转到粒子空间。`null` 停用 CPU 风，`[0,0,0]` 表示全局风为零。两者在非零出生混合下有差别。

- 出生时按 `initialTransitionRate` 混合限速后的风。此时不测试运行阈值和等待帧。静风也可能降低初速。
- 每帧先限制风速矢量的长度，再比较 `transitionThreshold`。严格超过阈值才趋近风速。强度为 `transitionRate × blend²`，帧步长为 t 时权重为 `1 − (1 − 强度)^t`。`isTransitionWaitFramePerParticle` 切换计时起点，`isMergeGravity` 让累计重力速度也按此权重衰减。
- `PtVortexelWindExpression` 走现有表达式求值器。全库 18 条使用的都是 `ptVortexelWind.transitionRate`，包括 16 条 CPU 和 2 条 GPU。`tests/efx/check_wind.py` 用替换常量验证两条路径。
- 离线原生参考驱动在 `11_pl_slinger_029_jimen` #11 上未能完成 tick。CPU 路径借用 GPU 语义推断，未确认 CPU 随机数盐值、完整预滚、形变及空间气流。保留 REasy 的 CPU 速度积分顺序。速度系数为 1 的受控样本通过 10 组逐帧比对，系数为 0.5 时 GPU 先衰减，CPU 在位移后衰减。例如满过渡、6 m/s 风，首次位移各为 0.05 和 0.10 m。

## 外部 EFX 和子轨道

`PlayEfx` 的资源先以原来的 Wilds 版本读取，再在本轮回放内借用 DD2 的布局。内嵌 `PlayEmitter` 沿用原来的递归转换。缓存、循环检查和转换都只在一次播放内有效。结束后把时间线上的容器和动作关联还原到编辑器文档或资源库原件。应使用同版本的子文件，缺失、版本不匹配和循环引用见 `status.launch_problems`。

`efx_simulate(include_children=true)` 对 `only` 选中的顶层轨道展开 `children`。例如 `11_it05_021_jimen` #1 的 `1/PtLife[0]/3` 表示第一个子效果里的第 3 条轨道，`source` 指向 `11_it05_ss.efx`，同一条轨道的多个活跃实例按帧合并。`draw_checked` 需要 `check_draws=true` 且对应轨道实际建立过绘制命令。外部文件用自己的参数默认值，父级同名、同类型值优先，见 `parameter_sources`。此继承顺序为离线推断。`11_pl_slinger_025_jimen` 的 `SkillLv` 来自子文件，`11_em1023_00_010` 的 `Length` 从父级传入 5，子文件的默认值 10 保持不变。

检查脚本为 `tests/efx/check_launch.py`。原版 586 个文件有 723 条 PlayEfx 记录，指向 325 个不同路径。多个发射器可以引用同一动作。样本 0 的前 12 帧展开 5,120 条外部子轨道，其中 3,199 条至少有一帧活跃。该轮是接入子文件参数前的记录。

## FlowMap 与可见性

Wilds CPU 粒子沿用 DD2 的 `flowStrength` 和 `flowPhase` 顶点列。现在 `FlowMap.texture` 也会传入实际程序的 `FlowMapTex`。没有贴图时沿用预览空绑定。原版 PAK 的 1,709 个 FlowMap 实例涉及 Billboard3D、RibbonLength、Polygon、RibbonChain、RibbonParticle 和 RibbonFollow。

`tests/efx/check_render.py -v` 的 `test_flow_map` 使用 `11_it10_002` 第 3 号发射器、样本 0、640×360、yaw 20、pitch −60，将 `002_MSK2` 和 `003_MSK4` 互换。第 5、17 帧本地分别有 2,348、1,625 个像素 RGB 变化。强度及随机幅度清零后两组图片应完全一致。仅检查了离线画面的响应。渲染程序加载贴图或提交绘制命令都不能保证画面能看见粒子，做对照前先确认 `images[].pixels.pixels_changed` 大于零。

## 透明粒子与地面深度

负的 `ShaderSettings.softParticleDist` 会把一部分粒子限制在场景表面附近。只在模拟时设置地面高度，离屏画面仍可能只有背景。Wilds Stage 的 `Ground` 旁新增 `Depth`。打开后，渲染器在背景与透明粒子之间把同一水平面的相机深度写入深度缓冲。使用当前帧的视图投影求交，保留更近的实物。平面无颜色、法线、阴影或材质，不替代关卡。它可能遮住地下粒子，默认关闭。

`efx_render` 对照用 `11_it10_002`、`only=[1]`、`frames=[3,9,16]`、`size=[640,360]`、`fit="all"`、`pitch=-30`、`yaw=20`。`scene={"ground":0}` 时将参数 `ground_depth` 由 false 改为 true。第 9 帧从背景变为水花，改为 `scene={"ground":-20}` 应回到背景。`ground=null` 表示没有地面，不能启用深度。这个选项只影响透明层渲染，模拟中的地面由 `scene.ground` 单独决定。

## UVSequence 与裁切

Wilds 有些 UVS 在资源头声明有裁切轮廓，但发射器实际选择四边形。如 `FlowMap` 置 fc 的第 16 位，`ProceduralDistortion` 置第 4 位，这两种情况下 UVSequence 绑定会关闭 f8 的第 25 位。原来的列打包仍可能只分配 4 字节。`Billboard3DAcFmDefault` 的顶点程序在 UV 头之后还读取两对坐标和两对 UV 矩形数据。现在非混帧列与绘制顶点数、轮廓表共同读取最终 f8 位，四边形 20 字节，裁切 4 字节，混帧维持 28 字节。DD2 规则未改。

固定 `fit="all"`、640×360、yaw 20、pitch −30、帧 3/9/16，`11_hit_elem_stun` 第 1 号、`11_it05_ss` 第 3 号和 `11_it13_903` 第 4 号均从全背景恢复可见。`test_flow_disables_cutout` 检查资源特性、实际列类型、顶点数和画面。MCP 诊断同时收集场景准备阶段和帧提交阶段的 `not_drawn`。`failures` 是另一组按对象报告的错误。

## MeshEmitter、骨骼和颜色采样

`efx_simulate` 与 `efx_render` 都接受 `scene.owner_mesh`。例如 `11_em0071_00_000` 的第 1 号发射器可用 `{"owner_mesh":"art/model/character/ch90/071/0000/ch90_071_0000.mesh","owner":{"0":[0,0,0],"30":[0,3,0]}}`。模型只提供发射几何与绑定姿势，不参加场景绘制。`scene.joints` 可额外指定关节轨迹，例如 `{"hand":{"0":[0,1,0],"30":[0,2,0]}}`。每帧给的是模型空间的绝对矩阵或纯平移，会覆盖同名关节，之后再整体应用 `owner`。没有对未指定的后代做 FK。无模型时也可单独输入命名关节。动画驱动权与实际部件开关需要外部场景，`syncEmissionWithPartsEnabled` 默认假设可见并列入近似项。

Wilds 从指定 LOD 的 submesh 所在流读取索引、位置、UV、权重和颜色，只将该 cluster 的顶点范围上传。`cbCSSkinning` 比 DD2 少一个源 UV 偏移。多部件共享每帧的蒙皮矩阵。上例绑定姿势的 48,764 个 GPU 顶点相对源位置最大绝对误差约 0.000002 米。颜色采样现绑定 `staticColorMapPath` 与 `colorUVSet`，写入独立的平移和分块数。`11_em0157_00_004` 第 20 号使用 `art/model/character/ch90/157/0000/ch90_157_0000.mesh`。只在第 1 帧将所有骨骼上移 3 米，只有同时打开 `ParentOptions.particleUseLocal` 和 `MeshEmitter.useMeshLocal` 时已发射粒子随之上移。`constFrame.s` 值 0 和 60 的这组结果相同。见 `tests/efx/check_owner.py`。

本机 595 条 MeshEmitter 中 579 条未直接指定网格。按怪物编号和活动模型材质查找候选，31 个文件中 563 条可建立模拟，其中 527 条在 12 帧内有粒子且通过绘制检查。按文件和发射器索引去重，每条只要求至少一组候选成功。例如 `11_evc2003_50_019` 使用 `art/vfx/mesh/event/food/mesh_emitter/11_evc2003_fish_03.mesh` 可以满足全部 35 条，`fish_00` 缺少其中 14 条要用的第 2 个 cluster。候选模型不能证明实机绑定。大容量 GPU 发射器同种子重复运行也可能出现位置分布变化，研究微小差异前先跑同配置对照。

## 从 PAK 选取对照样本

MCP 服务仍用仓库的 `.venv\Scripts\python.exe -X utf8 tools\efx_mcp\server.py` 启动。以下对象依次传给 `efx_find_examples`、`efx_open` 和 `efx_validate`。

```json
{"contains":"/weapon/","items":["FlowMap","UVSequence"],"exclude":["RgbWater"],"where":{"FlowMap.texture":{"contains":"/FlowMap/"}},"select":["FlowMap.strength.s","ShaderSettings.softParticleDist"],"limit":5}
```

```json
{"path":"pak://11_it10_002","name":"flow","summary":true}
```

```json
{"name":"flow"}
```

检索范围为文件列表里的顶层容器，默认 `kind="emitters"`，跳过根记录。`items` 必须在同一容器中全部出现。`where` 取字段或 extras 的精确值，也可指定 `gt`、`lt`、`ne` 或不区分大小写的字符串 `contains`。例如 `{"MeshEmitter.staticColorMapPath":{"ne":""}}`。字段键为 `Type.key`，重复类型可用 `Type#1.key` 访问第 2 个。结果中 `matches` 按容器计，`common_items` 给出这些容器最常搭配的其他类型。用 `next_offset` 翻页。首次全量检索这台机器的 9,245 个文件用了约 16.5 秒，已索引后的纯类型查询约 0.05 秒。限制路径会减少首次读取的文件数量。会话内只缓存容器名与类型，筛选值来自 PAK 原件，未保存的本地修改不会污染样本。

`efx_open` 接受结果中的完整 `pak://` 路径，也可用唯一的短名。已有同名文档未保存时须换名或显式 `replace=true`。`efx_validate` 在内存中做编辑器结构检查和写出、重读、再写出比对，同时报告材质参数与曲线的数量差异。此处 `roundtrip` 检查的是当前修改后的字节能否稳定往返，不要求与原版相同。`efx_save` 不能写入 PAK，首次保存需给出版本相符的本地路径。另存后本地副本成为后续保存目标。`tests/efx/check_catalog.py` 覆盖协议、检索、警告定位、另存和撤销。

## 逐粒子追踪

`efx_trace` 捕获一个顶层发射器的指定帧。沿用 `efx_simulate` 的 `sample`、`scene` 和 `actions`。不删除其他发射器。默认返回每帧前 4 个存活槽，另有该帧的总存活数。显式传 `slots` 可以看到指定槽的空闲状态。`draws` 包括该发射器触发的子特效命令，设置 `check_draws=false` 可跳过。

```json
{"name":"flow","container":3,"frames":[3,5,17],"slots":[0],"fields":["frame","velocity","flowPhase","flowStrength","gravityAccume"]}
```

CPU 返回 `serial`、`world`、寿命、UV 序列状态和运动记录。`fields=["*"]` 展开全部原生运动记录键。`materials=true` 可取材质覆盖行的 8 个内部浮点分量与标志，用 `hash` 对照参数。材质行值还没经过最终着色。GPU 从原有读回中保留槽号、状态字、位置和偏移，`world` 为后二者之和。槽位可能复用，不能仅凭相同槽号断定是同一粒子。`tests/efx/check_trace.py` 包含跨 GPU 64 帧批次、CPU 统计对照、材质状态和 stdio 协议检查。

## 一次比较多组设置

`efx_compare` 从当前文档建立独立副本，包含未保存的修改。每个副本保留其余发射器的模拟，只追踪选中的顶层发射器，画面也会包含它触发的子特效。以下是从 `pak://11_it10_002` 打开 `flow` 后的用例。

```json
{
  "name":"flow","container":3,"frames":[5,17],"sample":0,
  "variants":[
    {"label":"强度归零","edits":[{"item":"FlowMap","values":{"strength.s":0,"strength.r":0}}]},
    {"label":"换贴图","edits":[{"item":"FlowMap","values":{"texture":"Art/VFX/Texture/Common/FlowMap/11_flowmap_003_MSK4.tex"}}]}
  ],
  "out":".research/wilds-efx/comparison-flow","render":{"pitch":-60,"yaw":20}
}
```

省略 `out` 和 `render` 就只比较数值与绘制元数据。带 `out` 会在指定目录写 `comparison.json` 和各组的 `trace.json`、`render.json`、PNG，同名文件会被新实验覆盖。相机默认按基线全部指定帧取景并锁定，亦可在 `render` 里给定 `position`、`yaw` 和 `pitch`。数值追踪与 Stage 图像是两次独立播放，画面中的 GPU 抽样可能与追踪不同。可给每个 variant 指定 `scene`，顶层键覆盖共享场景。数值对照可试验 `scene.camera`，含图像的实验统一用 `render` 控制相机。

- `base` 为未调整的结果。`repeat` 是同一配置再跑一次，用于显示自身波动，设置 `repeat=false` 可省略。`variants` 各自与基线比，不累积前一组改动。
- `stats` 是存活粒子整体统计，`changes` 还比较采样槽的逐项数据，每个字段列出变化最大的样本和槽号。默认每帧取前 4 个存活槽，`slots` 可手动指定。`epsilon` 默认 0.000001。`also_changed_in_repeat` 标出重复基线时也变化的字段。`draw_metadata_changed` 只比较程序、贴图、列宽等元数据，着色常量的值仍可不同。
- `pixels.changed` 统计任一 RGB 分量绝对差超过 `pixel_tolerance` 的像素，默认阈值 0。`outside_repeat` 排除两次基线间有变化的像素。两次基线不足以估计所有随机性。
- 该例的基线重复均为 0 个像素变化。强度归零导致 `record.flowStrength` 和画面变化，未改变绘制元数据。换贴图的粒子记录不变，元数据不同，两帧分别相差 2,348、1,625 个像素。高容量 `11_em0071_00_000` 第 1 号的重复基线则能观测到第 3、7、11 帧的均值和包围盒波动。

确定要采用哪组设置后，把该组的 `edits` 数组连同 `name`、`container` 交给 `efx_batch`。它先在副本上试做和校验，成功后作为一个撤销步骤应用到内存。每步 `op` 缺省为 `set`，其他可选 `set_formula`、`set_header`、`set_parameter`、`add_item`、`remove_items`，参数沿用对应的 `efx_` 工具。测试见 `tests/efx/check_compare.py`。

## 直接编辑曲线和 MDF 覆盖

- `efx_clip` 接受基础项或 Clip 项，返回可添加的属性名、完整关键帧和可选的 `frames` 采样值。这里的帧是曲线自身的时间。发射器延迟、循环和绑定寿命可能使它与播放帧不同。`efx_set_clip` 的 `track` 可以是名称或索引。`action` 可用 `add`、`put`、`replace`、`delete` 和 `remove`。`put` 按帧更新或插入，`delete` 删除 `frames` 中的键，`remove` 删除整条命名曲线。新键支持 Linear、Hermite 和 Discrete。
- `efx_material` 接受基础项，例如 `TypeMesh`。`overrides` 给出已有覆盖行的名称、值及可驱动通道。`available` 来自 MDF。`drivers` 列出公式与材质曲线的对应关系。`track=null` 代表有驱动行却没有配对曲线。`efx_set_material` 可按名称或覆盖行号 `set`、`add`、`remove`。`value` 可传标量、向量、范围两端或贴图路径。`action="formula"` 写入指定 `part` 的 `text`，`operator` 可显式选 `Assign` 等。`action="curve"` 添加或替换键。`remove_formula`、`remove_curve` 删除对应驱动。删除覆盖行也会删除它的驱动。
- 两种写操作都能作为 `efx_batch` 或 `efx_compare` 的 `op="set_clip"`、`op="set_material"`。要求的索引均从 0 开始。`11_em0157_00_100` 第 3 号的 `WaveControl X` 原本缺少曲线，添加其他曲线会保留它。只有显式指定这个参数和通道并提供键时才会补配。
- 本机原版 1,555 个有 clip 数据的条目中，`loop` 为 2 的有 1,448 个，−1 的有 104 个，0 的有 3 个。REasy 的时钟在 0 或 1 时不前进。Wilds 新建含时钟的曲线项默认 2，播放一次后停在结尾。已存在的值不改。

例如用 `efx_open` 打开 `pak://11_em0046_00_200` 为 `mat`，再对 `efx_batch` 传入下列对象。`efx_trace` 取 `container=4`、`frames=[4,8,12]`、`materials=true`，覆盖第 0 行的 X、Y 应依次得到 `[0.5,1]`、`[2.5,3]`、`[4.5,5]`。见 `tests/efx/check_author.py`。

```json
{"name":"mat","container":4,"edits":[
  {"op":"set_material","item":"TypeRibbonLengthMaterial","parameter":"EmissiveParam","action":"curve","part":"X","keys":[{"frame":0,"value":0},{"frame":12,"value":6}]},
  {"op":"set_material","item":"TypeRibbonLengthMaterial","parameter":"EmissiveParam","action":"formula","part":"Y","operator":"Assign","text":"TIMER * 0.5"}
]}
```

## 闪电主干与分支

用 `efx_open` 打开 `pak://11_em0046_00_102`，然后调用 `efx_trace`。所有帧号、容器序号和槽号从 0 开始。

```json
{"name":"x","container":5,"frames":[0,1,2,3],"slots":[0],"ribbons":true}
```

- `ribbon` 返回 CPU 闪电、带和轨迹的原始控制点。`TypeLightningExpensive` 的 `joints` 每行依次是世界位置、本地位置、切线、归一化段长、纹理 U、打包 RGBA、宽度倍率。`branches.pending` 记录待触发的弧长比例，`branches.fired` 给出本帧触发的比例、估计 alpha 和世界位置。`efx_simulate` 开 `include_children` 可以检查实际生成的子轨道。
- 该例在 sample 0 第 0 帧等待射线，第 1 帧建好 16 个控制点，主干亮起进度约 −0.00589，分支在 0.35462 处等待。第 2 帧进度约 0.49508，启动 `elec_high_horn_down_R3`。另一个例子 `11_hit_elem_dragon` 第 9 轨第 0 帧即分叉，首 10 帧子粒子峰值 4，`spawnActionNum.s` 改成 0 后不再生成。
- 复用 DD2 的随机流、分支数量和实例池。Wilds 按弧长在相邻控制点间插值，沿用粒子变换并响应 `ignoreParticleRotation`。明暗过渡根据 `RibbonAcRiDefault` 顶点和像素程序推导。**采样顺序、触发条件与方向继承尚无原生数值对照**。目前触发采用控制点颜色 alpha、过渡、粒子颜色和 Blink 等倍率的乘积。渐隐处可能达不到阈值。例 `11_em0100_51_701` 第 19 轨 sample 0 在 0.74805 处达不到 1.0，前 96 帧未触发。
- 指定 `Attack_Put`、`Attack_Enemy` 的类型 2 走无敌人时的未命中路径，地板不会冒充敌人。需要重新编译 `fastparticles`（`BOLT_FILTER`），旧二进制仍报告此项受限。其他未实现的碰撞过滤继续报告。
- `tests/efx/check_lightning.py` 覆盖即时、延迟、槽位复用、旋转、边界和过滤。239 个含 `TypeLightningExpensive` 的原作文件，sample 0 前 24 帧播放无文件异常。737 轨均通过模拟构建，其中 232 轨带分支，181 轨有粒子，177 轨在该窗口内产生至少一个子粒子。此轮仍有 3 个主干被水下绘制条件拒绝。

## Ribbon 绘制阶段与 Forward 网格

- Wilds 的 `RibbonNoSoft` 和 `RibbonDefault` 输出混合颜色，深度写入关闭。普通 Ribbon 勾 `drawGBuffer` 的样本仍引用这类程序。预览把它们放在 Forward 较早时段，保留已有几何和混合状态。`efx_trace` 会显示 `layer="early"`，并标注近似。材质粒子原有的 G-buffer 路径不变。
- `underWater` 用水下层和相同的深度占位。DD2 在实体模糊前插入这一步。Wilds 离线管线从次表面模糊直接进入 Forward，因此在其间插入，避免等待不存在的阶段。没有模拟水面折射与体积吸收。
- 着色类型 17 的网格即使启用粒子灯光，也使用主材质提供的 `PrePassStaticVfx`、`ForwardStaticVfx` 及其变体。`VFX_RoughTransparent_D` 没有单独的粒子光照槽。`11_em0162_00_064` 第 1 轨关闭 `particleLighting`、`enableLighting` 和 `enableFog`，相同机位第 5、12、20、30 帧 RGB 差异均为零。不能根据这一预览断定这些开关在游戏中无效。
- 这批原先被拒绝的轨道中，`drawGBuffer` 93 条、水下 24 条和 Forward 34 条均能构建绘制命令，前 12 帧分别有 93、14、32 条有粒子。已查像素的例子包括 `11_gm265_000_01` 第 1 和 5 轨、`11_npc_ryunyu_000` 第 1 轨、`11_em0046_00_504` 第 4 轨和 `11_evc0009_50_023` 第 23 轨。

## 控制 GPU 选槽噪声

默认保留 GPU 的原版发射调度。要做参数对照，可在 Wilds 的 Stage → Scene 中启用 Stable GPU slots，或传给 `efx_trace`、`efx_simulate`、`efx_compare`、`efx_render` 相同的 `"scene":{"stable_slots":true}`。预览开关不会写入 EFX。

Wilds 的 `EmitCS_Phase1` 在扫描空槽时，对每个候选槽原子递增 `EmitterInstances` 的 +4 计数，返回值决定谁先拿到本次发射名额。槽号也参与随机数计算。同一 sample 重跑 `11_em0022_00_310` 第 23 轨时，曾在同一帧观察到存活数量相差 15。

启用后，额外的计算着色器按槽号从小到大选择足量空槽，把其余空槽暂时标为不可用。原版发射程序照常执行。随后的计算恢复被跳过的清位和计数，进入原有更新流程。主时间轴和绘制重放都采用此规则。屏幕发射、环形覆盖、尝试全部槽和满容量发射不改变调度。该选项控制的是**哪些槽能发射**，不保证槽内的序号、排序或其他并行程序绝对可重复。做实验仍应保留重复基线。

两个本机样本重复 6 次，逐帧的坐标与存活数一致。`11_em0022_00_310` 第 23 轨测 80 帧，`11_em0071_00_000` 第 1 轨挂 `ch90_071_0000.mesh` 测 18 帧。两例各抽 4 帧固定机位，A/A 像素差均为 0。第一例把挂点提高 4 米后，第 3、8、16、40 帧分别有 787、1,223、1,526、1,892 个像素变化。检查见 `tests/efx/check_stable_slots.py`、`tests/efx/check_gpu_mesh.py`。

## 扭曲和亮度扩散

在 Wilds 的 Stage → Scene 里选 Checkerboard background。MCP 的 `efx_render` 传 `"checkerboard":true`，`efx_compare` 则传 `"render":{"checkerboard":true,"yaw":20,"pitch":-30}` 和新的 `out` 目录。交替色块只覆盖深度还保持为清屏值的像素，参与后面两种场景图的生成。统计时按物理分辨率重建棋盘，再做和 PNG 一样的居中裁切和缩放。颜色从边缘采样，铺满画面的特效仍建议用固定机位的 A/B 比较。

- GPU `Distortion` 读取前面已绘制的全尺寸颜色。Wilds 的程序表与 DD2 的 SSR 段不同，旧偏移会把 29 / 30 转到光照图集的 33 / 34。`11_em0162_00_021` 第 1 轨用 `BillboardDistortionShader`。在 640×360、第 4、10、18 帧、固定机位开启稳定选槽，将 `influence` 从 50 调到 0 后分别有 1,258、2,402、1,163 个 RGB 像素变化。关掉偏移仍可能有透明混合。
- `LuminanceBleed` 的 19 条原作轨道都为 `type=1`。使用 Wilds 的 `DownSampleUtility` 将场景颜色的宽高各缩为 1/8。CPU 的五个浮点字段写入从 +96 开始的五个常量，GPU 使用自己的常量表。`efx_trace` 中 `sub=13` 且 `downsample=true` 表示请求该输入。`RibbonLbNoSoft` 和 `RibbonLengthLuminanceBleedShader` 的像素程序读取 `primDownSampleTex`。受光的 `RibbonLiFgLbNoSoft` 与 `RibbonDtLiFgLbNoSoft` 没有这个采样，给着色器填常量并不能保证它会使用该效果。
- `11_evc0013_50_016` 第 2 / 3 轨为 GPU / CPU Ribbon。把 `bleed`、`slide`、`colorScaler` 一起改为 300、1、20 以放大差异，第 9 帧测得 129 / 46 个像素变化。GPU 第 4 帧还没有粒子，改前、改后和空棋盘一致。调整多个字段只证明这组输入有反应。检查见 `tests/efx/check_post.py`。未对齐游戏完整后处理、场景灯光、动态曝光和其他取样阶段。

## DepthOperator 表面筛选

Wilds 的 `DepthEmitter` 和 `DepthCollision` 都读 `CollisionStencil.y`，右移 5 位后取低 5 位，用于测试 GPU item 11 的 +20 掩码。预览将深度和表面编号同时光栅化到两个目标上，清屏处保持 0。Stage → Scene → Collision stencil 或 MCP `"scene":{"collision_stencil":4}` 指定统一的场景表面编号。0 到 15 对应 `ignoreStencilValue0` 到 `ignoreStencilValue15`，16 对应 `ignoreSkinnedMesh`。16 只测试这一个掩码，不会创建蒙皮几何。默认为 0。默认模拟相机与零高地面同高，做碰撞实验时建议使用 `"camera":{"position":[0,8,8],"pitch":-45}`。

`tests/efx/check_depth.py` 在静止空气下以每秒 6 米向下发射单粒子，开启 `ignoreStencilValue1`，`frontDistance=.2`、`backDistance=.5`。从 1.75 米出发，第 25 帧表面 0 时反弹模式 Y 为 .55，贴附模式为 .05，换为表面 1 均为 -.75。没有 Listener 时，`DepthCollision` 在粒子年龄不超过约 0.15 秒时跳过通常的表面检测。从 .35 米出发会在这个时间窗内穿过地面。发射模式另测 0、1、4、8、15、16 这六个编号。

本机 301 个带该属性的文件，572 条轨道，前 12 帧 226 条有粒子，550 条实际检查了绘制命令。先前因 stencil 标志无法构建的 28 条已可构建。最初单独排除的 `11_pl_debuf_freeze` 第 10 轨已接入下文的 HQSS 查询。

## AssignCSV 和 DestinationCSV

GPU 能接管 `VanishArea3D` 等存活判断时，先载入 `.efcsv` 供设备使用。旧流程在 CPU 判断存活性时提前跳过了这一步，造成 23 个 `positionList unread`。`11_evc0105_50_040` 第 5 轨所用表有 3,919 行，首帧 6 颗粒子的世界位置扣除发射器平移后，都能在表里找到。最大分量误差 0.0000122 米。

`DestinationCSV` 对应 Wilds GPU item 48，记录长 60 字节，每粒子另存 116 字节。+28 开始是位置、旋转、缩放和颜色的字节偏移与行数。四张表和 `AssignCSV` 共用一个缓冲区。`EmitCS_Phase1` 选择行与延迟、时长，`UpdateCS_Phase1` 计算饱和到 0～1 的插值时间 t。`interpolateType` 低两位的响应如下。

| 值 | 权重 | t = 0.25 时 |
|---|---|---|
| 0 | t | 0.25 |
| 1 | t² | 0.0625 |
| 2 | t(2−t) | 0.4375 |
| 3 | t²(3−2t) | 0.15625 |

单粒子从原点到 (0.25, −0.5, 0)，固定 2 帧延迟、4 帧插值，四种模式逐帧比对通过。原作 3 条目标表都只用位置且 `interpolateType=2`，旋转、缩放和颜色只核对了表入口，时长随机区间的末端约定仍需原生对照。`11_em0070_11_052` 第 2 轨、`11_em5010_004` 第 3 轨和 `11_em5011_002` 第 3 轨在第 20 帧分别有 523、6、27 颗粒子。检查见 `tests/efx/check_csv.py`。

## Trigger 事件

原作 30 条 GPU Trigger 都在 `TypeGpuMesh` 上并配有 `PtVortexelPhysics`。预览执行 Wilds 自带的 `ResetTrigger` 和 `CollectTrigger`。`efx_trace` 和 `efx_compare` 的 `trigger.count` 是这一帧通过筛选的总数，`stored` 为缓冲区实际存下的位置数，`positions` 最多返回 `limit` 个坐标。原始 xyz 来自 `ParticleStructures` 的位置列，未叠加渲染偏移。并行追加顺序可能不同。游戏端对这些事件的监听和后续回调未运行。

- `triggerOnStart=1` 用出生标志筛事件，`11_em1152_00_000` 第 11 轨将上限设为 2，首帧 16 次、存 2 个位置，下一帧清零。`maxTriggerNum=0` 直接作为位置上限传给程序，仍能读出计数。游戏提交常量前是否再次转换 0 值还需核对。
- 关闭出生触发时，物理反馈设置状态位 8。程序对比相邻速度差的平方与 item 52 的 +8。预览按速度单位将 `speedThreshold` 平方写入，原生写入方式未独立验证。离线单球从 .35 米以 6 米/秒落下，第 4 帧记录 Y 约 .0405，阈值从 8 提至 12 不再记录。撤掉地面同样没有事件。测试见 `tests/efx/check_trigger.py`。
- 只支持 GPU `triggerType=0`。CPU 轨的 Trigger 暂无事件收集，静态粒子预览可继续。

## GPU Listener

Wilds 的 `SpawnListener` 读取来源轨的粒子结构，每颗来源粒子有自己的计时器、请求数和位姿。`EmitListener` 用状态位 9 封锁未获许可的空槽，`UpdateListener` 跟踪存活粒子。来源轨与监听轨分别批量提交到设备。模拟在对应更新后复制来源状态，在监听轨提交前完成来源队列，并在消耗计数之前保存每颗来源粒子的 4 字节计数和 124 字节变换等数据，供 Stage 单独播放和倒回时使用。这个缓存每个更新帧占 `128 × 来源容量` 字节。若来源恰好在最后一颗粒子死亡时结束，保留它最后的位置和朝向，再清掉存活状态。

`efx_trace` 的 `listener` 给出 `emitter`、`action`、每个来源能用的槽数 `per_source`、总发射请求 `requested`，以及本帧请求数非零的来源槽数 `active_sources`。`sources` 展示前 `limit` 个来源槽和各自请求数。`efx_compare` 也比较这些字段。请求数与最终 `count` 可能不同，后者包含之前就存活的粒子，也会受到空槽限制、寿命和删除区域影响。例如 `11_gm253_000_01` 第 3 轨首帧收到 256 个请求，但实际存活为 0，临时去掉 `VanishArea3D` 则为 256。

- `actionType=1` 读来源粒子状态位 17。本机单球的 `PtVortexelPhysicsSimple` 触地时这一位从 0 变 1，下一帧复位，能引发一次监听。`markHitParticle` 打开后多设置位 27，下一帧仍为 1。关闭该属性并不会禁止碰撞监听。
- `actionType=2` 看出生位 2，延迟由每个来源计时，整个监听轨必须从第一帧开始接收。预览将 `spawnNum`、`intervalFrame` 和 `emitterDelayFrame` 的上下限转换为下限与跨度，`loopNum`、`spawnFrame` 本身就是下限与跨度。单粒子延迟 0 在第 0 帧响应，延迟 2 在第 3 帧响应。游戏写入这些范围、距离和相对变换的惯例仍待对照。
- `actionType=3` 看上一次存活、本次死亡的转换。`11_em0082_00_005` 第 4 轨监听第 3 轨，第 55 帧第一次有请求，第 64 帧以后仍可 Solo 预览。
- 支持 `reactionType=1`、非嵌套的 GPU 和 3D CPU 来源，接收槽数需为来源槽数的整数倍。32 份文件 55 条监听轨，斜俯视相机和稳定选槽测 100 帧，55 条通过绘制命令检查，41 条有粒子。部分 GPU 来源的请求数和峰值仍有波动。检查见 `tests/efx/check_listener.py`。

### CPU 雨滴驱动 GPU 雨花

两条 CPU 来源都没有可见的 GPU 碰撞位。预览取同一槽、同一代粒子相邻两帧的世界坐标，与场景平面或三角形求交。命中时将交点、法线和事件位传给 `SpawnListener`，雨滴本身保持原轨迹。出生和死亡由槽位序号、存活变化决定。接收端沿用设备上的三个监听程序及回放记录。CPU 到 GPU 的变换、随机输入和命中条件是预览近似，游戏是否通过相同机制发出事件尚无证据。

看 `efx_trace` 和 `efx_compare` 的 `cpu_events` 可以区分 `births`、`hits` 和 `contacts` 给出的交点。另看 `listener.requested` 确认监听器实际发出的请求。

- `11_evc0014_50_001` 第 1 轨监听第 0 轨。默认地面，第 7 帧首次命中。高度改成 2 米，第 2 帧命中。只有 y=3+0.04x 的三角形时，第 1 帧命中，粒子和交点一致。禁用全部表面后 110 帧无请求。把 actionType 改成 2 或 3，可以分别观察首帧 9 个来源同时出生和第 68 帧的首次死亡。
- `11_evc0010_50_013` 第 5 轨监听第 1 轨。第 50 帧首次命中。第 51 帧虽然没有新交点，之前的来源仍会按循环设置发出请求。

## 波浪网格的位移和法线

`TypeMesh.recalculateNormals` 同时要求网格带法线重算区。Wilds 的 `VFX_ExpensiveTransparent_Wave` 用 `PreTransformStaticVFXCS` 读取世界矩阵、`UserMaterial` 和替换后的 `DisplacementMap`。预变形和重算法线使用当前帧与前一帧两份位置，绘制走 `ForwardPreTransformVfx`。普通 `ForwardStaticVfx` 自己就会算位移。系统法线程序指定 `computeskinning.sdf.250206176`，避免 PAK 中另一版同名文件的歧义。

- 作用范围为单粒子、非实例化、无实例参数行、着色类型 16 的静态网格。仍禁用依赖场景的 DPGI。没有推断多粒子共享目的顶点缓冲的调度。
- `11_em0157_00_100` 第 3 轨，固定机位，打开棋盘底，`efx_compare` 取第 5、15、32 帧。重复组均为 0 像素差。`DisplacementMap` 换 `systems/rendering/NullBlack.tex` 后分别改变 0、18,971、23,170 像素。改 `WaveControl` 为 `[0.5,0,0,0]` 后改变 0、24,559、28,459 像素。关法线重算则第 5 帧已能看到差异。颜色、光照和位移幅度尚未做游戏实拍校验。`11_evc0019_50_074` 第 24 轨要等到第 30 帧才发射。见 `tests/efx/check_wave.py`。

## 网格的取景和槽位矩阵

Stage 的 Fit 和 `efx_render` 的 `fit=all/frame` 使用原网格的包围盒和当前世界变换。CPU 包括非实例化和实例化的 `TypeMesh`，GPU 包括 Wilds 的 `TypeGpuMesh`。旋转、负缩放和非均匀缩放都参与计算。这里估计的是静态模型外框，不包括网格拖尾的形变、材质顶点位移或各个子部件的裁剪。

`efx_trace` 启用绘制检查时，存活粒子的 `mesh_world` 是变换的前 12 个数，按行展开的 3×4，平移位于索引 3、7、11。GPU 在构造实例之后读取 `VfxWorldInstances`，分批处理，只缓存各帧包围盒和请求的样本，以免把所有粒子的矩阵都留在内存里。`11_em0022_00_310` 第 23 轨与 `11_em0159_00_306` 第 20 轨开稳定槽，取 0、1、7、21、63、64、65 帧，共 1,124 个存活实例，矩阵平移与该槽的 `position+offset` 一致。只改材质的预变形不会改这组矩阵。

## 2D 和默认 GUI 目标

普通 2D 与 `DrawOverlay` 的默认目标都可以在 REasy 里预览。默认目标要求 `segment/cameraID/renderTargetID` 全为 0，预览用 2D 主画面代替游戏 GUI 合成，其他目标仍会报告 `gui`。`efx_trace` 的 `screen` 是每个 2D 槽位实际提交的 `xy`、`rgba`、两项半精度 `extent` 和排序后的 `order`。普通四边形记录的是半宽高，cutout 记录完整尺寸。这里是设计坐标，还没做窗口缩放。

- `eff000130_0` 第 1 轨用 `efx_set_parameter` 设 `PositionX=960`、`PositionY=540`，在 640×360 的预览中中心约为 320、180。`PtSort` 的 `ByPosition=0` 假定同深度保留槽顺序，`ByAlpha=1` 用 3D 的排序实现按提交的 alpha 升序，`None=2` 不排。现有 30 条带排序的原始 2D 轨都用 0，1 通过编辑测试。`IgnoreSettings` 复用既有标志。
- `11_ms512001_0042_000_2d` 第 0、1 轨是 `TypeNoDraw`，`PtLife` 通过 `PlayEmitter` 启动三个嵌套公告板。`PtTransform2DClip` 复用逐粒子曲线，父矩阵控制子层位置，公告板尺寸和转角来自本层。子层跟随和排序规则待原生验证。
- 25 个文件 60 帧，44 条 2D 轨和 4 条隐藏父轨通过绘制检查，43 条有粒子。`eff0100_0` 第 1 轨、`eff0100_1` 第 3 轨、`eff0111_01` 第 1 轨的发射数是 0，仅测试时把 `spawnNum.s/r` 都改成 2。`eff0111_20` 第 1 轨将 `Range_X/Y` 改为 100、80 得到 18 粒子。`eff020213_0` 第 1 轨由 `ParticleNum` 控制，设为 6、`ScaleX/Y=1` 后可分别试 `AngularVelocity2DDelayFrame.delayFrame=[10,0]` 和 `[0,0]`。第一个数是中心，第二个是随机半径。其他输入一样时，前者第 11 帧的首粒子横坐标与后者第 2 帧相同。见 `tests/efx/check_flat.py`。

## 读取属性最终提交的绘制常量

给 `efx_trace` 或 `efx_compare` 加 `"constants":["cbEmissiveRate","cbAlphaRate"]`，或者用 `["*"]` 探索当前布局。按每帧第一个直接绘制命令取样，`constant_source` 给出程序、块大小、可用的部件和槽号，未匹配名称在 `unmatched`。嵌套命令标为 `nested`，不会把子层的常量当成父层的。无直接绘制时没有常量值。取样在 Stage 构造命令之后、渲染器补场景值之前，不能保证每个成员都被程序读取。

- `offset` 是相对本次提交常量块的字节偏移，`u32` 和 `f32` 为同一组位的无符号整数和浮点解读。按字段含义使用。比较常量时按位判等并给 `xor`，不受粒子数值的 `epsilon` 过滤。`["*"]` 的比较只展开变化项，完整值可查各组的 `trace.json`。
- `TypePolygonClip` 的 `colorRate`、`alphaRate`、`intensity` 对应 `cbEmissiveRate`、`cbAlphaRate`、`cbIntensity3D`，支持基础属性、曲线和表达式更新。现有 7 个带曲线的多边形使用 `colorRate`，另有一条由表达式更新该值。`11_evc0019_50_084` 第 2 轨第 5 帧开始绘制，`cbEmissiveRate` 为 1.5，第 70 帧为 1。`11_gm504_000_03_01` 第 1 轨使用 TIMER 表达式，第 40 帧为 1.7，第 120 帧约 1.2712。
- `11_evc2030_50_015` 第 27 轨运行 `efx_compare`，选 `frames=[1,15,32]`，`constants=["*"]`，640×360，yaw 20、pitch -30。单个变体编辑 `{"op":"set_clip","item":"TypePolygonClip","track":"colorRate","action":"replace","keys":[{"frame":0,"value":0},{"frame":31,"value":0}]}`。重复组的前后读数和像素都一致，变体仅 `constants.cbEmissiveRate` 变化，首帧偏移 268 的值从 5 到 0，三帧差异像素分别为 2,444、4,040、3,817。烟团变黑但轮廓还在。适用范围取决于具体混合模式和着色器。见 `tests/efx/check_constants.py`。

## 拖尾、颜色和材质表达式

- `efx_trace` 与 `efx_compare` 开启 `ribbons=true`。`TypeRibbonParticle` 的 `ribbon` 给出 `group/head/active/count`，`joints` 依次为位置、切线、U、打包 RGBA（R 在低位）、缩放。同组不同粒子返回同一条带。比较时 `ribbon.joints` 报告变化节点最多的样本槽、节点数和第一处差异，受 `epsilon` 影响。
- `11_it02_001` 第 1 轨用 `{"op":"set_parameter","parameter":"Color","values":{"color.r":0,"color.g":255,"color.b":10}}`。第 6 帧 26 个节点都改色。静止时各点重合，图像差分为 0。设 `"scene":{"owner":{"0":[-1.5,0,0],"12":[1.5,0,0]}}`，640×360，yaw 20、pitch -20，第 3、6、11 帧分别有 108、151、203 个差异像素。
- `TypeRibbonParticleMaterialExpression` 按 primitive 标志位 11 启用，和网格的位 7 分开。`11_em0008_00_021` 第 6 轨第 5、15、20、37 帧 `EmissiveIntensityParam` 第 4 行 `lanes[1]` 为 45、45、43.9067、22.5。发射后要有足够节点才能画出带子，第 5 帧已有粒子但还没有绘制命令。
- `RepeatArea` 回绕时平移 `TypeRibbonFollow` 和对应材质类型的历史控制点，分别使用世界和局部位移。`tests/efx/check_ribbon.py` 固定速度测试 5 种组合，26 帧多次回绕，对齐头部后和无限制轨迹的偏差不超过 0.000003 米。这是几何连续性测试。原生回绕处理与逐粒子表达式标志仍待验证。重编 `fastparticles` 后应有 `RIBBON_UPDATES=1`，旧模块继续报告回绕和节点颜色表达式未支持。

仅当 Wilds `TypeRibbonFollow` 的 `shapeDivision=1`、`splineDivision=0`、`stretchType=1` 时，预览按两个端点拉伸一段处理，保留文件值并标记近似。这符合 `11_evc0001_50_029` 第 3 轨、`11_evc2018_50_001` 第 0 轨和 `11_evc2018_50_007` 第 27、28、29、56 轨。六条在各自发射后都有两个活动点。第 29 轨延迟 70 帧发射。第 0 轨的第 12 帧两端点间距和随机抽到的 `reach` 一致，和显式设为 2 的采样结果相同。尚未验证 Wilds 引擎在这种配置下的几何形状。

## MeshEmitter 自带网格和贴地

`11_em5210_000` 第 5 轨的 `MeshEmitterExpression` 没有任何 solver。`MeshEmitter` 自带 `11_em5210_00_pos_00.mesh`，本地 X、Y 缩放为 1.5。对这种不带骨骼的指定网格，预览先缩放再按 `rotationOrder` 旋转，再乘发射器变换。空表达式不再挡住预览。按字段名推测的表达式槽覆盖独立网格的缩放和角度、`yNormalRange`、颜色和遮罩的平铺与偏移、两个阈值。局部旋转表达式用度，文件原值用弧度。切换部件、通道或外部骨骼网格的局部变换仍会报未支持。

默认场景中 `PtVortexelSnap` 的射线与地面平行，`failedTo=2` 会清掉所有粒子。直接设置以下 `scene` 即可用原始文件看到地面上的粒子。第 0 帧 600 个粒子，Y 约 0.0999 m。第 45 帧 640×360、yaw 30、pitch -32 有 2,557 个非背景像素。`tests/efx/check_owner.py` 另用去掉贴地的试验验证 32 个出生点的局部轴、缩放和 90 度旋转。

```json
{"owner":{"0":[[1,0,0,0],[0,0,-1,0],[0,1,0,0],[0,1.5,0,1]]}}
```

## GPU Layout 中的异常行

1,412 条带寿命的 GPU Layout 中，8 条含未知寿命状态。原始读写和 `saved_layout` 保持原样。只有当同一张表既有未知寿命状态，又含非有限数或绝对值达到 2⁶⁴（平方即超出 float32）的浮点值，Wilds 预览才尝试恢复。需要行数和各数组宽度均匹配。留下状态 0–3、寿命计数处于 16 位范围且三个寿命字不全为零、各浮点以上述标准可用的行。所有数组同时按原序筛选，拖尾点按每粒子的宽度整块保留。首帧发射数和设备数据使用同一份预览副本。保留数、跳过的原索引区间见 `approximations`。这是近似处理，常规编辑产生的非有限值仍会报错。

- `11_evc0103_50_029` 第 24 轨保留 1 至 7 共 7/33 行，延迟 130 帧，首帧均值 [2.1001, -2.8937, 1.5409]。第 31 轨保留 226/265 行。第 25 轨以及 `11_evc0031_50_051`、`052` 的第 1 轨没有可恢复的保存行，使用常规 Spawn。
- 上述五轨和第 23 轨对照，均实测 156 帧无异常，预览后重写字节一致。`tests/efx/check_layout.py` 还覆盖了每粒子两点的拖尾行重排、正常文件的严格拒绝逻辑和不含极值的未知寿命。

## DepthOperator 的 HQSS 查询

`operator=3` 运行 `SendDepthCollisionHQSS → HQSSFetch → PostDepthCollisionHQSS`，`operator=4` 改用发射时的 `SendDepthEmitterHQSS` 和 `PostDepthEmitterHQSS`。三个阶段都来自本机 Wilds 的 `depthoperatorcoprocessor.vsdf`。使用静态场景分支，物体 ID 取决于光栅化的三角形编号，每 21,845 个三角形一组 16 位索引。支持平地、Stage 的静态实心模型和 MCP 的 `scene.triangles`。没有场景骨骼、动态物体、动态表面跟随或独立的 HQSS 拖尾段。第 4 种模式用编辑测试，库中只有第 3 种。

`triangles` 是三角形数组，每个三角形由三个世界空间 XYZ 点组成，顺序决定法向。它们供 CPU 实体碰撞和深度查询使用，不画可见模型。地面在列表末尾，`ground=null` 可去掉，`collision_stencil` 对所有面统一设置。以下场景可用于 `11_pl_debuf_freeze` 第 10 轨。

```json
{"ground":null,"owner":{"0":[0,0.4,0]},"camera":{"position":[0,8,8],"pitch":-45},
 "triangles":[[[-4,-0.6,-4],[0,0.4,4],[4,1.4,-4]]]}
```

- `efx_trace` 第 63、64、65 帧各有 50 个粒子。本机每帧有 22 个查询。渲染调用使用独立相机，移除 `camera` 后设 yaw 0、pitch -35、640×360，第 20 帧有 2,302 个非背景像素。
- `hqss.count` 是本帧查询数。`samples` 按提交顺序抽取前 `limit` 条，顺序可受并行调度影响，与粒子槽位无对应保证。结果包含从 0 起计的 `triangle`、`query`、`input`、返回的 `position`、重心 `weights` 和解码的 `normal`。初次投射用位置，已贴附后可直接查询上一帧的三个权重。回读在 Post 清除查询计数前复制，随普通帧批次取回，常规播放不读回。
- `tests/efx/check_depth.py` 以 6 m/s 向下发射。模式 3 在 −0.25、0、0.2、0.45 米的地面均停在相应高度，取消地面或忽略表面后第 25 帧为 −0.75 米。斜面在第二个索引块，命中点满足 Y=0.25X+0.4，法向约 [−0.2425, 0.9701, 0]。第 11 帧的返回权重与第 12 帧的输入完全一致。

## GPU 粒子写入二维流体

需要重编 `fastparticles` 并确认 `fastparticles.PARTICLE_GRID == 1`。旧扩展仍用空密度图，保留共享目标和运动模糊的拒绝条件。DD2 的 `FluidSimulator2D` 仍用原先的 CPU 源路径。

- Wilds 的 `FluidParticle2DSimulator` 从原生运动步骤取对齐网格的平面、方向和尺寸，按帧保存上游 GPU 发射器的回放位置。Solo 模拟器仍会收到未显示的 `FluidParticleEmitter`。暂停保持网格不变，MCP `actions` 也可用 `pause`、`step`、`resume`。
- `FluidParticleEmitterWrite` 把粒子写到密度、速度、压力和世界位置纹理。`PostProcess2CS` 处理历史输入，平面移动时由 `CalcSourceId` 和 `Reproject` 重投影，目标分辨率不同时使用 `UpresCS`。深度来自预览相机和场景几何，Vortexel 障碍使用水平地面占据位。
- `gridfluid2d.sdf.250206176` 负责平流、旋度、散度、Jacobi 迭代和投影。绘制读回求解后的密度和速度，颜色使用 EFX 自带色带。单帧时间按 `delta / (1/60)` 归一化。
- 同一格子允许多个粒子覆盖。`scene.stable_slots=true` 下按槽位递增顺序写，避免同时写入的调度差异。会增加派发次数，默认关闭。相机和各轨共用一套预览场景。投影参数、源衰减顺序、格子平移和密度恢复系数仍为推断，未复现外部水场、网格风、运动模糊阈值和游戏里的共享纹理生命周期。

`efx_trace`、`efx_compare` 的 `fluid=true` 需要相机和绘制检查。`source_density`、`source_velocity`、`source_pressure` 是注入端，`density` 和 `velocity` 是求解结果。速度按向量长度统计。返回非零格子数、峰值及坐标、总量和非有限格子数，按需读取 `obstacle`。`draw_checked` 只表示能建立命令，验证密度请用 `fluid`。

以 `pak://11_em0162_00_055` 为例，以下参数可用于 `efx_compare`。

```json
{"name":"smoke","container":1,"frames":[6,24,48],"fluid":true,"scene":{"stable_slots":true},
 "render":{"pitch":-8,"yaw":10,"position":[0.35,1,4]},"out":"smoke-ab",
 "variants":[{"edits":[{"container":2,"item":"FluidParticleEmitter","values":{"densityScale":0}}]},
             {"edits":[{"item":"FluidParticle2DSimulator","values":{"sourceDensityScale":0}}]},
             {"edits":[{"item":"FluidParticle2DSimulator","values":{"sourceVelocityScale":0.5}}]}]}
```

本机三帧 A/A 的数值和像素差均为零。第 48 帧基准源图 218 格、结果 2,615 格。前两组都消去 4,272 个变化像素，只有第一组让源图也为空。第三组源图仍有 218 格，结果增至 18,176 格，与基准相差 25,328 个像素。

本机 PAK 找到 49 个带目标的文件、59 条源轨和 45 条模拟器。默认相机前 60 帧每 15 帧采样，38 条模拟器有非零密度。`11_em0082_00_020` 平面位于 Z=10，相机移到 [0,1,80]。两条 `debuf_stench` 要让 DepthEmitter 看到地面，相机移到 [0,1,5]、俯仰 −10°。`11_em0159_00_001` 等待 60 帧才发射，采至第 95 帧。调整后同文件有源的 42 条均有非零密度和速度，所有采样均为有限数。`tests/efx/check_particle_fluid.py` 覆盖两级注入、Solo 成像、暂停、双源、移动网格和占据位。

## 共享流体目标和根记录检索

`efx_find_examples(kind="roots")` 查顶层根记录，返回的 `kind="emitters"`、`container` 可以直接用于 `efx_get`。查普通轨道时可在 `items`、`exclude`、`where`、`select` 的类型名前加 `root.`，例如查同一目标的源轨。

```json
{"items":["FluidParticleEmitter"],"where":{"root.FluidParticleEmitterTarget.userDataPath":{"contains":"11_em0158_2dfluid_00.user"}}}
```

对 9,245 份 EFX 扫描根记录，52 份有 `FluidParticleEmitterTarget`。其中 49 份有源或模拟器。`11_evc1003_50_035`、`11_evc1003_50_036`、`11_evc1005_50_088` 只有目标配置。

接收端在 Stage → Scene → Fluid sources… 填相对资源路径，每行一份 .efx 文件。MCP 在 `scene.fluid_sources` 给相同的路径列表，也接受 `pak://唯一名称` 和 `doc://已打开的名称`。检查两份文件都启用了全局目标且 `userDataPath` 一致。各自使用自己的参数和随机流，预览时同步开始、共用场景输入。多个源按给定顺序写入。没有推断游戏中的触发时机、左右脚动作、多个物体的独立位姿或全局纹理的其他使用者。不会写入接收文件。

- `11_em0158_00_060` 和 `11_em0078_00_709` 第 1 轨可用 `{"fluid_sources":["pak://11_em0158_00_711"],"stable_slots":true}`。相机 [0,5,12] 俯仰 −20°。前者第 70 帧，把源文档第 5 轨 `densityScale` 设为 0，再用 `doc://sender` 引用改动，差 13,591 像素，速度仍有值。移除源后密度和速度均为 0。`11_em0158_00_710` 和 `714` 还需要 MeshEmitter 的宿主，`710` 已用 `art/model/character/ch90/158/0000/ch90_158_0000.mesh` 试通。
- `11_pl_pfluid_000` 第 1 轨的 `TypePolygon` 基础 alpha 为 0。用 `fluid=true` 即使没有直接绘制也能读出网格。`11_pl_slid_w_001` 第 7 轨作为源时，第 15 帧 1,048 个非零密度格子。`11_pl_si_000` 和 `11_pt_si_000` 的外部参数 `ESI_SPEED` 默认 0。在各自文档用 `efx_set_parameter` 设成 6 后，分别作为唯一源测得 1,039 和 1,594 个非零格子。

## 找到 MeshEmitter 的宿主

Stage → Scene → Emitter mesh… 显示每个模型能匹配多少条外部发射轨。选择后沿用当前角色的动作，没加载动作时用该模型的绑定姿势。也可以手填模型资源路径。选第一行恢复 Stage 角色。此项只影响预览。

MCP 先用 `efx_open` 打开 `pak://11_evc0026_50_301`，取名 `a`。再用 `efx_owner_meshes` 查询。

```json
{"name":"a","container":18}
```

- 不指定 `container` 时查全文件的顶层发射器。`requests` 需要宿主，`assigned` 已有 `meshPath`。候选先按匹配轨道数排列，同分时优先使用 `via.effect.MeshMaterialEmitter`。`selection` 在只查一条时列出 LOD、组号、部件 ID、材质、子网格和三角形数量。把候选的 `scene` 传给 `efx_simulate`、`efx_trace`、`efx_render` 或 `efx_compare`。
- 怪物和装备从文件名定位预制体，检查 effect provider 是否引用同名 EFX。`origins` 中的 `provider` 为空表示缺少该引用证据。事件文件沿 `EventEffectManager.Elements` 找到特效，再沿 `TargetGameObject` 的 GUID 查场景对象。例中管理器名指向 EM0160_00，GUID 实际连到 EM0160_50，两个道具也复用该特效。只有 `ch90_160_5000.mesh` 匹配第 18、19 轨。
- `11_evc2003_50_020` 的 42 条发射轨需要分开实验。`fish_02` 只匹配 35 条，`veg_02` 覆盖其余 7 条。`origins` 里的 `any_of`、`all_of` 来自场景变体控制器。不要把不同食材的匹配结果叠成同一帧。预览不自动猜测游戏当时的角色、部件显隐或料理选择。
- 名称被改过、共用特效或要换模型时，传 `hosts` 数组，元素为 `.pfb` 或 `.mesh` 资源路径。例如 `{"name":"shared","hosts":["gamedesign/enemy/_prefab/character/em0157_00_0.pfb"]}`。

本机 39 份文件的 579 条外部发射轨里，577 条查到匹配项。共用的 `11_em_crystal` 和 `11_em_molded` 各一条用上述手选宿主。按模型分别跑 16 帧，558 条见粒子，另 21 条延长到 240 帧，最晚在第 90 帧第一次发射。合并后 579 条都有粒子并通过绘制命令检查。这个检查不衡量图像相似度。见 `tests/efx/check_surfaces.py` 和 `check_owner.py`。

### 控制宿主部件的发射

Stage → Scene → Enabled mesh parts… 和 MCP `scene.enabled_parts` 接受部件 ID 列表，也可以按播放帧给不同的列表。`[]` 禁止新粒子，帧值 `null` 恢复全部。首次设定之前默认全开。MCP 还需提供 `scene.owner_mesh`。

```json
{"owner_mesh":"art/vfx/mesh/enemy/em0071/11_em0071_00_100.mesh","enabled_parts":{"0":[],"3":[10],"6":[],"8":null}}
```

只有引用宿主且打开 `MeshEmitter.syncEmissionWithPartsEnabled` 的轨道受影响。使用实际选中 LOD 的部件 ID，`efx_trace` 和 `efx_compare` 返回 `surface.part_id` 及组号 `surface.part`。`11_em0071_00_000` 第 1 轨对应 ID 10、组号 0，临时打开同步后，第 0、2、5、6、8 帧依次有 0、0、21、21、42 个粒子。实现假设部件隐藏时继续走时间和更新已有粒子，丢弃当次发射，不累积补发。没有原生可见性数据验证这点。

实测 `11_evc2003_50_020` 第 0 轨，指定 `11_evc2003_fish_02.mesh`，部件 7。固定相机和 GPU 分配顺序，比对第 4、10、20 帧，原样重复每帧 0 像素差。`enabled_parts=[]` 后每帧均从 50 个粒子降为 0，2,676 个像素改变。再单独关闭该轨同步开关，三帧与基线完全一致。

### 用点云布置火点

Stage → Scene → Point clouds… 可输入下例 `point_clouds` 内部的 JSON 对象，MCP 可以把整段作为 `scene`。打开 `pak://11_cm_grassburn_fire` 第 5 轨，观察第 6、18、34、41 帧。

```json
{"point_clouds":{"2":{"0":[[-1,0,0]],"10":[[1,0,0],[2,0,0]],"35":[]}},"stable_slots":true}
```

- `PointCloudEmitter.usePointListID` 打开时，按 `pointListID` 选列表，关闭时用 0。每个列表可以直接给固定点数组，或按播放帧切换整个数组。点可写世界坐标三元组，或平移放在最后一行的 4×4 矩阵，支持朝向和正缩放。首个键之前和 `[]` 之后为空。清空会影响新发射，旧粒子继续更新。
- `useSpawnNumFromPointCloud` 用点数代替每次发射的数量，延迟、间隔和池容量仍生效。没有提供对应 ID 时保留 `limits.spawns` 提示。`efx_trace` 和 `efx_compare` 报告 `point_list` 的 ID、是否提供、点数与开关。每次选点允许重复，3 个点发射 3 个粒子时可能有未用的点。
- Wilds GPU 读第 42 号记录，依次为 local 标记、资源字节偏移、当帧和前帧点数。`EmitCS_Phase1` 将随机数乘以 N−1 后四舍五入，保存索引。`usePointCloudLocal` 打开时使用对应世界矩阵，关闭时把点的位置换到发射器局部坐标。后续跟随还受 `ParentOptions.particleUseLocal` 和继承时间影响。CPU 端用相同思路估算，保留 CPU 随机源，`point_index` 给出选择结果。需要带 `POINT_CLOUD` 的 fastparticles。没有游戏侧的动态点来源或 CPU 逐粒子实测。
- 本机 4 个燃烧和烟雾文件的 13 条轨在配置点列表后均有粒子且完成绘制检查。两条 `TypeNoDraw` 的脚本贴花仍未执行。上例第 34 帧有 60 个粒子，关闭按点数发射后是 35 个，固定相机 640×360 有 289 像素变化。4 帧原样重复的像素差均为 0。见 `tests/efx/check_cloud.py`。

清空列表会解除跟随。油面燃烧 `11_cm_oilburn_fire` 第 2 轨临时打开 `particleUseLocal`，索引 0 在第 2 帧跟随点从 x=3 移到 13，第 4 帧清空后回落到发射器，GPU 将索引改为 `0xffffffff`、继承率改为 0。第 6 帧恢复同号点 x=23，旧粒子没有跟过去。CPU 预览据此处理解除跟随。

### GPU 序列帧混合

`UVSequence.textureBlend` 占 GPU 第 7 号记录偏移 24 的 bit 10。Wilds 在 `ParticleStructures` 里为前一个图案的 UV 和混合权重单独留了 12 字节，在偏移 384 乘以对齐粒子数的位置。屏幕发射器还有偏移 396 处的一个字。因此 Wilds 按 400 字节分配，DD2 仍按 384 字节分配。

原版顶层 147 个文件中有 298 条 GPU 轨设了该开关。实际变化取决于图集、播放进度和渲染程序。`11_evc0013_50_086` 第 2 轨只有一张静止的烟雾面片。在同一相机下渲染第 5、12、24、48、64 帧，旧布局各帧逐像素相同，新布局相邻帧分别有 22,750、27,079、34,894、33,085 个像素变化，原样重复 5 帧各自相同。`11_it10_002` 第 6 轨只有一个图案，采样的五帧前后没有像素变化。见 `tests/efx/check_render.py`。

原版开混合的 GPU 轨道按第 0、1、2、5、10、15 帧抽样，未见活动的再每 5 帧抽到第 150 帧。`11_evc1003_50_057` 指定事件宿主。7 条仍未发射的轨道按最大发射延迟再加 60 帧检查。298 条都通过绘制命令检查，267 条在采样帧有活动位，246 条出现非零混合权重。239,329 个活动槽次里这三个浮点值均有限。未包含实际游戏环境和脚本。

## 查看 GPU 运行参数和各粒子状态

`efx_trace` 直接从这次模拟取样。例中先把 `pak://11_evc0013_50_086` 打开为 `smoke`。

```json
{"name":"smoke","container":2,"frames":[0,5,6,12,24],"fields":["frame","velocity","sizeScalar","color"],"gpu_items":["Life","UVSequence"],"limit":1}
```

- 轨道的 `gpu_layout` 列出可选项、未匹配项、item 编号、输入字节位置和每槽步长。`gpu_items` 接收类型名数组，`["*"]` 取全部。`samples[].gpu_items` 来自这次派发的 `ItemBuffer`，已包含表达式和参数覆盖。`gpu_emitter` 直接列出 `GpuEmitterInstance` 计数器，`spawnNum` 会被内核用作分配计数，不等于本帧出生数。
- `particles[].gpu` 是 `GpuParticleBuffer` 在模拟更新后保留的各 item 的槽位数据。步长为 0 表示该项没有独立的逐粒子块。`u32` 和 `f32` 是同一组位的两种读法，需区分标记、半精度数对、索引和普通浮点数。`efx_compare` 也支持 `gpu_items`，用 `gpu_items.Life` 区分提交参数、`gpu.Life` 区分槽位。每项返回变化的字节偏移和异或值，槽位变化只留首个例子。原样复跑用来检查噪声。
- `particles[].record` 来自公共的 `ParticleStructures`。`fields=["*"]` 增加前一帧局部和全局位置、秒数、颜色倍率、变换等。外层 `position + offset = world`。`record.position` 是粒子局部位置，`transformX/Y/Z` 分别包含三个世界轴的系数和位移。`life` 的状态、阶段总帧、剩余帧来自高 4 位和两个 14 位整数。出生帧尚未写入 `life.alpha`，看 `record.color` 的 RGBA。`point_index` 为点云索引，解除跟随后省略。`uv` 的 `cell` 与 `previous_cell` 是图集 UV 偏移。上例第 5、6 帧从 [0.75,0.5] 向 [0.875,0.5] 混合，权重约 0.40、0.75。
- `11_it01_902` 第 7 轨的单粒子对照，固定 128 帧寿命和 6 m/s 风力。将 `transitionRate.s` 从 1 调为 0.25 后，第 0 帧输入发生变化，随后公共速度和世界位置变化，但 `PtVortexelWind` 自身的两个槽位字未变。单独把 `keepFrame` 改成 [110,110]，则提交参数和槽位都变化，`life.remaining` 第 3 帧从 125 降至 107。见 `tests/efx/check_gpu_trace.py`。
- 只有请求的帧会排入额外的读回，暂停帧复用同一个 GPU 步。读回预算按批次约 32 MiB，到达后提前提交，网格等待构造完毕。大粒子池配合 `gpu_items=["*"]` 仍会增加传输量。

### 让闪电触发命中特效

`PtLightningColliderAction` 可以在 `TypeLightningExpensive` 的射线命中后启动 `PlayEmitter` 或 `PlayEfx`。使用带 `BOLT_IMPACT` 的 fastparticles，`efx_trace` / `efx_compare` 的 `bolt_impacts` 按帧报告触发次数、槽号、序号、估算的透明度、命中点和法线。`ribbons=true` 可以同时看有抖动的绘制端点和原始射线落点。`efx_simulate(include_children=true)` 用 `path` 区分命中、分支和普通子发射器，子轨可能同名。

- 对 `Attack_Put` / `Attack_Enemy`，在 Stage → Scene → Lightning targets… 填世界坐标三角形，或在 MCP 传 `scene={"enemy_triangles":[[[-10,-10,2],[0,10,2],[10,-10,2]]]}`。默认与静态地形、深度及光照独立，启用 `triangle_depth` 时也写入渲染深度，没有目标时射线穿过。普通地面命中仍走 `ground` 和 `triangles`。
- 原版 `11_gm202_000_01` 第 12 轨用上例时，第 6 帧射线已命中，第 7 帧触发分支，命中动作在第 11、13、13、23 帧各触发一次。将 `invokeAlphaThreshold` 调成 0，首次提前到第 6 帧。设为 1.1 后没有触发，和原样在第 11、14、20 帧有 4757、5222、3292 像素差。开启 `stable_slots`，固定 640×360 相机，原样重复 5 帧像素差为零。
- `11_em0156_00_052` 第 1 轨，`ground=-1.25` 时第 9 帧触发两次外部 `11_em_stab_000`。同一存活粒子仅触发一次，复用槽可以再次触发。使用射线命中点作为子发射器原点，按照 `ignoreParticleRotation` 保留或去掉粒子旋转。目前以到达末端的出现动画包络判定阈值，排除末端装饰性色带，尚未在游戏内验证朝向、时机或动态目标。见 `tests/efx/check_lightning.py`。

### 按地表或自定义组选发射器

原版有 1,834 个文件带实际分组，覆盖 23,647 条顶层轨道。另有 34 份内嵌 `PlayEmitter` 带自己的分组。默认仍播放全部。Stage → Scene → Effect groups… 双击一组可以单选，再勾选其它组可组合。每份文件或内嵌动作独立。Reset 恢复全选。选择只影响本次预览。

1. `efx_groups(name="x")` 列出当前文件 `$root`、可读取的外部 `PlayEfx` 和内嵌数据。`$root#1.1` 表示当前文件的第 1 号动作、第 1 号 item，两个编号都从 0 起。`linked=false` 可跳过外部文件。`levels` 给出源文件的类型和 UVar 路径，`groups[].indices` 是发射器下标。`rows` 统计原文件中的同名记录数。原版共 14,061 行，按文件内名称合并后有 12,382 个名称。原始数据不改。
2. 向 `efx_simulate`、`efx_trace`、`efx_compare` 或 `efx_render` 的 `scene.groups` 传组名或数组即可筛选主文件。多个名称取并集，空数组只留未分组的发射器。不同文件用对象单配，例如 `{"groups":{"$root":"Group_1","$root#0.0":["ShinZaku","Through"]}}`，实际名称以 `efx_groups` 为准。未知名称会报错。41 个文件有 `Group_1&&&Water` 这类组合名，要按完整名称选择。还没有来自游戏的材质、天气或 UVar 自动切换规则。
3. 过滤在模拟前生效，关联动作、Listener 和随机数也可能受影响。`status.group_enabled` 表示是否入选，`group_source` 标出来源。`only` 仍只控制报告或绘制范围。共享的外部流体源独立播放。13 个原版文件里的某些发射器既有成员关系又设了 `ungrouped`，预览始终保留，`conflicts` 列出重叠下标。
4. 用 `pak://11_em0156_00_052` 第 1 轨，`scene={"ground":-1.25,"stable_slots":true,"groups":{"11_em_stab_000":"Rock"}}`。只把外部命中特效改为 `Water` 或 `Snow`，第 5 帧像素相同，第 9 帧都触发两次，第 27 帧对岩石组分别有 4135 和 4252 像素变化，原样复跑五帧均为 0。`11_pl_slinger_035` 的 `$root#0.0` 选 `ShinZaku` 时保留 9 条内嵌轨道。见 `tests/efx/check_groups.py`。

## 查找和修改 PtBehavior

在本机的 9245 份 Wilds EFX 内发现 2916 个文件有 `PtBehavior`，共 10433 个条目，含内嵌动作 1345 条。按文件内存储次数统计，不重复展开外部引用。27 种脚本类，序列化属性可拆成 176775 个值。这里使用 EFX 的属性和本地枚举表，读取与修改均不需要游戏或托管脚本。不同目录有同名文件，遇到 `11_acc004_102_03` 或 `11_ch048_1000` 时请使用完整 PAK 路径。

- `efx_behavior(name="x")` 列出所有脚本的 `scope`、`container`、`item` 和类名。再加 `container`，必要时提供 `scope="$root#0.0"` 之类的内嵌地址，返回 `values`、`types` 和可用的贴花与光源单位枚举。打开外链时请直接指定对应的 EFX 文件。`efx_find_examples` 的 `where` 与 `select` 可用 `PtBehavior.className`、`PtBehavior.DecalPrefab`、`PtBehavior.Extent.z` 等，查询范围仍为文件顶层。
- `efx_set_behavior` 使用返回的键名。`efx_batch` 与 `efx_compare` 的编辑步骤使用 `op="set_behavior"`。只改已存在的属性，不补出假定的 C# 默认值。颜色可传打包整数或 4 个 RGBA 字节。原始对象和数组保持顺序。`EffectDecal_V2` 的 `VariableName` 被改名时同步更新同级的 `VariableNameHash`，除非显式给定后者。本机原版 8197 对均匹配 UTF-16LE Murmur3。
- `efx_copy_behavior` 从已打开的同版本、同脚本类借用具名的完整属性。用 `efx_behavior.property_names` 中的顶层名字，可补缺或覆盖，连同嵌套成员一起拷贝。`scope`、`item` 指定目标，`source_scope`、`source_item` 指定来源。每次一次撤销。
- 示例用 `pak://11_cm_grassburn_fire` 第 4 轨。下列步骤可一起传给 `efx_batch`，作为一次撤销。下标 22 来自原版字符串，不代表它在用户覆盖列表里的排序。见 `tests/efx/check_behavior.py`。

```json
[{"op":"set_behavior","values":{
  "ScaleXYZ.s":1.5,
  "Extent.y":0.25,
  "BaseColorMod":[255,0,64,128],
  "OtherMaterialParamater.OtherMaterialParamList.OtherMaterialParamList[22].ValueF":0.5
}}]
```

### 预览 EffectDecal_V2

Wilds 的 Stage → Scene → Preview script decals 或 `scene={"decals":true}` 会在地面生成灰色受体，把贴花写入 G-buffer 后再受光。`ground=null` 关闭受体。选项默认关闭。重用原版 PFB 的 `via.render.VolumeDecal` 或 `via.effect.VolumeDecalVfx`、MDF2 的 26 号材质类型和 MMTR 的 `CustomMaterialVolumeDecal`。在同一发射器里可同时看到多个贴花。`efx_trace` 的 `particles[].decals[]` 给出每个粒子的变换、路径、优先级、动画结果、额外参数及纹理覆盖。`efx_compare` 的 `image.draws.decal_draws` 是本帧的投影请求数，另查 `failures` 和像素差异确认画面。

```json
{"name":"x","container":4,"frames":[1,5,8,12,29],
 "scene":{"decals":true,"stable_slots":true},"out":"./burn-test",
 "render":{"yaw":5,"pitch":-54,"width":640,"height":360},
 "variants":[{"edits":[{"op":"set_behavior","values":{"EmissiveIntensity":0}}]},
             {"edits":[{"op":"set_behavior","values":{"EmissiveMod":[0,110,255,255]}}]},
             {"edits":[{"op":"set_behavior","values":{"ScaleXYZ.s":1.15}}]}]}
```

- 上例先打开 `pak://11_pl_slinger_029_jimen` 为 `x`。第 4 轨只有脚本贴花，固定相机重复渲染 5 帧均 0 像素差异。第 29 帧禁用自发光、改蓝、放大三个版本分别变化 8105、8200、21656 像素。`11_cm_grassburn_fire` 的第 4 轨需要 `point_clouds={"4":[[2,0,1]]}`。回归见 `tests/efx/check_decals.py`。
- 本机 3861 个实例引用 153 个预制体。3859 个可走自定义材质路径，`11_evc0106_50_005` 的两个直接贴图实例暂未实现。按完整资源名跑 1395 份文件，16 帧内 1235 份有投影记录。这里统计的是模拟，未逐个验证可见性。
- `scripts_not_run` 仍保留 `PtBehavior`。仅根据序列化值和 CPU 粒子状态推算盒投影、旋转、跟随、寿命阶段、遮罩、UV 镜像、颜色和随机缩放。没有执行 C#。地形搜索只对水平面有效，缺省值、优先级和参数覆盖顺序需实机校准。投影轴冲突、缺预制体、参数名未匹配等记录在 `approximations`。

### DrawSubscene 和材质的外部 RTEX

在 Stage → Scene → Subscene sources… 逐行填入带 `DrawSubscene` 根属性的 EFX 资源路径。MCP 的 `scene.subscene_sources` 还能引用 `pak://` 或 `doc://`。在 `efx_find_examples` 中选 `kind="roots", items=["DrawSubscene"]` 查找来源。单独打开来源文件依旧直接预览其图元，便于修改。

```json
{"name":"receiver","container":1,"frames":[12,90,120,180,240],
 "scene":{"decals":true,"subscene_sources":["pak://11_gm650_000_01_ss"]},
 "render":{"width":640,"height":360,"yaw":5,"pitch":-54},"out":"./subscene-test",
 "variants":[{"scene":{"subscene_sources":[]}}]}
```

- 以 `pak://11_gm650_000_00` 为 `receiver` 用 `efx_compare` 执行上例。来源有 90 帧延迟。640×360 下第 12、90 帧断开来源与接入相同，120、180、240 帧分别有 2556、9603、13927 像素不同。5 次同帧对照都是 0。两份文件用作可控实验，实际触发配对、相对原点与起始时刻仍需游戏侧证据。
- 各来源有独立时间轴与根参数，共享场景、相机、动作和取样号。要提前触发，可以单独打开来源，修改 `Spawn.emitterDelayFrame.s` 和 `.r` 后引用 `doc://来源名`。Solo 只过滤主文档。`efx_trace` 的 `subscene_draws` 标出来源、轨号、程序和纹理。`efx_render` 的 `draws.subscene_draws` 为仍在播放的外部绘制数。
- 重用解析出的 `Art/VFX/VFX_SubScene_RenderTarget.rtex`，本机为 960×540、R11G11B10_FLOAT。在主 G-buffer 前清黑并绘制独立图元，读取远平面深度，使用同一视图。空来源、延迟和回退都重新清黑。接收者按材质的 RTEX 路径查找。没有重建游戏场景的深度、遮挡及环境光，贴花以外的材质能否看出差异还取决于材质开关与照明。
- 本机 179 份来源文件，490 条顶层 TypePolygon、27 条 TypeNoDraw。按延迟再加 36 帧，有 471 条顶层图元轨产生绘制，另有嵌套图元。组合检查见到的 13 种图元 VSDF 都能提交。`tests/efx/check_subscene.py` 验证了原始描述、来源限制、多来源同号轨、未保存编辑和倒放清空。

## PtBehavior 点光源与多轨对照

Stage 的 Scene 菜单可勾选 Preview script lights。MCP 使用 `scene.lights=true`，两者默认关闭。`EffectLight5000lm` 和 `EffectLight1500lm` 逐粒子读取位置、颜色、透明度和寿命。`efx_trace`、`efx_compare` 的 `particles[].lights[]` 包含 `item`、`position`、`color`、`alpha`、`amplitude`、`candela`、`range`、`radius`、`start`、`curve` 和 `min_roughness`。`Unit` 在本机 RSZ 类型中是 `via.render.LightPowerUnitType`，0 表示流明，1 表示坎德拉。流明按全向点源换算为强度。`scene.light_scale` 是预览环境额外的倍率，在 `EnableIntensityScale` 为真时使用。

先打开 `pak://11_hit_elem_dragon`，#1 是红色的 `TypeNoDraw`。灯位在原点附近，把测试面放低一米。下例可直接传给 `efx_compare`。

```json
{"name":"x","container":1,"frames":[1,3,5,6],"scene":{"lights":true,"ground":-1},
 "out":"./red-light","render":{"pitch":-54,"yaw":5,"width":640,"height":360},
 "variants":[{"edits":[{"op":"set_behavior","values":{"Intensity":0}}]},
             {"edits":[{"op":"set_behavior","values":{"Unit":0}}]}]}
```

- f1 强度 10，f5 寿命透明度 85/255，估算强度 3.333。4 帧重复原值无像素差异，关闭强度后分别变化 56,360、52,080、42,020、30,193 个像素。设置 `ground=null` 可以去掉中性接收面。
- `efx_compare` 默认只画跟踪的轨道。可以用 `render.only` 指定一组共同绘制的轨道，传 `[]` 画全部。仍然只追踪 `container`。打开 `pak://11_em0159_00_306`，`container=6`，`scene={"lights":true,"ground":null}`，`render={"only":[6,20],"yaw":5,"pitch":-30}`。帧 5、11、22、37、46，#6 的 `Intensity` 从 30 改为 300，#20 前向网格第 22 帧改变 317 个像素，重复原值无变化。没有可见地面。

Wilds 的延迟与前向程序直接读取 112 字节的 `LightParameterSRV`。所有 32 个深度分片复用同一候选位图，着色器负责按距离筛选。`tolerance` 内的两个半精度系数分别对应一次项、二次项，`ext.xy` 提供常数项与衰减起点。序列化的 `AttenuationCurve` 名称到系数的映射、默认值、近源半径处理和振幅插值是估算，随机序列独立于粒子模拟。没有运行 C#，`scripts_not_run` 仍保留 `PtBehavior`。不包含动态阴影、间接光反弹、体积散射或实际环境曝光。见 `tests/efx/check_lights.py`。

本机 1,077 份 EFX 含 1,831 个顶层点光脚本，其中 1,559 个 `EffectLight5000lm`、272 个 `EffectLight1500lm`。另有 295 个在内嵌动作中，在不同场景输入下也都触发过。默认样本播放 16 帧，1,606 个顶层脚本输出非零光强。延长播放后达到 1,820 个。余下 11 个按下表全部取得非零输出。这一统计验证光源数据生成和 112 字节打包，未逐一对照游戏画面。

|条件|文件和轨道|
|---|---|
|随机发射 0 或 1 个粒子，改用 sample 3 或 2|`11_em0156_00_066` #9 用 3，`11_em0156_00_100` #8、#14 用 2|
|等待公式指定时间|`11_em0164_50_015` #5 在 f106 亮起，`11_em0166_00_201` #52 在 f216 亮起|
|改变 EFX 外部参数|`11_pl_slinger_200` #1 的 `ShellLife=0.5`，`11_st101_sandstorm_001` #17 的 `Progress=1`，`11_it05_005` #1 的 `NoteLife=0.9`|
|改变武器状态|`11_it07_101` 和 `11_it11_011` #1 的 `ChargeRate=0.8`，`11_it11_007` #1 的 `IsBoost=1`|

例如 `11_it07_101` 的 `TypeNoDrawExpression.noDraw.alpha` 是 `ChargeRate * ChargeRate * ChargeRate`，0.8 的三次方量化为 130/255。可在 `efx_compare` 中临时使用 `{"edits":[{"op":"set_parameter","parameter":"ChargeRate","values":{"value":0.8}}]}`。布尔参数请用 `boolValue`。

### 聚光灯

`scene.lights` 同时处理 `EffectSpotLight` 和 `EffectProjectionSpotLight`。19 个普通和 6 个投影脚本均取得非零光强，含终止事件触发的内嵌脚本。`11_em0166_00_193` 的 `$root#1.0` 需触发父级 #2 的 `PtLife.status=4`，测试用了 `actions={"12":"finish"}`。本机六个投影脚本都使用 `NullWhite.tex`。其他投影纹理、选定对象和阴影未实现。

方向取粒子旋转与变换矩阵合成后的局部负 Z 轴。天气特效的灯在空中，旋转 −π/2 后朝下，`11_em0009_00_projectionlight` 的两盏灯在 X=±6 处朝向中间。`Spread` 和 `Cone` 取小、大值作为内外全角，同角度时使用窄过渡。像素着色器使用角度的余弦、饱和、除以 `Falloff`、再次饱和及平滑插值。脚本与着色器的映射仍待原生对照。

用 `11_st104_blizzard_002` #1，帧 10、30、60，地面 0，yaw 5、pitch −68，640×360。f60 相对关灯的像素变化为 56,596，把 `Spread/Cone` 从 135/135 改为 20/45 后降至 1,553。反转 `Transform3D.localRotation` 的 X 分量使其朝上，3 帧与关灯完全相同。

### 定位内嵌光源

`efx_simulate(include_children=true, scene={"lights":true})` 逐帧统计每条轨道及子轨道的 `lights`，即便 `every` 很大也保留首次、末次有效发光帧及最强单灯的 `peak_frame`、`peak_candela`、`slot`、`item`。`scope` 对应动作所在文件及内嵌路径。同一子轨道重复实例合并统计。无有效光时参考 `first_frame` 是否为空，未激活的脚本可能无 `lights`。

在默认样本、延长播放、切换样本、`finish`、外参和碰撞面的组合下，295 个子点光、25 个聚光及 1,831 个顶层点光均至少一次产生了非零光强。例子如下。

* `11_em0153_00_130` 用 `ground=0.3` 播放 30 帧，父级 #1 至 #6 触发 `$root#1.0` 下的 #1、条目 #10，最高约 93.69 cd。关闭地面没有这个触发。
* `11_em0164_50_107` 用 `ground=null` 和 `triangles=[[[-30,-30,55],[0,30,55],[30,-30,55]]]` 提供前方碰撞面。
* `11_gm577_000_02` 将 `Charge` 设为 1 可走满蓄力分支。

## 用外参关键帧驱动原文件

Stage → Scene → External parameters… 列出文件值、范围、临时预览值。展开可查看引用公式、容器和条目号。每行可直接填一个 JSON 值或按帧编号的对象。留空用文件值，Reset 清除临时输入。仅本次预览生效，不影响保存和撤销。`efx_parameters` 可取得相同信息，`readers` 含 `$root#动作.条目` 中的引用。它给出公式引用关系，当前模式可能不读取该槽。跨文件 `PlayEfx` 的引用请在文件自身查。

```json
{"name":"x","container":1,"frames":[0,3,5,8,10,12],
 "scene":{"lights":true,"ground":-0.4,"parameters":{"ChargeRate":{"0":0,"10":1}}},
 "variants":[{"label":"empty","scene":{"parameters":{"ChargeRate":0}}},
             {"label":"full","scene":{"parameters":{"ChargeRate":1}}}],
 "render":{"width":640,"height":360,"yaw":5,"pitch":-54},"out":"charge-test"}
```

将 `pak://11_it07_101` 打开为 `x` 后，上例可传给 `efx_compare`。默认采样号 0 下 #1 在第 5、8、10 帧的 alpha 分别是 31、130、255。原样重跑六帧都无像素差。与恒为 0 相比，第 8 帧变化 31,310 像素。第 10 帧与恒为 1 的对照相同。脚本灯光和地面受体均为预览估计。

* `scene.parameters` 适用于 `efx_simulate`、`efx_trace`、`efx_compare` 和 `efx_render`。`samples[].parameters` 记录 trace 和 compare 的实际采样输入。变体给出的 `parameters` 整体替换基线该项。`efx_set_parameter` 仍用于编辑文件本身。
* 浮点数及四个 0–255 的 RGBA 字节线性插值，颜色四舍五入。布尔值填 `true` 或 `false`，到指定帧切换。按 Stage 的绝对帧号计，暂停保持，恢复时使用恢复帧的插值。首键之前用文件值，末键之后保持最后值。范围作为参考，方便测试边界。类型 4 的骨骼名也按键切换。
* 动作内嵌和 `PlayEfx` 同名同类型子参数随父级更新。异名或不同类型保留各自默认值。独立的流体和子场景来源使用自己的根参数。`Spawn.ignoreParentExternParameters` 的精确作用未确认，当前不按此位切断继承。
* 库存 697 份声明外参，628 份有 14,415 次数值及颜色公式引用。8 次未声明，`efx_parameters.undeclared` 单列哈希和推定名称。`11_guide_005` 的吸引偏移对应 `11_guide_002` 的 `Route_posX/Y/Z`，`11_ch03_085_0001` 的 `blendType.colorRange` 对应 12 个其他文件的 `SColor_A`。可按这些名字试值，前提是文件有对应哈希。没有指定的未声明输入保留求值器原有的 0 回退。
* `11_guide_005` #2 用 `Route_posX={"47":0,"55":4}`，原 `Attractor.attractPosType=2` 只读位置。改成 0 则偏移参与求值，第 48 帧出现速度和位置差异。`11_gm577_000_02` #28 的 `Charge={"0":0,"8":1}` 在第 8 帧开始发射。`11_st101_sandstorm_001` #17 的 `Progress={"0":0.5,"10":1}` 第 4 帧过阈值，受发射间隔影响，第 43 帧有首个粒子。见 `tests/efx/check_parameters.py`。

### 末端骨骼参数

4 份藤蔓文件有 19 个类型 4 参数，共 27 处字符串引用。库存均为 `TypeStrainRibbonMaterialExpression.expression.terminalJointName` 的单变量字符串求值器。可指定骨骼名绑定 `owner_mesh` 或 `scene.joints`，也可在播放过程中换目标。未给名字保留条目原有末端，指定但没有对应姿势时使用发射器坐标系。`efx_trace` 的 `terminal_joint` 报告所选名字和 `bound`，`ribbons=true` 可检查 `particles[].ribbon.terminal` 和 `shape`。任意拼接表达式尚未实现。

```json
{"parameters":{"Chest":{"0":"A","9":"B"}},
 "joints":{"A":{"0":[-1,1,0],"7":[-2,2,0]},"B":{"0":[2,3,0.25]}}}
```

用此 `scene` 播放 `11_em_ivytrap_00` #1。第 7 帧与固定 A 完全相同，第 9 帧与固定 B 相同，固定相机比固定 A 差 6,281 像素。原样重复五帧像素差均为 0。浅色背景更便于观察深色藤条。另给 `11_em_fallivy_01`、`_03`、`_05` 以及 `11_em_ivytrap_00` 各参数独立的平移骨骼，播放 85 帧，27 条轨道均有绑定。每条首帧存活粒子的末端对比骨骼平移、末端偏移和形状偏移之和，最大绝对误差 1.67×10⁻⁷ 米。此项为预览内部一致性检查。

`status.joint_names` 列出本轨道 Motion 登记的姿势名，`missing_joints` 表示播放期间遇到过缺失。没有实际执行的骨骼查询可能不会报告缺失。Wilds 吸引器若缺目标骨骼，按无骨架预览处理，以发射器变换为基础。原先仅提供部分姿势时会把未提供的骨骼作为空目标传给底层，导致 6 份带外参的文件中断。

回归覆盖了本机所有 697 份有外参的文件。每份用临时外参键及一个测试骨骼播放 6 帧，读取 14,415 处数值和颜色引用、27 处骨骼名引用，9,719 条顶层轨道中 6,979 条在窗口内出现粒子，697 份均无文件级异常，未保存的序列化结果均保持原始字节。该测试不衡量原生还原度。

## 区分公式求值与实际输出

`efx_trace` 和 `efx_compare` 增加 `expressions` 与 `instances` 两个可选列表。使用既有时间轴的记录，不重复执行公式。举例，打开 `pak://11_it07_101` 后调用 `efx_trace`。

```json
{"name":"x","container":1,"frames":[0,3,8,10],"expressions":["noDraw.alpha"],
 "instances":["TypeNoDraw.color"],"scene":{"parameters":{"ChargeRate":{"0":0,"10":1}},"lights":true}}
```

* `expressions` 可用类型名、槽名、`类型.槽名` 或 `["*"]`。`evaluation_layout.expressions` 含原公式文本、运算符编号及整个播放窗口内的求值次数与首末帧。`samples[].expressions` 只列该帧记录到的原始求解结果，按调用顺序排列。颜色通道是四元组。暂停和条件未满足都可能没有记录。这里只观察 Stage 的发射器求值器，原生逐粒子、字符串和材质也可能有各自处理，不能仅凭零次断定无用。末端骨骼请另看 `terminal_joint`，材质请用 `materials=true`。
* `instances` 可指定类型、`类型.成员` 或 `["*"]`。返回该帧发射器更新后保留的 Motion 输入，按内部名分组。`evaluation_layout.instances` 列出可读成员，`unmatched_instances` 和 `unmatched_expressions` 标明没有匹配的选择。未激活帧可能仍有初值或上次值。部分运算只修改粒子，不更新此表。
* 第 8 帧，`ChargeRate=0.8` → `TypeNoDrawExpression.noDraw.alpha` 约 0.512 → `instances.TypeNoDraw.color` 第四字节 130 → 粒子颜色 alpha 130 → 估计光强 5.098 cd。另一个例子是 `11_ch03_085_0001` #4 给 `SColor_A` 赋红色，`TypeRibbonChain.range` 和公式结果都变了，但 `ranged=0`，颜色范围关闭，粒子主色没变。见 `tests/efx/check_evaluations.py`。

## 发射器速度与风速

Wilds 公式的 `EM_SPEED` 接入和 DD2 相同的速度读取。读取发射器变换当前与前一位置的距离除以秒数。`Spawn` 在变换更新之前求值，通常看到上一时间步的速度。`Life` 和 `UVSequence` 在更新后求值。不要强行让三个阶段共用同一个速度。

* `11_pl_slinger_037` #1 使用 `scene={"owner":{"0":[0,0,0],"3":[0,0,0],"15":[1.2,0,0]}}`。用 `expressions=["*"]` 检查第 3、4、5 帧。`life.vanish` 的原始公式输出依次为 40、20、20。`spawn.intervalFrame` 则为 8、8、0。实际发射仍受倒计时和随机范围约束。
* `11_em0046_00_003` #1 的 `Saturate(Ceil(EM_SPEED - 3))` 在同一路径下第 5 帧升到 1，第 15 帧产生首个粒子。未接速度时无粒子。离线原生参考新增五个 `speed-` 样本，每个 140 帧、三种种子，包含反向、停止和高速。独立驱动和预览使用相同的 X 坐标序列，输出保留 `owner_x`。合计新增 2,100 个时间步、5,882 个存活槽帧，14 组字段无差异。另试的 `11_em0082_00_052` #6、`11_gm200_000_06_03` #3、`11_em0008_00_200` #3 和 #5 未能在独立驱动中运行，没有纳入一致性样本。
* `WIND_SPEED` 暂取统一预览风速向量长度。`11_pl_slinger_029_jimen` #7 用 [0,0,0]、[-7.5,0,0]、[0,6,8] 时，间隔公式分别输出 20、15、10，对应消失阶段公式为 1、0.625、0.25。`wind=null` 保留缺少输入提示。尚未对照原生环境风、局部阵风和遮挡。
* 296 份含速度变量的原始文件，各播放 18 帧两轮。第一轮挂点静止且无风，第二轮前 12 帧位移 [1.75,0,0.5]，风速 [0,6,8]。`EM_SPEED` 引用 1,822 次，`WIND_SPEED` 627 次。同一公式可同时用到两者，合计 2,318 个不同槽。两轮均无文件级异常，2,080 个槽取得求值记录，268 份文件的 2,008 个槽出现差异。两个场景同时改变运动和风，单项归因见 `tests/efx/check_speed.py`。未记录的槽可能未触发或其属性尚未接入，例如 `VortexelWindEmitterExpression`。

## 局部风源和受风粒子

`VortexelWindEmitter` 在 441 份 Wilds EFX 中出现 505 次，含 40 个内嵌源。379 份还包含 `PtVortexelWind`。源可以在 `TypeNoDraw` 上工作。Stage 的 Scene → Local wind emitters 默认开启。Wind sources… 接受额外 EFX 资源路径，MCP 的 `scene.wind_sources` 也接受 `pak://` 和 `doc://`。只共享风场，各文件独立播放。`scene.local_wind=false` 暂停局部风的影响，保留 `scene.wind` 和属性本身。`wind=null` 关闭风输入。新 CPU 路径需要重编 `fastparticles` 并确认 `LOCAL_WIND=1`。

- 每帧采集仍活着的源粒子，下一次更新统一采样，避免依赖轨道顺序。暂停保留上次采样，重启清空。Solo 只过滤绘制。`VortexelWindEmitterExpression` 处理速度、三轴盒尺寸、半径、长度、两端半径和压力上下限。库存有 63 条表达式共 74 个使用中的槽，其中 61 个速度、12 个半径、1 个盒深度。`WIND_SPEED` 仍取全局风速，避免风源对自身递归求值。
- GPU 使用 Wilds `vfxincludes` 的 `EmitCS_Phase1WithVortexel` 与 `UpdateCS_Phase1WithVortexel` 场外分支。`gOutOfRangeVelocityInfos` 记录为 80 字节，风速、半径比和八面体编码的方向为半精度，旋转四元数和形状的逆矩阵为单精度。场外网格的 8 格引用同一组记录，域为各轴 ±65536 米，以着色器做精确形状筛选。按 `vortexelturbulenceoutofrange` 的 Build 上限，每类取前 16 个，超出时提示。CPU 直接解码相同字节，按每个粒子的世界位置采样。
- 盒子取归一坐标的最大绝对值，球取模，柱体只取 XZ 径向距离，圆台按 Y 插值两端半径。四种方向为定向、向外、水平向外、水平切向。五条衰减取 1、1−r²、1−r⁴、min(1,2−2r)、1−r。加速组含全局风，覆盖组从零开始，每组逐轴取正负极值相加，两组按该轴绝对值占比混合。
- 源的中心、局部轴、长度按全长、粒子尺寸继承、`useLife` 按出现和消失系数调速、延迟一帧是预览假设。实际游戏中场内的流体传播、气压、遮挡、室内掩码、户外风标记及剔除没有参与这条场外路径。原生 CPU 也未对照。`status.approximations` 保留说明。
- `efx_trace` 和 `efx_compare` 的 `wind_field.sources` 给出本帧输入，`next` 是选定源下一次更新的输出，`skipped` 是超过上限的数量。`origin` 和 `at_particles` 为世界原点和记录位置上的场速。粒子坐标是积分后的，仅供检查空间分布，实际加速还受采样时机、限速、阈值和过渡率影响。

用 `efx_open` 打开 `pak://11_pl_slinger_042` 并命名为 `fx`。以下 `efx_compare` 请求可观察 #3 对 #8 的影响。

```json
{
  "name": "fx", "container": 8, "frames": [0, 3, 6, 9, 14, 20],
  "scene": {"stable_slots": true}, "variants": [{"scene": {"local_wind": false}}],
  "out": "E:/Temp/efx-local-wind",
  "render": {"width": 640, "height": 360, "yaw": 12, "pitch": -15}
}
```

`tests/efx/check_local_wind.py` 将静止单粒子分别放到 CPU 和 GPU，在旋转和非均匀尺寸下比较 4 种形状 × 4 种方向，6 帧坐标分量误差不超过 0.0002 米。另测射程外、衰减、重叠组、跨文件、生命周期、动态表达式及绘制重放。在上述相机和帧下，`11_pl_slinger_042` #8、`11_pl_slinger_036` #9、`11_em0156_00_041` #4 的重复渲染全部一致，关闭局部风后第 20 帧分别改变 476、1623、115 个像素。这是离线程序和输入的对照，不能据此推定原生视觉一致。

对包含风源的全部 441 份文件先用 `wind=[3,0,0]`、稳定槽位、24 帧检查，全部可回写相同字节。首轮 406 份发布非零场，357 份同时存在可用的受风路径。复查其余样本时修正了 `TypeBillboard3D` 未使用的 Z 尺寸会压平风盒的问题，`11_st101_wind_000` 的 15 个盒子均恢复。连同延长时间至 72 帧或延迟后 20 帧、移动宿主，共新增 22 份。另有 8 份 `11_gm008_*` 依赖 `PtProjection`，把测试地面设到各自局部 Y 下方 1 米均可出风。`11_em0082_00_000` 在第 8 帧发 `finish` 后，#20 的内嵌风源在第 10 帧开始生效。合计 437 份在至少一种场景下发布风场。余下 `11_evc0009_50_025` 原始速度为 0，`11_st101_sandstorm_002`、`11_st102_heavyrain_004`、`11_st104_blizzard_000` 的内嵌风源生成数区间均为 0。这里统计的是可采样场，未要求场内存在受风粒子。

## 粒子光照读回

`efx_render` 的 `lighting_samples` 和 `efx_compare` 的 `render.lighting_samples` 设为 1 到 32 时，在每次请求的绘制结束后，按实际执行的光照批次返回 `particle_lighting`。默认 0 无读回。渲染设备需要读回完整结果缓冲区，数量设置只限制每批返回的行数。建议用 `only` 限制绘制范围。单纯的 `efx_trace` 不执行这一步。通过 `efx_compare` 时，渲染侧的诊断写入 `render.json` 和 `comparison.json`，也参与 `changes` 和重复组比较。

* CPU 路径含网格。`primitivecslighting` 输入每条 80 字节，含采样位置和半精度直接、间接光系数。输出 `PreCalcParticles` 每条 32 字节，给出漫反射、阴影值和雾。这一序号是光照记录序号，细分或带状特效可用多条记录。它表示本次预计算的结果，未合并之后的历史反馈。
* GPU 公告板、多边形和网格在 `lightingvfx` 执行后，从重放自身的存活掩码选取槽位。`ParticleStructures` 中 `64 × aligned` 开始是雾，`112 × aligned` 开始是光照结果。GPU 飘带取两端颜色至少一个非零的 `RibbonParticleSegments`，每段 128 字节，偏移 64 和 80 为两端光照，100 为粒子索引，112 为雾。只有实际提交相应计算的绘制才能提供记录。
* `lights=true` 时，之前两条预计算路径已拿到灯数，却把 `LightParameterSRV` 留空。受控重放中可读到非有限值。现与场景共用 112 字节灯记录。带时间反馈的效果仍可能受跳帧和历史光源姿态影响。
* `tests/efx/check_particle_lighting.py` 设 `ground=null` 排除地面，使用稳定槽位、480×270、yaw 5、pitch −20，在第 4 和 7 帧比较灯与接收轨道。第 7 帧 `11_em0046_00_132` #3 → #7、`11_gm651_000_03` #1 → #11、`11_em0100_51_010` #1 → #5 关灯后分别改变 511、1384、677 个像素。`11_em0046_00_561` #3 → #11 的第一条漫反射从约 [442,2223,3532] 变为 [0.955,0.955,0.955]，图像没有差异。`11_em0002_50_110` #13 → #17 的 GPU 网格可同时读到光照变化和画面变化，另有延迟光照参与。不能只凭画面推断参数没有执行，或把整个像素差异归给某个计算程序。

## 间接光输入

`scene.indirect` 和 Stage 的 Scene → Indirect lighting… 可给 Wilds 着色器提供受控的线性 HDR RGB。省略或传 `null` 保持此前预览。已有环境光、直射光、脚本灯光和曝光保持各自原来的路径。这里不生成游戏世界的探针、遮挡、反弹和时间历史。

* `{"diffuse":[1,0.3,0.1],"specular":[0.1,0.2,1]}` 设置前向程序的两个屏幕纹理，缺省的另一个为黑。`DPGIForwardCB` 开启并选半分辨率，`DPGIGIDSRV2` 与 `DPGIGISSRV2` 用于前向实体粒子，后缀 3 用于前向网格。提供任一字段即启用该分支。使用 `[0,0,0]` 时仍走已开启的分支。
* `{"volume":[5,0,0],"scale":0.5}` 为粒子和透明材质提供均匀红色。也能设置下方的单格光照体。`min` 和 `max` 是世界坐标。8 个角从最小 XYZ 起，X 最快，依次是 Y 和 Z。着色器用 `DPGITransCB` 和 2×2×2 的 `DPGITransGIDSRV` 线性插值，越界钳到边缘。`scale` 默认 1，只乘体光照。两路可叠加配置，`efx_compare` 的每个变体会整体替换 `indirect`。
* `efx_render` 和有图像的 `efx_compare` 返回 `prepared_indirect`，是本次准备绘制时绑定的资源名。是否真的执行了采样还要看程序分支。`lighting_samples` 提供的粒子中心与光照采样位置可能不同，例如 GPU 公告板会加上粒子位移和光照偏移。

```json
{"scene":{"indirect":{"volume":{
  "min":[-1,-1,-1],"max":[1,1,1],
  "corners":[[0,0,0],[10,0,0],[0,10,0],[10,10,0],[0,0,10],[10,0,10],[0,10,10],[10,10,10]]
}}}}
```

`tests/efx/check_indirect.py` 验证输入范围、单色增益、空间插值和材质。以 480×270、稳定槽位、无地面、yaw 5、pitch −20 单独画第 7 帧，`11_em0046_00_561` #11、`11_em0046_00_132` #7、`11_em0100_51_010` #5、`11_em0002_50_110` #17 的第一条漫反射红通道均增加 5，只有中间两组在这帧改变图像，分别 983 和 581 像素。前向材质使用 yaw 20、pitch −30，漫反射或镜面反射单独设 `[20,0,0]`。`11_em0159_00_306` #20 第 37 帧分别改 226 和 137 像素。`11_em0046_00_200` #4 关 `material.enableDrawInGBuffer` 后，第 9 帧两组各改 2112 像素，组间有 2028 像素不同。`11_em0157_00_100` #3 第 15 帧给体光照同样的红色，改 9725 像素。

## Wilds 逐像素光照图集

Stage 的 Scene → Per-pixel particle lighting 以及 `scene.particle_atlas` 默认启用。关掉可以复现之前把光照索引设为无效时的着色。需要重编 `fastparticles`，确认 `PARTICLE_ATLAS` 至少为 1。DD2 屏幕空间的逐像素路径保持独立。

* 由原 EFX 的 `EffectShader.shaderHashTbl.default` 选择图集程序。原索引 5 和 6 在 DD2 布局分别对应 7 和 8。Wilds 的组合键需要第 38 和 45 位，单改 `perPixelLighting` 不会为没有对应程序的 VSDF 增加变体。普通 `TypeBillboard3D` 和 `TypePolygon` 的每个可绘制实例各有一条 48 字节 `ParticleInfo`。0 处是世界位置，12 是边界标志，16 是宽高，24 是包围半径，28 是邻居步长，32 是粒子光照偏移。半径保守估计，旋转与透视由原着色器处理。
* 用 `primitivecslighting.vsdf` 的 `PreComputePerPixelAtlas` 做视锥检查和分配，`PrepareIndirectArgsPerPixelAtlas` 生成各层的间接调度参数。每轨用自身的 `PerpixelLighting` 或 `PerpixelLightingOutdoor` 变体写入浮点目标，然后调用 `FillEdgePerPixelAtlas` 和 `FilterPerPixelAtlas`，原主程序读取过滤后的 `ParticleLightingTex`。灯光、DPGI 和脚本灯的输入与其他绘制共用。索引先在各轨局部生成，最终绘制前按同一帧的实际记录数修正，排序不改变绑定。
* 预览使用 64、32、16、8 像素四级格子，按峰值记录数调整，整张图最大 2048×2048。分辨率系数为 0.5，随机抖动为零。不保证与游戏的画质设置一致。分配失败的粒子用程序原有的无效索引处理。`efx_trace` 的 `draws` 有 `atlas_program` 和 `atlas_records`。`efx_render` 和 `efx_compare` 开启 `lighting_samples` 后，`family="atlas"` 提供是否分配、层级、像素矩形、中心 RGB、区域均值与峰值。这是过滤后、主材质采样前的值，可能包含空白区域。分配器使用原子计数，地址可随轨道数与运行顺序变化。
* 原始库中 `particleLighting=5` 且 `enableLighting=1` 的结构共有 18,810 处，包含内嵌 EFX。普通公告板和多边形 15,271 处。其中 28 处 `AdDl` 程序没有图集槽位，主着色器直接读灯光。不要把 `particleLighting` 一项当成实际执行分支。

`tests/efx/check_particle_atlas.py` 比较实例隔离、通道、灯光与重复渲染。下面的参数可以直接在 `efx_compare` 复现。`11_hit_accurate_000` 的 #4、11、12 各有 4 个粒子。输入红光，原始灰度比为 1，三轨第一格中心都是约 [3.08,3.08,3.08]。只改 #4 的灰度比，#4 变为 [10.95,0.95,0.95]，其他两轨保留灰色。第 4、7 帧共画三轨，重复组零差异，灰度变体分别改变 7906 和 9785 个像素。直射和间接系数同时归零时图集亮度落到约 0.00001。`11_em0100_51_621` #10 多边形与 #12 脚本灯同画，第 7 帧关灯后中心从约 [12.90,20.59,47.94] 变为 [0.95,0.95,0.95]，改变 22,189 像素。

```json
{
  "name":"hit","container":4,"frames":[4,7],"out":"lab/hit-grey",
  "scene":{"stable_slots":true,"ground":null,"indirect":{"volume":[10,0,0]}},
  "render":{"only":[4,11,12],"width":480,"height":270,"yaw":5,"pitch":-20,"lighting_samples":4},
  "variants":[
    {"edits":[{"item":"ShaderSettings","values":{"lightingGrayscaleRatio":0}}]},
    {"edits":[{"item":"ShaderSettings","values":{"particleDirectLightingCoef":0,"particleIndirectLightingCoef":0}}]},
    {"scene":{"particle_atlas":false}}
  ]
}
```

## Wilds 的 VSDF 版本混用

当前 PAK 清单的 `vfxshaderlist.vsdflist.1` 有 417 个名称哈希。REasy 优先查 `.vsdf.250206180`，只有找不到该文件才查同一路径的 `.vsdf.240906215`，在同一个 `Packs` 中缓存选择，`efx_trace` 直接显示实际程序包。不会把缺失的程序静默替换成另一个程序。当前数据中有 25 个名称只提供旧版本。遍历 9245 份 EFX 含内嵌效果，有 34 份文件共 68 处使用这些名称。其默认表共 64 个不同的程序包与非零哈希组合，全部能从旧包读取对应程序。

`tests/efx/check_wilds_packs.py` 覆盖优先顺序、`11_em0078_00_706` #39 的旧版 FlowMap 图集和充能开关。默认播放 36 帧时有 22 个旧包参与绘制。余下 3 个出现在 `11_gm577_000_00` 和 `11_gm577_000_02`，默认播放 132 帧仍无绘制。只设 `scene.parameters.Charge=1` 即可触发。前者 #59 在第 30 帧、#37 在第 45 帧开始，后者 #26 的子效果第 1 帧、#12 第 25 帧开始。只改 `ChargeCount=3` 都没触发。后者只设 `PlugCount=4` 或 `IsChargeStop=true` 也没触发。

为这 25 个程序包分别选一处用 Stage 单独绘制，均没有拒绝，均有至少一帧出现背景外像素。其中 6 个首轮无可见像素，需要换成棋盘底、移动宿主、改变观察角度或取更多帧。最后 3 个 `gm577` 样本使用随时间变化的充能输入。这个检查没有遍历每个包的所有预通道、阴影和立体变体。

## Wilds 飘带的逐段光照

需要 `fastparticles.PARTICLE_ATLAS` 至少为 2。普通 RibbonLength、Follow、Chain、Particle、FixEnd、Strain 都按可见线段分配图集格。每段各有四角，QuadPolygon 另加中心点。光照格中心用两端中点，尺寸取最大宽度和端点距离，包围半径是保守估计。相邻段的补边从前后格取值，断开处、粒子间和首尾不跨界。超出 16 位索引容量时沿用无图集的条带。`lighting_samples` 的 `previous` 和 `following` 表示记录中的连接，实际分配另见 `allocated`。`nonzero` 是格内过滤后至少一个 RGB 分量非零的像素数。

* 32 个普通飘带图集顶点程序中，24 个按 `SV_VertexID & 3` 取角，8 个名称以 `qd` 结尾的程序按余 5 取角和中心。启用光照且 `particleLighting=5` 的 2923 处普通飘带里有 46 处设了 `quadPolygonRibbon` 却选用四角程序，全部为 `TypeStrainRibbon`。预览以选定的着色器为准，`approximations` 说明冲突。文件值不变。未对其他光照模式推断相同规则。
* `tests/efx/check_ribbon_atlas.py` 在同一帧比较图集开关对应的三角形、索引、补边和重复绘制。关图集时保留着色器要求的几何模式。以下各轨单画，480×270、yaw 5、pitch −20、稳定槽位、无地面，比较 `scene.indirect.volume=[10,0,0]` 与默认值。头五行宿主从 0 到 10 帧移到 [0.2,1,0.3]。末两行用测试中的关节轨迹，宿主运动延长到 30 帧。重复绘制均零差异。

| 文件和轨号 | 两帧 | 加红光后变化像素 | 关闭图集后变化像素 |
| --- | --- | --- | --- |
| `11_hit_arrow_000` #5 | 4、7 | 2033、2301 | 983、1105 |
| `11_em0022_00_200` #3 | 4、7 | 865、1013 | 129、235 |
| `11_em0009_00_952` #7 | 4、7 | 971、1052 | 582、674 |
| `11_em0008_00_008` #5 | 4、7 | 0、94 | 0、17 |
| `11_evc0002_50_904` #2 | 4、7 | 2856、3609 | 963、1218 |
| `11_evc0003_50_952` #8 | 15、22 | 577、1297 | 211、473 |
| `11_em0150_50_012` #8 | 15、22 | 175、157 | 127、107 |

另查相同光照设置的 614 处自定义材质与网格。178 处自定义粒子材质的第一项 MDF2 类型都是 22 且打开 `material.enableDrawInGBuffer`。379 处 CPU 和 57 处 GPU 网格的首项 MDF2 类型分别为 0（373、46）、9（3、2）和 17（3、9）。这些按实际材质和通道处理，不能只凭 `particleLighting` 字段判断需要粒子图集。

对包含上述 2923 处设置的 948 份文件，用前 12 帧、种子 0、稳定槽位和 0 至 10 帧宿主平移 [0.2,1,0.3] 再跑一次。818 份实际产生图集飘带，28 个程序包执行到几何构建。统计 26,317 次条带绘制，369,821 格、283,007 对相邻段。每次在同一状态下比较去除光照索引和格坐标后的三角形，其余顶点位一致。46 处冲突均报出。没有文件报错、拒绘或因容量回退。全部 948 份保持逐字节回写。这里比较的是 CPU 生成的几何，未逐份核对像素。

## Wilds 多边形拖尾的逐格光照

`TypePolygonTrail` 用 `fastparticles.PARTICLE_ATLAS` 第 3 版。`PolygonStripDlRiPerpixelLighting` 按顶点编号余 4 读四角。每个小面各有一条记录，中心是四角均值，宽高取对边中较长者，剔除半径取最远角距离。按原来的列顺序做深度排序，只拆分条带内部顶点。`FillEdgePerPixelAtlas` 读取偏移 12 的第 8 至 11 位，分别查上、下、左、右。偏移 28 高低半字给出纵横步长。`lighting_samples` 增加 `left`、`right`、`column_stride`、`row_stride`。

两条原始实例都在 `11_evc0004_50_062`，#29 从第 41 帧开始画，#31 从第 56 帧开始画。`tests/efx/check_ribbon_atlas.py` 用 `L_ForearmTwist_HJ_02` 的示例轨迹同时绘制这两条，第 84 帧分别有 12 格和 18 格。第 58、72、84 帧重复绘制零差异。加入 `indirect.volume=[10,0,0]` 后分别变化 1421、1918、1524 个像素，关图集分别变化 325、665、621 个像素。另取 #29 在内存中改成双粒子、三列、十二行，逐格检查邻居、中心、带排序的三角形及粒子间隔离。实机的尺寸和剔除策略未校准。

## Wilds 脚本碎块和透明网格

Stage 的 Scene 菜单打开 **Preview script meshes**，或在 `efx_simulate`、`efx_trace`、`efx_render` 和 `efx_compare` 中用 `scene.clusters=true`。默认关闭。先用 `efx_behavior` 读取 PtBehavior，改 `Parts.s`、`Parts.r`、`PartsInOrder` 时选 `set_behavior`。嵌套的轨道可用 `efx_simulate(include_children=true)` 查 `clusters.groups`、首末帧和峰值。CPU 槽的 `clusters` 有物件路径、材质名、组号、3×4 世界矩阵和 alpha。绘制统计里的 `clusters` 计入送往场景的脚本实例，一组可以有多个子网格。`scripts_not_run` 保留 PtBehavior，表示未执行 C#。

`app.EffectMeshClusterMaterial` 共 653 条，含 134 条嵌套的记录。633 条为 TypeNoDraw，另外 20 条的 TypeMesh 指向空模型。648 条给出模型和材质，5 条空属性保留提示。按 LOD 0 以 0 为起点取组，`Parts.s` 给首组，`Parts.r` 是额外的组数，超出时截断并提示。538 条同时带 AssignCSV 的记录中有 492 条启用表范围，其中 462 条两个值都与表范围相等。按序选择用粒子出生序号循环，乱序另设独立随机流，不改变 EFX 的随机状态。姿态采用粒子的位置、旋转和尺寸。无独立动作时 18 条有骨骼的记录用绑定姿态。这些是观察资产后做的估计。

每个活动组作为 Stage 场景物体走原模型、MDF2 和 MMTR 绘制，使用自己的接收贴花标志。共用几何和静态材质，槽的变换与可见性逐帧更新。6 条指定 `AlphaParamaterName=ColorParam`，其原值的第四个分量乘粒子 alpha，其他材质保留自己的透明度。透明 Wave 的 `PrimitiveMeshEmitterCB` 设中性曝光和无远距淡出。`11_gm508_000_00` 按 meshlet 的子网格段绘制。GBlend 地面不存在时，`CBGroundCvtLocator` 用落在 UV 区间外的空定位器。普通材质和 EFX 材质都核对 `CBGroundVirtualTexture` 偏移 2080、2608 在实际分支上是否屏蔽了堆读取。只给确认的空资源绑定相应类型，未推断地表高度、覆盖或足迹。

- 前 24 帧共检查 147 份原文件，142 份出现实例，累计 168004 个实例帧，单帧峰值 604。矩阵有限，147 份逐字节回写一致。延长 4 份到第 40、46、56、331 帧后都开始出现实例。最后一份 `11_gm555_001_01` 把地面降到 Y = -15 后，#10、#11 的碰撞子轨分别在第 87、125 帧出现。
- 按各文件的活动轨选两帧，384×216，147 份共 294 帧。包含修复后按相同设置重测的样本。45 种场景材质主文件，共 14285 个实例帧，全部有前景，无拒绘、缺纹理或绘制错误。126 份仅有脚本网格，另 21 份包含其他绘制，不能据此逐层断言视觉正确。
- `tests/efx/check_clusters.py` 复现 `11_gm016_000_01` #2 的 13 块碎石，`Parts.s` 从 1 改为 17，第 0、7 帧各变 15391 个像素。`11_gm100_001_00` #2 只把 `TypeNoDraw.color.a` 从 105 改到 225，第 1、3、5 帧分别变 13137、13166、13166 个像素。两组均为 480×270，重复原样绘制差异为 0。`tests/efx/check_ground_blend.py` 对原始 GBlend 着色器的 6 个受保护的读取做正反例。

## 批量截图耗时和内存

`efx_render` 和 `efx_compare` 使用的隐藏编辑器等场景参数和窗口大小就绪再开始构建，关闭中途预览。Wilds 在指定机位或按选中帧取景时只算到最后一帧。若还在空白开头，补到整秒以便后续的粒子提供绘制资源。`frames_played` 返回实际模拟的帧数。交互式 Stage 的预览行为不变。

`11_gm606_000_01` 前 12 帧 13020 条 CPU 网格绘制命令的用户材质、矩阵、实例等缓冲现在按批次共享。独立字节从 802087680 降到 14419200，不含 Python 对象、纹理或显存。每条命令的内容与修改前一致。`tests/efx/check_mesh_batches.py` 检查同批的部件共用不可变字节。取 #2 第 3、10 帧时，本机带分析器的两次运行由 6 次构建、约 94 秒变成 3 次构建、约 25 秒。并发任务及缓存状态有差异。另两份透明、meshlet 样本一起检查，6 张 PNG 逐字节一致。

## Wilds 脚本网格的动作和逐帧换组

`scene.clusters=true` 也处理 `app.EffectMeshClusterMotoin`（文件里的拼法）与 `app.EffectMeshClusterMaterialAnim`。前者 190 条，188 条有模型、材质和动作。39 份独立 `.mot.932` 均为 60 fps。用动作通道的名称哈希绑定模型骨架，缺通道的分量保留绑定姿态。按骨骼重映射与逆绑定矩阵产生蒙皮矩阵，按变形后的骨盒取景。`efx_trace` 的 `clusters[].motion` 给出时间、速度、通道匹配数、第一块蒙皮矩阵和局部包围盒。`11_em0046_00_404` #1 匹配 13/14 通道，取景中心远离发射点。`11_gm151_000_00` #1 匹配 30/30。

- 出生时对 `StartFrame` 和 `PlaySpeed` 各取一次 `s + r × U[0,1)`。沿用粒子帧龄，循环周期暂按 `end_frame + 1`，关闭循环后停在末帧。原脚本的随机流、过场同步、事件、沙地混合未验证。静态零件的随机选择固定在出生种子，已检查 1941 次存活槽位，后续发射未改变已选组。
- MaterialAnim 仅 3 条，均在 `11_evc2003_50_000` 的 #5、9、14。没有独立动作，每个网格 60 组，每组有两个子网格。按粒子帧龄取整选组，开启循环后回绕。`clusters[].sequence_length` 返回组数。
- `11_em0166_00_004` #3 和 `11_em0166_00_017` #2 缺 Mesh 和 Material，保留诊断。`11_egm0003_50_000` #0、1、2、5 的 `TypeMesh.color.a` 均为 0，按预览规则隐藏。仅在内存改成 255 后分别于第 0、150、60、0 帧出现。合绘第 3、161 帧有 2、28 个实例，撤销后原字节一致。未确认原脚本是否这样处理透明度。
- 34 份文件各跑 90 帧，187/193 条出现，累计 51534 个蒙皮实例帧与 270 个换组实例帧。已出现的动作均有有限包围盒。原件全部逐字节回写。3 份文件中另有 126 条普通 MeshEmitter 缺宿主，未计入这批脚本。取 32 份能直接出图的文件各两帧，384×216、宿主从第 0 到 10 帧平移 [0.25,0.5,0.25]，16 个主材质、1106 个脚本实例，所选轨无拒绘或缺贴图。63/64 帧有超过背景 2 个色阶的像素。`11_em0046_00_603` 鱼群第 4 帧仅变动 7 个像素，最大差 2。
- `tests/efx/check_cluster_motion.py` 检查零透明度、缺项、循环、随机区间、根位移和固定机位 A/B。`11_em5209_001` #0 将速度从 (2,0.5) 改为 (0,0)，第 0、8、31 帧变化 0、1469、1247 个像素。`11_gm151_000_00` #1 的 `StartFrame.s` 从 15 改到 45，第 0、10 帧变化 6576、5836 个像素。两次原样重复差均为 0。分辨率 480×270。

### 脚本网格的粗糙透明材质

`VFX_RoughTransparent_D` 用真实 `PrePassStatic` 或 `PrePassSkinning` 输出法线，再用对应 Forward 程序读取五级模糊背景。在预绘制前保存不透明深度，否则材质读取自己的深度，厚度会接近零。`tests/efx/check_cluster_surface.py` 在 480×270 棋盘、yaw 20、pitch -55 下检查半透明区域着色。`11_evc2003_50_000` #5 第 30 帧 28187 个像素偏离背景，`11_evc2003_50_006` #0 第 0、5 帧分别为 10627、10583。以上均为离线 Stage，未与游戏画面校准。

### 查看偏离原点的局部动作

先打开 **Preview script meshes**，再勾选 **Remove initial script root translation**。MCP 同一设置为 `scene={"clusters":true,"cluster_origin":"relative"}`。默认 `authored` 保留原始坐标。相对模式只扣除有位移通道的具名根骨在动作第 0 帧相对绑定姿态的常量位移。不会移除后续运动、清空髋骨位移或移动粒子。追踪输出 `motion.root_offset`。无法判定根骨时保留原状并提示。

鱼群 `11_em0046_00_603` #15、16 的两份过场动作在原点外约 256 米。按前述 384×216 设置，`ground=0` 供 PtProjection 使用。相对模式第 4、17 帧仍各有 120 个实例，取景范围约 91 米，分别有 68、78 个像素通过阈值。`11_em0046_00_404` #1 第 0、9、25 帧的包围盒减去同一偏移后与相对模式一致，最大差 0.000027 米。该选项仅供观察。

## 跨文件补脚本属性的实验

先用 `efx_open` 把 `pak://11_em0166_00_004` 打开为 `x`，把 `pak://11_em0166_00_130` 打开为 `r`。两者都有 `RckPunch/本体`，前者缺 Mesh 和 Material。将下列参数交给 `efx_copy_behavior`。再用 `efx_render` 取 `only=[3]`、`scene={"clusters":true,"ground":null}`。

```json
{"name":"x","container":3,"source":"r","source_container":3,"properties":["Mesh","Material"]}
```

`efx_batch` 和 `efx_compare` 也能用 `op="copy_behavior"`，省略 `name`，默认用当前轨道。比较时只编辑临时副本。若原轨整段无绘制，基线图片无法计算像素差，可在 `efx_render` 选中有绘制的兄弟轨一起检查，或直接查看补完资源后的 PNG。`efx_set_behavior` 仍负责按点分路径编辑已有属性值。

`tests/efx/check_copy_behavior.py` 对 `_004` #3、`_017` #2 各补两项后，原动作仍是 `em0166_60_006_Loop.mot`，起始帧 90，速度 (1,19)，匹配 17/20 通道。两份各增 278 字节，读回重写一致，撤销恢复原字节，来源不变。480×270、yaw 5、pitch -20，第 0、8、22 帧分别有 3666、3576、2789 和 10252、8639、3165 个像素通过阈值。借用是显式实验，未断定游戏会用相同资产。

## Wilds 脚本径向模糊

Stage 打开 **Preview script radial blur** 和 **Checkerboard background**。MCP 用 `scene.radial_blur=true` 和 `checkerboard=true`。默认关闭。`via.effect.script.EffectRadialBlur` 有 437 条（402 份文件，54 条内嵌），其中 436 条 TypeNoDraw。选择单条也能在参考背景上查看。`efx_trace` 的 `particles[].radial_blur` 是每槽请求，`screen` 以画面中心为原点，右、下为正，单位为整幅宽、高。`efx_render` 每张图的 `radial_blur` 是实际选用的请求，含程序名和 GPU 回读的 `compute_alpha`。`efx_compare` 可查看 `radial_pass.compute_alpha` 等差异。

**原始程序**。Stage 使用 `advancedsystem.sdf` 里原有的 `LwLDRPostProcessWithToneMapC4L3Section`。有活动请求时换成后缀 `RadialBlur` 或 `RadialBlurSharpMode` 的变体，保留原曝光与 LUT。与 DD2 相同的 `LDRPostProcessParam` 布局，从 336 起写颜色、中心、遮罩、强度与锐化范围，384 写标志。普通变体平均原像素和 9 次径向采样，锐化变体还按 `SharpRange` 与方向改变采样。按帧投影中心，不叠加抗锯齿的子像素偏移。

`RadialBlurCompute` 用 48 字节 `CBRadialBlurCompute`。标志位 1 读取深度，中心加至多 64 个周边样本。位 2 使用角度范围，位 4 反转，位 8 可作双面判断。像素程序在 `cbRadialBlurFlags & 2` 时用 `ComputeResultSRV` 的首个 float 乘 alpha。MCP 的回读是最后一次绘制的原值，不能用它代替最终图像的 alpha。

**估计部分**。优先级高者优先，同优先级取较大 alpha，再按轨道和槽顺序。采用粒子位置、颜色与生命周期，`ColorAlpha` 按 `(s+r×alpha)/255`，RGB 乘 `ColorRate`。`EnableFadeDistance` 线性衰减强度，`EnableFadeDistanceColorAlpha` 决定 alpha 是否也衰减。距离完全衰减或在镜头后方时跳过。`OccludeScale` 大于零开启遮挡，`OccludeSampleNum=0` 只测试中心。`FadeConeRange` 按角度起点和跨度取余弦，假设粒子的局部 -Z 为轴。`MaskSmoothstep` 按起点和宽度转换。缺省值、字段到标志的映射和请求合并未从 C# 核对，未实现角色可见性联动。

**复测**。`tests/efx/check_radial_blur.py`。用 480×270、稳定槽、种子 0、棋盘，4 个对照文件共 11 个采样帧原样重复差均为 0。

- `11_pl_slinger_024` #3，位置 [0,0,10]，yaw、pitch 均为 0。第 0、1、5 帧把 `BlurPower` 从 8 改到 0，变化 0、62197、61822 像素。单开 `SharpMode` 变化 0、49054、55060 像素。普通模式只把 `SharpRange` 从 100 改为 240，三个帧的图像不变。
- `11_em5001_10_000` #6，位置 [0,3,7]，pitch -20，`ground_depth=true`。第 1、6 帧地面从 -1 改为 1，遮挡系数由 1 降至 0。设 16 个周边样本后两种地面各约 12/17、5/17。
- `11_em0046_00_561` #2，第 5 帧单改 `EnableFadeInvert` 由 1 到 0，系数由约 1 变为约 0。`11_evc0023_50_030` #3，第 5、12 帧从原始锐化切到普通，分别变化 55160、55044 像素。

## Wilds 镜头震动

打开 Stage 的 **Preview script camera shake**，或用 `scene.camera_shake=true`。默认关闭。`app.EffectShakeCameraCustom` 的 725 处实例全是 TypeNoDraw。绘制时请把可见的兄弟轨也放进 `only`，例如 `11_pl_slinger_012` 的 `[1,2,3,4]`。单独一条震动轨在均匀背景上没有可供观察的几何。`efx_render` 每张图内的 `camera` 仍是锁定的基础机位，`camera_shake` 包含作用后的世界位置、3×4 视图矩阵、局部平移和角度。`efx_trace` 逐槽给出原始采样、周期、距离、衰减及最终偏移，`efx_compare` 的 `shaken_camera` 报告合成后实际提交的视图差。

这是根据序列化数据做的近似，未执行 C#。717 处写入 Y 范围，655 处满足 `s + r/2 = 0`（容差 0.000001）。按 `s + r×U[0,1)` 取样，六个轴都占随机数。`Period` 在出生时取闭区间整数，最短一帧，按粒子年龄线性插值。单独的随机流避免影响粒子。以米、度为单位，在初始镜头局部坐标系叠加，乘粒子透明度和线性距离衰减。启用角度衰减时暂按粒子与视轴夹角计算。只改变 Stage 的绘制矩阵。底层模拟、碰撞深度构造、编辑器相机和操作手柄仍使用基础视角。径向模糊中心跟随实际绘制视角。

`tests/efx/check_camera_shake.py` 使用稳定槽、480×270、yaw 0、pitch 0，前三组原样重复像素差为 0。

- `11_pl_slinger_012` #1，机位 [0,0,7]，第 0、1、6、9 帧。关闭震动、把 Y 范围归零、把衰减范围缩至 [1,6] 分别与基线得到相同的差异，3922、4803、4879、0 像素。只把周期从 1 改为 4 时为 0、3806、3238、0。
- `11_pl_slinger_024` #2，机位同上，仅显示 #2 和 #3，打开棋盘与径向模糊。第 1、5 帧关闭震动改变 9360、22440 像素，中心 Y 回到 0。
- 另测 `11_em0156_00_156` #1，机位 [0,0,20]，显示 #1、2、3、4、5、7、8、9。第 0、6、13 帧只把 X 旋转范围清零，变化 590、5291、1245 像素。

## 弹壳按接触材质改变运动

Wilds `PtCollisionInfluence` 在 6 个文件中有 8 条顶层轨道，均为带 `PtCollision`、`PtColliderAction`、`Velocity3D` 和 `RotateAnim` 的 TypeMesh 弹壳。每条都有同一组 20 条 `influenceInfos`。`Art/VFX/collision.fxct.4` 和 4 个分区版本中的组名按 UTF-16LE 计算 RE 名称哈希，恰好匹配全部 20 个 `groupNameHash`。切换地表时按哈希读当前属性表，修改系数后无需重建组名清单。

| 组名 | rotationCoef | velocityCoef | gravityCoef |
| --- | ---: | ---: | ---: |
| Soil、Wood、Rock、Leaf、Dust、Ice、Soil_Wet、Wood_Wet、Rock_Wet、Rock_Dragon | 1 | 1 | 1 |
| Ivy | 0.9 | 0.5 | 1 |
| Sand、Mud、Snow、Sand_Wet、Oil、Web | 0 | 0 | 1 |
| Water、MuddyWater、Lava | 0.8 | 0.5 | 0.4 |

Stage 选择 Collision material，或用 `scene.collision_material` 传入组名或 `#` 加 8 位十六进制哈希。默认不指定。`efx_trace` 返回 `samples[].collision_influence` 的可选组和选中系数，活动粒子的同名字段显示半径、待处理命中、累计命中、上次生效的粒子帧和世界坐标。未提供地面或三角形、找不到分组、启用额外过滤或旧扩展缺少 `COLLISION_INFLUENCE` 时，保留 `scene_missing`。

`fastparticles` 为这次实验给地面和三角形统一指定一种材质。从出生位置开始，按初始间隔、后续间隔扫过上次查询点到当前点，间隔为 0 时每次更新查询。球形检测可同步 `PtCollision` 半径。命中下一步对旋转速度和衰减基准、移动速度、重力加速度乘一次系数，保留已累积的下落速度。查询有独立状态，不消耗反弹次数。上述时序和作用位置都是离线估计，尚未验证游戏中的查询调度、`Effect_Water` 遮罩和分层地形。

`tests/efx/check_influence.py` 覆盖表、缺组、无地面、三角形、球半径、重复对照与像素。实测 owner 高 1 m、样本 0，8 条都触发了接触，`11_it12_199` #1 到第 80 帧才生效。`11_it08_199` #3 第 30 帧穿过平面，第 31 帧应用 Water，X 速度约从 0.0616 降到 0.0308。固定相机 [1.925, −0.133, 1.22]，800×450、曝光 2、仅显示 #3，Water 原样重跑 4 帧差异为 0。换 Sand，第 30、31、32、34 帧分别有 0、0、1855、2780 个像素改变。

## VortexelCollider 和移动挂点

Wilds 的 `PtVortexelPhysics`、`PtVortexelPhysicsSimple` 和 `PtVortexelSnap` 可使用静态砖块之外的碰撞体。`scene.dynamic_colliders` 默认开启。`ground=null` 或 `collideBrickTree=0` 可隔离静态地面。Stage 的 Dynamic Vortexel collisions 可单独关掉动态分支。

- 同文件的 `VortexelCollider` 自动参与。Stage 的 Collider sources 或 `scene.collider_sources` 可加独立的 EFX，沿用接收端的 owner 和 joints。MCP 也可传 `doc://body`，编辑打开的碰撞文件后直接重跑。只分享碰撞体，接收端不绘制来源文件。
- Stage 的 Test colliders 和 `scene.colliders` 可直接指定固定物体。盒子用完整 XYZ 尺寸，球用半径，胶囊的 length 是两端球心沿局部 Y 的间距。可传 xyzw 四元数 rotation。group 的 0 到 3 对应 `collisionGroupMask` 的低四位。
- `efx_trace` 和 `efx_compare` 的 `vortexel_colliders` 列出活动物体、来源、组、尺寸、姿态和速度。来源轨还返回下一次更新的 `next`。挂点缺失时退到 owner，记录 `missing_joints`。`collapsed_axis` 保留零缩放诊断。

```json
{"ground":null,"colliders":[{"shape":"box","center":[0,-0.5,0],"size":[2,1,2],"group":0}]}
```

从 `coprocess.vsdf` 和 `vortexelsnapcoprocess.vsdf` 核对了每个动态基元 32 字节、速度参数 12 字节。头部低 3 位为形状，接下来的 5 位给出组号。EFX 的 Box/Sphere/Capsule 0/1/2 分别写成着色器的 2/3/4。盒子带逆旋转和半尺寸，球带中心和半径，胶囊带两球心和半径。实际过滤、求交、法线、反弹或贴地由各自原始计算程序执行。Stage 回放也保存每次更新的输入。

离线选择包括一个查询格，最多容纳 128 个物体，固定物体、本文件、外部文件依次进入，超出数量见 `skipped`。活动粒子的世界姿态从上一更新取得，线速度和角速度由相邻姿态按 60 Hz 估算，均乘 `velocityBias`。胶囊按局部 Y 对称展开，径向用 X、Z 缩放中较大者，长度为零按球处理。仅一条轴缩放为零时用另两轴恢复方向，厚度保持为零。没有执行游戏地图、角色动作和运行时空间树调度。

本机 PAK 45 文件共 323 条顶层来源，逐文件前 12 帧、稳定槽、移动 owner 检查到 3,874 次存活采样，全部生成了 32+12 字节记录。原文件读写一致。89 条盒、56 条球、178 条胶囊中，3 条零长胶囊按球处理，14 条记录 Z 零缩放。

`tests/efx/check_vortexel_colliders.py` 控制一颗起点 0.35 m、向下 6 m/s 的粒子。第 7 帧组不匹配时 Y 为 −0.35 m，三种形状的顶部都在 0 时简化物理为 0.2691 m。`11_em0001_00_collision` 副本只保留右脚对组 0 生效，移动 `R_Foot2` 使碰撞盒在 5 帧内抬升 0.12 m，读到速度约 1.44 m/s，第 7 帧 Y 为 0.4497 m。用 `11_it01_902` #7 副本将 `FadeByDepth` 近距调为 0.1 到 0.5 m，在 1.8 m 外拍摄。关闭碰撞后，第 1、3、4、6 帧的 480×270 截图分别改变 0、0、438、429 个像素。相同输入重跑、换成顶部同高的球均为零差异。这些是受控输入下的离线结果。

## interactParticle 和同一发射器内的刚体接触

Wilds 的 `PtVortexelPhysics.interactParticle` 会在同一条 GPU 轨道上启用刚体之间的接触。Sphere、Box、Card、Tetrahedron、Capsule 都用原始的提交和反馈程序。关掉 `collideBrickTree`、设 `ground=null` 和 `dynamic_colliders=false` 可以把地形、外部碰撞体从实验里分离出来。

`efx_trace` 和 `efx_compare` 的 `vortexel_pairs` 记录每一次更新的统计。可在打开 `11_evc0021_50_040` 之后运行以下比较。

```json
{"name":"x","container":13,"frames":[0,2,6,12,23],"limit":3,
 "scene":{"stable_slots":true,"owner":{"0":[0,1,0]}},
 "variants":[{"edits":[{"item":"PtVortexelPhysics","values":{"interactParticle":0}}]}]}
```

实测上例在这五帧分别有 70、918、1816、1079、19 条候选，关掉相互作用后第 23 帧粒子平均位置的最大分量差为 0.0056 米。对 `11_evc0016_50_102` 第 7 轨做同一实验时，差值达到 0.1182 米。两例的同参数重复比较均无差异。

- `active` 是提交的球数，`in_grid` 是进入空间查询的数量。盒子的半径由最短边限制。`11_gm452_000_02` 第 1 轨第 0 帧为 25 个零半径球，全部未入格。只将 `size.y` 改成 0.5 后全部进入。
- `directed` 和 `entries` 分别是交集程序产生的有方向的候选数和索引表中的条目数。`involved` 是至少有一个候选邻居的粒子数。球形粗筛会将对方的位置和半径压成半精度，极端情况下两个方向不一定对称。不能把条目数除二当作实际产生冲量的接触数。
- `samples` 按 `limit` 截取参与者，包含邻居数、球心、半径和求解器反馈的速度、角速度。`stable_slots=true` 时追加一次 GPU 排序，在原始 `BuildPairTree` 之后按槽号排列每条邻居列表，参与者给出 `slot`。默认保留并行写入的次序，`compact_index` 只对应当次提交，不能用于跨帧认人。固定种子不约束 GPU 的原子写入顺序，密集接触会放大这种差异。

当前调度是在 `UpdateVortexelPhysicsWith*` 后提交，运行 `VortexelSphereTree` 的 CountupToGrid、AllocateNode、InsertToGrid、IntersectionDualWithPairTreeBySingleThread、SetupPairIndirectArgs、BuildPairTree，然后 `Simulation`、`FeedbackVortexelPhysics`，最后进入常规第二阶段更新。活跃计数和间接调度留在 GPU。这里使用一个坐标范围为 [-32768,32768) 的查询格，允许每个粒子检查其余所有粒子，`cbPenaltyDepthLimit` 暂取 1。容量限制在 2 到 512，超过时会说明原因。没有跨发射器配对，也没有还原实机的全局调度策略。

本机 97 个文件的 275 条原版顶层轨道，最大容量 250，3 条只有单槽。上例场景、样本 0、前 24 帧，177 条提交过粒子，58 个文件的 103 条找到候选邻居。共 131769 个球次，其中 5398 个半径为零，970 个有邻居的轨道帧共有 37994 条候选。两次统计及各轨首次采样一致，无计数异常、非有限读数或构建绘制错误，97 个输入重新序列化后字节相同。这里只核对了模拟数据和绘制准备。

`tests/efx/check_vortexel_pairs.py` 包含五种形状、两颗静止相邻球、零厚度盒子、密集重放和容量边界。另将双球实验的 `FadeByDepth` 近端改为 0.1 到 0.5 米，从 1.25 米外渲染。第 0、3、10、16 帧与关掉 `interactParticle` 时相比，480×270 画面有 0、1124、1506、1756 个像素不同。相同输入重画差异为零。

## 从父轨追踪嵌套 EFX

`efx_outline` 列出本文件所有 `embedded` 路径。再次传入 `scope` 就能查看子特效自己的轨道号。`$root#0.0` 表示第 0 个 action 中第 0 项的 PlayEmitter，路径可以继续向下拼。`efx_get`、`efx_set`、`efx_set_header`、`efx_set_formula`、`efx_add_item`、`efx_remove_items` 和曲线、材质、脚本读写都可指定这个路径。`efx_compare`、`efx_batch` 的每一步编辑可以独立给出 `scope` 和 `container`。省略 `scope` 始终选顶层。外链 PlayEfx 的源文件要另行打开编辑。

追踪或对比的主 `container` 仍选发射动作的顶层轨道。加 `children={}` 追踪它启动的所有层级，或者按子轨的 `scope`、`container`（编号或名字）、`item`（属性类型）筛选。只读外链也可以用 `child_tracks` 返回的资源路径作为 `scope`。`child_tracks` 中保留被关闭的轨道及原因，空表表示没有匹配目标。每个采样帧的 `children` 通过 `id` 对应到该表。`running` 统计当前仍运行的动作实例，子发射器还在等待时粒子数可为 0。`via` 中的 `pool` 和 `frame` 可以区分同一池位的多次触发。`limit` 分别限制每轨显示的实例数和每个实例的粒子数。父轨的 `slots` 对子轨不起作用。

在 `11_it12_103_hit` 上对照 `EmitMask`。以下 `efx_compare` 只改变副本。

```json
{"name":"x","container":1,"frames":[0,2,8,15],"scene":{"camera_shake":true,"stable_slots":true},
 "children":{"scope":"$root#0.0","container":5},
 "variants":[{"edits":[{"scope":"$root#0.0","container":5,"item":"EmitMask","values":{"maskBit":1}}]}]}
```

- 原版 `CamShake` 的 `maskBit=0`，`child_tracks[0].disabled` 显示 `EmitMask`。改为 1 后，`PtLife` 在第 0 帧启动它，持续 60 帧。共享随机流时，增加一条轨道也会改变其他发射器的随机序列，不能把图像差全部归到震动上。
- `11_gm565_000_06` 第 19 轨，`children={"scope":"$root#3.0","container":1,"item":"PtBehavior"}`，`scene={"ground":-6,"owner":{"0":[0,0,0],"18":[0,-5,0]},"camera_shake":true}`。子轨 `shake_M3` 由 `PtColliderAction` 在第 3、4 帧各触发一次，改成 `ground=null` 时两次均不触发。另一个例子 `11_gm607_000_00` 第 8 轨的 `$root#2.0` 第 5 轨在第 31 帧启动。
- `11_em0070_11_006` 第 2 轨，`children={"scope":"$root#1.0","container":4,"gpu_items":["Spawn","Life"]}`，`stable_slots=true`。GPU 子轨第 0、5、12 帧有 1、14、33 个活粒子。第 5 条是 CPU 网格，可同时测 `Transform3DClip`、`TypeMesh` 的 EmissiveIntensity 和 `Spawn` 的 `spawn.emitterDelayFrame`。见 `tests/efx/check_child_trace.py`，包含同批编辑、逐字节撤销和 stdio 调用。

### 镜头脚本的离线触发范围

759 个原文件，725 条 EffectShakeCameraCustom 中有 59 条嵌套，437 条 EffectRadialBlur 中有 54 条嵌套。先跑 24 帧，再对 118 个文件延长至 180 帧。默认相机和测试挂点下分别观察到 659 和 382 条非零请求。针对剩余记录延长时间（最久 412 帧）、补参数、下落轨迹或地面，再对 44 条震动和 33 条径向模糊移动相机重跑。最后保持文件原样得到 724 和 437 条非零请求。唯一例外是上面的零掩码。`11_em0166_00_201` 第 53 轨到第 215 帧才出现。输入重新序列化一致。另有 `11_em0156_00_156` 中三条无主网格的 MeshEmitter，未计入镜头脚本。这些数字是多个场景的并集，验证的是离线脚本请求。实际 C# 调度、画面和游戏环境依赖仍需对照。

## 隔离启用轨道引起的随机数偏移

在 Stage 的 Comparison 菜单勾选 **Independent emitter seeds**，或在 MCP 的 `scene` 传 `{"independent_seeds":true,"stable_slots":true}`。两个开关互相独立。前者把随机数流按样本、父动作路径、作用域、轨道编号和实例创建次序分开，后者约束 GPU 空闲槽位和刚体邻居顺序。两个开关都默认关闭。独立流会改变基准画面，比较两边要用相同设置。重新编号轨道、修改同一轨内部的随机数消耗、改变该轨触发顺序或直接影响它的风、碰撞、照明，仍然会影响结果。它保留 `FixRandomGenerator` 的取种规则，池位复用时继续消费已有流。Wilds 的 `efx_trace` 和 `efx_compare` 现在都返回 `seeds.seed` 和 `seeds.state`。子轨见 `children[].instances[].seeds`。

对照上一节 `11_it12_103_hit` 的 `EmitMask` 实验。选全场景 `render.only=[]`，640×360，yaw 和 pitch 都为 0，位置 [0,0,5]，背景 [80,80,80]，固定样本 0 和 `stable_slots=true`。在原始共享随机流下只开子轨、保持镜头震动关闭，仍会有 10120、12497、17655、12406 个像素变化，其他轨的种子也跟着改变。打开独立流后，父轨和其余 8 条子轨在第 0 帧的种子与状态都不变。只开子轨、关闭震动时四帧像素完全一致。开启震动时，第 0、2、8、15 帧分别有 10679、12823、15047、7800 个像素变化。这是控制变量的预览模式，不能拿此种子分配推断游戏调度。

## 直接检查绘制前的顶点

粒子存活、draw 已提交，画面却完全空白时，在 `efx_render` 或 `efx_compare.render` 加 `"vertex_samples":6`。比较时要给 `out` 目录。需要本机重编 `fastmatpreview`，可用 `fastmatpreview.STREAM_OUTPUT` 检查。默认关闭。下面是已打开 `11_it01_902` 后的 `efx_compare` 参数，替换文档名和输出目录即可。

```json
{"name":"x","container":7,"frames":[0,3,8],"out":"E:/Temp/it01-depth",
 "scene":{"stable_slots":true},
 "render":{"only":[7],"width":640,"height":360,"position":[0,0,1.8],"pitch":0,"yaw":0,
           "background":[80,80,80],"vertex_samples":6,"vertex_fields":["Color0","AlphaCorrection0","TexCoord0"]},
 "variants":[{"edits":[{"item":"FadeByDepth","values":{"nearStart":0.1,"nearEnd":0.5}}]},
             {"edits":[{"item":"FadeByDepth","values":{"nearStart":1,"nearEnd":3}}]}]}
```

- 读 `images[].vertex_output` 或比较中的 `samples[].vertex_output`。它在 Stage 的 D3D12 主绘制上使用 Stream Output，读的是光栅化前实际输出。`available` 给出签名。默认选上例三个字段并始终附带 `SV_Position0`，空数组只看坐标，`["TexCoord"]` 选全部同名索引，`["*"]` 选所有可读字段。省略程序没有的字段。覆盖 CPU 粒子、GPU 粒子和两边的网格，暂不含独立的贴花、脚本网格群、子场景、预计算及额外深度 pass。
- 每个 draw 最多取前 3072 个输出顶点，`at_limit` 提示可能截断。`vertices` 含重复索引和 GPU 空槽。`records` 按 `vertex_samples` 展示 1 到 64 条，优先展示有限且 w 正的顶点。`vertex` 为流内序号，不能当粒子槽位。`pixel` 原点在左上。部分 Wilds 程序会把零透明度顶点的裁剪坐标写为无穷，仍保留颜色。`positive_w` 与 `inside` 分别统计有效正 w 和落在 D3D 裁剪体内的顶点，`positive_alpha`、`inside_positive_alpha` 只用浮点四通道 Color0 的第四分量。穿过屏幕的大三角形、深度测试、纹理和像素着色器均可能改变最终覆盖。总分配预算 64 MiB，超出或无法挂接时保留正常绘制并报告 `unavailable`。
- 8 个原文件、22 帧、73 次主绘制，CPU 粒子 30、GPU 粒子 10、CPU 网格 13、GPU 网格 20。选全字段共读 69744 个顶点，13 次达到上限，7 次输出为空。与关闭读回时逐一比较，22 张 PNG 字节一致。

同一机位、样本 0、只看目标轨，三组基线重跑像素差均为零。几种空白原因可以这样分开验证。

| 文件和轨道 | 编辑 | 观察 |
| --- | --- | --- |
| `11_it01_902` #7，z=1.8 | 上例 `FadeByDepth` | 原始近端区间 3 到 6，三帧均为 0/300 个正 w。改为 0.1 到 0.5，第 3、8 帧变成 300/300，第 0 帧仍全透明。改为 1 到 3，第 3 帧首个样本 w=1.857984，alpha 从 0.274510 降到 0.117762，符合乘以 (w−1)/2。 |
| `11_guide_102` #2，z=7 | `FadeByAngle.inverse=0` 或单改 `alphaRate=0.5` | 原始全透明，前者第 0、3、8 帧正 w 为 18、72、162，alpha 峰值 1，后者峰值 0.5。 |
| `11_hit_blow_000` #7，z=7 | `FadeByEmitterAngle.alphaRate=1` 或 `cone=0.01, spread=0.1` | 第 8 帧正 w 从 90/144 分别变为 144/144 和 0/144，与基线相差 12559 和 18540 个像素。 |

见 `tests/efx/check_vertices.py`。这些数据来自本地 Stage 使用的原着色器和 REasy 提供的输入，游戏场景的照明、遮挡和粒子输入仍需另行验证。

### 径向模糊的跳帧复核

`11_em5001_10_000` #6，`scene={"radial_blur":true,"stable_slots":true,"ground":-1}`，480×270，yaw=0、pitch=−20、位置 [0,3,7]，开启 `checkerboard` 和 `ground_depth`。原来先刷新常量再选径向参数，缓存的 LDR 和可见性缓冲区可能晚一帧。6 轮中第 1 帧出现了两种基线，相差 20468 个像素，即使 `compute_alpha` 都是 1。把选择提到刷新之前，重跑 6 轮，第 1、6 帧各 12 次基线及重复图逐字节一致。正序和倒序分别跳到 1、4、6、9 帧也得到相同的对应 PNG。见 `tests/efx/check_radial_blur.py`。

## 逐粒子检查深度、角度和缩放

给 `efx_trace` 或 `efx_compare` 加 `"visibility":true`，配合 `slots` 或 `limit`。需要 `check_draws` 和相机。可以只跑 trace，无需输出 PNG。适用于顶层 `TypeBillboard3D` 和 `TypeGpuBillboard`，缺少直接绘制时会说明原因。比较带 `out` 时使用渲染锁定的相机。例如打开 `11_hit_blow_000` 后运行以下 `efx_trace`。

```json
{"name":"x","container":7,"frames":[0,8],"limit":8,"visibility":true,
 "scene":{"camera":{"position":[0,0,7],"pitch":0,"yaw":0,"size":[640,360]}}}
```

- `samples[].visibility` 从该帧绘制常量读取表达式处理后的值。`depth` 为近起、近止、远起、远止。`samples` 中每项有 `slot`、中心裁剪坐标 `w`、左上原点的 `pixel`、中心是否在视锥内、`depth_alpha` 和 `scale`。深度按 w 计算，离轴时与相机到粒子的直线距离不同。
- `angle_score` 是从目标指向相机的单位向量与锥轴的点积，双向取绝对值。`emitter_score` 是发射器到相机和到粒子两个方向的点积。无方向时为 null。`angle_alpha` 和 `emitter_alpha` 分别应用锥角、过渡区、最低 alpha、反转或近距离恢复及启用系数。`blend` 取 0、1 时按 (alpha+1)×启用系数选较大、较小的分支，取 2 时相乘，3 时为 1。`combined` 为 `angle_blend` 乘深度因子。`positive` 只统计已采样的活槽。
- `input_alpha` 在 CPU 取按相机排序后的实例字节，含生命期与消失倍率，`instance` 是该次绘制中的序号，未提交的槽位为 null。GPU 使用 `record.color`，手动排除该字段就不估算 alpha。`estimated_alpha` 为输入值乘 `combined`，`positive_alpha` 统计其中大于零的槽位。`11_guide_006` #1 第 16 帧槽 0 的原始颜色 alpha 为 255，打包后为 76，实际读回 0.298039。`11_guide_005` #1 第 2 帧有 30 个活粒子通过淡化，只有 20 个输入颜色非零。
- 估算使用粒子中心。单独 trace 用场景相机，带渲染的比较用最后一次实际绘制相机。静态遮挡见下节，未包含贴图、材质、额外顶点修正及像素测试。GPU 的 `expanded_depth=true` 提醒实际程序可按展开后的顶点深度处理，`occlusion_requested` 表示有遮挡属性。要确认输出请同时开 `vertex_samples`。

按上一节机位和样本验证 7 个文件。3 组淡化示例各取两帧，另测 `11_guide_300` #7（6、10 帧）、`11_em0001_00_506` #16（14、18 帧）、`11_guide_005` #1（2、6 帧）、`11_guide_006` #1（14、16 帧）。两条缩放测试把自动缩放关掉，近端设 9 到 11，远端 100 到 120，再把 `nearScale` 从 1 改成 2。同一组顶点的横纵跨度均翻倍。基线与两个编辑分支共 42 次绘制、4458 个采样槽、35100 个输出顶点。按本批 CPU 每实例 18、GPU 每实例 6 个输出顶点换算，正 alpha 数量一致，alpha 峰值最大绝对差约 1.31e−7。`11_em0001_00_506` 的 6 次均到 3072 上限，只比较采样范围。14 次未编辑重跑无变化。见 `tests/efx/check_visibility.py`。

## 用碰撞三角面测遮挡

Stage → Scene → Comparison → **Collision triangle depth**，或者给 `efx_render`、`efx_compare.render` 传 `"triangle_depth":true`。默认关闭。启用后把 `scene.triangles` 和 `scene.enemy_triangles` 的世界空间三角形双面写入深度，保留原来的碰撞分层，背景不显示实体颜色。渲染报告的 `scene.depth_faces` 给出提交面数。与 `ground_depth` 平面可独立或同时使用。Stage 可以用 Lightning targets 手填三角形，也可用已载入的静态碰撞体。此开关不改 EFX。

```json
{"name":"x","container":5,"frames":[1,8],"out":"E:/Temp/occlusion",
 "scene":{"ground":null,"stable_slots":true},"visibility":true,
 "render":{"only":[5],"width":640,"height":360,"position":[0,0,7],"pitch":0,"yaw":0,
           "triangle_depth":true,"vertex_samples":8,"background":[80,80,80]},
 "variants":[{"scene":{"triangles":[[[-8,-8,3],[8,-8,3],[8,8,3]],[[-8,8,3],[8,8,3],[-8,-8,3]]]}},
             {"scene":{"enemy_triangles":[[[-8,-8,3],[0,-8,3],[0,8,3]],[[-8,8,3],[0,8,3],[-8,-8,3]]]}}]}
```

打开 `11_em0100_51_103`。整面墙两帧均无有效顶点。半面墙下，`FadeByOcclusion` 的顶点 alpha 分别保留 14/25、12/25。`minSize=0.2`，横纵跨度相对无遮挡变为 0.648、0.584。换成 `11_hit_blow_000` #7 第 8 帧，整面墙挡住 18540 个变化像素，90 个正 w 顶点的输出完全不变。换成 `11_em5001_10_000` #6 加 `scene.radial_blur` 和 `render.checkerboard`，第 1、6 帧整面墙把 GPU `compute_alpha` 从 1 降到 0，半面墙时仍为 1。上述三例把整面墙移到 z=−4 都恢复原图。另测 `11_evc0043_50_021` #0，GPU 第 8 帧正 w 顶点从 72 降到 0，半面墙为 42，z=−4 为 66。该例有粒子在墙后，原始像素很暗，顶点读回更容易判断。见 `tests/efx/check_triangle_depth.py`。

### 查看 25 个遮挡采样点

把上例的 `visibility` 换成 `{"taps":true}`。在 `samples[].visibility.samples[].occlusion` 里读 `visible`、`blocked`、`alpha`、`scale` 和可选的 `taps`。位置按三圈从外到内，最后一个是中心。`blocked` 按屏外、解析地面、静态三角面和雷电目标面分类，重叠时只记第一种命中。独立 `efx_trace` 可传 `"visibility":{"triangle_depth":true,"ground_depth":true,"taps":true,"temporal_sample":7}`，配合 `scene.camera` 指定机位和尺寸。默认不开两个深度输入，不加抗锯齿偏移。显式 `temporal_sample` 接受 0 到 7。带渲染的比较从 `render` 取两个深度开关，用本次 `images[].draw_camera` 的实际视图、尺寸、投影和抖动，包含镜头震动。`images[].camera` 保持原始机位，用于复现。着色器读回只代表最后一次绘制，最终 PNG 会受多个抗锯齿采样影响。

`combined` 仍只含深度与角度。`estimated_alpha` 再乘输入 alpha 和遮挡剩余比例。带遮挡时 `estimated_scale` 含深度缩放和遮挡尺寸修正。`scale` 单独表示深度缩放。遮挡计算按原程序的三圈半径和旋转角度重建采样点，纹素取整后按像素中心向场景发射线。范围仅含显式平面和静态碰撞面，未涵盖游戏中的其他物体、额外深度 pass、低分辨率深度副本及光栅化精度边界。半径为 0 时关闭整段采样。

- `11_em0100_51_200` #3，沿用上面的半墙。第 1 帧居中投影有 14、5 点可见，640×360 的最后一次采样横向移动 0.4375 像素，变成 15、6，对应两个实际输出 alpha 0.60 和 0.24。宽度改为 1280，输出变回 0.56 和 0.20。单独比较时保留相同分辨率和抗锯齿采样。
- `11_em0100_51_103` #5 第 8 帧，半墙下保持 12/25 可见，`FadeByOcclusion.minSize` 从 0 改到 1，横纵跨度由 48% 变为 100%，alpha 不变。`offset.x` 改为 +0.3 或 −0.3 分别剩 18、5 点。`11_evc0043_50_021` #0 把墙右边移到 x=2.126，首个槽有 13/25 可见，改偏移分别剩 22、4 点。该 GPU `BillboardShader` 的 `occlusionSizeRate` 常量随 `minSize` 变化，顶点跨度、alpha 和像素均不变。对其他程序不能直接类推。
- `11_pl_guidecage_000` 和 `11_gm150_002_00` 的第 3 轨都有粒子存活且原始颜色 alpha 为零。`visibility.zero_color_slots` 标出已采样的这些槽，`color_inputs` 按表达式引用列出可查的外部参数。此处 `blendType.colorAlpha` 读取范围参数 `Darkness`，设 `scene.parameters={"Darkness":1.0}` 两条轨道均有输出。引用关系本身不证明因果，建议用单变量比较核实。

复测用本机 14 个原文件带 `FadeByOcclusion` 的全部 44 条顶层 `TypeBillboard3D` 或 `TypeGpuBillboard`，第 1、8、19、34、60 帧。机位 [0,0,7]，yaw、pitch 为 0，640×360，`ground=null`，半墙用 `triangles`，样本 0，`stable_slots=true`，仅上面两条 `dark0` 另设 `Darkness=1.0`。220 个轨道时点中 155 次有可采的主绘制，合计 590 个槽、10632 个顶点。216 个槽部分遮挡。按每个程序的输出顶点数换算，估算正 alpha 数与实测有效正 w 数逐次一致，峰值 alpha 最大绝对差 1.16e−7 以内。`11_em0166_00_201` #61 在相机背面，两次提交均被消隐。单独移到 [0,0,25]、墙面 z=17 后，第 34、60 帧分别有 12 和 126 个有效顶点，估算仍一致。至此每条轨都至少有一次正 w 输出。此检查不含另 5 条嵌入式 CPU 广告牌或 16 条条带和网格，也不代表实机画面吻合。回归脚本见 `tests/efx/check_occlusion.py`，含抗锯齿边缘采样、地面、偏移、GPU 尺寸和颜色参数。
