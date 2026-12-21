"""PyTorch3D primary visibility for the retained CoreX PBR renderer."""
import os
import sys
from pathlib import Path

import numpy as np


def runtime():
    extension = os.environ["TIANSHU_PYTORCH3D_MODULE"]
    sys.path.insert(0, str(Path(extension).parent))
    try:
        import torch
        import benchforge_pytorch3d_raster as raster
    finally:
        sys.path.pop(0)
    return torch, raster


def _clip_near(faces, ids, near, torch):
    """Carry original triangle weights through near-plane clipping."""
    inside = faces[..., 2] >= near
    counts = inside.sum(dim=1)
    original = torch.eye(3, dtype=faces.dtype, device=faces.device)
    for count in (3, 1, 2):
        selected = counts == count
        vertices = faces[selected]
        src = ids[selected]
        if count == 3:
            if len(vertices):
                yield vertices, src, None
            continue
        if not len(vertices):
            continue
        start = (inside[selected] if count == 1 else ~inside[selected]).int().argmax(dim=1)
        order = (start[:, None] + torch.arange(3, device=faces.device)) % 3
        weights = original[order]
        a, b, c = vertices.gather(1, order[..., None].expand(-1, -1, 3)).unbind(1)
        wa, wb, wc = weights.unbind(1)
        t_ab = ((near - a[:, 2]) / (b[:, 2] - a[:, 2]))[:, None]
        t_ac = ((near - a[:, 2]) / (c[:, 2] - a[:, 2]))[:, None]
        ab, ac = torch.lerp(a, b, t_ab), torch.lerp(a, c, t_ac)
        wab, wac = torch.lerp(wa, wb, t_ab), torch.lerp(wa, wc, t_ac)
        ab[:, 2] = near
        ac[:, 2] = near
        if count == 1:
            yield torch.stack((a, ab, ac), 1), src, torch.stack((wa, wab, wac), 1)
        else:
            yield torch.stack((ab, b, c), 1), src, torch.stack((wab, wb, wc), 1)
            yield torch.stack((ab, c, ac), 1), src, torch.stack((wab, wc, wac), 1)


class RasterScene:
    def __init__(self, triangles):
        self.torch, self.raster = runtime()
        self.device = self.torch.device("cuda", int(os.environ.get("TIANSHU_DEVICE_ORDINAL", "0")))
        self.points = self.torch.from_numpy(np.ascontiguousarray(triangles["points"])).to(self.device)
        self.double_sided = self.torch.from_numpy(
            np.ascontiguousarray(triangles["double_sided"] != 0)).to(self.device)

    def fragments(self, params, size):
        torch, device = self.torch, self.device
        origin = torch.as_tensor(params[:3], device=device)
        axes = torch.as_tensor(params[3:12].reshape(3, 3).T.copy(), device=device)
        tangent, near, far = map(float, params[15:18])
        packed = torch.empty((size, size, 4), device=device, dtype=torch.float32)
        face_output = packed[..., 0].view(torch.int32)
        face_output.fill_(-1)
        depth = packed[..., 1]
        depth.fill_(far)
        packed[..., 2:].zero_()
        # Bounds are exact. A bin can contain every face in its chunk.
        bin_size = max(8, (size + 15) // 16)
        first = torch.zeros(1, dtype=torch.int64, device=device)
        for offset in range(0, len(self.points), 196608):
            world = self.points[offset:offset + 196608]
            camera = (world - origin) @ axes
            z = camera[..., 2]
            x, y = camera[..., 0], camera[..., 1]
            normal = torch.linalg.cross(world[:, 1] - world[:, 0], world[:, 2] - world[:, 0])
            front_facing = (normal * (origin - world[:, 0])).sum(dim=1) > 0
            keep = ((self.double_sided[offset:offset + len(world)] | front_facing)
                    & (z >= near).any(dim=1) & (z <= far).any(dim=1)
                    & (x <= z * tangent).any(dim=1) & (x >= -z * tangent).any(dim=1)
                    & (y <= z * tangent).any(dim=1) & (y >= -z * tangent).any(dim=1))
            ids = torch.nonzero(keep, as_tuple=True)[0]
            for faces, source, weights in _clip_near(camera[ids], ids + offset, near, torch):
                faces[..., :2] /= faces[..., 2:] * tangent
                faces[..., 0].neg_()
                # Zero-blur rasterization tests pixel centers. Exclude bounds
                # that cannot reach a center before populating the coarse bins.
                lower, upper = faces[..., :2].amin(dim=1), faces[..., :2].amax(dim=1)
                lower = ((lower + 1) * (size * .5) - .5 - .002).ceil().clamp_min_(0)
                upper = ((upper + 1) * (size * .5) - .5 + .002).floor().clamp_max_(size - 1)
                covers_center = (lower <= upper).all(dim=1)
                faces, source = faces[covers_center], source[covers_center]
                if weights is not None:
                    weights = weights[covers_center]
                for i in range(0, len(faces), 32768):
                    chunk = faces[i:i + 32768].contiguous()
                    group = source[i:i + len(chunk)]
                    count = torch.tensor([len(chunk)], dtype=torch.int64, device=device)
                    neighbors = torch.full((len(chunk),), -1, dtype=torch.int64, device=device)
                    bins = self.raster.coarse(chunk, first, count, (size, size), 0., bin_size, len(chunk))
                    index, zbuf, barycentric, _ = self.raster.fine(
                        chunk, bins, neighbors, (size, size), 0., bin_size, 1, True, False, False)
                    index, zbuf = index[0, ..., 0], zbuf[0, ..., 0]
                    best = (index >= 0) & (zbuf >= near) & (zbuf <= far) & (
                        (zbuf < depth) | ((zbuf == depth) & (face_output < 0)))
                    ids = index[best]
                    bary = barycentric[0, ..., 0, :][best]
                    if weights is not None:
                        bary = (bary[..., None] * weights[i + ids]).sum(dim=1)
                    face_output[best] = group[ids].int()
                    depth[best] = zbuf[best]
                    packed[..., 2:][best] = bary[:, 1:]
        # Recheck coverage near a triangle edge or a foreground silhouette.
        # A change of face ID inside a tessellated surface is normal.
        weights = packed[..., 2:]
        foreground = face_output >= 0
        uncertain = foreground & ((weights < 1.e-5).any(dim=-1)
                                  | (1 - weights.sum(dim=-1) < 1.e-5))
        row_edges = foreground[1:, :] != foreground[:-1, :]
        col_edges = foreground[:, 1:] != foreground[:, :-1]
        uncertain[1:, :] |= row_edges
        uncertain[:-1, :] |= row_edges
        uncertain[:, 1:] |= col_edges
        uncertain[:, :-1] |= col_edges
        face_output[uncertain] = -2
        torch.cuda.synchronize(self.device)
        return packed
