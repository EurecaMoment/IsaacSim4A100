[English](README.md)

<!--
版权 (c) 2026 NVIDIA 公司和附属公司.所有权利保留.
产品的使用量:
-->

# 在gRPC上模拟一个立方体

这个例子将本地编写一个立方体,将舞台发送到一个OV SIM gRPC服务器,并推进远程模拟.

## 运行榜样

首先,要跟随`server setup instructions <isaacsim-libraries-tutorial-ovsim-workflow-remote-simulation>`
设置PATH并启动服务器. 保持该终端开放. 在第二个终端,使用所描述的运行器
在 {ref}`Build and run examples <isaacsim-libraries-run-examples>`中,使用以下参数:

```text
run falling_cube_ovsim.simulate_cube_grpc -- --endpoint 127.0.0.1:50051
```

在完成时,用**Ctrl+C**来关闭服务器.
