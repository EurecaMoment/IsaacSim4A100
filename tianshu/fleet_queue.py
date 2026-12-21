"""Schedule retained scene work out of the original job directory on shared storage."""
import contextlib
import ctypes
import errno
import fcntl
import json
import logging
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4

from a100sim.service_queue import JOB_ID, persist

LOG = logging.getLogger(__name__)
TERMINAL = {'succeeded', 'failed', 'interrupted'}
CPU_SLOTS_PER_HOST = 4
PREVIEW_PRIORITY_WINDOW_SECONDS = 300
RENDER_STALL_SECONDS = 45 * 60
RASTER_INIT_TIMEOUT_SECONDS = 60


def read(path):
    return json.loads(path.read_text())


class FileLock(ctypes.Structure):
    # Linux struct flock on the 64-bit CoreX hosts. l_len=0 covers the entire inode.
    _fields_ = [('type', ctypes.c_short), ('whence', ctypes.c_short),
                ('start', ctypes.c_int64), ('length', ctypes.c_int64), ('pid', ctypes.c_int)]


@contextlib.contextmanager
def claim(path, *, shared=False):
    # The NFS client and the local export must contend in the same locking namespace.
    # An inherited fd protects the execution until the child has actually exited.
    with path.open('a+b') as stream:
        lock = FileLock(fcntl.F_RDLCK if shared else fcntl.F_WRLCK, os.SEEK_SET, 0, 0, 0)
        try:
            fcntl.fcntl(stream, fcntl.F_OFD_SETLK, bytes(lock))
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            yield None
        else:
            yield stream.fileno()


def progress_at(directory, start):
    latest = start
    for name in ('capture-progress.json', 'physics-progress.json', 'fleet-result.json'):
        file = directory / name
        try:
            latest = max(latest, file.stat().st_mtime)
        except FileNotFoundError:
            pass
    return latest


def capture_expired(directory, attempt_started, now):
    latest = progress_at(directory, attempt_started)
    age = now - latest
    if age > RENDER_STALL_SECONDS:
        return True
    if age < RASTER_INIT_TIMEOUT_SECONDS:
        return False
    try:
        progress = read(directory / 'capture-progress.json')
    except (FileNotFoundError, ValueError):
        return False
    phase_start = progress.get('phase_started_at', 0)
    return (progress.get('phase') == 'initializing_raster'
            and attempt_started <= phase_start <= now - RASTER_INIT_TIMEOUT_SECONDS)


def stopped_on_executor(record, executor, generation):
    generations = record.get('stalled_executor_generations') or {}
    return generations.get(executor) == generation if executor in generations else False


def record_stall(record, executor, generation):
    devices = record.setdefault('stalled_devices', [])
    if executor not in devices:
        devices.append(executor)
    record.setdefault('stalled_executor_generations', {})[executor] = generation
    record['last_stall_at'] = time.time()


def recoverable(directory, record, request):
    if record.get('fleet_managed') or record['state'] == 'queued':
        return True
    if request['operation'] == 'scene.capture':
        # Pre-receipt captures require adoption of any existing complete images first.
        return all(image.with_suffix('.receipt.json').is_file() for image in directory.glob('view_*.png')
                   if image.stem.removeprefix('view_').isdigit())
    if request['operation'] == 'physics.step' and not (directory / 'physics.json').exists():
        session = directory.parent.parent / 'sessions' / request['session_id']
        return all((session / name).stat().st_mtime < record['started_at'] for name in ('stage.usdc', 'session.json'))
    return False


class PendingJobs:
    """Publish a small FIFO index; job.json and the frozen session stay in place."""

    def __init__(self, jobs, capacity):
        self.jobs = jobs
        self.index = jobs.parent / '.fleet-pending'
        self.index.mkdir(exist_ok=True)
        self.maxsize = capacity

    def put_nowait(self, item):
        job, payload = item
        directory = self.jobs / job
        record = read(directory / 'job.json')
        session = payload.get('session_id') or job
        if not JOB_ID.fullmatch(session):
            raise ValueError('Invalid retained session identity')
        suffix = '.frozen' if payload['operation'] == 'scene.capture' and 'frozen_cameras' in payload else ''
        prefix = f"{int(record['queued_at'] * 1e6):020d}.{session}.{job}"
        marker = self.index / (prefix + suffix)
        if payload['operation'] == 'scene.capture' and 'sensor_carriers' in payload:
            # Older fleet processes skip the unfamiliar suffix.
            marker = self.index / (prefix + suffix + '.v4')
        elif any(self.index.glob(f'*.{session}.*.v4')):
            marker = self.index / (prefix + suffix + '.v4')
        elif (payload['operation'] == 'scene.capture' and 'expected_state_version' in payload
                or any(self.index.glob(f'*.{session}.*.v3'))):
            # Version-aware capture requires the updated resident renderer.
            # Later jobs must wait behind its state guard on the same session.
            marker = self.index / (prefix + suffix + '.v3')
        elif (payload['operation'] == 'physics.act' or payload.get('render_mode') == 'hybrid'
              or any(self.index.glob(f'*.{session}.*.v2'))):
            # CPU operations start a fresh executor from the fleet checkout.
            # Retained-control actions can use existing v2-aware CPU dispatchers
            # while their long-lived renderers are still rolling forward.
            protected = self.index / (prefix + suffix + '.v2')
            if not marker.exists():
                marker = protected
        marker.touch(exist_ok=True)

    def qsize(self):
        return sum(1 for _ in self.index.iterdir())

    def full(self):
        return self.qsize() >= self.maxsize


