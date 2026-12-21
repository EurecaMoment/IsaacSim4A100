"""Checkpoint a contact-gated, breakable CPU PhysX suction gripper."""

from __future__ import annotations

from typing import Any

import numpy as np
from ovphysx.types import SimObjectType
from pxr import Gf, Usd, UsdGeom, UsdPhysics

from a100sim.scenes.physics_state import snapshot_physics, validate_retained_poses
from a100sim.scenes.sessions import prim_path
from a100sim.service_queue import integer
from tianshu.physics import ScenePhysics
from tianshu.retained_interaction import DT, measure_bodies, binding, reading, write
from ovphysx import TensorType


CONTROLLER = "ovphysx-contact-gripper/v1"
JOINT_CONTROLLER = "ovphysx-contact-gripper-joint/v1"
MULTI_CONTROLLER = "ovphysx-multi-room-gripper/v1"
MULTI_KIND = "multi_gripper"
MULTI_FIELDS = {"kind", "gripper_path", "objects", "rooms", "doors", "initial_room"}
BOX = ("min_world_m", "max_world_m")


class BlockedMotion(ValueError):
    """The submitted move could not traverse the physical route."""


def _bounds(region):
    lower, upper = (_vector(region[key]) for key in BOX)
    if np.any(lower >= upper):
        raise ValueError("Room and doorway bounds must have positive extent")
    return lower, upper


def _inside(position, bounds):
    lower, upper = bounds
    return bool(np.all(position >= lower - 1e-6) and np.all(position <= upper + 1e-6))


def _door_crossing(start, target, bounds):
    first, last = 0., 1.
    for origin, delta, lower, upper in zip(start, target - start, *bounds, strict=True):
        if abs(delta) < 1e-9:
            if not lower <= origin <= upper:
                return False
        else:
            enter, leave = sorted(((lower - origin) / delta, (upper - origin) / delta))
            first, last = max(first, enter), min(last, leave)
    return first <= last


def _room_move(controller, previous_room, room, start, target):
    rooms = controller["rooms"]
    if not _inside(start, _bounds(rooms[previous_room])) or not _inside(target, _bounds(rooms[room])):
        raise BlockedMotion("Gripper is outside the declared navigable room bounds")
    if room != previous_room:
        for door in controller["doors"]:
            if set(door["rooms"]) != {room, previous_room}:
                continue
            bounds = _bounds(door)
            if (all(_inside(point, _bounds(rooms[name])) for point in bounds for name in (room, previous_room))
                    and _door_crossing(start, target, bounds)):
                return
        raise BlockedMotion("Cross-room movement must pass through an authored doorway")


def _check_motion_contacts(contacts, gripper_path, held_path):
    pairs = [(gripper_path, held_path)]
    if held_path:
        pairs.append((held_path, gripper_path))
    if any(point["other_prim_path"] != linked and point["separation_m"] < -.004
           for path, linked in pairs for point in contacts.get(path, ())):
        raise BlockedMotion("Native colliders obstruct the gripper or the carried object")

LATCH_PATH = "/BenchForgeGraspConstraint"
MAX_SPEED_M_S = 0.75
BREAK_FORCE_N = 100.0
BREAK_TORQUE_N_M = 10.0
FIELDS = {"controller", "camera_path", "step_index", "expected_state_version", "physics_steps", "action"}
CONFIG_FIELDS = {"kind", "gripper_path", "object_path", "workspace_min_world_m", "workspace_max_world_m"}


def _vector(value: Any) -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3 or any(type(axis) not in (int, float) for axis in value):
        raise ValueError("Expected three finite world coordinates")
    if not all(-1e4 <= axis <= 1e4 for axis in value):
        raise ValueError("Expected world coordinates within the supported metre range")
    return np.asarray(value, dtype=float)


