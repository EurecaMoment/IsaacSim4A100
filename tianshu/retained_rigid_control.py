"""Native CPU PhysX force and velocity control for unconstrained rigid bodies."""

from __future__ import annotations

import math
from contextlib import ExitStack
from typing import Any, Iterable

import numpy as np
from ovphysx import TensorType
from ovphysx.api import TensorBinding
from pxr import Usd, UsdGeom, UsdPhysics

from a100sim.scenes.physics_state import snapshot_physics
from a100sim.scenes.sessions import prim_path
from a100sim.service_queue import integer
from tianshu.physics import ScenePhysics
from tianshu.retained_interaction import DT


CONTROLLER = "ovphysx-rigid-body/v1"
FIELDS = {"controller", "camera_path", "step_index", "expected_state_version", "physics_steps", "action"}
LIMIT_CEILINGS = {
    "max_force_n": 10_000,
    "max_linear_velocity_m_s": 100,
    "max_angular_velocity_rad_s": 1000,
}
LINEAR_VELOCITY = "linear_velocity_world_m_s"
ANGULAR_VELOCITY = "angular_velocity_world_rad_s"
BindingPair = tuple[TensorBinding, TensorBinding]


def bounded_vector(value: Any, name: str, limit: float) -> tuple[float, ...]:
    """Validate an SI vector against a Euclidean magnitude limit."""
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(type(component) not in (int, float) or not -limit <= component <= limit for component in value)
            or math.hypot(*value) > limit):
        raise ValueError(f"{name} must be a finite world vector with magnitude at most {limit}")
    return tuple(map(float, value))


def bind_tensor(physics: ScenePhysics, stack: ExitStack, path: str, tensor: TensorType, width: int) -> TensorBinding:
    """Bind an exact native body path and release the view with the stack."""
    view = stack.enter_context(physics.sim.create_tensor_binding(
        prim_paths=[path], tensor_type=tensor, raise_if_empty=True,
    ))
    if tuple(view.prim_paths) != (path,) or view.shape != (1, width):
        raise ValueError(f"CPU PhysX cannot bind a standalone rigid body at {path}")
    return view


def rigid_bindings(
    physics: ScenePhysics, stack: ExitStack, paths: Iterable[str] | None = None,
) -> dict[str, BindingPair]:
    """Open pose and velocity bindings for the selected native bodies."""
    return {
        path: (
            bind_tensor(physics, stack, path, TensorType.RIGID_BODY_POSE, 7),
            bind_tensor(physics, stack, path, TensorType.RIGID_BODY_VELOCITY, 6),
        )
        for path in sorted(physics.paths if paths is None else paths)
    }


def read_tensor(view: TensorBinding) -> np.ndarray:
    """Read one finite body row from PhysX."""
    values = np.empty(view.shape, dtype=np.float32)
    view.read(values)
    if not np.isfinite(values).all():
        raise ValueError("CPU PhysX returned a nonfinite rigid-body state")
    return values[0]


def write_tensor(view: TensorBinding, values: Iterable[float]) -> None:
    """Write one finite body row to PhysX."""
    buffer = np.asarray([list(values)], dtype=np.float32)
    if buffer.shape != view.shape or not np.isfinite(buffer).all():
        raise ValueError("Invalid rigid-body tensor write")
    view.write(buffer)


def measure_body(path: str, bindings: BindingPair) -> dict[str, Any]:
    """Read one body's world pose and SI velocities."""
    pose, velocity = map(read_tensor, bindings)
    return {
        "prim_path": path,
        "position_world_m": pose[:3].tolist(),
        "orientation_xyzw": pose[3:].tolist(),
        LINEAR_VELOCITY: velocity[:3].tolist(),
        ANGULAR_VELOCITY: velocity[3:].tolist(),
    }


def measure_rigid(bindings: dict[str, BindingPair]) -> list[dict[str, Any]]:
    """Read the full rigid checkpoint in binding order."""
    return [measure_body(path, pair) for path, pair in bindings.items()]


def restore_rigid(bindings: dict[str, BindingPair], bodies: list[dict[str, Any]]) -> None:
    """Restore and verify the committed poses and velocities through native bindings."""
    by_path = {body["prim_path"]: body for body in bodies}
    if len(bodies) != len(by_path) or by_path.keys() != bindings.keys():
        raise ValueError("The rigid-body set differs from the committed checkpoint")
    for path, (pose, velocity) in bindings.items():
        body = by_path[path]
        transform = [*body["position_world_m"], *body["orientation_xyzw"]]
        speed = [*body[LINEAR_VELOCITY], *body[ANGULAR_VELOCITY]]
        write_tensor(pose, transform)
        write_tensor(velocity, speed)
        if (not np.allclose(read_tensor(pose), transform, rtol=0, atol=1e-6)
                or not np.allclose(read_tensor(velocity), speed, rtol=0, atol=1e-6)):
            raise ValueError(f"Could not restore the committed native rigid-body checkpoint for {path}")


