[English](README.md)

# 固体状态阅读基准

一个旋转立方体落在地面平面上.每一个框架完成物理,并读取主机的位置,方向,线性速度和角速度.这测量了IMU所使用的公共硬体路径;它不包括教程本地过或传感器框架算法.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --physics-device cpu --output /tmp/imu-cpu.json
```

默认:CPU物理,0.005秒时间步骤,100个排除加热框架,以及1000个测量框架. 使用  `--physics-device gpu` 对于GPU动态.