def _validate_stage(stage: Usd.Stage, config: dict, camera_path: str) -> list[str]:
    if UsdGeom.GetStageMetersPerUnit(stage) != 1 or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
        raise ValueError("Gripper control requires an accepted metre-scale Z-up stage")
    multi = config["kind"] == MULTI_KIND
    cameras = [room["camera_path"] for room in config["rooms"].values()] if multi else [camera_path]
    for path in cameras:
        camera = UsdGeom.Camera.Get(stage, str(prim_path(path)))
        if not camera or camera.GetProjectionAttr().Get() != "perspective":
            raise ValueError("Gripper control requires authored perspective cameras")
    objects = list(config["objects"].values()) if multi else [config["object_path"]]
    paths = [config["gripper_path"], *objects]
    if len(set(paths + cameras)) != len(paths + cameras):
        raise ValueError("Gripper, objects and cameras must have distinct prims")
    cache = UsdGeom.XformCache()
    for index, path in enumerate(paths):
        is_gripper = index == 0
        body = stage.GetPrimAtPath(path)
        rigid = UsdPhysics.RigidBodyAPI(body) if body else None
        if (not rigid or not rigid.GetRigidBodyEnabledAttr().Get()
                or rigid.GetKinematicEnabledAttr().Get() != is_gripper):
            raise ValueError("Gripper control requires a kinematic gripper and a separate dynamic object")
        if not any(p.HasAPI(UsdPhysics.CollisionAPI) and UsdPhysics.CollisionAPI(p).GetCollisionEnabledAttr().Get()
                   for p in Usd.PrimRange(body)):
            raise ValueError("Both gripper and object require authored collision geometry")
        scale = Gf.Transform(cache.GetLocalToWorldTransform(body)).GetScale()
        if not np.allclose(scale, [1, 1, 1], atol=1e-5, rtol=0):
            raise ValueError("Gripper and object rigid body frames must be unscaled")
    return paths



def _joint_views(physics, stage, config, previous):
    fields = {"object_id", "joint_id", "joint_path", "articulation_path", "unit", "limits"}
    if not isinstance(config, dict) or set(config) != fields:
        raise ValueError("The gripper joint requires its frozen public IDs, prims, unit and limits")
    joint_path = str(prim_path(config["joint_path"]))
    root = str(prim_path(config["articulation_path"]))
    prim = stage.GetPrimAtPath(joint_path)
    articulation = stage.GetPrimAtPath(root)
    if (not prim or not articulation or not articulation.HasAPI(UsdPhysics.ArticulationRootAPI)
            or not (prim.IsA(UsdPhysics.PrismaticJoint) or prim.IsA(UsdPhysics.RevoluteJoint))):
        raise ValueError("The gripper joint must bind one authored fixed-base driven articulation")
    linear = prim.IsA(UsdPhysics.PrismaticJoint)
    joint = (UsdPhysics.PrismaticJoint if linear else UsdPhysics.RevoluteJoint)(prim)
    drive = UsdPhysics.DriveAPI(prim, "linear" if linear else "angular")
    factor = 1. if linear else np.pi / 180
    limits = [joint.GetLowerLimitAttr().Get() * factor, joint.GetUpperLimitAttr().Get() * factor]
    requested = config["limits"]
    if (not joint.GetJointEnabledAttr().Get() or not drive
            or not isinstance(requested, list) or len(requested) != 2
            or not np.isfinite(limits).all() or not np.isfinite(requested).all()
            or not limits[0] <= requested[0] < requested[1] <= limits[1]
            or config["unit"] != ("m" if linear else "rad")
            or any(not np.isfinite(value) or value <= 0
                   for value in (drive.GetStiffnessAttr().Get(), drive.GetMaxForceAttr().Get()))):
        raise ValueError("The frozen joint limits and units must match the native driven joint")
    bodies = {str(path) for relation in (joint.GetBody0Rel(), joint.GetBody1Rel())
              for path in relation.GetTargets()}
    cache = UsdGeom.XformCache()
    if (len(bodies) != 2 or any(not stage.GetPrimAtPath(path) for path in bodies)
            or any(not np.allclose(Gf.Transform(cache.GetLocalToWorldTransform(
                stage.GetPrimAtPath(path))).GetScale(), [1, 1, 1], atol=1e-5, rtol=0) for path in bodies)
            or not all(any(p.HasAPI(UsdPhysics.CollisionAPI)
                           and UsdPhysics.CollisionAPI(p).GetCollisionEnabledAttr().Get()
                           for p in Usd.PrimRange(stage.GetPrimAtPath(path))) for path in bodies)):
        raise ValueError("The controlled lid needs two unscaled authored colliding links")
    name = prim.GetName()
    views = [binding(physics, root, tensor, name) for tensor in (
        TensorType.ARTICULATION_DOF_POSITION, TensorType.ARTICULATION_DOF_VELOCITY,
        TensorType.ARTICULATION_DOF_POSITION_TARGET)]
    if previous is not None:
        for view, key in zip(views, ("position", "velocity", "target"), strict=True):
            write(view, previous[key])
            if not np.isclose(reading(view), previous[key], atol=1e-6, rtol=0):
                raise ValueError("Could not restore the committed gripper joint checkpoint")
    return views, {"unit": config["unit"], "limits": limits, "axis": joint.GetAxisAttr().Get()}


