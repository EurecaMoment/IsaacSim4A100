"""Reuse prepared USD mesh geometry on the Kit thread, across independent simulation stages."""

from collections import OrderedDict
import json
import os
from pathlib import Path

import numpy as np
from pxr import Sdf, Usd, UsdGeom, UsdPhysics, Vt

from a100sim.materials import author_material, read_mesh_channels, read_mesh_colors


def _author_mesh(stage, path, source, material):
    with np.load(source, allow_pickle=False) as data:
        points = np.asarray(data["vertices"], dtype=np.float32)
        faces = np.asarray(data["faces"], dtype=np.int32)
        normals = np.asarray(data["normals"], dtype=np.float32)
        colors = read_mesh_colors(data, len(points))
        channels = read_mesh_channels(data, len(points))
    indices = faces.reshape(-1)
    counts = np.full(len(faces), 3, np.int32)
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(points))
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(counts))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(indices))
    mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(normals))
    mesh.SetNormalsInterpolation("vertex")
    mesh.CreateSubdivisionSchemeAttr("none")
    mesh.CreateDisplayColorPrimvar("vertex").Set(Vt.Vec3fArray.FromNumpy(colors))
    UsdPhysics.MeshCollisionAPI.Apply(mesh.GetPrim()).CreateApproximationAttr("convexHull")
    if material or channels:
        author_material(mesh, material, channels)
    return sum(a.nbytes for a in (points, counts, indices, normals, colors, *channels.values()))


class MeshVisuals:
    """Bound CPU-side mesh layers by uncompressed array bytes and number of materials."""

    def __init__(self, byte_limit=256 * 1024**2):
        self.layers = OrderedDict()
        self.byte_limit = byte_limit
        self.nbytes = 0

    def add(self, stage, path, body):
        directory = Path(body["asset"])
        source = directory / "mesh.npz"
        material = body.get("material", {})
        if not body.get("asset_id"):
            _author_mesh(stage, path, source, material)
        else:
            # Read identities from the open file so an atomic replacement cannot
            # associate a new payload with the previous file's identity.
            with source.open("rb") as file:
                stat = os.fstat(file.fileno())
                key = (source, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns,
                       stat.st_size, json.dumps(material, sort_keys=True))
                cached = self.layers.get(key)
                if cached is None:
                    template = Usd.Stage.CreateInMemory()
                    size = _author_mesh(template, "/Mesh", file, material)
                    if size <= self.byte_limit:
                        while self.nbytes + size > self.byte_limit or len(self.layers) >= 64:
                            _, (_, evicted) = self.layers.popitem(last=False)
                            self.nbytes -= evicted
                        self.layers[key] = (template, size)
                        self.nbytes += size
                else:
                    template, _ = cached
                    self.layers.move_to_end(key)
            # CopySpec retargets material bindings and shader connections inside
            # the copied subtree. Each job exports a complete, standalone scene.
            if not Sdf.CopySpec(template.GetRootLayer(), "/Mesh", stage.GetEditTarget().GetLayer(), path):
                raise RuntimeError(f"Could not author registered mesh at {path}")
        mesh = UsdGeom.Mesh(stage.GetPrimAtPath(path))
        ply = directory / "object.ply"
        if ply.is_file():
            mesh.GetPrim().CreateAttribute("a100sim:gaussianAsset", Sdf.ValueTypeNames.Asset).Set(
                Sdf.AssetPath(str(ply)))
        return mesh
