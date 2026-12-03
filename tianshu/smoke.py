"""Verify ground contact, RGB, metric depth, semantic IDs and exported poses."""

import argparse
import json
import os
from pathlib import Path

import numpy as np
from a100sim.materials import author_material
from PIL import Image
from pxr import Gf, Usd, UsdGeom, UsdLux, UsdPhysics, UsdShade
from tianshu.camera import CameraScene
from tianshu.physics import CorexPrimitives, ScenePhysics
from tianshu.worker import RUNTIME, Simulation


def check_articulation():
    """Read actual link poses from a fixed-base revolute pendulum under gravity."""
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    scene = UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
    scene.CreateGravityDirectionAttr(Gf.Vec3f(0, 0, -1))
    scene.CreateGravityMagnitudeAttr(9.81)
    for name, position in (("Anchor", (0, 0, 2)), ("Pendulum", (0.5, 0, 2))):
        body = UsdGeom.Cube.Define(stage, "/World/" + name)
        body.CreateSizeAttr(0.12)
        body.AddTranslateOp().Set(Gf.Vec3d(*position))
        UsdPhysics.RigidBodyAPI.Apply(body.GetPrim())
        UsdPhysics.CollisionAPI.Apply(body.GetPrim())
        UsdPhysics.MassAPI.Apply(body.GetPrim()).CreateMassAttr(1.0)
    fixed = UsdPhysics.FixedJoint.Define(stage, "/World/BaseJoint")
    fixed.CreateBody1Rel().SetTargets(["/World/Anchor"])
    fixed.CreateLocalPos0Attr(Gf.Vec3f(0, 0, 2))
    UsdPhysics.ArticulationRootAPI.Apply(fixed.GetPrim())
    hinge = UsdPhysics.RevoluteJoint.Define(stage, "/World/Hinge")
    hinge.CreateAxisAttr("Y")
    hinge.CreateBody0Rel().SetTargets(["/World/Anchor"])
    hinge.CreateBody1Rel().SetTargets(["/World/Pendulum"])
    hinge.CreateLocalPos1Attr(Gf.Vec3f(-0.5, 0, 0))
    solver = ScenePhysics(stage)
    samples = []
    try:
        for steps in (1, 29, 60):
            solver.step(steps, 1 / 240)
            anchor = solver.create_rigid_body_view("/World/Anchor").get_transforms().numpy()[0, :3]
            bob = solver.create_rigid_body_view("/World/Pendulum").get_transforms().numpy()[0, :3]
            np.testing.assert_allclose(anchor, (0, 0, 2), atol=0.002)
            length = float(np.linalg.norm(bob - anchor))
            np.testing.assert_allclose(length, 0.5, atol=0.008)
            samples.append({"link_z_m": float(bob[2]), "pivot_distance_m": length})
    finally:
        solver.close()
    if samples[-1]["link_z_m"] >= samples[0]["link_z_m"] - 0.15:
        raise RuntimeError("The articulated pendulum did not swing")
    return samples


def check_direct_materials(directory):
    stage = Usd.Stage.CreateInMemory()
    sphere = UsdGeom.Sphere.Define(stage, "/Sphere")
    author_material(sphere, {"base_color": [0.45, 0.22, 0.10], "roughness": 0.85, "metallic": 0.0})
    shader = UsdShade.Shader.Get(stage, "/Sphere/Material/Surface")
    camera = UsdGeom.Camera.Define(stage, "/Camera")
    camera.AddTranslateOp().Set((0, 0, 4))
    light = UsdLux.DistantLight.Define(stage, "/Sun")
    light.AddRotateYOp().Set(25)
    light.GetIntensityAttr().Set(1.0)
    images = {}
    for name, roughness, metallic in (("rough", 0.85, 0), ("glossy", 0.18, 0), ("metal", 0.18, 1)):
        shader.GetInput("roughness").Set(roughness)
        shader.GetInput("metallic").Set(metallic)
        path = directory / ("material-" + name + ".png")
        CameraScene(stage).render("/Camera", path, 96, 2, 42, False)
        with Image.open(path) as image:
            images[name] = np.asarray(image, dtype=np.float32)
    differences = {
        channel: float(np.abs(images[left] - images[right]).mean())
        for channel, left, right in (("roughness", "rough", "glossy"), ("metallic", "glossy", "metal"))
    }
    if min(differences.values()) < 0.5:
        raise RuntimeError(f"Direct-light material response missing: {differences}")
    return differences