def pending_markers(root):
    # Capture shards for the same frozen stage may run together. Earlier
    # mutable operations still fence every operation queued on that session.
    seen = {}
    markers = root.glob('*/*/scenes/.fleet-pending/*')
    for marker in sorted(markers, key=lambda item: item.name):
        parts = marker.name.split('.')
        if parts[-1] in {'v2', 'v3', 'v4'}:
            parts.pop()
        shared = len(parts) == 4 and parts[3] == 'frozen'
        if (len(parts) != (4 if shared else 3) or not parts[0].isdigit()
                or not all(JOB_ID.fullmatch(x) for x in parts[1:3])):
            continue
        _, session, job = parts[:3]
        key = (marker.parent, session)
        if seen.get(key) is False:
            continue
        if key in seen and not shared:
            seen[key] = False
            continue
        seen[key] = shared
        yield marker, session, job, shared


def render_priority(marker, payload, now):
    # Give a short exposure probe a free seat before a newly queued full
    # render. Aging keeps old renders ahead of a continuous preview stream.
    queued_at = int(marker.name.split('.', 1)[0]) / 1e6
    if now - queued_at >= PREVIEW_PRIORITY_WINDOW_SECONDS:
        return 0
    return 0 if payload.get('size') in range(1, 129) and payload.get('spp') in range(1, 9) else 1


class RendererProcess:
    """One native renderer process and CoreX context for a physical GPU."""

    def __init__(self, output, device_fd):
        executable = sys.executable
        env = os.environ.copy()
        config = Path(__file__).resolve().parents[1] / 'state/tianshu-runtime/renderer-environment.json'
        if config.exists():
            settings = read(config)
            device = f"{socket.gethostname().split('.')[0]}-{env['ISAACSIM_GPU_INDEX']}"
            if device in settings['devices'] or '*' in settings['devices']:
                executable = settings['python']
                env.update(settings['env'])
                # Hard-isolated system services see one logical card. The legacy
                # per-user service uses the physical ordinal on both native paths.
                env.setdefault('TIANSHU_DEVICE_ORDINAL', env['ISAACSIM_GPU_INDEX'])
        self.command, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
        try:
            with child:
                self.process = subprocess.Popen(
                    [executable, '-B', '-m', 'tianshu.scene_executor', str(output), str(os.getpid()),
                     '--serve-renderer', str(child.fileno())],
                    pass_fds=(device_fd, child.fileno()), start_new_session=True, env=env,
                )
        except BaseException:
            self.command.close()
            raise

    def receive(self, timeout):
        readable, _, _ = select.select([self.command], [], [], timeout)
        return self.command.recv(16) if readable else None

    def submit(self, directory, leases):
        socket.send_fds(self.command, [os.fsencode(directory)], leases)

    def close(self, *, graceful=False):
        # A drained renderer can tear down its context normally while still
        # holding the GPU lease. A blocked native call must be fenced.
        if graceful and self.process.poll() is None:
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                self.command.shutdown(socket.SHUT_WR)
                self.process.wait(timeout=5)
        if self.process.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.process.wait(timeout=.25)
        if self.process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait()
        self.command.close()


