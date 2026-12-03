# TG-V200 部署

`bash deploy.sh detect` 在 COREX 机器上选择 TG-V200，返回物理编号、PCI 地址、驱动和剩余显存相关信息。
`ISAAC_GPU=4` 固定使用物理 4 号设备。多芯片板上可能出现重复 UUID，此时使用物理编号或
`ixsmi --query-gpu=index,pci.bus_id --format=csv` 给出的完整 PCI 地址。

```bash
export ISAACSIM_BACKEND=tianshu
export ISAAC_GPU=4
export TIANSHU_RUNTIME=/absolute/shared/path/isaacsim-tianshu
bash deploy.sh detect
bash deploy.sh prepare
bash deploy.sh smoke
bash deploy.sh serve
```

`prepare` 需要 COREX 1.2、主机 G++ 开发文件、Python 3.10 和 uv。可通过
`COREX_ROOT`、`TIANSHU_PYTHON`、`UV_BIN` 指定路径。相机源码用 COREX Clang 编译为
`ivcore20`。运行时核对 COREX 实际返回的 PCI 地址。两台机器可以共用同一个运行时目录，
任务记录按主机名和物理卡分别存放。

HTTP 使用仓库已有的 `POST /simulate`、`GET /jobs/<id>` 和 `GET /health`。
默认地址为 `127.0.0.1:8321`。使用原仓库带的双物体示例即可提交任务。

```bash
python3 a100/examples/client.py a100/examples/cube.json --url http://127.0.0.1:8321
```

BenchForge / DSH 使用同一套 `isaacsim_rpc.v1.SimulationService` 协议。gRPC 网关使用独立的
Python 3.11 或 3.12 环境。可用 `TIANSHU_GRPC_PYTHON` 指定已有解释器。

```bash
bash deploy.sh prepare-grpc
bash deploy.sh serve-grpc
```

默认 gRPC 端口是 `18500`。该命令启动通用仿真、持久场景和交互预览工作进程。
持久场景包含 USD 导入、编辑、检查、物理步进、状态读取、相机采集、USD/USDZ 导出和关闭。
各工作进程完成真实暖机后才报告就绪。读写资产的根目录由 `TIANSHU_ASSET_ROOT` 指定。

| 环节 | 实现与范围 |
| --- | --- |
| 天数原生刚体 | TG-V200 求解独立球体、轴对齐方块的竖直下落与地面接触，以及水平投影完全重合的方块堆叠。方块从静止开始，可有间距、不同高度或静止底座，接触采用零恢复系数。多个堆叠列在卡上并行。错位、倾斜、初始穿透、一般碰撞、关节和持久 USD 会话使用 CPU PhysX。严格真卡模式 `TIANSHU_PHYSICS=corex` 会拒绝超出原生范围的通用作业。 |
| 通用物理 | NVIDIA OVPhysX 读取 OpenUSD，CPU 求解重力、物体间碰撞和刚体位姿，支持几何体以及已有 mesh.npz 的凸包碰撞。持久场景使用这一路径。`TIANSHU_PHYSICS=physx` 对通用接口强制使用 PhysX。`simulation.json` 返回实际的 `physics_device` 和 `physics_backend`。 |
| 相机与材质 | TG-V200 原生 COREX 主射线与阴影射线。支持透视相机、立方体、球体、胶囊体、圆柱、圆锥、静态拓扑的多边形网格和顶点色。方向光、点光和矩形光支持 PreviewSurface 金属度与粗糙度的 GGX 直接光照。矩形光按中心光源近似，穹顶光提供漫反射环境光。输出 RGB、米制轴向深度和距离、世界法线、实例 ID 和语义 ID。 |
| 接口边界 | 全量 NVIDIA Kit、CUDA GPU PhysX、原生 RTX 相机、RTX LiDAR、MDL 路径追踪、Gaussian、Replicator 和 Isaac Lab 训练均不在此后端提供的能力中。gRPC 的可用操作按本后端独立报告。 |

`smoke` 让立方体和球体在重力下落到地面，分别读取两个时刻的位姿，检查静止高度、
两种物体的有效深度像素以及导出 USD 的位姿。输出目录为
`$ISAACSIM_STATE_ROOT/tianshu/<hostname>/gpu-<index>/smoke`。日志中的 `gpu_pci` 来自实际提交渲染内核的设备。
