"""Own retained USD scenes; physics and rendering share the same settled stage."""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

import numpy as np
from a100sim.app import Physics
from a100sim.scenes.capture_cameras import frozen_capture_request, validate_capture_state
from a100sim.scenes.physics_state import flatten_retaining_inactive, snapshot_physics, validate_retained_poses
from a100sim.service_queue import finite, integer, persist
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade, UsdUtils

SESSION_ID = re.compile(r"[a-f0-9]{32}\Z")


def prim_path(value: str) -> Sdf.Path:
    """Require an absolute, nonroot USD prim path for a bounded scene action."""
    path = Sdf.Path(value)
    if not path.IsAbsolutePath() or not path.IsPrimPath() or str(path) == "/":
        raise ValueError("A nonroot absolute USD prim path is required")
    return path


class Sessions:
    """Serialize independent scenes, retaining one immutable result per queued job."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._frozen_stage = None
        self._frozen_session = None

    @staticmethod
    def stage_context():
        import omni.usd

        return omni.usd.get_context()

    def import_home(self, directory):
        identity = uuid.uuid4().hex
        home = self.root / identity
        home.mkdir()
        return identity, home

    def commit_operation(self, operation, home, stage, metadata, frozen, directory, result):
        if operation in {"asset.import", "scene.edit", "physics.step"}:
            flatten_retaining_inactive(stage).Export(str(home / "stage.usdc"))
        if not frozen:
            persist(home / "session.json", metadata)

    def validate_operation(self, operation, metadata):
        """Validate the operation against any runtime-specific session contract."""

    def retained_stage_path(self, home, metadata):
        return home / "stage.usdc"

    def execute(self, arguments: dict[str, Any], directory: Path) -> dict[str, Any]:
        """Load an independent retained stage, execute one action and save state."""
        values = dict(arguments)
        operation = values.pop("operation")
        identity = values.pop("session_id", None)
        frozen_capture = operation == "scene.capture" and frozen_capture_request(values)
        if not frozen_capture:
            self._frozen_stage = self._frozen_session = None
        if operation == "asset.import" and identity is None:
            identity, home = self.import_home(directory)
            metadata = {"session_id": identity, "physics_tick": 0, "dt": 1 / 60, "state": "open", "observation": None}
            context = self.stage_context()
            context.new_stage()
            stage = context.get_stage()
            UsdGeom.SetStageMetersPerUnit(stage, 1)
            UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
            stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
        else:
            if not isinstance(identity, str) or not SESSION_ID.fullmatch(identity):
                raise ValueError("A retained session_id is required")
            home = self.root / identity
            metadata = json.loads((home / "session.json").read_text())
            self.validate_operation(operation, metadata)
            if operation == "scene.capture":
                validate_capture_state(metadata, values)
            elif metadata["state"] != "open" and operation != "scene.close":
                raise ValueError("The retained scene session is closed")
            context = self.stage_context()
            retained_path = self.retained_stage_path(home, metadata)
            stage = context.get_stage() if frozen_capture and identity == self._frozen_session else None
            if (
                stage is None
                or stage != self._frozen_stage
                or Path(stage.GetRootLayer().realPath).resolve() != retained_path.resolve()
            ):
                if not context.open_stage(str(retained_path)):
                    raise ValueError("The retained stage could not be opened")
                stage = context.get_stage()
                if frozen_capture:
                    self._frozen_session, self._frozen_stage = identity, stage
        handler = getattr(self, operation.replace(".", "_"))
        result = handler(stage, metadata, values, directory)
        response = {"session_id": identity, **result}
        self.commit_operation(operation, home, stage, metadata, frozen_capture, directory, response)
        return response

    def asset_import(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Import an uploaded USD with native units, collision and contact inputs."""
        allowed = {"source_path", "path", "fix_base", "mass_kg", "source_up_axis", "physics", "preserve_articulation"}
        if set(values) - allowed:
            raise ValueError("Unsupported asset import fields")
        source = Path(values["source_path"])
        if source.suffix.lower() not in {".usd", ".usda", ".usdc", ".usdz"}:
            raise ValueError("Scene import requires an uploaded USD asset")
        path = prim_path(values.get("path", "/World/Scene"))
        if stage.GetPrimAtPath(path):
            raise ValueError("The destination prim already exists")
        wrapper = UsdGeom.Xform.Define(stage, path)
        native = "fix_base" in values
        preserve = values.get("preserve_articulation", False)
        if type(preserve) is not bool or preserve and any(key in values for key in (
                "fix_base", "mass_kg", "source_up_axis", "physics")):
            raise ValueError("Preserving an articulation forbids normalization and material overrides")
        if preserve:
            authored = Usd.Stage.Open(str(source))
            if (not authored or UsdGeom.GetStageMetersPerUnit(authored) != 1
                    or UsdGeom.GetStageUpAxis(authored) != UsdGeom.Tokens.z
                    or not any(prim.HasAPI(UsdPhysics.ArticulationRootAPI) for prim in authored.Traverse())):
                raise ValueError("Articulation import requires authored metre-scale Z-up USD with an articulation root")
        result = {"path": str(path), "articulation_roots": []}
        if not native:
            wrapper.GetPrim().GetReferences().AddReference(str(source))
            if preserve:
                result["articulation_roots"] = [
                    str(prim.GetPath()) for prim in Usd.PrimRange(wrapper.GetPrim())
                    if prim.HasAPI(UsdPhysics.ArticulationRootAPI)
                ]
                if not result["articulation_roots"]:
                    raise ValueError("The USD default prim does not contain the authored articulation")
        else:
            # Native assets keep their authored topology and material networks.
            frame = UsdGeom.Xform.Define(stage, path.AppendChild("AssetFrame"))
            # Keep the referenced root type, including assets rooted at a Mesh or Cube.
            child = stage.OverridePrim(frame.GetPath().AppendChild("Asset"))
            child.GetReferences().AddReference(str(source))
            source_stage = Usd.Stage.Open(str(source))
            scale = UsdGeom.GetStageMetersPerUnit(source_stage)
            correction = Gf.Matrix4d().SetScale(Gf.Vec3d(scale))
            up = values.get("source_up_axis", UsdGeom.GetStageUpAxis(source_stage))
            if str(up).upper() == "Y":
                correction = correction * Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(1, 0, 0), 90))
            units_op = frame.AddTransformOp(opSuffix="units")
            units_op.Set(correction)
            bounds = (
                UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
                .ComputeWorldBound(child)
                .ComputeAlignedRange()
            )
            result["imported_size_m"] = list(bounds.GetSize())
            center = bounds.GetMidpoint()
            # Put native geometry's measured centre at the parent origin.
            correction.SetTranslateOnly(-center)
            units_op.Set(correction)
            native_prims = list(Usd.PrimRange(wrapper.GetPrim()))
            colliders = [
                prim
                for prim in native_prims
                if prim.HasAPI(UsdPhysics.CollisionAPI)
                and UsdPhysics.CollisionAPI(prim).GetCollisionEnabledAttr().Get()
            ]
            if not colliders:
                colliders = [
                    prim
                    for prim in native_prims
                    if prim.IsA(UsdGeom.Mesh) and UsdGeom.Imageable(prim).ComputePurpose() in ("default", "render")
                ]
            for prim in native_prims:
                if prim.HasAPI(UsdPhysics.RigidBodyAPI):
                    UsdPhysics.RigidBodyAPI(prim).CreateRigidBodyEnabledAttr(False)
            for prim in colliders:
                UsdPhysics.CollisionAPI.Apply(prim).CreateCollisionEnabledAttr(True)
                if prim.IsA(UsdGeom.Mesh):
                    UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr(
                        "none" if values.get("fix_base", True) else "convexDecomposition"
                    )
            contact = values.get("physics", {})
            material = UsdShade.Material.Define(stage, path.AppendChild("ContactMaterial"))
            api = UsdPhysics.MaterialAPI.Apply(material.GetPrim())
            api.CreateStaticFrictionAttr(float(contact.get("static_friction", 0.5)))
            api.CreateDynamicFrictionAttr(float(contact.get("dynamic_friction", 0.5)))
            api.CreateRestitutionAttr(float(contact.get("restitution", 0)))
            for prim in colliders:
                UsdShade.MaterialBindingAPI.Apply(prim).Bind(material, materialPurpose="physics")
            if not values.get("fix_base", True):
                UsdPhysics.RigidBodyAPI.Apply(wrapper.GetPrim()).CreateRigidBodyEnabledAttr(True)
                UsdPhysics.MassAPI.Apply(wrapper.GetPrim()).CreateMassAttr(float(values.get("mass_kg", 0.25)))
        metadata["observation"] = None
        return result

    @staticmethod
    def carrier_motion(stage, carrier):
        """Classify the actual enabled body and its fixed-joint connection to the world."""
        body = stage.GetPrimAtPath(carrier) if isinstance(carrier, str) else carrier
        if not body or not body.HasAPI(UsdPhysics.RigidBodyAPI):
            return "fixed"
        rigid = UsdPhysics.RigidBodyAPI(body)
        if not rigid.GetRigidBodyEnabledAttr().Get():
            return "fixed"
        fixed = {}
        for prim in stage.Traverse():
            if not prim.IsA(UsdPhysics.FixedJoint):
                continue
            joint = UsdPhysics.FixedJoint(prim)
            if joint.GetJointEnabledAttr().Get() is False:
                continue
            endpoints = []
            for relation in (joint.GetBody0Rel(), joint.GetBody1Rel()):
                targets = relation.GetTargets()
                endpoint = stage.GetPrimAtPath(targets[0]) if targets else None
                while endpoint and not endpoint.IsPseudoRoot():
                    if (endpoint.HasAPI(UsdPhysics.RigidBodyAPI)
                            and UsdPhysics.RigidBodyAPI(endpoint).GetRigidBodyEnabledAttr().Get()):
                        break
                    endpoint = endpoint.GetParent()
                endpoints.append(str(endpoint.GetPath()) if endpoint and not endpoint.IsPseudoRoot() else None)
            first, second = endpoints
            fixed.setdefault(first, set()).add(second)
            fixed.setdefault(second, set()).add(first)
        connected, pending = set(), [str(body.GetPath())]
        while pending:
            path = pending.pop()
            if path is None:
                return "fixed"
            if path not in connected:
                connected.add(path)
                pending.extend(fixed.get(path, set()) - connected)
        fixed_root = body.GetAttribute("physxArticulation:fixRootLink")
        if fixed_root and fixed_root.Get() is True:
            return "fixed"
        return "kinematic_controlled" if rigid.GetKinematicEnabledAttr().Get() else "dynamic"

    @staticmethod
    def camera_mount(stage, camera):
        prim = stage.GetPrimAtPath(camera)
        if not prim or not prim.IsA(UsdGeom.Camera):
            return None
        carrier = prim.GetParent()
        while carrier and not carrier.IsPseudoRoot():
            rigid = UsdPhysics.RigidBodyAPI(carrier)
            if carrier.HasAPI(UsdPhysics.RigidBodyAPI) and rigid.GetRigidBodyEnabledAttr().Get():
                cache = UsdGeom.XformCache()
                relative, reset = cache.ComputeRelativeTransform(prim, carrier)
                if not reset:
                    return {'carrier_path': str(carrier.GetPath()),
                            'carrier_motion': Sessions.carrier_motion(stage, carrier),
                            'T_body_camera_usd': np.asarray(relative).T.tolist()}
                return None
            carrier = carrier.GetParent()
        return None

    def scene_edit(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Apply bounded transforms and explicit semantic labels before settling."""
        if set(values) != {"changes"} or not isinstance(values["changes"], list) or len(values["changes"]) > 256:
            raise ValueError("scene.edit requires at most 256 changes")
        edited_cameras = {}
        for change in values["changes"]:
            prim = stage.GetPrimAtPath(prim_path(change["path"]))
            if change["op"] == "object_presence":
                path = prim_path(change["path"])
                if (set(change) != {"op", "path", "present"} or type(change["present"]) is not bool
                        or "/Objects/" not in str(path) or not prim or not prim.IsDefined()
                        or path.GetParentPath().name != "Objects"):
                    raise ValueError("Object lifecycle requires an authored scene object and boolean present")
                if not change["present"] and prim.IsActive():
                    # Materialize the composed definition before deactivation hides its children.
                    layer = stage.GetRootLayer()
                    Sdf.CreatePrimInLayer(layer, path.GetParentPath())
                    if not Sdf.CopySpec(stage.Flatten(), path, layer, path):
                        raise ValueError("Could not preserve the authored object for later reactivation")
                    prim = stage.GetPrimAtPath(path)
                prim.SetActive(change["present"])
                metadata["inventory_enabled"] = True
                continue
            if not prim:
                raise ValueError("The edited prim does not exist")
            if change["op"] == "mount_camera":
                if set(change) != {"op", "path", "carrier_path"} or not prim.IsA(UsdGeom.Camera):
                    raise ValueError("Mount a native camera to an enabled rigid-body carrier")
                carrier = stage.GetPrimAtPath(prim_path(change["carrier_path"]))
                if not carrier or not carrier.HasAPI(UsdPhysics.RigidBodyAPI) or not (
                        UsdPhysics.RigidBodyAPI(carrier).GetRigidBodyEnabledAttr().Get()):
                    raise ValueError("camera carrier is not an enabled rigid body")
                target = carrier.GetPath().AppendChild(prim.GetName())
                if stage.GetPrimAtPath(target):
                    raise ValueError("Camera mount destination already exists")
                cache = UsdGeom.XformCache()
                relative = (cache.GetLocalToWorldTransform(prim)
                            * cache.GetLocalToWorldTransform(carrier).GetInverse())
                layer = stage.GetRootLayer()
                Sdf.CreatePrimInLayer(layer, target.GetParentPath())
                if not Sdf.CopySpec(stage.Flatten(), prim.GetPath(), layer, target):
                    raise ValueError("Native camera could not be copied onto its carrier")
                mounted = UsdGeom.Xformable(stage.GetPrimAtPath(target))
                mounted.MakeMatrixXform().Set(relative)
                mounted.SetResetXformStack(False)
                metadata.setdefault("camera_mounts", {})[str(prim.GetPath())] = str(target)
                edited_cameras[str(target)] = mounted.GetPrim()
                continue
            if change["op"] == "transform":
                if set(change) - {"op", "path", "translation", "rotation_deg", "scale"}:
                    raise ValueError("Unsupported transform fields")
                xform = UsdGeom.Xformable(prim)
                is_camera = prim.IsA(UsdGeom.Camera)
                if is_camera and set(change) == {"op", "path", "translation"}:
                    # A translation-only camera move retains its authored local basis.
                    # Resetting to identity would aim the USD camera straight down -Z.
                    matrix = xform.GetLocalTransformation()
                    matrix.SetTranslateOnly(Gf.Vec3d(*change["translation"]))
                    resets_parent = xform.GetResetXformStack()
                    xform.MakeMatrixXform().Set(matrix)
                    xform.SetResetXformStack(resets_parent)
                else:
                    xform.ClearXformOpOrder()
                    xform.AddTranslateOp().Set(Gf.Vec3d(*change.get("translation", [0, 0, 0])))
                    xform.AddRotateXYZOp().Set(Gf.Vec3f(*change.get("rotation_deg", [0, 0, 0])))
                    xform.AddScaleOp().Set(Gf.Vec3f(*change.get("scale", [1, 1, 1])))
                if is_camera:
                    edited_cameras[str(prim.GetPath())] = prim
            elif (
                change["op"] == "set" and change["attribute"] == "a100sim:semanticLabel" and change["type"] == "string"
            ):
                prim.CreateAttribute("a100sim:semanticLabel", Sdf.ValueTypeNames.String).Set(str(change["value"]))
            else:
                raise ValueError("This scene edit is not implemented")
        metadata["observation"] = None
        result = {"changes_applied": len(values["changes"]),
                  **({"camera_mounts": dict(metadata["camera_mounts"])} if metadata.get("camera_mounts") else {})}
        if edited_cameras:
            # Read after all edits so changes to camera parents are included.
            # Retained RGB receipts use column-vector camera-to-world matrices.
            cache = UsdGeom.XformCache()
            result["camera_world"] = {
                path: np.asarray(cache.GetLocalToWorldTransform(prim)).T.tolist()
                for path, prim in edited_cameras.items()
            }
        return result

    @staticmethod
    def create_physics(stage):
        return Physics(stage)

    @staticmethod
    def mdl_library():
        return Path(os.environ["A100SIM_ROOT"]) / "packages/isaacsim/kit/mdl/core/Base"

    def physics_step(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Advance CUDA PhysX and retain its measured pose and velocity state."""
        steps = integer(values.get("steps", 180), "steps", 1, 1200)
        dt = finite(values.get("dt", 1 / 60), "dt", 0.0001, 0.02)
        paths = [
            str(p.GetPath())
            for p in stage.Traverse()
            if p.HasAPI(UsdPhysics.RigidBodyAPI) and UsdPhysics.RigidBodyAPI(p).GetRigidBodyEnabledAttr().Get()
        ]
        physics = self.create_step_physics(stage, values, paths)
        try:
            views = [(path, physics.view.create_rigid_body_view(path)) for path in paths]
            if any(view.count != 1 for _, view in views):
                raise ValueError("A declared dynamic body is absent from CUDA PhysX")
            start_tick = metadata["physics_tick"]
            start_time = metadata.get("simulation_time_s", 0.0 if start_tick == 0 else None)
            sensor_data = self.step_physics(
                stage, physics, steps, dt, values, views,
                directory=directory, start_tick=start_tick, start_time=start_time,
            )
            bodies = []
            for path, view in views:
                pose = view.get_transforms().numpy()[0].copy()
                velocity = view.get_velocities().numpy()[0].copy()
                bodies.append(
                    {
                        "prim_path": path,
                        "position_world_m": pose[:3].tolist(),
                        "orientation_xyzw": pose[3:].tolist(),
                        "linear_velocity_world_m_s": velocity[:3].tolist(),
                        "angular_velocity_world_rad_s": velocity[3:].tolist(),
                    }
                )
            # suppressReadback leaves authored USD at initial poses even after
            # sync_usd(). Freeze measured tensors into a separate stage instead.
            frozen = snapshot_physics(stage, bodies).GetRootLayer()
            metadata.update(physics_tick=start_tick + steps, dt=dt)
            if start_time is not None:
                metadata["simulation_time_s"] = start_time + steps * dt
            metadata["observation"] = {
                "bodies": bodies,
                "physics_tick": metadata["physics_tick"],
                "dt": dt,
                "device": str(physics.view.device),
                "cpu_fallback": str(physics.view.device) == "cpu",
                **sensor_data,
            }
            persist(directory / "physics.json", metadata["observation"])
            result = {**metadata["observation"], "steps": steps, "report": str(directory / "physics.json")}
        finally:
            physics.close()
        # PhysX shutdown restores initial USD poses; retain the state measured above.
        stage.GetRootLayer().TransferContent(frozen)
        return result

    def create_step_physics(self, stage, values, paths):
        if set(values) - {"steps", "dt"}:
            raise ValueError("physics.step accepts steps and dt")
        return self.create_physics(stage)

    def step_physics(self, stage, physics, steps, dt, values, views, *, directory, start_tick, start_time):
        physics.step(steps, dt)
        return {}

    def world_observe(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Read measured rigid body state from the last completed physics step."""
        if (set(values) - {"bodies", "imu", "contacts", "inventory"}
                or type(values.get("inventory", False)) is not bool or values.get("imu") or values.get("contacts")):
            raise ValueError("This scene observer supplies rigid body state only")
        if metadata["observation"] is None:
            raise ValueError("Run physics.step after the last scene mutation")
        result = dict(metadata["observation"])
        requested = values.get("bodies")
        if requested is not None:
            by_path = {body["prim_path"]: body for body in result["bodies"]}
            if set(requested) - set(by_path):
                raise ValueError("A requested body has no retained CUDA observation")
            result["bodies"] = [by_path[path] for path in requested]
        if values.get("inventory") or metadata.get("inventory_enabled"):
            result["object_inventory"] = sorted(
                str(prim.GetPath()) for prim in stage.Traverse()
                if prim.GetParent().GetName() == "Objects"
            )
        return result

    def scene_inspect(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Return a bounded page of prim transforms and physics attributes."""
        if set(values) - {"limit", "cursor"}:
            raise ValueError("Unsupported inspection fields")
        limit = integer(values.get("limit", 2000), "limit", 1, 2000)
        offset = integer(values.get("cursor", 0), "cursor", 0, 200000)
        prims = list(stage.Traverse())
        cache = UsdGeom.XformCache(Usd.TimeCode.Default())
        result = []
        for prim in prims[offset : offset + limit]:
            attributes = {}
            for name in ("size", "radius", "height", "axis", "physics:collisionEnabled",
                         "physics:rigidBodyEnabled", "physics:kinematicEnabled"):
                attr = prim.GetAttribute(name)
                if attr:
                    attributes[name] = str(attr.Get())
            result.append(
                {
                    "path": str(prim.GetPath()),
                    "type": prim.GetTypeName(),
                    "apis": prim.GetAppliedSchemas(),
                    "attributes": attributes,
                    "world_matrix": np.asarray(cache.GetLocalToWorldTransform(prim)).tolist(),
                    **({"sensor_mount": self.camera_mount(stage, str(prim.GetPath()))}
                       if prim.IsA(UsdGeom.Camera) else {}),
                }
            )
        more = offset + limit < len(prims)
        return {"prims": result, "has_more": more, "next_cursor": str(offset + limit) if more else ""}

    def scene_capture(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Render authored cameras and annotations from the same settled stage."""
        from a100sim.scenes.capture_worker import run_capture

        return run_capture(stage, metadata, values, directory)

    def scene_export(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Export retained USD and optionally package its resolved dependencies."""
        if set(values) - {"format"} or values.get("format", "usd") not in {"usd", "usdz"}:
            raise ValueError("Scene export supports usd or usdz")
        if metadata["observation"] is not None:
            validate_retained_poses(stage, metadata["observation"]["bodies"])
        scene = directory / "scene.usdc"
        exported = Usd.Stage.Open(stage.Flatten())
        for prim in exported.Traverse():
            attribute = prim.GetAttribute("info:mdl:sourceAsset")
            value = attribute.Get() if attribute else None
            if value and Path(value.path).name == value.path:
                # Kit can resolve an MDL search name for rendering without giving
                # the USDZ writer a filesystem path. Author the resolved file.
                source = Path(value.resolvedPath)
                if not source.is_absolute() or not source.is_file():
                    source = self.mdl_library() / value.path
                if not source.is_file():
                    raise ValueError("The native MDL library cannot be packaged: " + value.path)
                attribute.Set(Sdf.AssetPath(str(source)))
        exported.GetRootLayer().Export(str(scene))
        result = {"scene": str(scene)}
        if values.get("format") == "usdz":
            package = directory / "scene.usdz"
            if not UsdUtils.CreateNewUsdzPackage(Sdf.AssetPath(str(scene)), str(package)):
                raise ValueError("USD dependency packaging failed")
            result["package"] = str(package)
        return result

    def scene_close(
        self, stage: Usd.Stage, metadata: dict[str, Any], values: dict[str, Any], directory: Path
    ) -> dict[str, Any]:
        """Mark the session closed while retaining every captured artifact."""
        if set(values) - {"delete"} or values.get("delete", False):
            raise ValueError("Closing retains scenes and captured artifacts")
        metadata["state"] = "closed"
        return {"closed": True, "retained": True}
