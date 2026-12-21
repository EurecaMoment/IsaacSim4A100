#!/usr/bin/env bash
set -euo pipefail
code="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
action="$1"
shift
root="${TIANSHU_RUNTIME:-$code/state/tianshu-runtime}"
state="${ISAACSIM_STATE_ROOT:-$code/state}/tianshu/$(hostname -s)/gpu-$ISAACSIM_GPU_INDEX"
export COREX_ROOT="${COREX_ROOT:-/usr/local/corex}"
export LD_LIBRARY_PATH="$COREX_ROOT/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$COREX_ROOT/bin:$PATH"
export ISAACSIM_SCENE_ADMISSION_SECONDS="${ISAACSIM_SCENE_ADMISSION_SECONDS:-600}"
# Keep the renderer with its checkout when different checkouts share a Python runtime.
renderer_dir="$code/state/tianshu-runtime"
export TIANSHU_CAMERA_LIBRARY="${TIANSHU_CAMERA_LIBRARY:-$renderer_dir/libcamera-v9-visibility.so}"
export TIANSHU_PATH_BOUNCES="${TIANSHU_PATH_BOUNCES:-32}"
export PYTHONPATH="$code:$code/a100:$code/rtx4090_grpc/generated${PYTHONPATH:+:$PYTHONPATH}"
export A100SIM_ROOT="$root" A100SIM_STATE_ROOT="$state" A100SIM_LOCAL_STATE="$state"
export A100SIM_ASSET_ROOT="${TIANSHU_ASSET_ROOT:-$root/assets}"
export PXR_WORK_THREAD_LIMIT="${PXR_WORK_THREAD_LIMIT:-4}"
export OPENBLAS_NUM_THREADS="${TIANSHU_BLAS_THREADS:-1}"
export CUDA_DEVICE_ORDER=PCI_BUS_ID
python="$root/venv/bin/python"
gateway="${TIANSHU_GRPC_PYTHON:-$root/grpc/bin/python}"
uv_bin="${UV_BIN:-uv}"
mkdir -p "$root" "$state"
if [[ "$action" == prepare || "$action" == prepare-grpc || "$action" == build-camera ]]; then
    if [[ "$action" != prepare-grpc ]]; then
        if [[ "$action" == prepare ]]; then
            if [[ ! -x "$python" ]]; then "$uv_bin" venv --python "${TIANSHU_PYTHON:-python3}" "$root/venv"; fi
            "$uv_bin" pip install --python "$python" -r "$code/tianshu/requirements.txt"
        fi
        gcc_lib="$(dirname "$(g++ -print-libgcc-file-name)")"
        mkdir -p "$renderer_dir"
        tmp="$(mktemp "$renderer_dir/libcamera.XXXXXXXX.so")"
        trap 'rm -f -- "$tmp"' EXIT
        "$COREX_ROOT/bin/clang++" -x ivcore --cuda-path="$COREX_ROOT" --cuda-gpu-arch=ivcore20 \
            --gcc-install-dir="$gcc_lib" -Wno-unknown-cuda-version -O2 -shared -fPIC \
            "$code/tianshu/camera.cu" -L"$COREX_ROOT/lib64" -lcudart -o "$tmp"
        chmod 755 "$tmp"
        mv -f -- "$tmp" "$TIANSHU_CAMERA_LIBRARY"
    else
        if [[ ! -x "$gateway" ]]; then
            "$uv_bin" venv --python "${TIANSHU_GRPC_BASE_PYTHON:-3.12}" "$root/grpc"
        fi
        "$gateway" -c 'import sys; assert sys.version_info >= (3,11), "gRPC requires Python 3.11+"'
        "$uv_bin" pip install --python "$gateway" -r "$code/a100/requirements-grpc.txt"
    fi
    exit 0
fi
[[ -x "$python" && -s "$TIANSHU_CAMERA_LIBRARY" ]] || { echo "Run bash deploy.sh prepare first" >&2; exit 2; }
case "$action" in
    smoke) exec "$python" -m tianshu.smoke --output "$state/smoke" "$@" ;;
    serve) exec "$python" -m tianshu.worker generic --output "$state" --host "$ISAACSIM_HOST" --port "$ISAACSIM_PORT" "$@" ;;
    serve-grpc)
        [[ -x "$gateway" ]] || { echo "Run bash deploy.sh prepare-grpc first" >&2; exit 2; }
        generic="${ISAACSIM_INTERNAL_PORT:-18323}"
        scenes="${TIANSHU_SCENE_PORT:-18324}"
        preview="${TIANSHU_PREVIEW_PORT:-18325}"
        export A100SIM_GRPC_LISTEN="$ISAACSIM_HOST:$ISAACSIM_GRPC_PORT"
        export TIANSHU_GENERIC_STATE="$state/grpc-worker"
        export A100SIM_GRPC_GENERIC_URL="http://127.0.0.1:$generic"
        export A100SIM_SCENE_URL="http://127.0.0.1:$scenes"
        export A100SIM_PREVIEW_URL="http://127.0.0.1:$preview"
        children=()
        cleanup() {
            trap - EXIT INT TERM
            if (( ${#children[@]} )); then kill "${children[@]}" 2>/dev/null || true; wait "${children[@]}" 2>/dev/null || true; fi
        }
        trap cleanup EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM
        "$python" -m tianshu.worker generic --output "$TIANSHU_GENERIC_STATE" --port "$generic" > "$state/generic.log" 2>&1 &
        children+=("$!")
        "$python" -m tianshu.worker scenes --output "$state/scenes" --port "$scenes" > "$state/scenes.log" 2>&1 &
        children+=("$!")
        "$python" -m tianshu.preview --sessions "$state/scenes/sessions" --port "$preview" > "$state/preview.log" 2>&1 &
        children+=("$!")
        "$gateway" -m a100sim.rpc.server "$@" &
        children+=("$!")
        wait -n "${children[@]}" ;;
esac
