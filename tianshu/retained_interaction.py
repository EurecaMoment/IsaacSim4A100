"""Bounded, checkpointed CPU PhysX control of an authored fixed-base joint."""
import math

import numpy as np
from ovphysx import TensorType
from pxr import Gf, Usd, UsdGeom, UsdPhysics

from a100sim.scenes.contracts import CONTROL_SCHEMA
from a100sim.scenes.physics_state import snapshot_physics
from a100sim.scenes.sessions import prim_path
from a100sim.service_queue import integer
from tianshu.physics import ScenePhysics


DT = 1 / 240
CONTROLLER = "ovphysx-single-dof/v1"
FIELDS = set(CONTROL_SCHEMA["required"]) - {"session_id"}


def binding(physics, root, tensor, joint_name):
    view = physics.sim.create_tensor_binding(
        prim_paths=[root], tensor_type=tensor, raise_if_empty=True)
    if (tuple(view.prim_paths) != (root,) or view.shape != (1, 1)
            or tuple(view.dof_names) != (joint_name,) or not view.is_fixed_base):
        raise ValueError("Control requires a fixed-base articulation with exactly the bound DOF")
    return view


def reading(view):
    buffer = np.zeros(view.shape, dtype=np.float32)
    view.read(buffer)
    value = float(buffer.item())
    if not math.isfinite(value):
        raise ValueError("CPU PhysX returned a nonfinite joint state")
    return value


def write(view, value):
    view.write(np.full(view.shape, value, dtype=np.float32))


def measure_bodies(physics):
    bodies = []
    for path in physics.paths:
        view = physics.create_rigid_body_view(path)
        pose = view.get_transforms().numpy()[0]
        velocity = view.get_velocities().numpy()[0]
        if not np.isfinite(pose).all() or not np.isfinite(velocity).all():
            raise ValueError("CPU PhysX returned a nonfinite body state")
        bodies.append({
            "prim_path": path, "position_world_m": pose[:3].tolist(),
            "orientation_xyzw": pose[3:].tolist(),
            "linear_velocity_world_m_s": velocity[:3].tolist(),
            "angular_velocity_world_rad_s": velocity[3:].tolist(),
        })
    return bodies


def step(stage, values, previous):
    if set(values) != FIELDS:
        raise ValueError("Unsupported or missing physics.act fields")
    index = integer(values["step_index"], "step_index", 0, 64)
    expected = integer(values["expected_state_version"], "expected_state_version", 0, 64)
    steps = integer(values["physics_steps"], "physics_steps", 0, 240)
    if (previous is None and (index or expected or steps)
            or previous is not None and (expected != previous["state_version"]
                                         or index != previous["step_index"] + 1 or not steps)):
        raise ValueError("Interaction state or step conflict")
    controller = {key: str(prim_path(values[key])) for key in ("joint_path", "articulation_path", "camera_path")}
    if previous is not None and previous["controller"] != controller:
        raise ValueError("The frozen interaction controller cannot change")
    if UsdGeom.GetStageMetersPerUnit(stage) != 1 or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
        raise ValueError("Control requires an accepted metre-scale Z-up USD stage")
    joint_prim = stage.GetPrimAtPath(controller["joint_path"])
    camera = stage.GetPrimAtPath(controller["camera_path"])
    root = stage.GetPrimAtPath(controller["articulation_path"])
    if not camera or not camera.IsA(UsdGeom.Camera) or UsdGeom.Camera(camera).GetProjectionAttr().Get() != "perspective":
        raise ValueError("Control requires a bound authored perspective camera")
    if not root or not root.HasAPI(UsdPhysics.ArticulationRootAPI):
        raise ValueError("Bound articulation root is missing")
    if not joint_prim or not (joint_prim.IsA(UsdPhysics.PrismaticJoint) or joint_prim.IsA(UsdPhysics.RevoluteJoint)):
        raise ValueError("Bound joint must be a native prismatic or revolute joint")
    linear = joint_prim.IsA(UsdPhysics.PrismaticJoint)
    joint = (UsdPhysics.PrismaticJoint if linear else UsdPhysics.RevoluteJoint)(joint_prim)
    scale = 1. if linear else math.pi / 180
    lower, upper = (joint.GetLowerLimitAttr().Get() * scale, joint.GetUpperLimitAttr().Get() * scale)
    drive = UsdPhysics.DriveAPI(joint_prim, "linear" if linear else "angular")
    axis = joint.GetAxisAttr().Get()
    strengths = [drive.GetStiffnessAttr().Get(), drive.GetMaxForceAttr().Get()] if drive else []
    if (not drive or not joint.GetJointEnabledAttr().Get() or axis not in {"X", "Y", "Z"}
            or not math.isfinite(lower) or not math.isfinite(upper) or lower >= upper
            or any(not math.isfinite(value) or value <= 0 for value in strengths)):
        raise ValueError("Control requires a driven joint with a valid axis and finite physical limits")
    bodies = {str(path) for relation in (joint.GetBody0Rel(), joint.GetBody1Rel())
              for path in relation.GetTargets()}
    filter_paths = {path: stage.GetPrimAtPath(path) for path in bodies}
    cache = UsdGeom.XformCache()
    if (len(bodies) != 2 or not all(filter_paths.values())
            or any(not np.allclose(Gf.Transform(cache.GetLocalToWorldTransform(prim)).GetScale(), [1, 1, 1],
                                   atol=1e-5, rtol=0) for prim in filter_paths.values())):
        raise ValueError("A controlled articulation requires two unscaled authored links")
    if not all(
        any(prim.HasAPI(UsdPhysics.CollisionAPI) and
            UsdPhysics.CollisionAPI(prim).GetCollisionEnabledAttr().Get()
            for prim in Usd.PrimRange(body))
        for body in filter_paths.values()
    ):
        raise ValueError("Both controlled links require authored collision geometry")
    action = values["action"]
    if not isinstance(action, dict) or (
        previous is None and action != {"action": "initialize"}
        or previous is not None and action != {"action": "wait"}
        and not (set(action) == {"action", "target"} and action["action"] == "joint_target")
    ):
        raise ValueError("Choose an initialization, wait or position target action")
    target = action.get("target")
    if action["action"] == "joint_target" and (type(target) not in (int, float) or not lower <= target <= upper):
        raise ValueError("Target is outside the physical joint limits")
    physics = ScenePhysics(stage, contact_paths=sorted(bodies))
    try:
        if set(physics.paths) != bodies:
            raise ValueError("This controller requires that the articulation owns every dynamic body")
        arguments = (physics, controller["articulation_path"])
        name = joint_prim.GetName()
        position = binding(*arguments, TensorType.ARTICULATION_DOF_POSITION, name)
        velocity = binding(*arguments, TensorType.ARTICULATION_DOF_VELOCITY, name)
        drive_target = binding(*arguments, TensorType.ARTICULATION_DOF_POSITION_TARGET, name)
        if previous is not None:
            for view, key in ((position, "position"), (velocity, "velocity"), (drive_target, "target")):
                value = previous["joint"][key]
                write(view, value)
                if not math.isclose(reading(view), value, abs_tol=1e-6):
                    raise ValueError("Could not restore the committed native joint checkpoint")
        if target is not None:
            write(drive_target, target)
        samples = []
        for _ in range(steps):
            physics.step(1, DT)
            samples.append([reading(position), reading(velocity)])
        joint_state = {
            "position": reading(position), "velocity": reading(velocity), "target": reading(drive_target),
            "axis": axis, "unit": "m" if linear else "rad", "limits": [lower, upper],
        }
        measured = measure_bodies(physics)
        observation = {
            "controller_version": CONTROLLER, "controller": controller,
            "state_version": index + 1, "step_index": index, "joint": joint_state,
            "physics_tick": (previous["physics_tick"] if previous else 0) + steps,
            "dt": DT, "device": "cpu", "cpu_fallback": True, "bodies": measured,
            "contacts": physics.read_contacts(), "joint_samples": samples,
        }
        return snapshot_physics(stage, measured), observation
    finally:
        physics.close()


