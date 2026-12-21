"""Exercise retained-scene lane dispatch with the real job index and OFD leases."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Condition, Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from a100sim.service_queue import persist
from tianshu import fleet_queue


class SceneFleetDispatchTests(unittest.TestCase):
    """Keep CPU work independent of renderer readiness and session ordering."""

    def setUp(self) -> None:
        temporary = TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sequence = 0

    def make_fleet(self, gpu: str) -> fleet_queue.SceneFleet:
        """Create an independent scene worker sharing this fleet's job root."""
        output = self.root / 'owner' / f'gpu-{gpu}' / 'scenes' / 'jobs'
        output.mkdir(parents=True)
        queue = SimpleNamespace(output=output, changed=Condition(), completed=0, failed=0)
        queue.jobs = fleet_queue.PendingJobs(output, 16)
        with patch.dict(os.environ, ISAACSIM_GPU_INDEX=gpu):
            return fleet_queue.SceneFleet(queue, self.root)

    def submit(self, fleet: fleet_queue.SceneFleet, operation: str, session: str, **params: object) -> Path:
        """Write an original durable job and publish its standard pending marker."""
        self.sequence += 1
        job_id = f'{self.sequence:032x}'
        directory = fleet.queue.output / job_id
        directory.mkdir()
        request = dict(operation=operation, session_id=session, **params)
        persist(directory / 'request.json', request)
        persist(directory / 'job.json', {'id': job_id, 'state': 'queued', 'queued_at': self.sequence})
        fleet.queue.jobs.put_nowait((job_id, request))
        return directory

    def start(self, fleet: fleet_queue.SceneFleet) -> None:
        """Run the dispatcher entry point and stop it before cleaning job files."""
        dispatcher = Thread(target=fleet.work_forever, daemon=True)
        dispatcher.start()

        def stop() -> None:
            fleet.stop()
            dispatcher.join(timeout=4)
            self.assertFalse(dispatcher.is_alive())

        self.addCleanup(stop)

    def test_renderer_can_dispatch_other_sessions_during_physics(self) -> None:
        """Keep the rendering seat free and hold ordered session and job leases."""
        fleet = self.make_fleet('0')
        session = 'a' * 32
        physics = self.submit(fleet, 'physics.step', session)
        later = self.submit(fleet, 'scene.capture', session, frozen_cameras=[])
        independent = self.submit(fleet, 'scene.capture', 'b' * 32, frozen_cameras=[])
        cpu_started, cpu_release, independent_done, ordered_done = Event(), Event(), Event(), Event()
        observed = []
        renderer = Mock()
        renderer.receive.return_value = b'ready'
        renderer.process.poll.return_value = None

        def execute(directory: Path, request: dict, leases: tuple[int, int, int], started: float) -> bool:
            scenes = directory.parent.parent
            shared = request['operation'] == 'scene.capture'
            with fleet_queue.claim(scenes / f".session-{request['session_id']}.lock") as session_fd:
                with fleet_queue.claim(directory / '.executor.lock') as job_fd:
                    self.assertIsNone(session_fd)
                    self.assertIsNone(job_fd)
            self.assertEqual(len(leases), 3)
            if directory == physics:
                cpu_started.set()
                self.assertTrue(cpu_release.wait(3))
            elif directory == independent:
                self.assertTrue(cpu_started.wait(2))
                self.assertFalse(cpu_release.is_set())
                self.assertEqual(fleet.active, independent)
            persist(directory / 'fleet-result.json', {'state': 'succeeded', 'result': {}})
            observed.append(directory)
            if directory == independent:
                independent_done.set()
            elif directory == later:
                self.assertTrue(shared)
                ordered_done.set()
            return False

        with patch.object(fleet, 'wait_for_job', side_effect=execute), \
                patch.object(fleet_queue, 'RendererProcess', return_value=renderer), \
                patch.object(fleet_queue.signal, 'signal'):
            self.start(fleet)
            # LIFO cleanup releases blocked jobs before joining the dispatcher.
            self.addCleanup(cpu_release.set)
            self.assertTrue(independent_done.wait(2))
            self.assertEqual(fleet_queue.read(later / 'job.json')['state'], 'queued')
            cpu_release.set()
            self.assertTrue(ordered_done.wait(2))
            with fleet.queue.changed:
                self.assertTrue(fleet.queue.changed.wait_for(lambda: fleet.queue.completed == 3, timeout=2))
            self.assertEqual(observed, [independent, physics, later])
            for directory in observed:
                result = fleet_queue.read(directory / 'job.json')
                self.assertEqual(result['id'], directory.name)
                self.assertEqual(result['state'], 'succeeded')
            self.assertIn('-cpu-', fleet_queue.read(physics / 'job.json')['executor'])
            self.assertEqual(fleet_queue.read(later / 'job.json')['executor'], fleet.device)
            self.assertEqual(fleet.queue.jobs.qsize(), 0)

    def test_previews_use_free_render_seats_without_starving_older_work(self) -> None:
        fleet = self.make_fleet('0')
        old = self.submit(fleet, 'scene.capture', 'a' * 32, size=2048, spp=1024)
        full = self.submit(fleet, 'scene.capture', 'b' * 32, size=2048, spp=1024)
        self.submit(fleet, 'scene.inspect', 'c' * 32)
        self.submit(fleet, 'scene.capture', 'c' * 32, size=128, spp=8)
        preview = self.submit(fleet, 'scene.capture', 'd' * 32, size=128, spp=8)

        def complete(marker, directory, *_args, **_kwargs):
            marker.unlink()

        now = 1 + fleet_queue.PREVIEW_PRIORITY_WINDOW_SECONDS
        with patch.object(fleet_queue.time, 'time', return_value=now), \
                patch.object(fleet, 'run', side_effect=complete) as run:
            with fleet_queue.claim(fleet.device_locks / fleet.device) as fd:
                for _ in range(3):
                    self.assertTrue(fleet.take_one(fleet.device, fd, render=True))
                self.assertFalse(fleet.take_one(fleet.device, fd, render=True))
            self.assertEqual([call.args[1] for call in run.call_args_list], [old, preview, full])

    def test_cpu_lease_is_shared_across_gpu_workers_and_survives_quarantine(self) -> None:
        """Give another worker the same host slot after the first worker stops."""
        first = self.make_fleet('0')
        second = self.make_fleet('1')
        first.quarantined = second.quarantined = True
        first_started, release, second_done = Event(), Event(), Event()
        first_job = self.submit(first, 'asset.import', 'a' * 32)

        def execute_first(directory: Path, request: dict, leases: tuple[int, int, int], started: float) -> bool:
            self.assertEqual(directory, first_job)
            first_started.set()
            self.assertTrue(release.wait(4))
            persist(directory / 'fleet-result.json', {'state': 'succeeded', 'result': {}})
            return False

        def execute_second(directory: Path, request: dict, leases: tuple[int, int, int], started: float) -> bool:
            self.assertTrue(release.is_set())
            persist(directory / 'fleet-result.json', {'state': 'succeeded', 'result': {}})
            second_done.set()
            return False

        with patch.object(fleet_queue, 'CPU_SLOTS_PER_HOST', 1), patch.object(fleet_queue.signal, 'signal'), \
                patch.object(first, 'wait_for_job', side_effect=execute_first), \
                patch.object(second, 'wait_for_job', side_effect=execute_second), \
                patch.object(fleet_queue, 'RendererProcess') as renderer:
            self.start(first)
            self.addCleanup(release.set)
            self.assertTrue(first_started.wait(2))
            second_job = self.submit(second, 'scene.inspect', 'b' * 32)
            self.start(second)
            with fleet_queue.claim(first.device_locks / f'{first.host}-cpu-0') as cpu_fd:
                self.assertIsNone(cpu_fd)
            self.assertFalse(second_done.wait(1.1))
            self.assertEqual(fleet_queue.read(second_job / 'job.json')['state'], 'queued')
            first.stop()
            release.set()
            self.assertTrue(second_done.wait(3))
            with second.queue.changed:
                self.assertTrue(second.queue.changed.wait_for(lambda: second.queue.completed == 1, timeout=2))
            self.assertEqual(fleet_queue.read(second_job / 'job.json')['executor'], f'{second.host}-cpu-0')
            renderer.assert_not_called()


    def test_idle_cpu_worker_releases_host_slot_for_new_control_jobs(self) -> None:
        ordinary = self.make_fleet('0')
        controller = self.make_fleet('1')
        controller.queue.retained_joint_control = True
        ordinary.quarantined = controller.quarantined = True
        first = self.submit(ordinary, 'asset.import', 'a' * 32)

        def complete(directory, *_args):
            persist(directory / 'fleet-result.json', {'state': 'succeeded', 'result': {}})
            return False

        with patch.object(fleet_queue, 'CPU_SLOTS_PER_HOST', 1), patch.object(fleet_queue.signal, 'signal'),                 patch.object(ordinary, 'wait_for_job', side_effect=complete),                 patch.object(controller, 'wait_for_job', side_effect=complete):
            self.start(ordinary)
            with ordinary.queue.changed:
                self.assertTrue(ordinary.queue.changed.wait_for(lambda: ordinary.queue.completed == 1, timeout=2))
            self.assertEqual(fleet_queue.read(first / 'job.json')['state'], 'succeeded')
            second = self.submit(controller, 'physics.act', 'b' * 32)
            self.start(controller)
            with controller.queue.changed:
                self.assertTrue(controller.queue.changed.wait_for(lambda: controller.queue.completed == 1, timeout=3))
            self.assertEqual(fleet_queue.read(second / 'job.json')['state'], 'succeeded')
            self.assertFalse(ordinary.stopping)


    def test_fresh_cpu_control_is_compatible_but_versioned_render_fences_later_jobs(self) -> None:
        fleet = self.make_fleet('0')
        session = 'a' * 32
        action = self.submit(fleet, 'physics.act', session, expected_state_version=1)
        capture = self.submit(fleet, 'scene.capture', session, cameras=['/World/Camera'], expected_state_version=2)
        after = self.submit(fleet, 'physics.act', session, expected_state_version=2)
        markers = sorted(fleet.queue.jobs.index.iterdir())
        self.assertTrue(markers[0].name.endswith(action.name + '.v2'))
        self.assertTrue(markers[1].name.endswith(capture.name + '.v3'))
        self.assertTrue(markers[2].name.endswith(after.name + '.v3'))
        self.assertEqual([name for _, _, name, _ in fleet_queue.pending_markers(fleet.root)], [action.name])


    def test_embodied_capture_fences_later_jobs_and_leaves_other_sessions_eligible(self) -> None:
        fleet = self.make_fleet('0')
        session = 'a' * 32
        camera = '/World/Carrier/Camera'
        capture = self.submit(fleet, 'scene.capture', session, cameras=[camera],
                              sensor_carriers={camera: '/World/Carrier'})
        step = self.submit(fleet, 'physics.step', session)
        other = self.submit(fleet, 'scene.capture', 'b' * 32, cameras=['/World/Camera'])
        markers = sorted(fleet.queue.jobs.index.iterdir())
        self.assertTrue(markers[0].name.endswith(capture.name + '.v4'))
        self.assertTrue(markers[1].name.endswith(step.name + '.v4'))
        self.assertEqual([name for _, _, name, _ in fleet_queue.pending_markers(fleet.root)],
                         [capture.name, other.name])


if __name__ == '__main__':
    unittest.main()