def validate_controller(stage: Usd.Stage, config: Any, camera_path: Any) -> dict[str, Any]:
    """Freeze the controlled body, camera, and limits for an unconstrained scene."""
    if (not isinstance(config, dict) or config.keys() != {"kind", "body_path", "limits"}
            or config["kind"] != "rigid_body"):
        raise ValueError("Invalid rigid-body controller configuration")
    limits = config["limits"]
    if not isinstance(limits, dict) or limits.keys() != LIMIT_CEILINGS.keys():
        raise ValueError("Rigid-body controller requires force, linear velocity and angular velocity limits")
    for name, ceiling in LIMIT_CEILINGS.items():
        if type(limits[name]) not in (int, float) or not 0 < limits[name] <= ceiling:
            raise ValueError(f"{name} must be positive and at most {ceiling}")
    path = str(prim_path(config["body_path"]))
    camera_path = str(prim_path(camera_path))
    camera = UsdGeom.Camera.Get(stage, camera_path)
    if not camera or camera.GetProjectionAttr().Get() != UsdGeom.Tokens.perspective:
        raise ValueError("Control requires a bound authored perspective camera")
    body = stage.GetPrimAtPath(path)
    rigid_body = UsdPhysics.RigidBodyAPI(body)
    if not rigid_body or not rigid_body.GetRigidBodyEnabledAttr().Get():
        raise ValueError("Control requires an enabled authored dynamic rigid body")
    if not any(prim.HasAPI(UsdPhysics.CollisionAPI) and UsdPhysics.CollisionAPI(prim).GetCollisionEnabledAttr().Get()
               for prim in Usd.PrimRange(body)):
        raise ValueError("The controlled rigid body requires authored collision geometry")
    for prim in stage.Traverse():
        if prim.HasAPI(UsdPhysics.ArticulationRootAPI) or (
            prim.IsA(UsdPhysics.Joint) and UsdPhysics.Joint(prim).GetJointEnabledAttr().Get()
        ):
            raise ValueError("Rigid-body control requires a scene without enabled joints or articulations")
        if prim.HasAPI(UsdPhysics.RigidBodyAPI):
            rigid = UsdPhysics.RigidBodyAPI(prim)
            if rigid.GetRigidBodyEnabledAttr().Get() and rigid.GetKinematicEnabledAttr().Get():
                raise ValueError("Rigid-body control requires an independently simulated dynamic body set")
    return {"kind": "rigid_body", "body_path": path, "limits": dict(limits), "camera_path": camera_path}


def parse_action(action: Any, limits: dict[str, float], initializing: bool) -> tuple[str, tuple[float, ...]]:
    """Validate the action and normalize its native write payload."""
    if initializing and action == {"action": "initialize"}:
        return "initialize", ()
    if not initializing and isinstance(action, dict):
        if action == {"action": "wait"}:
            return "wait", ()
        if action.keys() == {"action", "force_world_n"} and action["action"] == "apply_force":
            return "apply_force", bounded_vector(action["force_world_n"], "force_world_n", limits["max_force_n"])
        if action.keys() == {"action", LINEAR_VELOCITY, ANGULAR_VELOCITY} and action["action"] == "set_velocity":
            linear = bounded_vector(action[LINEAR_VELOCITY], LINEAR_VELOCITY, limits["max_linear_velocity_m_s"])
            angular = bounded_vector(action[ANGULAR_VELOCITY], ANGULAR_VELOCITY, limits["max_angular_velocity_rad_s"])
            return "set_velocity", linear + angular
    raise ValueError("Choose initialization, wait, apply_force or set_velocity for the rigid-body controller")


