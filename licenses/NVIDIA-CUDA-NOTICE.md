# NVIDIA CUDA Runtime 再分发提示

本项目的 Windows 发行包使用 llama.cpp 官方 Windows CUDA 构建所附带的 CUDA 运行库
（如 `cudart64_*.dll`、`cublas64_*.dll`、`cublasLt64_*.dll`）。
这些文件是 NVIDIA CUDA Toolkit 的再分发组件，不属于本项目，也不适用本项目的
GPL-3.0 许可证。

使用、复制或再分发这些运行库时，应遵守 NVIDIA CUDA Toolkit 的许可条款：

<https://docs.nvidia.com/cuda/eula/index.html>

如果发布包中包含这些 DLL，建议在发布页面和发行包内同时保留本提示，并遵循
NVIDIA 的最新再分发条款。若不需要随包携带 CUDA 运行库，可改为要求用户自行安装
兼容的 NVIDIA 驱动/CUDA 运行库，并从发行包中移除这些 DLL。