def probe_runtime():
    """Confirm CPU PhysX can advance and read a small genuine articulation."""
    from a100sim.robotics import make_box
    from pxr import Gf

    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(stage, "/World")
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    scene = UsdPhysics.Scene.Define(stage, "/World/Physics")
    scene.CreateGravityMagnitudeAttr(0.)
    for name, height in (("Anchor", .5), ("Panel", 0.)):
        make_box(stage, "/World/" + name, [0., 0., height], [.02, .02, .02], .2)
    base = UsdPhysics.FixedJoint.Define(stage, "/World/Base")
    base.CreateBody1Rel().SetTargets(["/World/Anchor"])
    base.CreateLocalPos0Attr(Gf.Vec3f(0., 0., .5))
    UsdPhysics.ArticulationRootAPI.Apply(base.GetPrim())
    joint = UsdPhysics.PrismaticJoint.Define(stage, "/World/Joint")
    joint.CreateBody0Rel().SetTargets(["/World/Anchor"])
    joint.CreateBody1Rel().SetTargets(["/World/Panel"])
    joint.CreateLocalPos0Attr(Gf.Vec3f(0., 0., -.5))
    joint.CreateAxisAttr("X")
    joint.CreateLowerLimitAttr(0.)
    joint.CreateUpperLimitAttr(.2)
    drive = UsdPhysics.DriveAPI.Apply(joint.GetPrim(), "linear")
    drive.CreateStiffnessAttr(2000.)
    drive.CreateDampingAttr(100.)
    drive.CreateMaxForceAttr(100.)
    UsdGeom.Camera.Define(stage, "/World/Camera")
    common = {"joint_path": "/World/Joint", "articulation_path": "/World/Base", "camera_path": "/World/Camera"}
    _, initial = step(stage, {**common, "step_index": 0, "expected_state_version": 0, "physics_steps": 0,
                              "action": {"action": "initialize"}}, None)
    _, driven = step(stage, {**common, "step_index": 1, "expected_state_version": 1, "physics_steps": 36,
                             "action": {"action": "joint_target", "target": .1}}, initial)
    if not .06 < driven["joint"]["position"] < .12:
        raise RuntimeError("CPU PhysX joint readiness probe did not measure the driven displacement")


if __name__ == "__main__":
    probe_runtime()
