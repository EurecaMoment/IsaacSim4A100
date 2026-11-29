# Retained scene capture on A100

This worker implements the registered scene operations used by BenchForge. The
public gateway exposes `isaacsim_rpc.v1.SimulationService`. Kit,
CUDA PhysX and rendering run in the simulator worker, outside DSH and outside the
gateway Python environment.

Start the worker with the installed A100 runtime:

```bash
bash start-scenes.sh
```

`A100SIM_SCENE_GPU` selects its device (otherwise it inherits `ISAAC_GPU`). The
worker listens on loopback port 18324. Set
`A100SIM_SCENE_URL=http://127.0.0.1:18324` in the gateway environment and start
`serve-grpc.sh`. Supervise both processes with the deployment's service manager.
LLVM captures share a Dr.Jit thread budget of `capture_workers × capture_threads`.
An isolated capture with 16 or more cameras can use up to 96 threads on an idle LLVM
pool. The extra allocation uses at most 75% of the total budget and reserves two
threads per remaining slot when configured with at least two threads per slot.
Other captures share the standard peak of 32.
Set `A100SIM_CAPTURE_BURST_THREADS` to override the peak for both kinds of
capture. Each job keeps its assignment until it finishes. The health endpoint
reports both peaks and minimums, the budget, and the current allocation. Each
job receipt records its assigned `capture_threads`. With 16 slots and 8 threads
per slot, an isolated 16-camera job gets 96 of 128 threads, leaving at least two
for each of the other 15 jobs. The normal 32-thread peak leaves at least six.

The scene worker needs the same asset root and result directories as the gateway.

Discover operations with `GetCapabilities`. Call `SubmitJob` with a stable
`request_id` and place the operation in `native_task.extension`. The scene worker
provides `asset.import`, `scene.edit`, `physics.step`, `world.observe`,
`scene.inspect`, `scene.preview`, `scene.capture`, `scene.export` and `scene.close`.
Use the returned job ID with `WatchJob` or `GetJob`. The `native_job` field holds
the typed operation result. Download files with `DownloadArtifact` using the same
job ID and the artifact ID from its manifest.

From the repository root, the portable CLI can query the same endpoint and
invoke a catalog feature with its JSON arguments:

```bash
python a100/examples/grpc_client.py --target 127.0.0.1:50051 catalog
python a100/examples/grpc_client.py --target 127.0.0.1:50051 invoke joints.state --output ./observations
```

Use asset IDs and relative file names from `UploadAsset` for `asset.import.source`.
Subsequent operations take the returned `session_id`. Scene edits precede settling;
capture accepts up to 32 authored camera paths, 64–2048 square pixels, 1–1024 samples
per pixel and optional primary-surface annotations.

Scene state, measured velocities, jobs and artifacts are retained on disk. Each
physics step uses CUDA tensors. Every camera in a capture reads the same settled
stage. The result uses the existing gateway artifact handles and downloads.
Closing a session releases its use while retaining files; it does not delete them.

The renderer supports the registered office, mug and bin assets' explicit PBR
inputs, UV seams, face-varying normals, metallic/roughness textures and lamp emission.
Other MDL programs fail explicitly. Rendering uses the A100 CUDA adapter rather than
native RTX or Replicator. Primary-surface labels describe geometric intersections;
they do not simulate optical sensor noise or transmissive semantic labels.

The scene worker's loopback HTTP endpoint is an internal trusted transport. Public
asset resolution, request IDs, durable job ownership, authentication and artifact
authorization remain in the gRPC gateway. A worker restart retains settled scenes;
an interrupted accepted job is never submitted again automatically.
