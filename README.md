[Chinese translation](README_zh.md)

# IsaacSim4A100

The `tianshu` branch has added a third deployment path for Iluvatar TG-V200 OAM.
`ixsmi` selection card. The back end of the day uses OpenUSD, independent compact, residing square stacking and camera rendering on TG-V200. The general contact and joints are solved by the CPU PhysX
Installation, interface, testing range and operation instructions see [Deployment number ](tianshu/README.md)].

## Unified Agency

[deploy.sh](deploy.sh) identifies the graphics card and starts the corresponding backend. Three backend shared scene input, HTTP client and task state protocol, and operational retargeting to record actual physical devices.]

| The card | Automated rendering paths | Key competencies |
| --- | --- | --- |
| GeForce RTX 4090 | RTX/Replicator is officially | RGB, metric depth, semantic tags, USD |
| A100 / A800 | Mitsuba / Dr.Jit CUDA, shut down Kit RTX | RGB, mesh / custom Gaussian, USD, fast path in the permanent batch |
| Iluvatar TG-V200 OAM | COREX `ivcore20` | GPU standalone stacking with residing quadrants, general CPU PhysX, USD, RGB-D; semantic and instance IDs; persistent scenarios and previews |

```bash
git clone --branch tianshu https://github.com/EurecaMoment/IsaacSim4A100.git
cd IsaacSim4A100
cp .env.example .env
# Set the runtime path as follows; the default automatic selection identifies and displays the minimum card occupancy.
bash deploy.sh detect
bash deploy.sh prepare
bash deploy.sh smoke
bash deploy.sh serve
```

RTX machines need to install the official Isaac Sim 6.x standalone and set the `.env` to the root directory.
`ISAAC_SIM_DIR=/absolute/path/to/isaacsim`; `prepare` Directly checked and re-installed, not re-downloaded.
A100/A800's `prepare` uses the following A100 installation process to prepare for isolated running time, system libraries, matching driven OptiX libraries and Dr.Jit patches;
The CUDA Toolkit, `uv` and the system tools listed in the process are preinstalled to allow users to name spaces and set them after accepting the terms of NVIDIA.
`OMNI_KIT_ACCEPT_EULA=YES`. `A100SIM_ROOT` / `A100SIM_CONFIG` can be reused when running.
The new machines read the actual NVIDIA drive by default, using `/usr/local/cuda-12.2` as a priority and `/usr/local/cuda` when not available;
Special drivers can set `A100SIM_NVIDIA_DEB_URL`. Reuse running is not equivalent to acceptance, and `smoke` should continue to run.

Unified input is `http://127.0.0.1:8321` by default; `ISAACSIM_PORT` settings can be adjusted.
The rear end of the CUDA is managed by the General Services and Resident Batch front end at the same time as the input, with the internal port being the default 18323, and `ISAACSIM_INTERNAL_PORT` can be adjusted;
RTX rear end starts a single native service. Ctrl+C will stop the service from starting this input.

```bash
python3 a100/examples/client.py a100/examples/cube.json --url http://127.0.0.1:8321 --wait-ms 0
```

NVIDIA devices are identified by `nvidia-smi`, and TG-V200 numbers are identified by the `ixsmi`. `ISAAC_GPU=auto` selects the card that has been identified and has the least amount of memory available;
The physical numbering or full UUID can also be set, and the scheduling environment should specify the assigned card. It does not provide GPU resource reservation.
The RTX/L4/L40/A10/A16/A40 model enters the RTX path and the A100/A800 enters the CUDA path;
The unknown model is clearly error-prone and can be set by the user to `ISAACSIM_BACKEND=rtx|cuda`, without automatically converting to the CPU.
A100/A800 Forced setup of RTX will be rejected. Please do not set up `CUDA_VISIBLE_DEVICES` at the same time, lest Vulkan and CUDA be mistaken for a number.
When selecting a physical 0 RTX card, the launcher limits the CUDA visible device to the card in the process, avoiding the context of creating CUDA on other cards.

Other results have been identified on the real 4090, A100-SXM4-80GB and A800-SX M4-80GB.
4090 has completed the native simulation with the RGB-D/semantic request acceptance via the Unified Input, recorded in `state/main-http-acceptance.json`;
13 deployments and protocol tests have been approved. A100/A800 is a completely new dependency installation that has not been re-implemented.
The CUDA branch retains the original A100 capability and does not yet provide native RTX sensors or deep/semantic HTTP output.

