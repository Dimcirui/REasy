# MH Wilds 的离线预览和实机观测

在新打开的会话里调用 `efx_render`。先查看 `prepared_programs` 的 target、program 和 name，再用这些编号核对主材质输出引脚的 routes。`prepared_textures` 报告本次实际准备的贴图路径、绑定名、宽高和 mip 数。缓存命中时列表可能为空，空列表不能用来判断没有绑定贴图。

在本次 Wilds 的 VFX_Transparent 上，EmissiveOnlyWithSSR 为 2:12，使用 Target 0 的 xyz、w。单独接 x、y、z 并把 w 固定为 1 时，该程序的 DXIL 内没有 SampleBias。补接 xyz 后有一次。其他 pass 可能使用拆分的引脚，因此要核对两组输出。示例见 tests/mmtr/check_vfx_bias_routes.py，七槽测试需要一并应用第 1 条的修改并重编 fastdxiltext。

## 实验性环境参数

`lighting` 支持 `day_sample`、`night_sample`，也可以直接设 `exposure` 和 `global4_x`，直接输入优先。只对 Wilds 启用样本。默认不启用样本。实验档用来对比两组输入，不能用作游戏亮度标定。

- 11:06 的 NOON 样本为 0 和 44.240692。
- 02:04 的 MIDNIGHT 样本为 0 和 3358.1724。
- 两次天气均为 Abnormal。REFramework 通过 Renderer.getUserGlobalParam(16) 读取标量。DXIL 反射的 EnvironmentInfo.userGlobalParams 为 float4[32]，按连续分量解释时第 16 号标量对应 [4].x。尚未比对该帧的 GPU 常量缓冲。
- 0 来自将规则名 renderer_3508 解释为 Renderer + 0x3508 处的 float32 后得到的候选值。全程读数都是 0，尚未证实地址含义，不能推出游戏 EV 一直为 0。夜间标量读数比白天大，不能由此推导固定的白天增亮系数。
- 计时器读数来自 Renderer.get_UserGlobalParams().x。最高观测到 1857615.9 毫秒，还未观察到回绕。120000 毫秒仍是原代码中的临时周期。
- 未实测无 ShaderSettings 的常量、反向或相等的 SmoothStep、负底数分数幂。本补丁没有改这些表达式的语义。

参数和跟踪仅在一次请求期间生效。新建进程可排除缓存复用。
