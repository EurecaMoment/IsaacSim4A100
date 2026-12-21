[English](README.md)

# 整体驱动基准

控制器在设置过程中设置了恒定全能轮目标.
控制器设置是排除的.
`--render`还完成了1280 × 720的屏幕外染和像素反读.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --output /tmp/holonomic_drive.json --physics-device cpu
```

默认问题:CPU物理,转换,0.005秒的时间步骤,100个排除加热框架,以及1000个测量框架.
