"""Shared local-space triangle meshes for authored OpenUSD solids."""

import math

import numpy as np
from pxr import UsdGeom


def solid_topology(prim):
    """Tessellate the caps and sides using the primitive axis, radius and height."""
    kind = prim.GetTypeName()
    schema = {"Capsule": UsdGeom.Capsule, "Cylinder": UsdGeom.Cylinder, "Cone": UsdGeom.Cone}[kind](prim)
    radius, height = float(schema.GetRadiusAttr().Get()), float(schema.GetHeightAttr().Get())
    axis = str(schema.GetAxisAttr().Get())
    segments = 32
    if kind == "Capsule":
        rings = [(radius * math.cos(a), -height / 2 + radius * math.sin(a))
                 for a in np.linspace(-math.pi / 2, 0, 9)]
        rings += [(radius * math.cos(a), height / 2 + radius * math.sin(a))
                  for a in np.linspace(0, math.pi / 2, 9)]
    elif kind == "Cylinder":
        rings = [(0, -height / 2), (radius, -height / 2), (radius, height / 2), (0, height / 2)]
    else:
        rings = [(0, -height / 2), (radius, -height / 2), (0, height / 2)]
    points = np.asarray([[r * math.cos(a), r * math.sin(a), z]
                         for r, z in rings for a in np.linspace(0, 2 * math.pi, segments, endpoint=False)])
    if axis == "X":
        points = points[:, [2, 0, 1]]
    elif axis == "Y":
        points = points[:, [1, 2, 0]]
    elif axis != "Z":
        raise ValueError(f"Unsupported USD primitive axis: {axis}")
    faces = []
    for ring in range(len(rings) - 1):
        for j in range(segments):
            a, b = ring * segments + j, ring * segments + (j + 1) % segments
            c, d = a + segments, b + segments
            faces.extend(((a, b, d), (a, d, c)))
    return points, np.asarray(faces, dtype=np.uint32)
