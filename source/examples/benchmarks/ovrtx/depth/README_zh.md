[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# 单视深度传感器基准

这一基准指标测量`ovrtx`在运行模拟式音频深度环时每一个的成本
它将`--num-sensors`摄像头放置在地面,灯光和
通过将`OmniSensorDepthSensorSingleViewAPI`应用到
它的染产品,并将所需的深度传感器输出映射到每个图像中.

传感器是一个染后过程,所以该方案继续染产品而不是
产品还必须要求后处理所消耗的染变量.

每个传感器基准都有相同的场景和命令行,
`isaacsim.performance.benchmarking` 通过深度传感器运行,
雷达或雷达运行.

## 阅读多传感器运行

只有一个染产品才能将其深度传感器输出记录在每一个框架上,
其他传感器将被视为空置缓冲器,在结果中计算为`unwritten_outputs`.
哪个产品是写的产品,其次是染器的视图指数而不是原始路径,
所以`--num-sensors`在1以上的摄像头呈现
后处理读取,但不是后处理本身.

## 跑步

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --num-frames 300 --render-vars DepthSensorDistance DepthSensorImager --output /tmp/depth.json
```

默认情况下,一个传感器在1280x720,100个加热,和1000个测量在CPU上读返.

采用`--render-vars`的深度传感器输出,从`DepthSensorDistance`,`DepthSensorImager`中选择,
`DepthSensorPointCloudPosition` 其他 `DepthSensorPointCloudColor` 使用 `--help` 对于所有命令
线,包括模拟的`--baseline-mm`,`--focal-length-pixel`和`--max-disparity-pixel`;
`--confidence-threshold`.

## 结果

一个运行将其测量的框架时间和配置写入了由`--output`选定的JSON文件.
在系统临时目录中默认是`isaacsim-benchmarks/depth_result.json`;
`ISAACSIM_BENCHMARK_OUTPUT_DIR` 预示器日志,
结果旁边写着`depth_ovrtx.log`.

使用指标ID前的示例运行者s `--nsys`选项记录测量
阶段 (`nsys`必须在`PATH`上).`--nsys-scope full`包括启动和加热;
`--nsys-output PATH` 选择报告路径或前置.

`--print-stage` 印制了美国农业部的复合图,然后在没有创建染器的情况下出发. `--export-stage`
在结果旁边写出相同的层到`depth_stage.usda`,或者给出的路径,
然后继续跑步.

## 要求

基准指标声明`isaacsim_performance`,该指标提供了测量,资源指标,
报表的结果:`ovrtx`,`ovstage` ,NumPy和Warp均以`example.toml`表达.
测量运行需要一个 GPU 配备一个工作的 RTX 驱动器堆;
`--print-stage` 文件指出, `gpu` 要求,所以例子运行器
报告本基准测试是没有机器跳过的,而不是失败的.

## 测试

`test.py` 通过这个命令行运行一个简短的基准,检查它写的内容:
组合阶段,是否有效,它记录的配置以及它所记录的框架
测量.

```bash
python test.py
```
