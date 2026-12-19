# Wilds EFX 离线对照

REasy 解析和保存 `.efx.5571972`。播放时 `borrowed.lifted` 在副本上按属性名补齐 DD2 布局，结束后把轨道重新指向编辑文档。两作的属性序号经常不同。给 Wilds 添加差异时应限定版本，并检查播放前后原文件能否按字节往返。

## CPU 粒子数值

从仓库根目录用带有本地扩展的 Python 3.15 运行。普通编辑、预览和 MCP 都不需要参考程序。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 tests/efx/check_wilds_reference.py --out results.json
.\.venv\Scripts\python.exe -B -X utf8 tests/efx/check_wilds_reference.py --case water --seed 17
```

- `--driver` 或 `EFX_REFERENCE_DRIVER` 指向本机 RE-MotionVfxStudio 的 `tools/Re4Native`。只在隔离子进程中使用该项目已有的离线驱动。需要它支持的本地样本，文件大小 546013600，时间戳 `0x6aceca63`。本机安装版本不同。保留驱动的构建检查，游戏可以全程关闭。
- `--root` 或 `MHWILDS_EXTRACT` 指向解出的 `natives/STM/Art/VFX`。仅使用本机可信原版样本。`EFX_GAME_DIR` 和 `EFX_FILE_LIST` 分别指向 Wilds 本地目录和资源清单，供 REasy 从 PAK 获取 UVS。测试不复制、分发或修改原始资源。
- 解析时可传 `emitter_offsets=[]` 收集各顶层记录的真实文件偏移。测试对同一个根层 3D 发射器、同一个初始随机种子运行两边。独立参考程序没有后续玩家随机流，测试只为目标发射器注入相同输入。编辑器的随机逻辑不变。
- 第 0 帧 `dt=0`，之后每帧 `1/60` 秒。按帧号和槽位严格对应。REasy 提前自然结束时，剩余帧必须在参考侧也无存活粒子。每帧比较存活槽位集合和 14 组数值，输出最大绝对误差、首个超差帧和粒子槽。两个空结果也会报错。
- `UVSequence.sequenceNo` 的随机上界不包含在内。按实际选中序列取得图案数，填给参考侧的简化 UVS 表。选中多个不同长度的序列时拒绝测试。`water` 的 UVS 有 7 组，每组 64 格，使用驱动默认的 4 组 16 格会错误提前结束生命。生命周期透明度取 `particle.alpha`，与 REasy 提交绘制时一致。
- `Timeline(observe=...)` 在当前播放更新之后、记录绘制快照之前调用 `observe(frame, play)`。需要的值应当场复制。GPU 位置等 `resolved` 完成后再从 `shots` 取得。不要跨播放持有槽位引用。

2026-12-19，10 个原版 CPU Billboard3D 发射器，各用种子 0、17、12345。总共 3780 个时间步、7754 个非空粒子槽帧，14 组数值的最大误差均为 0。涉及延迟、随机数、发射形状、速度与重力、噪声、生命周期、旋转、缩放和 UV 序列。只比较各样本实际经过的分支。未覆盖全部形状和公式、外部状态、脚本、GPU 模拟或最终颜色。参考驱动的独立绘制不能当成原生画面。
