[English](README.md)

# 基准指标

测量模拟,控制和传感器工作负载
`isaacsim.performance.benchmarking` 建立图书馆,然后运行一个工作量:

```bash
source/libraries/build.sh -r
source/examples/examples.sh run benchmarks.robot_motion.controllers.differential_drive -- \
    --physics-device cpu --output /tmp/differential-cpu.json
```

查看 [](../../../docs/isaacsim_libraries/benchmarks.rst)的基准
测量公约,重复试验,结果解释和Nsight采集.
每个工作负载的README描述其完成的框架,选项和限制;
它的`example.toml`声明了跑者身份,依赖性和烟雾测试.

模拟工作负载默认为0.005秒的时间步骤,100个排除加热,
测量1000个框架,并将其转换.
热量和样本数量,采用1/60的染间隔.
保存原始JSON并记录硬件,依赖性,
在每次运行旁边,

## 作者

使用现有的工作流程生命周期:`setup`,`run` ,`validate`和`teardown`.
保持初始化时间之外,在`run`中完成一个定义操作,
声明公共依赖性和烟雾测试
`example.toml`;测试正确性而不是机器依赖的FPS门.

查看 [标记API](../../libraries/isaacsim/performance/docs/index.rst).