def _joint_reading(views, metadata):
    return {**metadata, **{key: reading(view)
                          for key, view in zip(("position", "velocity", "target"), views, strict=True)}}


def _quaternion(values: list[float]) -> Gf.Quatd:
    return Gf.Quatd(values[3], Gf.Vec3d(*values[:3])).GetNormalized()


def _grasp_anchor(gripper: dict, obj: dict, contact: dict) -> dict:
    point = np.asarray(contact["position_world_m"])
    gripper_rotation = _quaternion(gripper["orientation_xyzw"])
    object_rotation = _quaternion(obj["orientation_xyzw"])
    frame_rotation = gripper_rotation.GetInverse() * object_rotation
    local_positions = [list(rotation.GetInverse().Transform(Gf.Vec3d(*(point - body["position_world_m"]))))
                       for body, rotation in ((gripper, gripper_rotation), (obj, object_rotation))]
    return {
        "local_position_0_m": local_positions[0],
        "local_position_1_m": local_positions[1],
        "local_orientation_0_xyzw": [*frame_rotation.GetImaginary(), frame_rotation.GetReal()],
        "break_force_n": BREAK_FORCE_N,
        "break_torque_n_m": BREAK_TORQUE_N_M,
    }


def _add_latch(stage: Usd.Stage, paths: list[str], anchor: dict) -> None:
    joint = UsdPhysics.FixedJoint.Define(stage, LATCH_PATH)
    joint.CreateBody0Rel().SetTargets([paths[0]])
    joint.CreateBody1Rel().SetTargets([paths[1]])
    joint.CreateLocalPos0Attr(Gf.Vec3f(*anchor["local_position_0_m"]))
    joint.CreateLocalPos1Attr(Gf.Vec3f(*anchor["local_position_1_m"]))
    rotation = anchor["local_orientation_0_xyzw"]
    joint.CreateLocalRot0Attr(Gf.Quatf(rotation[3], Gf.Vec3f(*rotation[:3])))
    joint.CreateCollisionEnabledAttr(False)
    joint.CreateBreakForceAttr(BREAK_FORCE_N)
    joint.CreateBreakTorqueAttr(BREAK_TORQUE_N_M)


def _verify_anchor(gripper: dict, obj: dict, anchor: dict) -> None:
    rotation_0 = _quaternion(gripper["orientation_xyzw"])
    rotation_1 = _quaternion(obj["orientation_xyzw"])
    frame = rotation_0 * _quaternion(anchor["local_orientation_0_xyzw"])
    world = [
        np.asarray(body["position_world_m"]) + rotation.Transform(Gf.Vec3d(*anchor[f"local_position_{i}_m"]))
        for i, (body, rotation) in enumerate(((gripper, rotation_0), (obj, rotation_1)))
    ]
    if np.linalg.norm(world[0] - world[1]) > .005 or abs((frame.GetInverse() * rotation_1).GetReal()) < .999:
        raise ValueError("Native gripper constraint could not maintain the grasp")


def _set_target(physics: ScenePhysics, path: str, position: np.ndarray) -> None:
    with physics.sim.write_sync(SimObjectType.RIGID_BODY, "kinematicTargetPosition", pattern=path) as session:
        groups = session.groups
        if len(groups) != 1 or groups[0].prim_count != 1 or len(groups[0].tensors) != 1:
            raise ValueError("Could not bind native kinematic gripper target")
        groups[0].tensors[0].assign(np.asarray([position], dtype=np.float32))
        session.commit_sync(groups[0])


def _check_restore(measured: list[dict], previous: dict, stage: Usd.Stage, object_paths: list[str]) -> None:
    validate_retained_poses(stage, previous["bodies"])
    expected = {body["prim_path"]: body for body in previous["bodies"]}
    for body in measured:
        original = expected[body["prim_path"]]
        if not np.allclose(body["position_world_m"], original["position_world_m"], atol=1e-5, rtol=0):
            raise ValueError("Could not restore committed native gripper poses")
        if abs(np.dot(body["orientation_xyzw"], original["orientation_xyzw"])) < 1 - 1e-6:
            raise ValueError("Could not restore committed native gripper orientations")
        if body["prim_path"] in object_paths and any(
            not np.allclose(body[key], original[key], atol=1e-5, rtol=0)
            for key in ("linear_velocity_world_m_s", "angular_velocity_world_rad_s")
        ):
            raise ValueError("Could not restore committed native object velocities")


