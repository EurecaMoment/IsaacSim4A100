[English](README.md)

# TG-V200 部署

`bash deploy.sh detect` 在COREX机器上选择 TG-V200 返回物理编号,PCI地址,驱动和剩余显存相关信息.
`ISAAC_GPU=4` 固定使用物理 4 号设备──多芯片板上可能出现重复 UUID,此时使用物理编号或
`ixsmi --query-gpu=index,pci.bus_id --format=csv` 给出的完整的PCI地址:

```bash
export ISAACSIM_BACKEND=tianshu
export ISAAC_GPU=4
export TIANSHU_RUNTIME=/absolute/shared/path/isaacsim-tianshu
bash deploy.sh detect
bash deploy.sh prepare
bash deploy.sh smoke
bash deploy.sh serve
```

`prepare` 需要COREX 1.2 的主机 G++ 开发文件 Python 3.10 和可通过
`COREX_ROOT` ,我知道. `TIANSHU_PYTHON` ,我知道. `UV_BIN` 指定路径──相机源码使用COREX Clang 编译为
`ivcore20` △运行时核对 COREX 实际返回的PCI地址──两台机器可以共享相同的运行时目录,
任务记录按主机名和物理卡分别存放。

HTTP 使用库存已有的`POST /simulate`、`GET /jobs/<id>` 和 `GET /health`──
默认地址为 `127.0.0.1:8321`。使用原仓库带的双物体示例即可提交任务。

```bash
python3 a100/examples/client.py a100/examples/cube.json --url http://127.0.0.1:8321
```

BenchForge / DSH 使用相同的套件 `isaacsim_rpc.v1.SimulationService` 协议。gRPC 网关 使用独立的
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
| 天数原生刚体 | TG-V200 求解独立球体、轴对齐方块的直下落与地面接触,以及水平投影完全重重的方块堆叠──方块从静止开始,可有间距,不同高度或静止底座,接触采用零恢复系数──多个堆叠在卡上并行──错位、倾斜、初始穿透、一般碰撞、关节和持久的美元会话使用CPU PhysX──严格真卡模式 `TIANSHU_PHYSICS=corex` 会拒绝超原生出范围的通用业务── |
| 通用物理 | NVIDIA 体育 读取  OpenUSD 处理器 求重力、物体间碰撞和刚体位姿,支持几何体以及已有网格.npz的凸包碰撞──持久场景使用这一路径── `TIANSHU_PHYSICS=physx` 强制使用通用接口 PhysX ,我知道. `simulation.json` 返回实际的 `physics_device` 和  `physics_backend` ,我知道. |
| 相机与材质 | TG-V200 执行蒙特卡洛路径追踪，默认最多 32 次间接反弹，支持 GGX 金属度、粗糙度、漫反射、矩形面积光软阴影、方向光、点光和常量穹顶光。透视相机可采集球体、方块、胶囊、圆柱、圆锥、静态多边形网格和顶点色。像素中心射线独立生成米制深度和距离、世界法线、实例 ID 和语义 ID。 |
| 接口边界 | 全量NVIDIA 套件、CUDA GPU PhysX、原生RTX 相机、RTX LiDAR、MDL 路径追踪、Gaussian、Replicator 和 Isaac Lab 训练均不在后端提供的能力中──gRPC的可用操作按本后端独立报告── |

`smoke` 让立方体和球体在重力下落到地面，分别读取两个时刻的位姿，检查静止高度、
两种物体的有效深度像素以及导出 USD 的位姿。输出目录为
`$ISAACSIM_STATE_ROOT/tianshu/<hostname>/gpu-<index>/smoke`。日志中的 `gpu_pci` 来自实际提交渲染内核的设备。

启动前通过 `TIANSHU_PATH_BOUNCES` 可指定最多 1–32 次间接反弹。设为 0 可复现直接光照模式。
正式采集默认输出 2048 × 2048,每像素 1024 个样本──请求可用 `render.size` 和 `render.spp` 指定其他值──gRPC 健康 返回部署的分辨率和采样上限──
验收场景中，红色地面反射太阳光，照亮未受阳光直射的白墙。验收记录分别返回直接光与间接光的墙面 RGB。

## 保留场景原生操作

TG-V200 worker 根据实时能力发现提供版本化场景检查点、混合与路径追踪渲染、逐机位发布。保留场景的刚体、关节和夹爪控制器通过服务公开支持的动作合同。集群网关保持原作业的 worker 归属和持久作业身份。根据 worker 的健康检查与能力发现响应选择当前部署支持的操作。
