"""Running receipts, artifact downloads and reconnects through an actual gRPC channel."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest

import grpc
from google.protobuf.json_format import MessageToDict

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "a100"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_job_manager import FakeQueue, _make_settings
from server import job_manager, rpc
from server.servicer import SimulationServicer


class PublicationTest(unittest.TestCase):
    def test_completed_camera_downloadable_before_next_writer_or_ack(self):
        pb = rpc.simulation_pb2
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(Path(tmp))
            queue = FakeQueue(settings.output)
            manager = job_manager.JobManager(queue, settings)
            session = "3" * 32
            args = {"session_id": session, "camera_views": [{"id": "front"}, {"id": "back"}]}
            payload = {"retained": {"operation": "scene.capture", "arguments": args}}
            record = manager.submit("early", payload)
            job_id = record["id"]
            record.update(state="running")
            manager._write_record(job_id, record)
            server = grpc.server(ThreadPoolExecutor(max_workers=4))
            rpc.simulation_pb2_grpc.add_SimulationServiceServicer_to_server(SimulationServicer(manager), server)
            port = server.add_insecure_port("127.0.0.1:0")
            server.start()
            try:
                with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
                    stub = rpc.simulation_pb2_grpc.SimulationServiceStub(channel)
                    request = pb.GetJobRequest(job_id=job_id)
                    watch = stub.WatchJob(request, timeout=5)
                    self.assertEqual(next(watch).native_job.revision, 2)
                    directory = manager.output / job_id
                    metadata = {"session_id": session, "physics_tick": 180}
                    def frame(index, name):
                        root = directory / f"view_{index:02d}"
                        root.mkdir()
                        image, arrays, labels = (root / key for key in ("render.png", "annotations.npz", "labels.json"))
                        image.write_bytes(b"complete image")
                        arrays.write_bytes(b"complete arrays")
                        return {"view_id": name, "image": str(image), "camera_world": [[1]],
                                "fov_degrees": 51.0, "annotations": {"arrays": str(arrays), "labels": str(labels)}}
                    # Complete out of request order. The other image already exists on disk but is still private.
                    front = frame(0, "front")
                    back = frame(1, "back")
                    with self.assertRaises(ValueError):
                        manager.publish_retained_frame(job_id, metadata, back)
                    self.assertFalse(stub.GetJob(request).artifacts)
                    Path(back["annotations"]["labels"]).write_bytes(b"{}")
                    manager.publish_retained_frame(job_id, metadata, back)
                    early = next(watch)
                    self.assertEqual(early.native_job.revision, 3)
                    self.assertEqual((early.frames_done, early.frames_total), (1, 2))
                    result = MessageToDict(early.native_job.result)
                    self.assertEqual(result["session_id"], session)
                    self.assertEqual(result["physics_tick"], 180)
                    self.assertEqual([row["view_id"] for row in result["frames"]], ["back"])
                    self.assertEqual(len(early.artifacts), 3)
                    for artifact in early.artifacts:
                        data = b"".join(chunk.data for chunk in stub.DownloadArtifact(
                            pb.DownloadArtifactRequest(job_id=job_id, artifact_id=artifact.artifact_id)))
                        self.assertEqual(data, (directory / "view_01" / artifact.name).read_bytes())
                        self.assertEqual(len(data), artifact.size_bytes)
                        self.assertTrue(artifact.sha256)
                    with self.assertRaises(grpc.RpcError) as missing:
                        list(stub.DownloadArtifact(pb.DownloadArtifactRequest(job_id=job_id,
                             artifact_id=job_manager._artifact_id(f"{job_id}/view_00/render.png"))))
                    self.assertEqual(missing.exception.code(), grpc.StatusCode.NOT_FOUND)
                    with self.assertRaises(grpc.RpcError) as unready:
                        stub.AckJob(pb.AckJobRequest(job_id=job_id))
                    self.assertEqual(unready.exception.code(), grpc.StatusCode.FAILED_PRECONDITION)
                    watch.cancel()
                    resumed = stub.WatchJob(pb.GetJobRequest(job_id=job_id, after_revision=3), timeout=5)
                    Path(front["annotations"]["labels"]).write_bytes(b"{}")
                    manager.publish_retained_frame(job_id, metadata, front)
                    both = next(resumed)
                    self.assertEqual(both.native_job.revision, 4)
                    self.assertEqual([f["view_id"] for f in both.native_job.result["frames"]], ["front", "back"])
                    self.assertEqual(len(both.artifacts), 6)
                    with self.assertRaises(ValueError):
                        manager.publish_retained_frame(job_id, metadata, back)
                    record.update(state="succeeded", native_result=MessageToDict(both.native_job.result))
                    manager.finish_record(job_id, record)
                    manager._write_record(job_id, record)
                    manager._finalize(job_id)
                    final = next(resumed)
                    self.assertEqual(final.native_job.revision, 5)
                    self.assertEqual(final.native_job.result, both.native_job.result)
                    self.assertCountEqual(final.artifacts, both.artifacts)
                    self.assertFalse(stub.AckJob(pb.AckJobRequest(job_id=job_id)).released)
            finally:
                server.stop(0).wait()


if __name__ == "__main__":
    unittest.main()
