# 第三方组件与许可证声明

本项目采用 **GPL-3.0**（见 [LICENSE](LICENSE)）。之所以如此，是因为界面依赖
`PySide6-Fluent-Widgets`，其许可证为 **GPLv3**，构成衍生作品后必须整体以 GPLv3 发布。

第三方代码、模型权重和运行库各自保留自己的许可证；它们可以与本项目一起分发，
但不表示这些作品被重新授权为 GPL。完整模型/运行库许可证文本放在
[`licenses/`](licenses/README.md)。

以下清单由当前构建环境的组件元数据核对得出。

## 一、打包进发行版（必须遵守）

| 组件 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| [PySide6](https://pypi.org/project/PySide6/) | 6.12.0 | LGPL-3.0 / GPL-2.0 / GPL-3.0（三选一） | Qt 的 Python 绑定，界面基础 |
| [PySide6-Fluent-Widgets](https://pypi.org/project/PySide6-Fluent-Widgets/) | 1.11.3 | **GPLv3** | Fluent 风格控件（本项目的许可约束来源） |
| [PySideSix-Frameless-Window](https://pypi.org/project/PySideSix-Frameless-Window/) | 0.8.2 | LGPLv3 | 无边框窗口基类 |
| [onnxruntime](https://pypi.org/project/onnxruntime/) | 1.31.0 | MIT | OCR 推理引擎 |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) | 3.10.0 | Apache-2.0 | OCR 封装 + PP-OCR 模型 |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | 2.0.4 | Apache-2.0 | 说话人分割/嵌入推理 |
| [soundcard](https://pypi.org/project/SoundCard/) | 0.4.6 | BSD-3-Clause | WASAPI loopback 系统声音采集 |
| [mss](https://pypi.org/project/mss/) | 10.2.0 | MIT | 屏幕抓取 |
| [keyboard](https://pypi.org/project/keyboard/) | 0.13.5 | MIT | 开发环境中的全局热键依赖 |
| [pyperclip](https://pypi.org/project/pyperclip/) | 1.11.0 | BSD | 剪贴板 |
| [Pillow](https://pypi.org/project/pillow/) | 13.0.0 | MIT-CMU (HPND) | 图像处理 |
| [numpy](https://pypi.org/project/numpy/) | 2.5.4 | BSD-3-Clause（及 0BSD/MIT/Zlib/CC0 等） | 数值计算 |
| [httpx](https://pypi.org/project/httpx/) | 0.28.1 | BSD-3-Clause | 本地 HTTP 调用 |
| [safetensors](https://pypi.org/project/safetensors/) | 0.8.0 | Apache-2.0 | 模型权重读写（转换脚本用） |
| [darkdetect](https://pypi.org/project/darkdetect/) | 0.8.0 | BSD-3-Clause | 系统深浅色检测 |
| [pywin32](https://pypi.org/project/pywin32/) | 312 | PSF | Windows API（无边框窗口依赖） |

## 二、外部程序与运行库

| 组件 | 许可证 | 说明 |
|---|---|---|
| [llama.cpp](https://github.com/ggml-org/llama.cpp)（`llama-server.exe` 及 DLL） | MIT | 本地推理后端，以独立进程调用；源码仓库不分发，Windows Release 发行包包含官方构建 |
| CUDA 运行库（cudart / cuBLAS） | NVIDIA CUDA 许可 | 由 llama.cpp 官方 Windows CUDA 构建提供；源码仓库不分发，Windows Release 发行包包含。详见 [`licenses/NVIDIA-CUDA-NOTICE.md`](licenses/NVIDIA-CUDA-NOTICE.md) |

`llama.cpp` 的 MIT 许可证文本见 [`licenses/llama.cpp-MIT.txt`](licenses/llama.cpp-MIT.txt)。

## 三、模型权重

### 3.1 仓库内的模型

以下三个轻量 ONNX 模型随源码仓库分发，许可证允许再分发：

| 模型 | 许可 | 版权/来源 | 许可证文本 |
|---|---|---|---|
| Silero VAD（`app/vad/silero_vad.onnx`） | MIT | Silero Team | [`licenses/Silero-VAD-MIT.txt`](licenses/Silero-VAD-MIT.txt) |
| pyannote segmentation 3.0（`app/spk/pyannote_segmentation_3_0.onnx`） | MIT | CNRS | [`licenses/pyannote-segmentation-3.0-MIT.txt`](licenses/pyannote-segmentation-3.0-MIT.txt) |
| 3D-Speaker CAM++ zh/en（`app/spk/campplus_zh_en_16k.onnx`） | Apache-2.0 | Alibaba / 3D-Speaker | [`licenses/Apache-2.0.txt`](licenses/Apache-2.0.txt) |

### 3.2 不在仓库、但在发行包或运行时使用的模型

| 模型 | 许可 | 是否随 Release 发行包分发 | 说明 |
|---|---|---|---|
| [Tencent Hy-MT3-1.8B-Q4_K_M.gguf](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) | Apache-2.0 | **否** | 用户需自行下载到 `models/`；上游没有额外限制 |
| [Cohere Transcribe 2.0 Nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano)（GGUF 编码器 + mmproj） | Apache-2.0 | 是（v1.6.19 Windows 发行包） | 上游权重转换为 GGUF；发布时注明转换/量化 |
| [PP-OCRv6 / PP-OCRv5](https://rapidai.github.io/RapidOCRDocs/latest/en/model_licenses/) | Apache-2.0 | 是（由 RapidOCR 打包） | PaddleOCR 模型，经 RapidOCR 注册分发 |

旧版备份 `models/_backup/mt-1.8b-bf16-Q5_K_M.gguf` 不在当前发行包中，也不应随当前版本发布。

> 说明：`models/`、`runtime/`、`dist/`、`*.gguf` 已在 `.gitignore` 中排除；
> `app/vad/silero_vad.onnx` 和 `app/spk/*.onnx` 通过 `.gitignore` 例外规则随源码仓库分发。

## 四、再分发要求

- Apache-2.0 作品：保留 Apache-2.0 许可证文本、版权/署名信息及上游 NOTICE（如有），
  并说明对模型所做的转换或量化。
- MIT 作品：保留版权声明和 MIT 许可全文。
- 本项目代码：分发二进制时必须同时提供对应源码（本仓库）并附 [LICENSE](LICENSE)。
- 如果只使用模型权重、而不使用本项目代码，模型仍只受各自许可证约束；
  不要将模型误标为本项目 GPL-3.0 的代码。

## 五、GPLv3 对你意味着什么

- **自己用 / 内部用**：不受影响。
- **分发本程序的二进制（exe）**：必须同时以 GPLv3 提供完整对应源码（本仓库即为对应源码），
  并向接收者附上 [LICENSE](LICENSE)。
- **想闭源分发**：需要向 `PySide6-Fluent-Widgets` 作者购买商业授权，
  或改用非 GPL 的替代界面方案（如 qt-material / 自绘 QSS）。
