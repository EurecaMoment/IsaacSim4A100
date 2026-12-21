"""Build the PyTorch3D forward mesh rasterizer against the deployed CoreX PyTorch."""
import inspect
import sys
from pathlib import Path

from torch.utils import cpp_extension


def forward_kernel(upstream):
    # Coarse bins are filled contiguously by atomicAdd.
    replacements = (
        ("continue; // bin_faces uses -1 as a sentinal value.",
         "break; // No indices follow the first empty slot."),
        ("(face_area <= kEpsilon && face_area >= -1.0f * kEpsilon)",
         "face_area == 0.0f"),
        ("const float3 p_bary0 = BarycentricCoordsForward(pxy, v0xy, v1xy, v2xy);",
         '''// NDC area shrinks with distance. Using an additive epsilon here
  // perturbs the weights and depth of visible, nondegenerate triangles.
  const float3 p_bary0 = make_float3(
      EdgeFunctionForward(pxy, v1xy, v2xy) / face_area,
      EdgeFunctionForward(pxy, v2xy, v0xy) / face_area,
      EdgeFunctionForward(pxy, v0xy, v1xy) / face_area);'''),
    )
    for original, replacement in replacements:
        if upstream.count(original) != 1:
            raise ValueError("Unexpected PyTorch3D rasterizer source")
        upstream = upstream.replace(original, replacement)
    return upstream


def main():
    source, destination = (Path(value).resolve() for value in sys.argv[1:])
    source = source / "pytorch3d" / "csrc"
    destination.mkdir(parents=True, exist_ok=True)
    binding = destination / "binding.cpp"
    binding.write_text('''#include "rasterize_meshes/rasterize_meshes.h"

PYBIND11_MODULE(TORCH_EXTENSION_NAME, module) {
    module.def("coarse", &RasterizeMeshesCoarseCuda);
    module.def("fine", &RasterizeMeshesFineCuda);
}
''')
    fine = destination / "rasterize_meshes.cu"
    upstream = (source / "rasterize_meshes/rasterize_meshes.cu").read_text()
    fine.write_text(forward_kernel(upstream))
    writer = cpp_extension._write_ninja_file
    signature = inspect.signature(writer)

    def write_corex_ninja(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.arguments["cuda_cflags"] = ["-x", "ivcore"] + bound.arguments["cuda_cflags"]
        return writer(*bound.args, **bound.kwargs)

    cpp_extension._write_ninja_file = write_corex_ninja
    try:
        cpp_extension.load(
            "benchforge_pytorch3d_raster",
            [str(binding), str(fine), str(source / "rasterize_coarse/rasterize_coarse.cu"),
             str(source / "rasterize_meshes/rasterize_meshes_cpu.cpp")],
            extra_include_paths=[str(source)], extra_cflags=["-DWITH_CUDA", "-O2"],
            extra_cuda_cflags=["-O2", "--gcc-install-dir=/usr/lib/gcc/x86_64-linux-gnu/11"],
            build_directory=str(destination), verbose=True,
        )
    finally:
        cpp_extension._write_ninja_file = writer


if __name__ == "__main__":
    main()