def step(stage: Usd.Stage, values: dict, previous: dict | None) -> tuple[Usd.Stage, dict]:
    """Advance a request, committing a stationary checkpoint if motion is obstructed."""
    try:
        return _step(stage, values, previous)
    except BlockedMotion:
        snapshot, observation = _step(stage, {**values, "action": {"action": "wait"}}, previous)
        observation["motion_blocked"] = True
        return snapshot, observation


def _step(stage: Usd.Stage, values: dict, previous: dict | None) -> tuple[Usd.Stage, dict]:
    if set(values) != FIELDS:
        raise ValueError("Unsupported or missing gripper physics.act fields")
    index = integer(values["step_index"], "step_index", 0, 64)
    expected = integer(values["expected_state_version"], "expected_state_version", 0, 64)
    steps = integer(values["physics_steps"], "physics_steps", 0, 240)
    if (previous is None and (index or expected or steps)
            or previous is not None and (expected != previous["state_version"]
                                         or index != previous["step_index"] + 1 or not steps)):
        raise ValueError("Interaction state or step conflict")
    controller = values["controller"]
    multi = isinstance(controller, dict) and controller.get("kind") == MULTI_KIND
    joint_control = isinstance(controller, dict) and controller.get("kind") == "gripper_joint"
    expected_fields = MULTI_FIELDS if multi else CONFIG_FIELDS | ({"joint"} if joint_control else set())
    if (not isinstance(controller, dict) or set(controller) != expected_fields
            or controller["kind"] not in ("gripper", "gripper_joint", MULTI_KIND)):
        raise ValueError("Unsupported or missing gripper controller fields")
    path_keys = ("gripper_path",) if multi else ("gripper_path", "object_path")
    controller = {**controller, **{key: str(prim_path(controller[key])) for key in path_keys}}
    camera_path = str(prim_path(values["camera_path"]))
    if multi:
        rooms, objects = controller["rooms"], controller["objects"]
        if (not isinstance(rooms, dict) or not 2 <= len(rooms) <= 32
                or not isinstance(objects, dict) or not 2 <= len(objects) <= 32
                or camera_path != rooms[controller["initial_room"]]["camera_path"]):
            raise ValueError("Expected a complete multi-room gripper controller")
        controller["objects"] = {key: str(prim_path(path)) for key, path in objects.items()}
        previous_room = previous["room"] if previous else controller["initial_room"]
    else:
        if previous is not None and previous["camera_path"] != camera_path:
            raise ValueError("The frozen interaction camera cannot change")
        lower = _vector(controller["workspace_min_world_m"])
        upper = _vector(controller["workspace_max_world_m"])
        if np.any(lower >= upper) or np.any(upper - lower > 5):
            raise ValueError("Gripper workspace must have finite positive extents up to 5 m")
    if previous is not None and previous["controller"] != controller:
        raise ValueError("The frozen interaction controller cannot change")
    paths = _validate_stage(stage, controller, camera_path)
    gripper_path = paths[0]
    action = values["action"]
    name = action.get("action") if isinstance(action, dict) else None
    if previous is None:
        if action != {"action": "initialize"}:
            raise ValueError("Initialize the gripper controller at step zero")
    elif not (
        name in ("release", "wait") and set(action) == {"action"}
        or name == "grasp" and set(action) == ({"action", "object"} if multi else {"action"})
        or name == "move" and set(action) == ({"action", "target_position_world_m", "room"}
                                              if multi else {"action", "target_position_world_m"})
        or joint_control and name == "joint_target" and set(action) == {"action", "target"}
    ):
        raise ValueError("Choose a grasp, move, release or wait action")
    anchor = previous["gripper"]["constraint"] if previous is not None else None
    grasp_contact = previous["gripper"]["grasp_contact"] if anchor else None
    if multi:
        held_path = previous["gripper"]["held_object_path"] if anchor else None
        object_path = controller["objects"][action["object"]] if name == "grasp" else held_path
        room = action.get("room", previous_room)
        camera_path = controller["rooms"][room]["camera_path"]
    else:
        object_path = paths[1]
        held_path = object_path if anchor else None
    latch_paths = [gripper_path, object_path]
    if (name == "grasp" and (anchor or steps < 2)) or (name == "release" and not anchor):
        raise ValueError("Grasp requires a free gripper and two ticks, release requires an active grasp")
    latch = stage.GetPrimAtPath(LATCH_PATH)
    if (bool(latch) != bool(anchor) or
            (anchor and list(map(str, UsdPhysics.FixedJoint(latch).GetBody1Rel().GetTargets())) != [object_path])):
        raise ValueError("Retained USD grasp does not match its checkpoint")
    physics_stage = Usd.Stage.Open(stage.Flatten())
    if anchor:
        physics_stage.RemovePrim(LATCH_PATH)
        if name == "release":
            anchor = grasp_contact = held_path = None
        else:
            _add_latch(physics_stage, latch_paths, anchor)
    physics = ScenePhysics(physics_stage, contact_paths=paths)
    try:
        if not set(paths) <= set(physics.paths):
            raise ValueError("The controlled gripper or object is absent from the native scene")
        joint_views = joint_metadata = None
        if joint_control:
            joint_views, joint_metadata = _joint_views(
                physics, physics_stage, controller["joint"], previous["joint"] if previous else None)
            if name == "joint_target":
                target = action["target"]
                limits = controller["joint"]["limits"]
                if type(target) not in (int, float) or not limits[0] <= target <= limits[1]:
                    raise ValueError("Joint target exceeds the frozen native limits")
                write(joint_views[2], target)
        measured = measure_bodies(physics)
        if previous is not None:
            _check_restore(measured, previous, stage, paths[1:])
        gripper = next(body for body in measured if body["prim_path"] == gripper_path)
        start = np.asarray(gripper["position_world_m"])
        target = _vector(action["target_position_world_m"]) if name == "move" else start
        if multi:
            if name == "move":
                _room_move(controller, previous_room, room, start, target)
            elif not _inside(start, _bounds(controller["rooms"][room])):
                raise ValueError("Committed gripper is outside its room")
        elif not all(_inside(point, (lower, upper)) for point in (start, target)):
            raise ValueError("Gripper motion exceeds the frozen workspace")
        if name == "move" and (steps < 2 or np.linalg.norm(target - start) > MAX_SPEED_M_S * DT * (steps - 1)):
            raise ValueError("Gripper motion exceeds the allowed speed for the requested tick count")
        tick = previous["physics_tick"] if previous else 0
        samples = []
        joint_samples = []
        for offset in range(1, steps + 1):
            if name == "move":
                point = start + (target - start) * min(1, offset / (steps - 1))
                _set_target(physics, gripper_path, point)
            physics.step(1, DT)
            measured = measure_bodies(physics)
            if joint_control:
                joint_samples.append([reading(joint_views[0]), reading(joint_views[1])])
            by_path = {body["prim_path"]: body for body in measured}
            gripper, obj = by_path[gripper_path], by_path.get(object_path)
            if name == "move" and not np.allclose(gripper["position_world_m"], point, atol=1e-5, rtol=0):
                raise ValueError("Native gripper failed to reach its commanded incremental target")
            if multi and name == "move":
                _check_motion_contacts(physics.read_contacts(), gripper_path, held_path)
            if anchor:
                _verify_anchor(gripper, obj, anchor)
            if multi:
                samples.append({
                    "physics_tick": tick + offset,
                    "held_object_path": held_path,
                    "objects": {path: {key: by_path[path][key] for key in (
                        "position_world_m", "linear_velocity_world_m_s")} for path in paths[1:]},
                })
            else:
                samples.append({
                    "physics_tick": tick + offset,
                    "holding": anchor is not None,
                    "gripper_position_world_m": gripper["position_world_m"],
                    "object_position_world_m": obj["position_world_m"],
                    "object_linear_velocity_world_m_s": obj["linear_velocity_world_m_s"],
                })
            if name == "grasp" and offset == 1:
                # The contact comes from the unconstrained native solve.
                contacts = physics.read_contacts().get(gripper_path, [])
                grasp_contact = next((row for row in contacts if row["other_prim_path"] == object_path
                                      and abs(row["separation_m"]) <= .015), None)
                if grasp_contact is None:
                    continue
                anchor = _grasp_anchor(gripper, obj, grasp_contact)
                physics_stage = snapshot_physics(physics_stage, measured)
                _add_latch(physics_stage, latch_paths, anchor)
                held_path = object_path
                joint_checkpoint = _joint_reading(joint_views, joint_metadata) if joint_control else None
                physics.close()
                physics = ScenePhysics(physics_stage, contact_paths=paths)
                if joint_control:
                    joint_views, joint_metadata = _joint_views(
                        physics, physics_stage, controller["joint"], joint_checkpoint)
        observation = {
            "controller_version": (MULTI_CONTROLLER if multi else JOINT_CONTROLLER if joint_control else CONTROLLER),
            "controller": controller, "camera_path": camera_path,
            "state_version": index + 1, "step_index": index, "physics_tick": tick + steps,
            "dt": DT, "device": "cpu", "cpu_fallback": True, "bodies": measured,
            "contacts": physics.read_contacts(),
            "gripper": {"holding": anchor is not None, "constraint": anchor, "grasp_contact": grasp_contact},
        }
        if joint_control:
            observation.update(joint=_joint_reading(joint_views, joint_metadata), joint_samples=joint_samples)
        if multi:
            observation.update(room=room, motion_blocked=False, object_samples=samples)
            observation["gripper"]["held_object_path"] = held_path
        else:
            observation["gripper_samples"] = samples
        return snapshot_physics(physics_stage, measured), observation
    finally:
        physics.close()

