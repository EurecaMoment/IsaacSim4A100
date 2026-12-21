[English](README.md)

# 遵循轨迹基准指标

一个框架完成了控制器更新,物理步骤,
`--render`还完成了1280 × 720的屏幕外染和像素反读.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --output /tmp/follow_trajectory.json --physics-device cpu
```

默认问题:CPU物理,转换,0.005秒的时间步骤,100个排除加热框架,以及1000个测量框架.