def step(stage: Usd.Stage, values: dict[str, Any], previous: dict[str, Any] | None) -> tuple[Usd.Stage, dict[str, Any]]:
    """Resume a retained rigid checkpoint and collect native observations."""
    if values.keys() != FIELDS:
        raise ValueError("Unsupported or missing rigid physics.act fields")
    index = integer(values["step_index"], "step_index", 0, 64)
    expected = integer(values["expected_state_version"], "expected_state_version", 0, 64)
    steps = integer(values["physics_steps"], "physics_steps", 0, 240)
    if (previous is None and (index or expected or steps)
            or previous is not None and (expected != previous["state_version"]
                                         or index != previous["step_index"] + 1 or not steps)):
        raise ValueError("Interaction state or step conflict")
    if UsdGeom.GetStageMetersPerUnit(stage) != 1 or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z:
        raise ValueError("Control requires an accepted metre-scale Z-up USD stage")
    controller = validate_controller(stage, values["controller"], values["camera_path"])
    if previous is not None and (previous["controller_version"] != CONTROLLER or previous["controller"] != controller):
        raise ValueError("The frozen interaction controller cannot change")
    action, target = parse_action(values["action"], controller["limits"], previous is None)
    path = controller["body_path"]
    physics = ScenePhysics(stage, contact_paths=[path])
    try:
        with ExitStack() as stack:
            bindings = rigid_bindings(physics, stack)
            if previous is not None:
                restore_rigid(bindings, previous["bodies"])
            if action == "set_velocity":
                write_tensor(bindings[path][1], target)
            force = None
            if action == "apply_force":
                force = bind_tensor(physics, stack, path, TensorType.RIGID_BODY_FORCE, 3)
            samples = []
            for _ in range(steps):
                if force is not None:
                    write_tensor(force, target)
                physics.step(1, DT)
                samples.append(measure_body(path, bindings[path]))
            measured = measure_rigid(bindings)
            observation = {
                "controller_version": CONTROLLER, "controller": controller,
                "state_version": index + 1, "step_index": index,
                "physics_tick": (previous["physics_tick"] if previous else 0) + steps,
                "dt": DT, "device": "cpu", "cpu_fallback": True, "bodies": measured,
                "contacts": physics.read_contacts(), "body_samples": samples,
            }
            return snapshot_physics(stage, measured), observation
    finally:
        physics.close()



def probe_runtime() -> None:
    """Verify force, velocity, and checkpoint restore on the installed CPU runtime."""
    from a100sim.robotics import make_box

    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(stage, "/World")
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdPhysics.Scene.Define(stage, "/World/Physics").CreateGravityMagnitudeAttr(0)
    body_path = "/World/Body"
    make_box(stage, body_path, [0, 0, 0], [.1, .1, .1], 2)
    UsdGeom.Camera.Define(stage, "/World/Camera")
    common = {
        "controller": {
            "kind": "rigid_body", "body_path": body_path,
            "limits": {"max_force_n": 10, "max_linear_velocity_m_s": 4, "max_angular_velocity_rad_s": 8},
        },
        "camera_path": "/World/Camera",
    }
    _, initial = step(stage, {
        **common, "step_index": 0, "expected_state_version": 0, "physics_steps": 0,
        "action": {"action": "initialize"},
    }, None)
    _, forced = step(stage, {
        **common, "step_index": 1, "expected_state_version": 1, "physics_steps": 24,
        "action": {"action": "apply_force", "force_world_n": [6, 0, 0]},
    }, initial)
    if not math.isclose(forced["bodies"][0][LINEAR_VELOCITY][0], 0.3, abs_tol=.002):
        raise RuntimeError("CPU PhysX rigid readiness probe did not measure the expected applied force")
    # Start with the original stage so both the measured initial pose and the
    # nonzero velocity in the next observation depend on checkpoint restore.
    _, resumed = step(stage, {
        **common, "step_index": 2, "expected_state_version": 2, "physics_steps": 12,
        "action": {"action": "wait"},
    }, forced)
    previous, current = forced["bodies"][0], resumed["bodies"][0]
    displacement = current["position_world_m"][0] - previous["position_world_m"][0]
    if not math.isclose(displacement, 0.015, abs_tol=.002):
        raise RuntimeError("CPU PhysX rigid readiness probe did not resume the measured checkpoint")
    _, driven = step(stage, {
        **common, "step_index": 3, "expected_state_version": 3, "physics_steps": 12,
        "action": {"action": "set_velocity", LINEAR_VELOCITY: [0, 2, 0], ANGULAR_VELOCITY: [0, 0, 2]},
    }, resumed)
    measured = driven["bodies"][0]
    if (not math.isclose(measured[LINEAR_VELOCITY][1], 2.0, abs_tol=.002)
            or not math.isclose(measured[ANGULAR_VELOCITY][2], 2.0, abs_tol=.01)
            or abs(measured["orientation_xyzw"][2]) <= .04):
        raise RuntimeError("CPU PhysX rigid readiness probe did not measure the requested velocity")


if __name__ == "__main__":
    probe_runtime()

