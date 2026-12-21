[Chinese translation](README_zh.md)

# rtx4090_grpc

The service offers RTX snapshots and durable USD scenes through `isaacsim_rpc.v1.SimulationService`. Snapshots share GPU queues with durable scenes, executed on the main thread of the Kit. Each durable scene has a separate USD state, and upload assets can contain USD, textures, and other dependencies.

The two can be deployed simultaneously, with different `ISAAC_GPU` and different product directories suggested, and are not interdependent, nor inter-transmitted.

```
          ┌── HTTP  :18409  (rtx4090/service.py)  ──┐
Client ───┤                                         ├──► Isaac Sim engine (Kit/PhysX/RTX)
          └── gRPC  :18500  (rtx4090_grpc)        ──┘
```

## Interface mapping

| GRPC method | Useful |
| --- | --- |
| `Health`、`GetCapabilities`、`GetApiCatalog` | Read the running status, current supported operations and parameters structure |
| `UploadAsset`、`ListAssets` | Uploaded unchanged file, organized by the same asset ID and relative path USD with texture |
| `SubmitJob` | Submit a snapshot, persistent scene task or directory function based on the workload field and return the task ID |
| `GetJob`、`WatchJob`、`CancelJob` | Inquiry, observation or request cancellation of accepted tasks |
| `DownloadArtifact`、`AckJob` | Download products according to the to-do list and clear the downloaded documents after confirmation |

Passed by `asset.import` I'm not going to be able to do that. `session_id` It's a great way to continue editing, advancing physics, checking, collecting or exporting. `scene.preview` Returns a PNG of the current stable version of USD. `scene.capture` Using the most recent physics-developed state-of-the-art, and simultaneously rendering the designated camera. Each viewpoint is covered with depth, distance, line of sight, instance, semantic and valid pixel masks when it opens the tag.

Error code mapping: Error of parameters→ `INVALID_ARGUMENT` There is no mission `NOT_FOUND` The queue is full. `RESOURCE_EXHAUSTED` Engine not ready→ `UNAVAILABLE` - What?

## Directory structure

```
rtx4090_grpc/
├── proto/isaacsim_rpc/v1/
│   └── simulation.proto        # shared protocol definitions
├── generated/                  # generated protoc output (ignored)
├── server/
│   ├── config.py               # configuration: CLI > .env > defaults
│   ├── rpc.py                  # generated binding import entry
│   ├── engine.py               # creates SimulationApp and RtxQueue; main-thread job loop
│   ├── codec.py                # protobuf to/from upstream JSON
│   ├── servicer.py             # three RPCs operating on the local queue
│   └── main.py                 # service entry point
├── client/
│   ├── scenes.py               # built-in scenes and JSON parsing
│   └── cli.py                  # health / submit / status / run
├── start.sh                    # start in background
├── shutdown.sh                 # graceful stop
├── restart.sh                  # restart
├── scripts/
│   ├── lib/
│   │   └── common.sh           # shared .env loading and PID/port checks
│   ├── system/                 # environment preparation and runtime launch
│   │   ├── setup_venv.sh       # venv, dependencies, generated bindings and runtime libraries
│   │   ├── gen_proto.sh        # generate pb2 from proto
│   │   ├── install_runtime_deps.sh  # install gRPC runtime for Isaac Python 3.12
│   │   └── run_server.sh       # foreground engine and gRPC entry used by start.sh
│   └── test/                   # test scripts
│       └── test_api.sh         # API tests using the address in .env
├── tests/
│   ├── test_servicer_unit.py   # RPC unit tests without engine
│   ├── test_api.py             # API tests (Health/SubmitJob/GetJob/error codes)
│   └── smoke_test.py           # minimal end-to-end smoke test
├── runtime_python/             # gRPC runtime libraries for Isaac Python 3.12 (ignored)
├── state/                      # runtime: grpc.pid, grpc.log and jobs (ignored)
├── .env                        # active configuration (ignored)
├── .env.example
├── requirements.txt            # development dependencies (client and code generation)
├── requirements-runtime.txt    # engine dependencies (Isaac Python 3.12)
└── README.md
```

## It started fast.

```bash
cd /mnt/data/zhouwei/IsaacSim4A100/rtx4090_grpc

# 1) For the first time: venv + dependency + generate pb2 + install Isaac Python operating library
bash scripts/system/setup_venv.sh

# 2) Activate the back-end residency, automatically manage PID and logs)
bash start.sh               # returns immediately; background loading in state/grpc.log
bash start.sh --wait        # wait until ready for scripted orchestration
bash shutdown.sh            # graceful stop, force after 30s
bash restart.sh             # restart

# 3) Interface testing (Health / SubmitJob / GetJob + error code)
bash scripts/test/test_api.sh
```