## RTX 4090 branch

The `4090` branch was added [rtx4090/](rtx4090/), duplicate the A100 service's request for proofreading, scenario building, CUDA PhysX],
Persistent task queues with clients, using the official native RTX/Replicator to output RGB, microphone camera depth, semantic ID and USD.
The current official run time on the target machine is **6.0.1**; the official source code baseline retained by the warehouse is still **6.2.0**,
When the launcher is running directly, the 6.2 source extension will not be mixed into 6.0.1.

In 2026-11-12, the world's population is at an all-time low. `infini` Physics No. 1 RTX 4090 This is the first time I've ever seen this feature.
Complete the actual verification: CUDA free fall, square/spherical ground collision, 512px RGB-D/ semantic capture, and continuous HTTP
Primitive and mesh requests. Both HTTP tasks are `succeeded`, and the product contains valid semantic pixels.
The USD bit that was exported is consistent with the simulation status. `rtx4090/results/smoke-fixed/acceptance.json`
In the case of `rtx4090/results/http-acceptance.json`, the output of the machine is not submitted with the source code.

```bash
cd /mnt/data/jby/IssacSim4A100
cp rtx4090/.env.example rtx4090/.env
# Edit ISAAC_SIM_DIR, ISAAC_GPU according to the machine situation; select Physics 1 card by default.
bash rtx4090/run.sh --smoke --output rtx4090/results/smoke
bash rtx4090/run.sh
```

The default unified interface is `http://127.0.0.1:18409`, which supports `GET /health`、 `POST /simulate`٬ `GET /jobs/<id>`:

```bash
python3 a100/examples/client.py a100/examples/cube.json \
  --url http://127.0.0.1:18409 --wait-ms 0
# The actual finished product of a primitive + mesh is verified by the machine in the service:
/mnt/data/zhouwei/isaacsim/python.sh rtx4090/validate_http.py
```

Only the mission to return `state=succeeded` is completed. Each rendering mission is written `render.png`, `depth_m.npy`,...
`semantic_ids.npy`、`semantic_labels.json`、`state.npz`、`simulation.json`、`scene.usdc`。
`depth_m.npy` is the axis-directional distance of the camera plane, units of m; the background can be infinitely large.
Physics, depth, RGB, and semantics are from the same simulated post-scene; no additional physical time is added when captured.

Kit/Vulkan and PhysX use the same `ISAAC_GPU` ** physical number**, and do not set `CUDA_VISIBLE_DEVICES` simultaneously.
The launcher records the GPU UUID; CUDA tensor devices must match the selected number, otherwise error is detected.
4090 supports cubic, spherical and ready `mesh.npz`, not supporting A100 custom Gaussian rendering.
`render.spp` controls the subspace under real-time RTX, and the result clearly records this difference, not equal to the Mitsuba path tracking sample;
`render.seed` is preserved in `request.json`, but the time-sample of native RTX is not currently controlled by the seed.
The input light intensity is converted to the native USD unit of luminosity, so the image on the two back ends does not guarantee pixel consistency.
This branch has no additional link controls for HTTP interfaces, LiDAR,ROS2 or Isaac Lab; it retains its original extension in official operation.

Ctrl+C is used to exit when the front run; logs can be saved for permanent running:

```bash
mkdir -p rtx4090/state
nohup bash rtx4090/run.sh > rtx4090/state/service.log 2>&1 < /dev/null &
curl --fail http://127.0.0.1:18409/health
# It's ready. Python The process PID: rtx4090/state/service.pid
kill -TERM "$(cat rtx4090/state/service.pid)"
```

The following is a description of A100 deployments that have been kept:

It runs on NVIDIA A100 **Isaac Sim 6.2 GPU PhysX simulation + Mitsuba/Dr.JitZ CUDA rendering**

