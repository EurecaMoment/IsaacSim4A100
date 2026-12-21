[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# 用C++来表达一个立方体

这是一个C++版本的**Render a Cube**. 在`Bindings.cpp`中的代码创建了**Simulate a Cube***的场景,
通过 OvPhysX来模拟它,并使用`ovrtx`来染每个采集的框架. 它只使用公共C++ API.

物理引擎和染器共享一个OVStage. 基金会使用`openusd`后台创建场景,进口它
转换到OVStage支持的阶段,并为两种系统提供相同的原生指针.
`Stage::getStagePtr`返回了`ovstage_instance_t*`预期的`ovrtx_attach_ovstage`.

基础对象API创建摄像头,灯光,染变量和染产品.
产品的摄像头和转化变量与出口的USDA文本的关系,因为公共API没有
但也支持建立这些关系目标.

在每个模拟步骤之后,物理管理员将立方体的姿势发布到舞台上.
发布会创建一个修改,下一个染可以看到. `RigidBodyEntity`报告
模拟的高度用于确认立方体登陆.

与Python例子不同,`Workflow`拥有舞台,并关闭染器,物理管理器和舞台在
它将框架写成二进制PPM文件,而不是PNG文件,避免额外的压缩依赖.

## 为什么一个Python入口点

例子是建立一个 Python 延长和开始 `main.py` 基金会 OpenUSD 后端需要符号
在扩展之前,`isaacsim.foundation.usd.openusd`加载的`usd-core`.
所有工作流逻辑仍然在C++中;`main.py`将依赖性加载,选择输出
接下来,我们将把它传递到"目录"中.

## 跑步

```sh
python examples.py run falling_cube.render_cube.cpp_python
```

截图是默认地写入新的临时目录. 通过`--output`来选择一个:

```sh
python examples.py run falling_cube.render_cube.cpp_python -- --output /tmp/frames
```

图表显示了立方体的旅行,采集的框架数量,以及:

```text
The cube fell.
The render followed the simulation.
```

## 要求

存储器 `ovrtx` 在其 `pixi.toml` 包装提供C标题,
`ovrtx::ovrtx` 需要一个 GPU,RTX驱动器.