def probe_runtime(*, with_joint=False) -> None:
    """Exercise native contact, kinematic motion, and release before advertising support."""
    from a100sim.robotics import make_box

    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(stage, "/World")
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    scene = UsdPhysics.Scene.Define(stage, "/World/Physics")
    scene.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
    scene.CreateGravityMagnitudeAttr(9.81)
    make_box(stage, "/World/Floor", [0., 0., -.025], [1., 1., .05])
    make_box(stage, "/World/Object", [0., 0., .03], [.06, .06, .06], .08)
    gripper = make_box(stage, "/World/Gripper", [0., 0., .07], [.04, .04, .02], .05)
    UsdPhysics.RigidBodyAPI(gripper).CreateKinematicEnabledAttr(True)
    UsdGeom.Camera.Define(stage, "/World/Camera")
    config = {
        "kind": "gripper", "gripper_path": "/World/Gripper", "object_path": "/World/Object",
        "workspace_min_world_m": [-.2, -.2, .05], "workspace_max_world_m": [.2, .2, .4],
    }
    if with_joint:
        for name, height in (("Anchor", .5), ("Panel", 0.)):
            make_box(stage, "/World/" + name, [.3, .3, height], [.02, .02, .02], .2)
        base = UsdPhysics.FixedJoint.Define(stage, "/World/Base")
        base.CreateBody1Rel().SetTargets(["/World/Anchor"])
        base.CreateLocalPos0Attr(Gf.Vec3f(.3, .3, .5))
        UsdPhysics.ArticulationRootAPI.Apply(base.GetPrim())
        joint = UsdPhysics.PrismaticJoint.Define(stage, "/World/Lid")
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
        config.update(kind="gripper_joint", joint={
            "object_id": "container", "joint_id": "lid",
            "joint_path": "/World/Lid", "articulation_path": "/World/Base",
            "unit": "m", "limits": [0., .2],
        })
    plan = [
        ({"action": "initialize"}, 0),
        ({"action": "grasp"}, 12),
        ({"action": "move", "target_position_world_m": [0., 0., .17]}, 40),
        ({"action": "release"}, 48),
    ]
    if with_joint:
        plan.insert(1, ({"action": "joint_target", "target": .1}, 36))
        plan[3] = ({"action": "move", "target_position_world_m": [.06, 0., .17]}, 40)
        plan.append(({"action": "joint_target", "target": 0.}, 48))
    observation = None
    for index, (action, ticks) in enumerate(plan):
        stage, observation = step(stage, {
            "controller": config, "camera_path": "/World/Camera", "step_index": index,
            "expected_state_version": index, "physics_steps": ticks, "action": action,
        }, observation)
        grip_index = index - int(with_joint)
        if grip_index in (1, 2) and not observation["gripper"]["holding"]:
            raise RuntimeError("CPU PhysX gripper readiness probe did not maintain a native grasp")
        if grip_index in (2, 3):
            height = observation["gripper_samples"][-1]["object_position_world_m"][2]
            if grip_index == 2 and not .12 <= height <= .14 or grip_index == 3 and not .025 <= height <= .04:
                raise RuntimeError("CPU PhysX gripper readiness probe did not measure lift and gravity-driven drop")
        if with_joint and action["action"] == "joint_target":
            position = observation["joint"]["position"]
            if action["target"] == .1 and not .06 < position < .12 or action["target"] == 0. and abs(position) > .02:
                raise RuntimeError("Combined CPU PhysX controller did not restore and drive the native lid")


if __name__ == "__main__":
    probe_runtime()