You can also start the preview and see the output directly:

```bash
bash scripts/system/run_server.sh                  # run in foreground, using .env by default
ISAAC_GPU=1 bash scripts/system/run_server.sh      # temporarily select GPU
```

Other tests:

```bash
.venv/bin/python tests/test_servicer_unit.py    # RPC unit tests without engine or GPU
.venv/bin/python tests/smoke_test.py            # minimal end-to-end smoke test
```

The client:

```bash
.venv/bin/python -m client.cli health
.venv/bin/python -m client.cli submit --scene cube
.venv/bin/python -m client.cli status --job-id <32_HEX_DIGITS>
.venv/bin/python -m client.cli run --scene cube
.venv/bin/python -m client.cli run --scene ./my_scene.json
```

## Configuration

Prioritization: Command line parameters > `.env` / Environmental variables > Built-in default value.

| Variable | By default | Explanation |
|------|------|------|
| `GRPC_HOST` | `127.0.0.1` | Address of the hearing |
| `GRPC_PORT` | `18500` | Monitoring ports |
| `GRPC_MAX_WORKERS` | `16` | The number of working threads in gRPC |
| `GRPC_QUEUE_SIZE` | `64` | Capacity of the task queue |
| `GRPC_REFLECTION` | `1` | Whether to turn on gRPC reflection |
| `ISAAC_SIM_DIR` | Reuse the `rtx4090/.env` | Isaac Sim Installation directory |
| `ISAAC_GPU` | Reuse the `rtx4090/.env` | Physical GPU code |
| `RTX4090_GRPC_STATE_ROOT` | `<this_directory>/state` | Product root directory |
| `RTX4090_RETAINED_RENDER_SETTINGS` | Not set | The JSON file path at the server end, read once at the start of each persistent scene collection task |

The default rendering configuration for the durable scene collection is `{"product_limit":8,"tiled":true,"warmup_frames":2,"aov_device":"cuda"}`.
Each group of machines shares a native flat-painted rendering objective, where the number of sub-parts is temporarily present in the same freezing physical array as requested.
`ISAAC_GPU` On the same graphics card, complete images and labels of each camera are read after completion. `render_groups`
Record the actual GPU, the group size, the native subset and write the time. `product_limit` 16 places can be taken in a group.
The service supports atomic replacement of the file, which is read at boot time along the running operation.

`scripts/system/run_server.sh` will read `rtx4090/.env` first (only when `ISAAC_SIM_DIR` is not set) and then read this directory `.env`,
The GRPC parameters and the engine parameters are not overlapping.

## Differences from HTTP

| Dimension | HTTP version | GRPC edition |
|------|---------|---------|
| Agreement | JSON over HTTP | protobuf over HTTP/2 |
| Default port | 18409 | 18500 |
| Engine | `RtxQueue` | The same `RtxQueue` |
| List of products | `--output` parameters | `RTX4090_GRPC_STATE_ROOT/jobs` |
| Python Environment | Isaac Python 3.12 | Isaac Python 3.12 + `runtime_python/` |
| Service discovery | No, not yet. | GRPC reflection (grpcurl is available) |

## Explanation

- **Product path**: Returns are the absolute local path at the service end, and gRPC does not transfer the file itself.
- **Supported only mesh rendering**: RTX back end does not accept `render.kind=gaussian` and returns `INVALID_ARGUMENT`.
- ** Don't double open the same card**: use the `ISAAC_GPU` when running simultaneously with the HTTP version of the gRPC.
- ** Health check syntax**: `Health` always returns a response, and `status` fields give `ready/initializing/failed`.

## Frequently asked questions

| The phenomenon | Causes and treatment |
|------|-----------|
| `Warning: running in conda env` | Isaac's `python.sh` only suggests not to interrupt; if an abnormal occurrence occurs before `conda deactivate` |
| `CUDA error 304 / Failed to query CUDA device count` | The current process does not have a GPU (limited container, sandbox or drive not visible) and needs to be started in the normal shell of the accessible `/dev/nvidia*`. |
| `GLIBCXX_3.4.2x not found` | The `LD_LIBRARY_PATH` of the parent shell is injected into the older version of `libstdc++`, before the `unset LD_LIBRARY_PATH` starts, or only retains the `/usr/local/nvidia/lib*`. |
| `Missing runtime_python` | It was executed. `bash scripts/system/install_runtime_deps.sh` |
| Port occupied | `--port` Change a port or stop the old instance first |
