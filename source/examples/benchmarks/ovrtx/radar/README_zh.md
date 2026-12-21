[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# RTX雷达基准

这种基准指标测量了`ovrtx`在运行RTX雷达圈时每一个的成本.
`--num-sensors`   `OmniRadar` 围绕着地面,灯光和障碍的创作环境的,
为`--num-frames`框架进行`PointCloud`染产品的步骤,并绘制返回的检测.
在每一个框架里.

每个传感器基准都有相同的场景和命令行,
`isaacsim.performance.benchmarking` 雷达运行直接与相机,Lidar或
通过深度传感器.

## 扫描时间

一个雷达以自己的扫描速度发出检测,所以一个步骤只能在扫描一次产生一个框架
随着默认的10Hz速度,通用WPMDMAT模型在
1/60 步骤,每六步就有一个框架,所以保持 `--num-frames` 超过六个或跑步
提高`--frame-rate`使模型的扫描模式恶化
传感器继续发射框架,但它们没有检测 所以运行失败,而不是保存一个
没有工作的个人资料.

## 跑步

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --num-sensors 4 --num-frames 300 --output /tmp/radar-4.json
```

默认情况下,一个10Hz雷达,100个加热,以及1000个测量,

使用`--help`用于整个命令行,包括`--coords-type`,`--frame-of-reference`
`--aux-output-type` 现在 `--motion-bvh` 现在 `--readback` 其他 `--scene` 现在,我们要去.

## 结果

一个运行将其测量的框架时间和配置写入了由`--output`选定的JSON文件.
在系统临时目录中默认是`isaacsim-benchmarks/radar_result.json`;
`ISAACSIM_BENCHMARK_OUTPUT_DIR` 预示器日志,
结果旁边写着`radar_ovrtx.log`.

使用指标ID前的示例运行者s `--nsys`选项记录测量
阶段 (`nsys`必须在`PATH`上).`--nsys-scope full`包括启动和加热;
`--nsys-output PATH` 选择报告路径或前置.

`--print-stage` 印制了美国农业部的复合图,然后在没有创建染器的情况下出发. `--export-stage`
在结果旁边写出相同的层到`radar_stage.usda`,或者给出的路径,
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
