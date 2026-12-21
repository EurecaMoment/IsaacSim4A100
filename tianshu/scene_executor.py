"""Execute one retained operation under the dispatcher's session and device locks."""
import ctypes
import faulthandler
import json
import logging
import os
from pathlib import Path
import signal
import socket
import sys
import traceback

# A one-shot retained operation runs on CPU; keep CUDA visibility for the
# long-lived renderer and its existing warmup only.
if __name__ == "__main__" and len(sys.argv) == 3:
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"

from a100sim.service_queue import persist
from tianshu.camera import BVH_REUSE
from tianshu.worker import RetainedSessions, warm_device


def publish(directory):
    prepared = json.loads((directory / 'fleet-commit.json').read_text())
    result = prepared['result']
    home = directory.parent.parent / 'sessions' / result['session_id']
    stage_name = prepared.get('interaction_stage')
    stage = directory / 'next.usdc'
    if stage_name:
        # Give this state its own USD identifier. Long-lived renderers on
        # either host can still hold the previous stage.usdc inode open.
        versioned = home / stage_name
        if not versioned.exists():
            os.link(stage, versioned)
    for source, name in [('next.usdc', 'stage.usdc'), ('next-interaction-base.usdc', 'interaction-base.usdc'),
                         ('next-session.json', 'session.json')]:
        path = directory / source
        if path.exists():
            path.replace(home / name)
    if stage_name:
        for old in home.glob('interaction-stage-*.usdc'):
            if old != versioned:
                old.unlink(missing_ok=True)
    persist(directory / 'fleet-result.json', {'state': 'succeeded', 'result': result})


class TransactionalSessions(RetainedSessions):
    def import_home(self, directory):
        # The same accepted import always owns the same session, including after recovery.
        home = self.root / directory.name
        home.mkdir(exist_ok=True)
        return directory.name, home

    def retained_stage_path(self, home, metadata):
        if name := metadata.get('interaction_stage'):
            return home / name
        return super().retained_stage_path(home, metadata)

    def commit_operation(self, operation, home, stage, metadata, frozen, directory, result):
        prepared = {'result': result}
        if operation == 'physics.act':
            if result.get('native_action_job_id') != directory.name:
                # An identical replay publishes the original receipt only.
                persist(directory / 'fleet-commit.json', prepared)
                publish(directory)
                return
        stage_changed = operation in {'asset.import', 'scene.edit', 'physics.step', 'physics.act'}
        if stage_changed and (operation == 'physics.act' or metadata.get('interaction_stage')
                              or metadata.get('controlled_motion')):
            # Keep the existing pointer so resident renderers on either host
            # open the same immutable layer even during a rolling upgrade.
            name = f'interaction-stage-{directory.name}.usdc'
            metadata['interaction_stage'] = prepared['interaction_stage'] = name
        if stage_changed:
            # References point at immutable uploads on the shared asset store.
            # The root layer contains all authored edits and settled transforms.
            if not stage.GetRootLayer().Export(str(directory / 'next.usdc')):
                raise IOError('Could not export retained stage root layer')
        if not frozen:
            persist(directory / 'next-session.json', metadata)
        persist(directory / 'fleet-commit.json', prepared)
        publish(directory)


def execute(directory, sessions=None):
    if (directory / 'fleet-result.json').exists():
        return
    if (directory / 'fleet-commit.json').exists():
        publish(directory)
        return
    request = json.loads((directory / 'request.json').read_text())
    try:
        sessions = sessions or TransactionalSessions(directory.parent.parent / 'sessions')
        sessions.execute(request, directory)
    except Exception as error:
        traceback.print_exc()
        if (directory / 'fleet-commit.json').exists():
            raise  # A partially published transaction must finish, never become a failed receipt.
        persist(directory / 'fleet-result.json', {'state': 'failed', 'error': str(error)[:1000]})


