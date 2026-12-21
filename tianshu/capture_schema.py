"""Wire fields supported by the TianShu retained camera executor."""

from copy import deepcopy


def with_tianshu_capture_modes(schema, *, frozen_views=False):
    result = deepcopy(schema)
    properties = result["properties"]
    properties["render_mode"] = {
        "type": "string",
        "enum": ["hybrid", "path_trace"],
        "description": "Choose PyTorch3D PBR with sparse CoreX shadows or the configured CoreX path tracer.",
    }
    if frozen_views and "frozen_cameras" not in properties:
        properties["frozen_cameras"] = {
            **deepcopy(properties["cameras"]),
            "description": "Authored camera prims in the immutable session retained by scene.close.",
        }
        result["oneOf"].append({"required": ["frozen_cameras"]})
    return result