This warehouse fork is a self-contained isaac-sim/IsaacSim  ](https://github.com/isaac-sim/IsaacSim) And the Lord is with us. A100 Branch based on official `v6.2.0` - What? `release/6.2` (It's a good idea.) `74a9356b20250dd60337d90b4b4d913c9454d32b` The official source code and history are preserved, the original version explains [ README.upstream.md  ](README.upstream.md) The current deployment of custom code, patches, launcher, verification and asset handling examples are concentrated in [a100/] ](a100/) - What?

**A100 does not have an RT Core and does not meet the hardware requirements of the official full RTX renderer. ** This adapter is designed to shut down the native RTX Kit, retaining the CUDA PhysX, and track the real-time rendering USD scene using Mitsuba/Dr.Jit's CUDA/OptiX path. It is a deployed service adapter that does not represent that all functions of the full Isaac Sim have been transferred to A100.

![Six FastTrellis assets under unified lighting on A100](a100/examples/scene-preview.jpg)

* Actual deployment of rendering results; original geometry and bulk assets not distributed to warehouses.*

## Verified environment

Below is the actual operating environment for exporting code in 2026-11-12; other GPU, drive and system combinations need to be re-validated.

| Projects | Current configuration |
| --- | --- |
| GPU | A100-SXM4-80GB, single-service example using a card |
| Host system | Linux x86_64，Ubuntu 20.04.6 |
| NVIDIA is driven | 535.161.08 |
| CUDA Toolkit | 12.2, `/usr/local/cuda-12.2` by default |
| Isolated operating environment | Ubuntu 24.04 Noble rootfs; user name space + bind mount + chroot |
| Python | It's an independent CPython 3.12 managed by uv |
| Isaac Sim Python Package | `6.2.0.0` |
| Version is deployed when running | `6.2.0-rc.14+release.52805.02189a84.gl` |
| Rendering | Mitsuba 3.9.1，Dr.Jit 1.5.0，variant `cuda_ad_rgb` |
| Python mainly depends on | NumPy 2.3.1，Pillow 12.1.1，aiohttp 3.14.5，orjson 3.11.3 |

The Python package version, built-in strings and warehouse source tags when running, are different version information, kept in the table above respectively. Noble rootfs provides newer glibc/C++ operating libraries, without the need to upgrade the host system. The drive library is tied from the host, and the OptiX user logs are extracted from the matched version of the NVIDIA packages.

The host will need `bash`, `curl`, `tar`, `git`, `dpkg-deb` , `unshare` , `mount` , `chroot`،، C/C++ compiler, CMake ≥ 3.13 and `uv`. It is recommended to reserve at least 50 GB of disk space; large grid scenarios also require corresponding memory and storage.

First, check the GPU and the user namespace:

```bash
nvidia-smi
unshare -Ur -m true
```

If Article 2 is prohibited by the host strategy, the administrator will be required to allow the user to name the space, or to provide an equivalent container operating environment. The current boot script for the warehouse is directed to the native Linux, Windows does not directly run these services.

## Scope of functions

| Capacity | Current state of service |
| --- | --- |
| CUDA Physics, GPU broadphase | GPU execution is enforced |
| The square, the sphere, the mesh, the tangent. | Convex hull collisions with dynamic mesh |
| Input of the scene | It's the shape, size, mass, gravity, length, number of steps, ground. |
| USD scenarios and results exported | It's already implemented, including a simulation of post-mode poses and images. |
| RGB rendering | CUDA/OptiX, mesh and custom Gaussian path |
| Camera and Unified Light | Orbital cameras, dome, rectangular main light and up to 8 add-ons |
| Multi-asset portfolios | Support; provide GLB conversion, random representations and three-dimensional examples of seeds |
| In the meantime, I've been working on a new project. | The front end is conditionally flowing to the fast track or general rear end. |
| The official native RTX/Replicator sensor | This A100 back end is not available |
| This is the first time I've seen this. | Not yet implemented in existing services |
| I'm not going to say that I'm going to do this. | Not yet integrated into existing services; need for corresponding expansion, assets and additional interfaces |
| Full PBR texture network, software | Not within the current interface |

The base-color textures in the FastTrellis GLB can be sampled by the original UV and folded to the top, retaining geometry; metallic/roughness stickers, transparent materials and complex material networks will not be fully restored. The normal mesh without joints and collision definitions will not automatically become controllable robots.

## Installed

### 1. Get the code and configure

For large LFS assets that do not rely on official examples, please skip the following downloads:

```bash
git clone --branch tianshu https://github.com/EurecaMoment/IsaacSim4A100.git
cd IsaacSim4A100/a100
uv python install 3.12
cp .env.example .env
```

I'm not going to lie. `.env` I'm going to tell you.

```bash
ISAAC_GPU=0
A100SIM_CUDA_ROOT=/usr/local/cuda-12.2
A100SIM_DRIVER_VERSION=535.161.08
```

`ISAAC_GPU` is the physical number or GPU UUID of `nvidia-smi`; the original deployment uses the physical number 2, the new machine should choose it itself. `serve.sh` will be resolved as UUID, available as a further fixed card for `A100SIM_EXPECTED_GPU_UUID`. After isolation, the CUDA displays `cuda:0` internally, which does not represent the choice of the host physics 0 card.

Python is searched by default by `uv python find 3.12`. If not found correctly, set `A100SIM_PYTHON` to the user directory's uv-managed **Python 3.12 absolute path**. Please use independent Python, not to be confused directly with Isaac, CUDA in the Conda, or color packet.

Installation and use NVIDIA It has to be accepted when running [ Isaac Sim Additional software and materials license ](https://www.nvidia.com/en-us/agreements/enterprise-software/isaac-sim-additional-software-and-materials-license/) After confirmation of acceptance, `.env` Keeping `OMNI_KIT_ACCEPT_EULA=YES` - What?

### 2. Preparing for the operating environment

```bash
bash prepare.sh minimal
bash install-libs.sh
bash get-driver-libs.sh
bash build-drjit.sh
```

The steps involved:

1. `prepare.sh minimal` downloads Ubuntu Noble rootfs, the fixed versions Isaac packages and Python depend on, and extracts the required Kit extension of PhysX through HTTP Range. Download records are stored in `downloads/physics-extensions.json`, and unresolved necessary extensions will result in errors.
2. `install-libs.sh` downloads and decompresses the system library in rootfs without modifying the host installed software packages.
3. `get-driver-libs.sh` only extracts the matched-driven version of NVIDIA from the user mode library to provide `libnvoptix.so.1`, uninstall or replace the host drive. The default download address is 535.161.08; other versions are available through `A100SIM_NVIDIA_DEB_URL`'s specified matched official Debian package.
4. `build-drjit.sh` fixed `drjit-core` to `3b96411288b9938889045308654ba37d4ef24b71`, applying [A100 patch ](a100/patches/drjit-core-a100.patch) and compiling and replacing `libdrjit-core.so` in the rendering environment, retaining `.original` backups.

The patch contains the PTX required for the R535 OptiX JIT. `copysign` It is also the first of its kind in the world. x86_64   Linux This step should not be omitted only after installing the original Mitsuba wheel; reinstalling Dr.Jit will also require re-applying the compiled library. `-march=native` It should be done on a machine deployment.

The first step can be changed to `bash prepare.sh full` when full official kit extension caching is required, which will significantly increase downloads. This will not automatically enable native RTX or new HTTP features.

If there is already a running environment, it can be used in the future. `.env` Set up `A100SIM_ROOT=/absolute/runtime/path` Recycled `packages/` It's not. `rootfs/` It's not. `render-packages/` and `http-packages/` The code is still current. `a100/` Loading. If the asset is outside the operating directory, set `A100SIM_ASSET_ROOT` All submitted asset directories must be located within the root directory and cannot be cross-linked by symbols.

### 3. A GPU verification is performed

```bash
bash run-physics-fixed.sh scripts/smoke_gpu.py --output "$PWD/results/smoke"
```

Successful printing of `A100_GPU_SMOKE_SUCCEEDED` produces `render.png`, `scene.usdc` and `simulation.json`. See `physics_device: cuda:0` with the back end rendered as CUDA without `omni.hydra.rtx` enabled. The 64 square physical proofs originally deployed are also retained in `physics_smoke.py`

These scripts come from existing deployments; new installation processes are used to rebuild large volumes of operations from the network rather than distributing machine lenses. Ubuntu `current` lenses and packet sources may change, with `A100SIM_ROOTFS_URL` and `A100SIM_ROOTFS_SHA256` attaching their own rootfs snapshots.

## Start and stop

### Front stage running

Open two terminals and run in the same `a100/` directory:

```bash
# Terminal 1: General physics and rendering
bash serve.sh generic
```

```bash
# Terminal 2: Batch simulation and request distribution front end
bash serve.sh resident
```

| Default address | Useful |
| --- | --- |
| `http://127.0.0.1:8321` | Unified entrance, standing lines, batch fast routes |
| `http://127.0.0.1:18323` | General GPU scene simulation and rendering |
| `http://127.0.0.1:8320` | Optional: mesh/Gaussian rendering services for fixed assets |

The pre-loading asset service is not a prerequisite to launching the core service. Only when it is needed, set `A100SIM_RENDER_ASSET=/absolute/path/to/prepared/asset` in `.env` and run `bash serve.sh render`. Mesh requires `mesh.npz`, Gaussian needs `object.ply` that complies with the service agreement; ordinary point cloud PLY cannot directly replace Gaussian data.

### Systemd backdrop residence

```bash
bash install-systemd.sh
bash start.sh
curl --fail http://127.0.0.1:8321/health
curl --fail http://127.0.0.1:18323/health
```

`start.sh` is enabled and waiting to be ready; the third service is not launched until `A100SIM_RENDER_ASSET` has been configured. Health checks should return to `status=ready`, `cpu_fallback=false`, `native_rtx=false`. First initialization and compilation of the lander may take longer.

```bash
systemctl --user status 'isaacsim-a100-*'
journalctl --user -u 'isaacsim-a100-*' -f
bash stop.sh
```

The user service should continue to run after logging out, and the host needs to enable linger for the current user, such as an administrator to execute `loginctl enable-linger <username>`. In Slurm clusters, the GPU allocation should also be followed, starting in the GPU's nodes and sessions; installing scripts does not request scheduling resources.

The new service, named `isaacsim-a100-*`, will not automatically replace the original deployed `isaacsim-gpu2-*`. Old entries such as `serve-gpu2.sh`、 `start-gpu2.sh` remain as compatible aliases. When coexisting with existing services, `.env` is used to set up other ports and `A100SIM_STATE_ROOT`/`A100SIM_LOCAL_STATE` with .

## Calling services

From `a100/`, we submit examples of squares and globes with uniform illumination:

```bash
python3 examples/client.py examples/cube.json
```

The client submits only once and completes the status by returning the job ID query. Only **`state=succeeded`** declares completion; no queue, run or overtime should wait to submit the same request again.

The United Front supports the long queries:

```bash
curl --fail -X POST 'http://127.0.0.1:8321/simulate?wait_ms=30000' \
  -H 'Content-Type: application/json' --data-binary @examples/cube.json
curl --fail 'http://127.0.0.1:8321/jobs/<job-id>?wait_ms=30000'
```

The General Rear-End Direct Call uses a common roundabout, without the `wait_ms`:

```bash
python3 examples/client.py examples/cube.json --url http://127.0.0.1:18323 --wait-ms 0
```

Request for Inclusion `bodies` It's not. `steps` It's not. `dt` It's not. `gravity` It's not. `ground` and optional. `render` The general simulation supports 1 ton 256 solids, 1 ton 1200 steps, 64 ton 2048 pixel square images along the edges, and 1 ton 1024 `render.spp` The default queue capacity is 64. Unified gRPC Interface. `Health.max_image_size` and `Health.max_samples_per_pixel` Returns the two rendering limits of the current service. Mitsuba is rendered by the sample number of pixels per pixel, RTX uses real-time rendering sub-types, performing at least eight sub-typs. `size` Balls are used. `radius` The service end is perfect. `asset` Directory, rotation use `orientation_xyzw` - What?

`mesh.npz` must contain `vertices`, `normals`, `faces`, `colors`. The color is 01 RGB; read in linear color when there is a `colors_linear` key, or otherwise decoded by sRGB. For details see [physics_service .py](a100/a100sim/physics_service.py)'s `PhysicsQueue.prepare()`].

As a result, JSON returns the file path on the server, and HTTP interfaces do not accept any arbitrary file downloads. The general result is `results/physics-service/<id>/`; the fast path result is in `${A100SIM_LOCAL_STATE}/jobs/<id>/`, default `/var/tmp/a100sim-<uid>/jobs/` and retains the strategy for the default 24 hours or 4096 completed tasks. The first time the unfinished general task is restarted, it will be labeled `interrupted`.

## FastTrellis Multi-Asset and Unified Light

After preparing your own GLB file on the server:

```bash
uv venv --python 3.12 .venv-assets
uv pip install --python .venv-assets/bin/python -r requirements-assets.txt
.venv-assets/bin/python examples/prepare_fasttrellis_assets.py /path/to/glb-or-directory \
  --output "$PWD/assets/fasttrellis" --source-up y --max-size 1.2
python3 examples/make_scene.py assets/fasttrellis/assets.json --output results/gallery --seed 20261112
python3 examples/client.py results/gallery/overview.json
python3 examples/client.py results/gallery/left-angle.json
python3 examples/client.py results/gallery/close-up.json
```

Multiple inputs can be entered at once. The conversion keeps the grid complete, converts the Y-up to Z-up, unifies to 1.2 meters along the longest margin, samples the original base-color texture and records the original SHA-256 file. Z-up assets already use `--source-up z`.

The scene generators were disrupted by seed sequence, slightly randomized position and angle, combined stage, background, warm main light and cold light, and generated three perspectives. Zero gravity plus CUDA physical steps retained the presentation position. The original deployment completed six FastTrellis assets, rendering a unified scene of about 565 000 triangles; actual time was changed to geometry, resolution, and spp.

Optional [denoise_image.py](a100/examples/denoise_image.py) uses an alternately installed OIDN 2 library to process images as a CPU. It does not change the path of execution of the CUDA, which is physically and light-tracked, nor does it depend on the core startup.

## Verification and performance

```bash
# Python 3.12; runs from a100/ without the need for GPU
uv run --python 3.12 --no-project python -m unittest discover -s tests -v

# End-to-end checks and parallel benchmarks after service has been started
mkdir -p results/performance
python3 benchmarks/validate_http.py
python3 benchmarks/gpu2_http.py --url http://127.0.0.1:8321 --concurrency 64 --rounds 3 --workload default \
  --report results/performance/benchmark.json
```

`benchmarks/` The checks need to be run on a machine that can read the service end result path; `validate_http.py` 65 concurrent queue pressure checks shall be performed at the time of service vacancy. `a100sim/validate_*` It is a research verification script that was originally deployed, partly based on historical benchmark reports, and is not part of the required run-of-the-mill inspection of new installations. Tests involving external assets need to be set. `A100SIM_RENDER_ASSET` The rapid path is up to 64 environments, up to 64 blocks of 0.2 m2 per environment, with only requests to meet conditions such as ground, camera, size and sampling. The rest of the scenes flow to the general rear end. resident_service .py ](a100/a100sim/resident_service.py) - What?

This sorting has verified the migration of the CUDA simulation, 128px rendering and USD export on the existing A100 operating environment, and performed independent queue/path testing, Shell grammar checking and systemd template verification. The complete dependency on the new machines for download and installation has not been run end-to-end.

Historically, sub-second responses have been performed in specific 64 and associated block loads; this does not apply to arbitrary mesh scenarios, nor does it guarantee delay for all requests. The benchmarks should distinguish between cold start, preheat, queue, GPU computation and result disk write.

## Frequently asked questions

| The phenomenon | Directions of search |
| --- | --- |
| Glibc / GLIBCXX version error | Confirm the `run-*-fixed.sh` start-up through this warehouse; complete `install-libs.sh` first. Special environment can specify `A100SIM_CXX_LIB_DIR` |
| I can't find `libnvoptix.so.1` | Implement `get-driver-libs.sh`, verify the drive version with `A100SIM_NVIDIA_ROOT` |
| OptiX JIT / PTX `copysign` error | Check the fixed version and patch library of Dr.Jit and re-execut `build-drjit.sh` |
| `asset must be ... under ...` | Use an absolute directory at the service end to ensure that it is located within `A100SIM_ASSET_ROOT` |
| systemd user services not available | Start with the two front end platforms to check user session and cluster restrictions |
| Port conflict | Adjust the three ports of the `.env`; the front end connects to the general rear end by configuration |
| Material such as plastic or missing details | Current peak color rendering of incomplete reproduction source PBR material; check the peak density of the grid and base-color conversion |

## Source code and licenses

`a100/source-manifest.json` preserves the SHA-256 and the source versions of the source code before deployment, which can be traced. The source code is sorted through the migration of paths, devices, ports, installation and startup configurations; it is not a mirror of the entire server.

This warehouse is maintained by the official [LICENSE] ](LICENSE) with [ THIRD_PARTY_NOTICE .md ](THIRD_PARTY_NOTICE.md) It is available under Apache 2.0. Isaac Sim / When the Omniverse Kit is running, NVIDIA Driving components, Mitsuba, Dr.Jit, OIDN and model assets are subject to their respective licenses. mitsuba-renderer/drjit-core  ](https://github.com/mitsuba-renderer/drjit-core) The following is a list: `a100/research/` In the middle. NVIDIA The source code retains its original copyright declaration.

In large-scale operation, binary systems, rootfs, wheels, model weights, asset generation, operating results and machine configurations are all excluded by the `.gitignore`, which is obtained in the deployment of the machine by following the steps above.
