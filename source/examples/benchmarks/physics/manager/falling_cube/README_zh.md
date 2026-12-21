[English](README.md)

# 基础降立方体基准

一个立方体落在地面平面上.每一个框架完成物理并阅读其位置在主机上.`--render`添加了转换出版和完成的1280 × 720的屏幕染在测量框架内.无头模式不会发布转换.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --physics-device cpu --output /tmp/cube-cpu.json
```

默认:CPU物理,0.005秒时间步骤,100个排除加热框架,以及1000个测量框架. 使用  `--physics-device gpu` 对于GPU动态.