def warm_hybrid(output):
    from pxr import Sdf, Usd, UsdGeom, UsdLux
    from tianshu.camera import CameraScene
    from tianshu.photometry import RIG_METER_POLICY
    from tianshu.raster import runtime
    torch, _ = runtime()
    ordinal = int(os.environ['TIANSHU_DEVICE_ORDINAL'])
    torch.cuda.set_device(ordinal)
    # New CUDA allocations and custom kernels must agree with the native GPU.
    if torch.cuda.current_device() != ordinal:
        raise RuntimeError('Hybrid renderer CUDA device differs from its assigned card')
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Sphere.Define(stage, '/World/Sphere')
    camera = UsdGeom.Camera.Define(stage, '/World/Camera')
    camera.AddTranslateOp().Set((0., 0., 6.))
    camera.GetPrim().CreateAttribute('benchforge:exposureMode', Sdf.ValueTypeNames.Token).Set('sceneMeter')
    UsdLux.DistantLight.Define(stage, '/World/Light').GetIntensityAttr().Set(3.)
    image = output / 'warmup/hybrid.png'
    renderer = 'pytorch3d-sparse'
    receipt = CameraScene(stage).render('/World/Camera', image, 64, 1, 42, True,
                                       bounces=0, raster=renderer)
    photometry = receipt['photometry']
    if (receipt['render_mode'] != 'hybrid' or receipt['raster_strategy'] != renderer
            or receipt['cpu_fallback'] or receipt['path_bounces'] != 0
            or receipt['gpu_pci'].lower()[-12:] != os.environ['ISAACSIM_GPU_PCI'].lower()[-12:]
            or photometry['mode'] != 'scene_meter'
            or photometry['meter']['policy'] != RIG_METER_POLICY):
        raise RuntimeError('Hybrid warmup did not produce a native metered frame on its assigned device')
    persist(image.with_suffix('.json'), {**receipt, 'renderer_pid': os.getpid()})


def serve_renderer(output, fd):
    """Keep CoreX initialized and hold each job's leases through artifact publication."""
    # The supervisor owns shutdown, including when systemd sends TERM to the cgroup.
    # On supervisor death the parent-death signal still fences this process.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    with socket.socket(fileno=fd) as control:
        # Emit the blocked native call before the fleet's warmup deadline.
        faulthandler.dump_traceback_later(30)
        try:
            warm_device(None, output, True)
            ready = b'ready'
            if os.environ.get('TIANSHU_PYTORCH3D_MODULE'):
                try:
                    warm_hybrid(output)
                except Exception:
                    logging.exception('Hybrid warmup failed on %s', os.environ.get('ISAACSIM_GPU_PCI'))
                else:
                    ready = b'ready-hybrid'
        finally:
            faulthandler.cancel_dump_traceback_later()
        persist(output / 'warmup' / 'renderer-version.json',
                {'pid': os.getpid(), 'bvh_reuse': BVH_REUSE})
        control.sendall(ready)
        sessions = None
        while True:
            message, leases, flags, _ = socket.recv_fds(control, 65536, 2)
            try:
                if not message:
                    return
                if len(leases) != 2 or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
                    raise RuntimeError('Incomplete renderer command or execution leases')
                directory = Path(os.fsdecode(message))
                root = directory.parent.parent / 'sessions'
                if sessions is None or sessions.root != root:
                    sessions = TransactionalSessions(root)
                execute(directory, sessions)
            finally:
                for lease in leases:
                    os.close(lease)
            control.sendall(b'done')


if __name__ == '__main__':
    # A dead supervisor must not leave a native process keeping the lease forever.
    parent = int(sys.argv[2])
    if ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
        raise SystemExit(1)
    if sys.argv[3:4] == ['--serve-renderer']:
        try:
            serve_renderer(Path(sys.argv[1]), int(sys.argv[4]))
        except Exception:
            import logging
            logging.exception('Native renderer exited')
            raise SystemExit(1)
    elif sys.argv[3:] == ['--probe']:
        warm_device(None, Path(sys.argv[1]), True)
    else:
        execute(Path(sys.argv[1]))
