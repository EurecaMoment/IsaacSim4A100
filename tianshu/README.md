[Chinese translation](README_zh.md)

# TG-V200 deployment

`bash deploy.sh detect` on the COREX machine selects TG-V200 and returns the physical number, PCI address, drive and the remaining data.
`ISAAC_GPU=4` Fixed using Physical 4 device. Multi-chip boards may have a repeated UUID, this time using a physical number or
`ixsmi --query-gpu=index,pci.bus_id --format=csv` gives the full PCI address.

```bash
export ISAACSIM_BACKEND=tianshu
export ISAAC_GPU=4
export TIANSHU_RUNTIME=/absolute/shared/path/isaacsim-tianshu
bash deploy.sh detect
bash deploy.sh prepare
bash deploy.sh smoke
bash deploy.sh serve
```

`prepare` requires COREX 1.2, host G++ development files, Python 3.10 and uv.
`COREX_ROOT`, `TIANSHU_PYTHON`, `UV_BIN` Specify the path.
`ivcore20`. Verify the actual return PCI addresses of COREX when running. Two machines can share the same running time directory,
The task record is stored by the host name and physical card respectively.

HTTP uses the existing `POST /simulate`, `GET /jobs/<id>` and `GET /health`.
The default address is `127.0.0.1:8321`. The task can be submitted using a binary instance of the original warehouse band.

```bash
python3 a100/examples/client.py a100/examples/cube.json --url http://127.0.0.1:8321
```

BenchForge / DSH uses the same set of `isaacsim_rpc.v1.SimulationService` protocols.
Python 3.11 or 3.12 environments. `TIANSHU_GRPC_PYTHON` is available to specify an existing interpreter.

```bash
bash deploy.sh prepare-grpc
bash deploy.sh serve-grpc
```

The default gRPC port is `18500`. The command starts the process of generic simulation, durable scenarios and interactive previews.
The durable scenarios include USD input, editing, checking, physical steps, state reading, camera acquisition, USD/USDZ output and shutdown.
Work processes are not reported until the actual heater is completed. The root directory of read-write assets is specified by `TIANSHU_ASSET_ROOT`.

| Connections | Implementation and scope |
| --- | --- |
| Celestial numbers are natural. | TG-V200 solves the problem of independent spheres, straight-down contact of axis-aligned squares with the ground, and the stacking of squares that project horizontally with complete convergence. The squares start at a stationary position, with spacing, varying heights or static bases, contacting with zero recovery coefficients. Multiple stacks are parallel on the card. Error, slope, initial penetration, general collision, joints and persistent USD conversations use the CPU PhysX. The strict card mode `TIANSHU_PHYSICS=corex` will reject general operation beyond the original range. |
| General physics | NVIDIA OVPhysX is reading. OpenUSD The CPU attempts to solve gravity, inter-object collisions and rigidity, supporting geometry and convex collisions of existing mesh.npz. `TIANSHU_PHYSICS=physx` It's a must-have for public interfaces. PhysX - What? `simulation.json` It's the real thing. `physics_device` and `physics_backend` - What? |
| Cameras and materials | TG-V200 performs Monte Carlo path tracking, with a default of up to 32 indirect bounce, supporting GGX metallicity, roughness, long reflection, rectangular area light-soft shadows, directional light, spotlight and constant optical spectroscopy. Through the camera you can capture globes, squares, capsules, cylinders, cylindres, static polygonal grids and top colors. |
| The border crossing | The full range of NVIDIA Kit, CUDA GPU, PhysX, native RTX cameras, RTX LiDAR, MDL tracking path, Gaussian, Replicator and Isaac Lab training is not available at this rear end. |

`smoke` lets the cube and the sphere fall to the ground under gravity, reading the positions of the two moments, respectively, and checking the stationary altitude.
Effective depth pixels for both objects and the position of the USD to be exported.
`$ISAACSIM_STATE_ROOT/tianshu/<hostname>/gpu-<index>/smoke`. The `gpu_pci` in the log comes from the device that actually submitted the rendering kernel.

The `TIANSHU_PATH_BOUNCES` can be specified as a maximum of 1 ton32 indirect bounce before launch.
Officially collects the default output of 2048 × 2048, 1024 samples per pixel. Requests are made for `render.size` and `render.spp` to specify other values. GRPC Health returns the deployment resolution and sampling upper limit.
In the reception scene, the red ground reflects sunlight, illuminating white walls not directly exposed to sunlight. The reception records return RGB on the walls of direct and indirect light respectively.

## Retained native operations

The TG-V200 worker supports versioned scene checkpoints, hybrid and path-traced rendering, and per-view publication according to live capability discovery. Retained rigid-body, joint and gripper controllers expose their supported action contracts through the service. The fleet gateway preserves original job affinity and durable job identity. Use the worker's health and discovery responses to select operations supported by the deployed runtime.
