# 第三方权重与运行库许可

本目录只放第三方作品的许可证文本；本项目的 GPL-3.0 许可证见仓库根目录
[LICENSE](../LICENSE)，完整组件与模型清单见 [THIRD-PARTY-NOTICES](../THIRD-PARTY-NOTICES.md)。

## 当前发行版使用的模型与运行库

| 作品 | 版本 / 文件 | 许可 | 许可证文本 |
|---|---|---|---|
| Tencent Hy-MT3-1.8B | `Hy-MT3-1.8B-Q4_K_M.gguf`（发布包不含，需自行下载） | Apache-2.0 | [Hy-MT3-LICENSE.txt](Hy-MT3-LICENSE.txt)、[Apache-2.0.txt](Apache-2.0.txt) |
| Cohere Transcribe 2.0 Nano | `cohere-transcribe-2.0-nano-BF16.gguf`、`mmproj-*.gguf` | Apache-2.0 | [Apache-2.0.txt](Apache-2.0.txt) |
| Silero VAD | `silero_vad.onnx` | MIT | [Silero-VAD-MIT.txt](Silero-VAD-MIT.txt) |
| pyannote segmentation 3.0 | `pyannote_segmentation_3_0.onnx` | MIT | [pyannote-segmentation-3.0-MIT.txt](pyannote-segmentation-3.0-MIT.txt) |
| 3D-Speaker CAM++ zh/en | `campplus_zh_en_16k.onnx` | Apache-2.0 | [Apache-2.0.txt](Apache-2.0.txt) |
| PaddleOCR PP-OCRv6 / PP-OCRv5 | RapidOCR `models/` 下的 ONNX 文件 | Apache-2.0 | [Apache-2.0.txt](Apache-2.0.txt) |
| llama.cpp | `runtime/llama-server.exe` 及 DLL | MIT | [llama.cpp-MIT.txt](llama.cpp-MIT.txt) |
| NVIDIA CUDA Runtime | `runtime/cudart64_*.dll`、`cublas*.dll`、`cublasLt64_*.dll` | NVIDIA CUDA 许可 | 见 [NVIDIA-CUDA-NOTICE.md](NVIDIA-CUDA-NOTICE.md) |

## 来源与修改说明

- Hy-MT3：<https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF>；本项目分发的是 Q4_K_M
  GGUF 量化文件，属于对上游权重的转换/量化。
- Cohere Transcribe 2.0 Nano：<https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano>；
  本项目分发的是 llama.cpp 使用的 GGUF 编码器与 mmproj 文件，属于对上游权重的转换。
- Silero VAD：<https://github.com/snakers4/silero-vad>；本项目使用 ONNX 版本。
- pyannote segmentation 3.0：<https://huggingface.co/pyannote/segmentation-3.0>；
  本项目使用 sherpa-onnx 转换后的 ONNX 版本。
- CAM++：<https://www.modelscope.cn/models/iic/speech_campplus_sv_zh_en_16k-common_advanced>；
  本项目使用转换后的 ONNX 版本。
- PP-OCR：由 PaddleOCR 发布、RapidOCR 注册分发的模型，许可见
  <https://rapidai.github.io/RapidOCRDocs/latest/en/model_licenses/>。
- llama.cpp：<https://github.com/ggml-org/llama.cpp>；使用官方 Windows CUDA 构建。

MIT 与 Apache-2.0 均允许再分发和商业使用，但需要保留版权、许可文本和署名信息。
GGUF/ONNX 文件属于转换后的权重，发布时已注明上述修改。
