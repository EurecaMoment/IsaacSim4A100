"""Resolve authored cameras or compose job-local camera definitions over a frozen USD stage."""

from __future__ import annotations

import math
from contextlib import contextmanager
from uuid import uuid4


def frozen_capture_request(values):
    return "camera_views" in values or "frozen_cameras" in values


def validate_capture_state(metadata, values):
    """A closed, settled session is immutable and can serve camera-only readbacks."""
    frozen = frozen_capture_request(values)
    if len(values.keys() & {"cameras", "frozen_cameras", "camera_views"}) != 1:
        raise ValueError("Choose one camera selection")
    if metadata["observation"] is None:
        raise ValueError("Settle the scene before capture")
    if frozen and metadata["state"] != "closed":
        raise ValueError("Close the settled scene with delete=false before frozen capture")
    if not frozen and metadata["state"] != "open":
        raise ValueError("The retained scene session is closed")


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


EXPOSURE_ATTRIBUTES = {
    "compensation_ev": "exposure",
    "f_stop": "exposure:fStop",
    "time_seconds": "exposure:time",
    "iso": "exposure:iso",
    "responsivity": "exposure:responsivity",
}


def _view_definitions(views):
    if not isinstance(views, list) or not 1 <= len(views) <= 32:
        raise ValueError("camera_views requires 1 to 32 camera definitions")
    seen = set()
    definitions = []
    for view in views:
        if not isinstance(view, dict) or view.keys() - {
            "id",
            "position",
            "target",
            "focal_length_mm",
            "horizontal_aperture_mm",
            "exposure",
        }:
            raise ValueError("Unknown camera view field or invalid definition")
        identity = view.get("id")
        if not isinstance(identity, str) or not identity.strip() or identity in seen:
            raise ValueError("Camera view ids must be nonempty and unique")
        seen.add(identity)
        eye, target = view.get("position"), view.get("target")
        for vector in (eye, target):
            if not isinstance(vector, list) or len(vector) != 3 or not all(_number(v) for v in vector):
                raise ValueError("Camera position and target must contain three finite numbers")
        distance = math.dist(eye, target)
        if not math.isfinite(distance) or distance <= 0.0001:
            raise ValueError("Camera position and target must differ by more than 0.0001 m")
        focal = view.get("focal_length_mm", 24)
        aperture = view.get("horizontal_aperture_mm", 36)
        if not all(_number(v) and v > 0 for v in (focal, aperture)):
            raise ValueError("Camera focal length and horizontal aperture must be finite and positive")
        exposure = view.get("exposure", {})
        if not isinstance(exposure, dict) or exposure.keys() - EXPOSURE_ATTRIBUTES.keys():
            raise ValueError("Invalid photographic camera exposure fields")
        for key, value in exposure.items():
            if not _number(value) or (key != "compensation_ev" and (value < 0 or key == "f_stop" and value == 0)):
                raise ValueError("Photographic camera exposure requires finite physical values")
        definitions.append((identity, eye, target, abs(target[2] - eye[2]) / distance > 0.999, focal, aperture, exposure))
    return definitions


@contextmanager
def capture_camera_views(stage, values):
    """Yield ordered USD paths and optional view IDs, removing the anonymous layer even on failure."""
    from pxr import Gf, Sdf, Usd, UsdGeom

    if len(values.keys() & {"cameras", "frozen_cameras", "camera_views"}) != 1:
        raise ValueError("Choose one camera selection")
    if "cameras" in values or "frozen_cameras" in values:
        cameras = values.get("cameras", values.get("frozen_cameras"))
        if not isinstance(cameras, list) or not 1 <= len(cameras) <= 32:
            raise ValueError("Capture requires 1 to 32 authored cameras")
        for camera in cameras:
            path = Sdf.Path(camera) if isinstance(camera, str) else Sdf.Path.emptyPath
            if not path.IsAbsolutePath() or not path.IsPrimPath() or path == Sdf.Path.absoluteRootPath:
                raise ValueError("A nonroot absolute USD prim path is required")
        yield cameras, None
        return

    definitions = _view_definitions(values["camera_views"])
    root = "/_CaptureViews_" + uuid4().hex
    session = stage.GetSessionLayer()
    layer = Sdf.Layer.CreateAnonymous("capture-cameras.usda")
    session.subLayerPaths.insert(0, layer.identifier)
    try:
        paths = []
        view_ids = []
        with Usd.EditContext(stage, layer):
            for index, (identity, eye, target, vertical, focal, aperture, exposure) in enumerate(definitions):
                path = f"{root}/View{index}"
                camera = UsdGeom.Camera.Define(stage, path)
                up = Gf.Vec3d(0, 1, 0) if vertical else Gf.Vec3d(0, 0, 1)
                world = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*target), up).GetInverse()
                camera.AddTransformOp().Set(world)
                camera.CreateFocalLengthAttr(focal)
                camera.CreateHorizontalApertureAttr(aperture)
                camera.CreateVerticalApertureAttr(aperture)
                for key, value in exposure.items():
                    camera.GetPrim().GetAttribute(EXPOSURE_ATTRIBUTES[key]).Set(float(value))
                paths.append(path)
                view_ids.append(identity)
        yield paths, view_ids
    finally:
        session.subLayerPaths.remove(layer.identifier)