class SceneFleet:
    def __init__(self, queue, root):
        self.queue = queue
        self.root = root.resolve()
        self.host = socket.gethostname().split('.')[0]
        self.device = f"{self.host}-{os.environ['ISAACSIM_GPU_INDEX']}"
        self.device_locks = self.root / '.scene-executors'
        self.device_locks.mkdir(exist_ok=True)
        self._active: dict[str, Path] = {}
        self.compute_ready = False
        self.hybrid_ready = False
        self.renderer = None
        self.renderer_bvh_reuse = None
        self.executor_generation = uuid4().hex
        self.quarantined = False
        self.stopping = False

    def stop(self, *_):
        self.stopping = True

    @property
    def active(self) -> Path | None:
        """Return the active render job or the local CPU job for worker health."""
        return self._active.get(self.device) or next(iter(self._active.copy().values()), None)

    @property
    def renderer_pid(self):
        renderer = self.renderer
        return renderer.process.pid if renderer is not None else None

    def quarantine(self, reason):
        self.compute_ready = False
        self.hybrid_ready = False
        self.quarantined = True
        LOG.warning('Renderer %s stopped accepting GPU jobs: %s', self.device, reason)

    def recover(self):
        jobs = self.queue.output
        for path in jobs.glob('*/job.json'):
            record = read(path)
            if record['state'] in TERMINAL:
                continue
            request = read(path.parent / 'request.json')
            if not recoverable(path.parent, record, request):
                raise RuntimeError(f'Cannot activate shared scheduling before checkpointing {path.parent.name}')
            if not record.get('fleet_managed') and record['state'] == 'running':
                limit = 45 * 60 if request['operation'] == 'scene.capture' else 30 * 60
                latest = max([progress_at(path.parent, record['started_at'])] +
                             [file.stat().st_mtime for file in path.parent.glob('view_*.receipt.json')])
                if time.time() - latest > limit:
                    record_stall(record, record.get('executor') or self.device,
                                 record.get('executor_generation') or 'pre-fleet')
                record.update(fleet_managed=True, state='queued')
                persist(path, record)
            self.queue.jobs.put_nowait((record['id'], request))
        (jobs / '.planned-restart.json').unlink(missing_ok=True)

    def eligible_jobs(self, *, render: bool):
        for marker, session, job, shared in pending_markers(self.root):
            if shared and not render:
                continue
            directory = marker.parent.parent / 'jobs' / job
            # Read the immutable request before contending for the other lane's locks.
            try:
                payload = read(directory / 'request.json')
            except FileNotFoundError:
                if not marker.exists():
                    continue
                raise
            capture = payload['operation'] == 'scene.capture'
            if shared and (not capture or 'frozen_cameras' not in payload):
                raise ValueError('Frozen camera marker does not match its request')
            if payload['operation'] == 'physics.act':
                capability = 'retained_control' if 'controller' in payload else 'retained_joint_control'
                if payload.get('controller', {}).get('kind') == 'multi_gripper':
                    capability = 'retained_multi_room'
                elif payload.get('controller', {}).get('kind') == 'gripper_joint':
                    capability = 'retained_gripper_joint'
                if not getattr(self.queue, capability, False):
                    continue
            if payload.get('render_mode') == 'hybrid' and not self.hybrid_ready:
                continue
            if capture == render:
                yield marker, session, directory, shared, payload

    def take_one(self, executor: str, resource_fd: int, *, render: bool) -> bool:
        """Claim an eligible job without reordering mutations in its retained session."""
        jobs = self.eligible_jobs(render=render)
        if render:
            now = time.time()
            jobs = sorted(jobs, key=lambda job: render_priority(job[0], job[4], now))
        for marker, session, directory, shared, payload in jobs:
            scenes = directory.parent.parent
            # The snapshot stays at the original path so work and receipts
            # remain valid after a different executor takes over the job ID.
            with claim(scenes / f'.session-{session}.lock', shared=shared) as session_fd:
                if session_fd is None:
                    continue
                with claim(directory / '.executor.lock') as job_fd:
                    if job_fd is None or not marker.exists():
                        continue
                    record = read(directory / 'job.json')
                    if record['state'] in TERMINAL:
                        marker.unlink(missing_ok=True)
                        continue
                    if (stopped_on_executor(record, executor, self.executor_generation)
                            and not (directory / 'fleet-commit.json').exists()):
                        if record.get('queue_reason') != 'waiting_for_healthy_executor':
                            record['queue_reason'] = 'waiting_for_healthy_executor'
                            persist(directory / 'job.json', record)
                        continue
                    self.run(marker, directory, record, payload, (resource_fd, session_fd, job_fd), executor=executor)
                    return True
        return False

    def dispatch(self, executor: str, resource_fd: int, *, render: bool) -> None:
        """Run the next job or back off briefly before scanning the shared queue again."""
        try:
            if self.take_one(executor, resource_fd, render=render):
                return
        except (OSError, ValueError, RuntimeError):
            LOG.exception('Retained scene dispatcher %s will retry', executor)
        time.sleep(.5)

    def serve_cpu(self) -> None:
        """Share host CPU slots only while claiming and executing a single job."""
        while not self.stopping:
            executed = False
            try:
                for slot in range(CPU_SLOTS_PER_HOST):
                    executor = f'{self.host}-cpu-{slot}'
                    with claim(self.device_locks / executor) as resource_fd:
                        if resource_fd is None:
                            continue
                        executed = self.take_one(executor, resource_fd, render=False)
                        break
            except (OSError, ValueError, RuntimeError):
                LOG.exception('Retained scene CPU dispatcher will retry')
            if not executed:
                time.sleep(.5)

    def wait_for_job(self, directory, payload, locks, now):
        if payload['operation'] == 'scene.capture':
            try:
                self.renderer.submit(directory, locks[1:])
                while not capture_expired(directory, now, time.time()):
                    response = self.renderer.receive(.5)
                    if response == b'done':
                        return False
                    if response is not None:
                        break
            except ConnectionError:
                pass
            self.renderer.close()
            self.quarantine(f'capture {directory.name} lost its renderer or stopped progressing')
            return True

        child = subprocess.Popen(
            [sys.executable, '-B', '-m', 'tianshu.scene_executor', str(directory), str(os.getpid())],
            pass_fds=locks, start_new_session=True,
        )
        try:
            while child.poll() is None:
                if self.stopping or time.time() - progress_at(directory, now) > 30 * 60:
                    return True
                time.sleep(.5)
            return child.returncode < 0
        finally:
            if child.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
                child.wait()

    def run(self, marker: Path, directory: Path, record: dict, payload: dict,
            locks: tuple[int, int, int], *, executor: str) -> None:
        """Execute and publish one job while its resource, session and executor leases are held."""
        path = directory / 'job.json'
        lane = 'render' if payload['operation'] == 'scene.capture' else 'cpu'
        now = time.time()
        record.setdefault('started_at', now)
        record.pop('queue_reason', None)
        record.update(state='running', fleet_managed=True, executor=executor,
                      executor_generation=self.executor_generation, attempt_started_at=now,
                      queue_seconds=record['started_at'] - record['queued_at'])
        persist(path, record)
        self._active[executor] = directory
        try:
            interrupted = self.wait_for_job(directory, payload, locks, now)
            result = directory / 'fleet-result.json'
            if result.exists():
                record.update(read(result))
            elif interrupted:
                if lane == 'render' or not self.stopping:
                    record_stall(record, executor, self.executor_generation)
                    record['queue_reason'] = 'waiting_for_healthy_executor'
                record['state'] = 'queued'
                persist(path, record)
                LOG.warning('Handing off %s from %s', directory.name, executor)
                return
            elif (directory / 'fleet-commit.json').exists():
                raise RuntimeError(f'Scene transaction awaits publication ({directory.name})')
            else:
                record.update(state='failed', error='Scene executor exited without a receipt')
            record.update(finished_at=time.time(), execution_seconds=time.time()-record['started_at'])
            persist(path, record)
            marker.unlink(missing_ok=True)
            with self.queue.changed:
                if record['state'] == 'succeeded':
                    self.queue.completed += 1
                else:
                    self.queue.failed += 1
                self.queue.changed.notify_all()
        finally:
            del self._active[executor]

    def serve(self, device_fd):
        try:
            self.renderer = RendererProcess(self.queue.output.parent, device_fd)
            ready = self.renderer.receive(120)
            self.hybrid_ready = ready == b'ready-hybrid'
            self.compute_ready = self.hybrid_ready or ready == b'ready'
            if not self.compute_ready:
                self.quarantine('CoreX warmup failed')
            else:
                path = self.queue.output.parent / 'warmup' / 'renderer-version.json'
                try:
                    version = read(path)
                    if version.get('pid') == self.renderer_pid:
                        self.renderer_bvh_reuse = version.get('bvh_reuse')
                except (OSError, ValueError):
                    LOG.warning('Renderer %s has no readable version report', self.device)
            while self.compute_ready and not self.stopping:
                if self.renderer.process.poll() is not None:
                    self.quarantine('renderer exited while idle')
                    break
                self.dispatch(self.device, device_fd, render=True)
        except (OSError, ValueError) as error:
            self.quarantine(str(error))
        finally:
            self.compute_ready = False
            self.hybrid_ready = False
            self.renderer_bvh_reuse = None
            if self.renderer is not None:
                self.renderer.close(graceful=self.stopping and not self.quarantined)
                self.renderer = None

    def work_forever(self) -> None:
        """Supervise the resident renderer and independent CPU dispatcher."""
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        cpu_workers = [threading.Thread(target=self.serve_cpu, name=f'scene-fleet-cpu-{slot}')
                       for slot in range(CPU_SLOTS_PER_HOST)]
        for worker in cpu_workers:
            worker.start()
        try:
            while not self.stopping:
                try:
                    if not self.quarantined:
                        with claim(self.device_locks / self.device) as device_fd:
                            if device_fd is not None:
                                self.serve(device_fd)
                                continue
                except (OSError, ValueError, RuntimeError):
                    LOG.exception('Retained scene dispatcher will retry')
                time.sleep(1)
        finally:
            self.stopping = True
            for worker in cpu_workers:
                worker.join()