def check_indirect_light(directory):
    # Seen from the front, this wall is in grazing light. Only light bounced off
    # the illuminated red floor can produce a red signal on its center.
    stage = Usd.Stage.CreateInMemory()
    for name, center, scale, color in (
        ("Wall", (0, 0, 1), (4, 0.04, 2), (0.7, 0.7, 0.7)),
        ("Floor", (0, -2, -0.02), (5, 5, 0.04), (0.8, 0.03, 0.03)),
    ):
        shape = UsdGeom.Cube.Define(stage, "/" + name)
        shape.GetSizeAttr().Set(1.0)
        shape.AddTranslateOp().Set(center)
        shape.AddScaleOp().Set(scale)
        author_material(shape, {"base_color": list(color), "roughness": 0.9, "metallic": 0.0})
    sun = UsdLux.DistantLight.Define(stage, "/Sun")
    sun.GetIntensityAttr().Set(2)
    camera = UsdGeom.Camera.Define(stage, "/Camera")
    eye, target, up = Gf.Vec3d(0, -3, 1), Gf.Vec3d(0, 0, 0.65), Gf.Vec3d(0, 0, 1)
    camera.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(eye, target, up).GetInverse())
    scene = CameraScene(stage)
    signal = {}
    for name, bounces in (("direct", 0), ("path", 4)):
        path = directory / f"indirect-light-{name}.png"
        scene.render("/Camera", path, 96, 128, 42, False, bounces=bounces)
        with Image.open(path) as image:
            signal[name] = np.asarray(image, dtype=np.float32)[42:54, 42:54].mean(axis=(0, 1)).tolist()
    if max(signal["direct"]) > 1 or signal["path"][0] < max(12, 1.5 * signal["path"][1]):
        raise RuntimeError(f"Indirect illumination did not transfer the floor color to the wall: {signal}")
    return signal


def check_stack(queue, directory):
    bodies = [
        {"id": f"level_{i}", "shape": "cube", "size": [0.2] * 3, "position": [0, 0, 0.14 + 0.22 * i], "mass": 1}
        for i in range(8)
    ]
    # A solver that reorders the public result alongside its contact order fails this case.
    scene = {"bodies": list(reversed(bodies)), "steps": 600, "dt": 1 / 240, "gravity": 9.81, "ground": True}
    request = queue.prepare(scene)
    assert CorexPrimitives.columns(request) is not None
    folder = directory / "stack"
    folder.mkdir(exist_ok=True)
    result = queue.process(request, folder)
    expected = [0.1 + 0.2 * i for i in reversed(range(8))]
    z = [b["pose_xyzw"][2] for b in result["bodies"]]
    np.testing.assert_allclose(z, expected, atol=0.01)
    if os.environ.get("TIANSHU_PHYSICS") != "physx" and result["physics_device"] != "corex":
        raise RuntimeError("Centered stack did not run on COREX")
    # A small sideways offset requires torques and friction from the general solver.
    scene["bodies"][0]["position"][0] = 0.025
    if CorexPrimitives.columns(queue.prepare(scene)) is not None:
        raise RuntimeError("An offset stack was accepted by the vertical solver")
    return {"device": result["physics_device"], "top_center_m": z[0], "bottom_center_m": z[-1]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    directory = parser.parse_args().output.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    request = json.loads((Path(__file__).resolve().parents[1] / "a100/examples/cube.json").read_text())
    request["render"].update(size=160, spp=4, annotations=True)
    for body in request["bodies"]:
        body["semantic_label"] = body["id"]
    request["capture"] = {"frames": [5, 120]}
    queue = Simulation(directory / "probe-jobs", 1, RUNTIME)
    result = queue.process(queue.prepare(request), directory)
    early, final = result["frames"]
    with np.load(early["state_npz"]) as data:
        falling = data["poses_xyzw"][:, 2].copy()
    with np.load(final["state_npz"]) as data:
        poses = data["poses_xyzw"].copy()
    np.testing.assert_allclose(poses[:, 2], [0.1, 0.13], atol=0.025)
    if not np.all(falling > poses[:, 2] + 0.4):
        raise RuntimeError("The measured bodies did not fall onto the ground")
    ids = np.load(final["semantic_ids"])
    depth = np.load(final["depth_m"])
    rgb = np.asarray(Image.open(final["image"]).convert("RGB"))
    labels = json.loads(Path(final["semantic_labels"]).read_text())["classes"]
    for label in ("blue-cube", "red-sphere"):
        code = int(next(k for k, v in labels.items() if v == label))
        mask = ids == code
        if mask.sum() < 5 or not np.all(np.isfinite(depth[mask]) & (depth[mask] > 0)):
            raise RuntimeError(f"Missing valid camera pixels for {label}")
    if np.ptp(rgb.reshape(-1, 3), axis=0).min() < 20 or result["render"]["render_backend"] != "tianshu":
        raise RuntimeError("COREX RGB frame has insufficient color variation")
    stage = Usd.Stage.Open(result["scene"])
    for body, pose in zip(result["bodies"], poses):
        transform = UsdGeom.Xformable(stage.GetPrimAtPath(body["prim_path"])).ComputeLocalToWorldTransform(0)
        np.testing.assert_allclose(tuple(transform.ExtractTranslation()), pose[:3], atol=1e-5)
    print(
        json.dumps(
            {
                "status": "passed",
                "physics": result["physics_backend"],
                "physics_device": result["physics_device"],
                "camera_pci": result["render"]["gpu_pci"],
                "initial_sample_z": falling.tolist(),
                "resting_z": poses[:, 2].tolist(),
                "cpu_physx_articulation": check_articulation()
                if os.environ.get("TIANSHU_PHYSICS") != "corex"
                else None,
                "semantic_labels": labels,
                "material_mean_rgb_differences": check_direct_materials(directory),
                "indirect_wall_rgb": check_indirect_light(directory),
                "centered_stack": check_stack(queue, directory),
                "image": final["image"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
