"""Use COREX for vertical primitive contacts and OVPhysX for general USD dynamics."""

import ctypes as ct
import os
from fnmatch import fnmatchcase
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from pxr import Usd, UsdPhysics


class BodyArray:
    """Match the numpy() readback used by both existing scene workers."""

    def __init__(self, values):
        self.values = values

    def numpy(self):
        return self.values


class Bodies:
    def __init__(self, scene, paths):
        self.scene = scene
        self.paths = sorted(paths)
        self.count = len(self.paths)

    def array(self, attributes):
        columns = [self.scene.column(name) for name in attributes]
        return BodyArray(
            np.asarray([np.concatenate([column[path] for column in columns]) for path in self.paths], dtype=np.float32)
        )

    def get_transforms(self):
        return self.array(("position", "orientation"))

    def get_velocities(self):
        return self.array(("linearVelocity", "angularVelocity"))


class ScenePhysics:
    device = "cpu"
    schemas_registered = False

    def __init__(self, stage, contact_paths=()):
        import ovstage
        from ovphysx import PhysX
        from ovphysx.population import physics_population_descs
        from ovphysx.samples.python_samples.schema_support import physx_schema_paths

        # This worker has one simulation at a time. The CPU mode is a process-wide SDK setting.
        PhysX.set_cpu_mode(True)
        if not self.schemas_registered:
            ovstage.population.register_usd_schemas([str(p) for p in physx_schema_paths()])
            type(self).schemas_registered = True
        self.directory = TemporaryDirectory(prefix="ovphysx-")
        self.stage = self.sim = self.contact_binding = None
        self.attached = False
        self.values = {}
        self.view = self
        self.paths = [
            str(p.GetPath())
            for p in stage.Traverse()
            if p.HasAPI(UsdPhysics.RigidBodyAPI) and UsdPhysics.RigidBodyAPI(p).GetRigidBodyEnabledAttr().Get()
        ]
        try:
            path = self.physics_source(stage, contact_paths)
            self.stage = ovstage.Stage("tianshu-physics")
            ovstage.population.open_usd_with_desc(
                self.stage,
                str(path),
                ordinal=1,
                time=ovstage.population.DEFAULT_TIME,
                descs=physics_population_descs(),
            )
            self.stage.advance_write_floor(ordinal=1).wait()
            self.sim = PhysX()
            self.sim.wait_task(self.sim.attach_ovstage(self.stage, read_ordinal=1))
            self.attached = True
            if contact_paths:
                self.contact_binding = self.sim.create_contact_binding(
                    sensor_patterns=list(contact_paths), max_contact_data_count=16384
                )
                if set(self.contact_binding.sensor_paths) != set(contact_paths):
                    raise ValueError("A requested contact-report body is absent from CPU PhysX")
        except BaseException:
            self.close()
            raise

    def physics_source(self, stage, contact_paths):
        root = stage.GetRootLayer()
        session = stage.GetSessionLayer()
        # Retained sessions already have one composed layer on disk. Reuse it
        # when opening the file again would reproduce the same physics inputs.
        if (not contact_paths and root.realPath and not root.dirty and session.empty
                and set(stage.GetUsedLayers()) == {root, session}
                and not stage.GetMutedLayers()
                and stage.GetLoadRules() == Usd.StageLoadRules.LoadAll()
                and stage.GetPopulationMask() == Usd.StagePopulationMask.All()):
            return root.realPath

        path = Path(self.directory.name) / "physics.usdc"
        if not stage.Flatten().Export(str(path)):
            raise OSError("Could not export the CPU physics stage")
        if contact_paths:
            self.enable_contact_reports(path, contact_paths)
        return str(path)

    @staticmethod
    def enable_contact_reports(path, contact_paths):
        from pxr import Sdf, Usd

        stage = Usd.Stage.Open(str(path))
        for body in contact_paths:
            prim = stage.GetPrimAtPath(body)
            prim.AddAppliedSchema("PhysxContactReportAPI")
            prim.CreateAttribute("physxContactReport:threshold", Sdf.ValueTypeNames.Float).Set(0.0)
        stage.GetRootLayer().Save()

    def read_contacts(self):
        binding = self.contact_binding
        if binding is None:
            return {}
        capacity = binding.max_contact_data_count
        forces = np.empty((capacity, 1), dtype=np.float32)
        positions = np.empty((capacity, 3), dtype=np.float32)
        normals = np.empty_like(positions)
        separations = np.empty_like(forces)
        layout = np.zeros((binding.sensor_count, 2), dtype=np.int32)
        actors = np.empty((capacity, 2), dtype=np.int64)
        count = binding.read_raw_contact_data(forces, positions, normals, separations, layout, actors)
        if count > capacity:
            raise ValueError("CPU PhysX contact report exceeds the point capacity")
        others = binding.get_other_actor_paths_from_ids(np.ascontiguousarray(actors[:count, 1])) if count else []
        return {
            path: [
                {
                    "other_prim_path": others[index],
                    "position_world_m": positions[index].tolist(),
                    "normal_world": normals[index].tolist(),
                    "normal_force_n": float(forces[index, 0]),
                    "separation_m": float(separations[index, 0]),
                }
                for index in range(start, start + size)
            ]
            for path, (size, start) in zip(binding.sensor_paths, layout, strict=True)
        }

    def create_rigid_body_view(self, pattern):
        return Bodies(self, [path for path in self.paths if fnmatchcase(path, pattern)])

    def column(self, attribute):
        import ovstage
        from ovphysx.types import ObjectScope, SimObjectType

        if attribute not in self.values:
            result = {}
            with ovstage.PathDictionary(self.stage) as dictionary:
                for target in (SimObjectType.RIGID_BODY, SimObjectType.ARTICULATION_LINK):
                    with self.sim.read_sync(target, [attribute], scope=ObjectScope.ALL) as read:
                        for group in read.groups:
                            if group.is_delete or group.is_array or not group.tensors:
                                continue
                            names = dictionary.get_path_strings(group.prim_list)
                            values = group.tensors[0].numpy().reshape(group.tensors[0].shape[0], -1)
                            mapping = group.index_map.numpy() if group.index_map is not None else None
                            prims = group.prim_index_map.numpy() if group.prim_index_map is not None else None
                            for i in range(group.prim_count):
                                idx = int(prims[i]) if prims is not None else group.prim_offset + i
                                result[names[idx]] = values[int(mapping[i]) if mapping is not None else i].copy()
            self.values[attribute] = result
        return self.values[attribute]

    def step(self, steps, dt):
        for _ in range(steps):
            self.sim.step_sync(dt)
        self.values.clear()

    def close(self):
        try:
            if self.contact_binding is not None:
                self.contact_binding.destroy()
                self.contact_binding = None
        finally:
            self.close_scene()

    def close_scene(self):
        try:
            if self.attached:
                self.sim.wait_task(self.sim.detach_ovstage())
                self.attached = False
        finally:
            if self.sim is not None:
                self.sim.destroy()
                self.sim = None
            if self.stage is not None:
                self.stage.destroy()
                self.stage = None
            self.directory.cleanup()


