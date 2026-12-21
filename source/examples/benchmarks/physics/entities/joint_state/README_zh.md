[English](README.md)

# 关节状态阅读基准

简单Articulation 资产在0.5 rad/s和0.5 m/s.上运行其转动和体速度驱动.每个框架完成物理,并读取主机上的关联位置,速度和预测关联力量.滑动器最终达到其极限.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --physics-device cpu --output /tmp/joint-cpu.json
```

默认:CPU物理,0.005秒时间步骤,100个排除加热框架,以及1000个测量框架. 使用  `--physics-device gpu` 对于GPU动态.
