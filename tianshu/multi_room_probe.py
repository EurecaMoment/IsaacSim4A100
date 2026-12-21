"""Verify multi-object checkpoints and doorway crossings with native CPU PhysX."""

from pxr import Gf, Usd, UsdGeom, UsdPhysics

from a100sim.robotics import make_box
from tianshu.retained_gripper_control import step


def fixture():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(stage, "/World")
    UsdGeom.Xform.Define(stage, "/World/Scene")
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    scene = UsdPhysics.Scene.Define(stage, "/World/Physics")
    scene.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
    scene.CreateGravityMagnitudeAttr(9.81)
    root = "/World/Scene/"
    make_box(stage, root + "Floor", [0., 0., -.025], [1., 1., .05])
    for name, side in (("WallA", -.32), ("WallB", .32)):
        make_box(stage, root + name, [0., side, .2], [.03, .46, .4])
    make_box(stage, root + "ObjectA", [-.12, 0., .03], [.06, .06, .06], .08)
    make_box(stage, root + "ObjectB", [.15, .03, .03], [.06, .06, .06], .08)
    gripper = make_box(stage, root + "Gripper", [-.12, 0., .07], [.04, .04, .02], .05)
    UsdPhysics.RigidBodyAPI(gripper).CreateKinematicEnabledAttr(True)
    rooms = {}
    for name, low, high in (("left", -.4, .03), ("right", -.03, .4)):
        path = root + name + "Camera"
        UsdGeom.Camera.Define(stage, path)
        rooms[name] = {"camera_path": path, "min_world_m": [low, -.2, 0.],
                       "max_world_m": [high, .2, .4]}
    control = {
        "kind": "multi_gripper", "gripper_path": root + "Gripper",
        "objects": {"a": root + "ObjectA", "b": root + "ObjectB"},
        "initial_room": "left", "rooms": rooms,
        "doors": [{"rooms": ["left", "right"], "min_world_m": [-.02, -.065, .08],
                   "max_world_m": [.02, .065, .32]}],
    }
    return stage, control


def probe_runtime(on_step=None):
    stage, control = fixture()

    def move(room, xyz):
        return {"action": "move", "room": room, "target_position_world_m": xyz}

    plan = [
        ({"action": "initialize"}, 0),
        ({"action": "grasp", "object": "a"}, 8),
        (move("left", [-.12, 0., .17]), 45),
        (move("right", [.15, -.07, .17]), 100),
        ({"action": "release"}, 72),
        (move("right", [.15, .03, .07]), 51),
        ({"action": "grasp", "object": "b"}, 8),
        (move("right", [.15, .03, .17]), 45),
        (move("left", [-.12, .025, .17]), 100),
        ({"action": "release"}, 72),
        (move("right", [.15, .19, .17]), 110),
    ]
    observation = None
    for index, (action, ticks) in enumerate(plan):
        stage, observation = step(stage, {
            "controller": control, "camera_path": control["rooms"]["left"]["camera_path"],
            "step_index": index, "expected_state_version": index, "physics_steps": ticks, "action": action,
        }, observation)
        if on_step is not None:
            on_step(action, ticks, observation)
        expected_object = "a" if 1 <= index <= 3 else "b" if 6 <= index <= 8 else None
        if observation["gripper"]["held_object_path"] != control["objects"].get(expected_object):
            raise RuntimeError(f"Multi-room grasp checkpoint failed at step {index}")
        if observation["motion_blocked"] != (index == 10):
            raise RuntimeError(f"Unexpected multi-room motion outcome at step {index}")
        expected_room = "right" if 3 <= index <= 7 else "left"
        if (observation["room"] != expected_room
                or observation["camera_path"] != control["rooms"][expected_room]["camera_path"]):
            raise RuntimeError(f"Room and camera checkpoint disagree at step {index}")
    bodies = {body["prim_path"]: body for body in observation["bodies"]}
    position_a, position_b = (bodies[path]["position_world_m"] for path in control["objects"].values())
    if not (.12 < position_a[0] < .18 and -.095 < position_a[1] < -.045
            and -.15 < position_b[0] < -.09 and 0 < position_b[1] < .05):
        raise RuntimeError(f"Both delivered objects must remain in their rooms: {position_a}, {position_b}")
    return observation


if __name__ == "__main__":
    probe_runtime()
