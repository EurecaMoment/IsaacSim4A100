[English](README.md)

# 在gRPC上下降的OV Sim立方体

一个框架完成了一个物理步骤,然后把立方体位置传递给调用者.
默认情况下:0.005秒物理时间步骤 (200 Hz模拟时间),
一百个排除了加热框架和一千个测量框架.

从本目录中,在`example.toml`中安装了依赖性:

```bash
python main.py --physics-device cpu --output /tmp/cube-grpc-cpu.json
```

使用 `--physics-device gpu` 对于GPU动态. `--warmup-frames` 现在 `--measured-frames` 没有任何
并且`--time-step`选择测量尺寸和模拟时间步骤.

暂时循环回归服务器在测量之前启动,并在测量后停止.
`--endpoint 127.0.0.1:50051` 连接到现有服务器,开始
`isaacsim-ovsim-grpc-server --listen-address 127.0.0.1:50051`命令. 时间包括gRPC回路两次;进程资源
数据描述客户端,而不是服务器.
