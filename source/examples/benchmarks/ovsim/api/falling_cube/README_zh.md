[English](README.md)

# OV Sim 下降立方体

一个框架完成了一个物理步骤,然后把立方体位置传递给调用者.
默认情况下:0.005秒物理时间步骤 (200 Hz模拟时间),
一百个排除了加热框架和一千个测量框架.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --physics-device cpu --output /tmp/cube-cpu.json
```

使用 `--physics-device gpu` 对于GPU动态. `--warmup-frames` 现在 `--measured-frames` 没有任何
并且`--time-step`选择测量尺寸和模拟时间步骤.
