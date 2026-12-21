[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# 摄像头基准

这一基准测量了`ovrtx`在染摄像头圈时每一个的成本.
周围的`--num-sensors`摄像头在地面,灯光和障碍的环境中,
它们通过`--num-frames`框架,并将所要求的染变量映射到每个框架中.

每个传感器基准都有相同的场景和命令行,
`isaacsim.performance.benchmarking` 像是,一个相机运行直接与一个雷达,雷达,或
通过深度传感器.

## 跑步

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --num-sensors 4 --resolution 1920 1080 --output /tmp/camera-4x1080p.json
```

默认情况下,一个摄像头1280x720,100个加热,以及1000个测量在CPU上读取.

采用 `--render-vars` 选择每个相机产生的产品,从 `LdrColor`, `HdrColor`和 `DepthSD`
`DistanceToCameraSD` 现在 `DistanceToImagePlaneSD` 现在 `NormalSD` 现在 `Camera3dPositionSD` 并且
`DiffuseAlbedoSD` 每个图像是每像素的图像,所以读取成本量度与 `--resolution` 现在,我们要去.

使用`--help`用于整个命令行,包括`--readback`,`--warmup-frames`和`--time-step`.
`--gpus` 其他 `--scene` 现在,我们要去.

## 结果

一个运行将其测量的框架时间和配置写入了由`--output`选定的JSON文件.
在系统临时目录中默认是`isaacsim-benchmarks/camera_result.json`;
`ISAACSIM_BENCHMARK_OUTPUT_DIR` 预示器日志,
结果旁边写着`camera_ovrtx.log`.

使用指标ID前的示例运行者s `--nsys`选项记录测量
阶段 (`nsys`必须在`PATH`上).`--nsys-scope full`包括启动和加热;
`--nsys-output PATH` 选择报告路径或前置.

`--print-stage` 印制了美国农业部的复合图,然后在没有创建染器的情况下出发. `--export-stage`
在结果旁边写出相同的层到`camera_stage.usda`,或者给出的路径,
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
