[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# 给一个立方体

这一步将染添加到**模拟一个立方体**.它创建相同的场景,模拟它与 OvPhysX,并染每个
用`ovrtx`采集的框架.

物理引擎和染器共享一个OVStage. 基金会使用`openusd`后台创建场景,进口它
在一个OVStage支持的阶段,并给了两个系统相同的本地地址.

基础对象API创建了相机和光.
因为Python API尚未支持创建任意属性和关系.

在每个模拟步骤之后,物理管理员将立方体的姿势发布到舞台上.
发布会创建了一个新的OVStage版本,下一个染可以看到.

## 跑步

```sh
python examples.py run falling_cube.render_cube.python
```

截图是默认地写入新的临时目录. 通过`--output`来选择一个:

```sh
python examples.py run falling_cube.render_cube.python -- --output /tmp/frames
```

图表显示了立方体的旅行,采集的框架数量,以及:

```text
The cube fell.
The render followed the simulation.
```

## 要求

在 `pixi.toml` 运行时间环境中,存储器 `ovrtx`.它需要一个 GPU 与一个工作的RTX驱动程序.