class CorexPrimitives:
    """Vertical contact dynamics for isolated bodies and centered columns of cuboids."""

    device = "corex"
    layout = np.dtype([("z", "<f4"), ("velocity", "<f4"), ("half_height", "<f4"), ("dynamic", "<i4")])

    @staticmethod
    def columns(request):
        groups = {}
        bounds = []
        for i, body in enumerate(request["bodies"]):
            if body["shape"] == "sphere":
                half = np.full(3, body["radius"])
            elif body["shape"] == "cube" and body["orientation_xyzw"] in ([0, 0, 0, 1], [0, 0, 0, -1]):
                half = np.asarray(body["size"]) / 2
            else:
                return None
            xy = np.asarray(body["position"][:2])
            lower, upper = xy - half[:2], xy + half[:2]
            # The shared USD author uses a finite 200 x 200 m slab, 0.2 m thick.
            if request["ground"] and (np.any(lower < -100) or np.any(upper > 100) or body["position"][2] < half[2]):
                return None
            key = tuple(xy)
            if key not in groups:
                groups[key] = []
            for low, high, other in bounds:
                if not (np.all(upper >= low) and np.all(high >= lower)):
                    continue
                # Coincident cuboid footprints keep the contact force through both centers.
                if (
                    body["shape"] != "cube"
                    or other["shape"] != "cube"
                    or not (np.array_equal(low, lower) and np.array_equal(high, upper))
                ):
                    return None
            bounds.append((lower, upper, body))
            groups[key].append((body["position"][2], float(half[2]), body["mass"], i))
        columns = []
        for group in groups.values():
            group.sort()
            for lower_body, upper_body in pairwise(group):
                # With gravity as the only applied force, a body can meet a slower body below
                # only after the latter is supported. A static bottom or the ground can support it.
                if upper_body[2] == 0 or upper_body[0] - upper_body[1] < lower_body[0] + lower_body[1] - 1e-7:
                    return None
            columns.append([row[3] for row in group])
        return columns

    def __init__(self, request, columns):
        self.view = self
        self.gravity = request["gravity"]
        self.ground = request["ground"]
        self.paths = [f"/World/Bodies/B{i:04d}" for i in range(len(request["bodies"]))]
        self.positions = np.array([b["position"] for b in request["bodies"]], dtype=np.float32)
        self.orientations = np.array([b["orientation_xyzw"] for b in request["bodies"]], dtype=np.float32)
        self.states = np.zeros(len(self.paths), self.layout)
        self.states["z"] = self.positions[:, 2]
        self.states["half_height"] = [
            b["radius"] if b["shape"] == "sphere" else b["size"][2] / 2 for b in request["bodies"]
        ]
        self.states["dynamic"] = [b["mass"] > 0 for b in request["bodies"]]
        self.order = np.asarray([i for column in columns for i in column], dtype=np.int32)
        self.offsets = np.cumsum([0, *(len(column) for column in columns)], dtype=np.int32)

    def create_rigid_body_view(self, pattern):
        return Bodies(self, [p for p in self.paths if fnmatchcase(p, pattern)])

    def column(self, attribute):
        if attribute == "position":
            self.positions[:, 2] = self.states["z"]
            values = self.positions
        elif attribute == "orientation":
            values = self.orientations
        else:
            values = np.zeros_like(self.positions)
            if attribute == "linearVelocity":
                values[:, 2] = self.states["velocity"]
        return dict(zip(self.paths, values))

    def step(self, steps, dt):
        module = ct.CDLL(os.environ["TIANSHU_CAMERA_LIBRARY"])
        function = module.tianshu_step_columns
        function.restype = ct.c_char_p
        function.argtypes = [
            ct.c_int,
            ct.c_void_p,
            ct.c_int,
            ct.c_void_p,
            ct.c_void_p,
            ct.c_int,
            ct.c_int,
            ct.c_float,
            ct.c_float,
            ct.c_int,
            ct.c_void_p,
        ]
        pci = ct.create_string_buffer(32)
        error = function(
            int(os.environ.get("TIANSHU_DEVICE_ORDINAL", os.environ["ISAACSIM_GPU_INDEX"])),
            self.states.ctypes.data,
            len(self.states),
            self.order.ctypes.data,
            self.offsets.ctypes.data,
            len(self.offsets) - 1,
            steps,
            dt,
            self.gravity,
            self.ground,
            pci,
        )
        if error:
            raise RuntimeError("COREX dynamics failed: " + error.decode())
        if pci.value.decode().lower()[-12:] != os.environ["ISAACSIM_GPU_PCI"].lower()[-12:]:
            raise RuntimeError("COREX physics ran on a different PCI device")

    def close(self):
        pass
