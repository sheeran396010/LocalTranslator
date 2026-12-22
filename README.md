<div align="center">

# 猫抓翻译 · LocalTranslator

**截图即译 · 实时字幕 · 语音翻译 · 六语互译 · 全程离线，不上传任何画面或文本**

[![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey)
![Python](https://img.shields.io/badge/python-3.12-3776ab)

</div>

---

> 接手开发 / 继续迭代？先看 **[HANDOFF.md](HANDOFF.md)**（模块地图、构建测试、必须知道的坑）。
> 版本变化见 [CHANGELOG.md](CHANGELOG.md)。当前版本 **1.6.20.1**。

<!-- TODO(作者补充): 这里写项目的由来 / 一句话亮点 / 演示 GIF。README 其余部分同样可自由增删 -->

## 功能特性

> 说明：应用显示名是 **猫抓翻译**；仓库名、可执行文件名仍是 `LocalTranslator`
> （`LocalTranslator.exe`），配置目录与历史文件也沿用旧名，老用户可原地升级。

| 功能 | 说明 |
|---|---|
| **框选翻译** | `Alt+Q` 框选屏幕任意区域 → OCR → 本地模型翻译，结果在**贴着选区的浮窗**里显示 |
| **实时翻译** | `Alt+R` 框选一块区域后弹出独立浮窗，内容变化时自动重新翻译；默认 `Alt+P` 暂停、`Alt+W` 退出 |
| **自动暂停** | 画面长时间不变（默认 60 秒）自动停掉 OCR 省 CPU，浮窗底部提示「翻译已暂停」；画面一变立即恢复 |
| **上一段对照** | 实时浮窗里同时显示「最新译文」与灰色小字的「上一段」，滚动字幕也能接上下文 |
| **文本翻译** | 截图页左侧可直接粘贴文字翻译，`Ctrl+Enter` 触发 |
| **语音翻译** | 侧栏「语音翻译」页：识别**电脑正在播放的声音**（系统声音内录），本地识别 + 翻译，译文实时显示在浮窗里 |
| **六语互译** | 中文 / 英文 / 日语 / 俄语 / 西班牙语 / 法语，任意两种互译，源语种自动识别 |
| **可调外观** | 浮窗字号 12–32、遮罩透明度 25–95%、窗口自由缩放（最小 340×200），全部自动记忆 |
| **可调性能** | OCR 线程数（自动 / 2 / 4 / 6 / 8，默认 4）、实时抓取间隔（100–5000 ms，默认 500） |
| **自定义快捷键** | 四个动作都能改键，冲突/非法组合会提示 |

> 一会没看，token怎么消失了，api和周额度都归零了

## 界面截图

<!-- TODO(作者补充): 放 2-3 张截图，建议
     1) 主窗口（历史 + 详情）
     2) 实时翻译浮窗（含上一段/齿轮设置）
     3) 框选覆盖层
     放好后把下面这行改成 ![主界面](docs/screenshot-main.png) 之类 -->

_（截图待补充）_

## 系统要求

| 项 | 要求 |
|---|---|
| 系统 | Windows 10（2004+）/ Windows 11，x64 |
| 显卡 | NVIDIA 显卡，显存 **≥ 6GB** 建议（当前构建使用 CUDA 13.5 运行时） |
| 驱动 | NVIDIA 驱动 ≥ 580（支持 CUDA 13.x） |
| 磁盘 | 完整发行版（不含 Hy-MT3）约 2.2 GB 解压后；另需翻译模型约 1.3 GB |

> 没有 GPU 也能跑，但需要自己编译 CPU 版 `llama-server`；速度会明显变慢。

## 快速开始

### 方式一：使用打包好的发行版（推荐）

1. 下载/解压发行包，得到 `LocalTranslator\` 文件夹
2. 将额外下载的hy3模型放入models文件夹
3. 双击 `LocalTranslator.exe`
4. 首次启动会自动拉起内置推理服务（约 8–10 秒），右上角状态变为「服务就绪」

> 注意：**必须整个文件夹一起移动**，只拿 exe 出来无法运行。
> 详细操作见发行包内的 `使用说明.txt`。

### 方式二：从源码运行

```powershell
# Python 3.12 x64
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 准备 models\ 与 runtime\（见下节），然后：
.\.venv\Scripts\python.exe app\main.py
```

自检（不打开界面，验证模型/服务/OCR/翻译链路）：

```powershell
.\.venv\Scripts\python.exe app\main.py --selftest
```

## 模型准备

本仓库包含 `app/vad`、`app/spk` 下的 3 个轻量 ONNX 模型（Silero VAD、pyannote、
CAM++，许可均为 MIT/Apache-2.0）；**不包含**翻译模型、Cohere ASR 和 OCR 权重。
模型与运行库的许可证见 [THIRD-PARTY-NOTICES](THIRD-PARTY-NOTICES.md) 和
[`licenses/`](licenses/README.md)。

运行前需要确保程序目录下：

```
LocalTranslator\
  models\    ← 放置翻译模型 Hy-MT3-1.8B-Q4_K_M.gguf
  models\asr\ ← 放置 Cohere ASR 的 encoder + mmproj（Release 发行包自带）
  runtime\   ← 放置 llama-server.exe 及其 CUDA 运行库（llama.cpp 官方 Windows CUDA 构建）
```

- **翻译模型**：需下载 [tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF)
  的 `Hy-MT3-1.8B-Q4_K_M.gguf`（Apache-2.0）。Hy-MT3 不在本仓库和 v1.6.19 Release
  附件中，需要单独下载；本项目提示词模板针对 Hunyuan dense 系列编写。
- **语音识别模型**：Cohere Transcribe 2.0 Nano 的 GGUF 文件，来自
  [CohereLabs/cohere-transcribe-2.0-nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano)
  （Apache-2.0）；v1.6.19 Windows Release 发行包已包含，源码运行时也可从 Release
  或上游获取。
- **OCR 模型**：PP-OCRv6 / PP-OCRv5，由 RapidOCR 按需下载并随 PyInstaller 打包，许可见
  [RapidOCR 模型许可](https://rapidai.github.io/RapidOCRDocs/latest/en/model_licenses/)。
- 多个 `.gguf` 时程序取「修改时间最新」的一个；也可用环境变量 `LT_MODEL` 指定
- 推理后端可用环境变量 `LT_SERVER` 指定 `llama-server.exe` 路径

## 从源码构建发行版

```powershell
# 需要 PyInstaller
.\.venv\Scripts\python.exe -m pip install pyinstaller

# 打包（会收集 PySide6 / Fluent / onnxruntime / OCR 模型，并复制 runtime 与 models）
powershell -ExecutionPolicy Bypass -File build\build.ps1
```

产物在 `dist\LocalTranslator\`。构建脚本会：
- 拒绝在 `LocalTranslator.exe` 正在运行时构建（避免文件被锁定）
- 自动停止 `llama-server`
- 把 `build\使用说明.txt` 一并复制进发行目录

## 项目结构

```
LocalTranslator/
├─ app/                 应用源码
│  ├─ main.py           入口（--selftest 走无界面自检）
│  ├─ ui_main.py        主窗口与四页装配、线程、快捷键分发
│  ├─ ui_capture.py     截图翻译页（含左侧文本翻译）
│  ├─ ui_history.py     历史页
│  ├─ ui_settings.py    设置页（浮窗 / 快捷键 / 性能 / 其他）
│  ├─ ui_asr.py         语音翻译页（电脑声音 → 识别 → 翻译 → 浮窗）
│  ├─ speech.py         语音翻译流水线（有界队列：分析 / ASR / 翻译分线程）
│  ├─ audio.py          系统声音采集（WASAPI loopback，30 秒有界环形缓冲）
│  ├─ vad.py            Silero VAD 流式切句（ONNX）
│  ├─ diarize.py        说话人分割（sherpa-onnx pyannote + CAM++，换人切句）
│  ├─ asr.py            语音模型服务管理 + /v1/audio/transcriptions
│  ├─ float_panel.py    结果浮窗（单次 + 实时共用，含底部状态行）
│  ├─ live.py           实时翻译轮询、降频与自动暂停
│  ├─ overlay.py        全屏定格框选层
│  ├─ capture.py        mss 抓屏
│  ├─ ocr.py            RapidOCR 封装（六语 OCR、线程数、引擎缓存、预热）
│  ├─ layout.py         碎行 → 段落合并
│  ├─ translate.py      调用本地 llama-server 翻译
│  ├─ langs.py          语种表 / 语种检测 / OCR 模型映射
│  ├─ hotkeys.py        Win32 全局热键（RegisterHotKey）
│  ├─ paths.py          路径解析（源码运行 & 打包运行）
│  ├─ server.py         推理服务生命周期管理
│  ├─ settings.py       设置持久化（settings.json）
│  ├─ cancel.py         取消异常 Cancelled
│  ├─ http_client.py    可中断的本地 HTTP 工具（select 非阻塞）
│  ├─ selftest.py / uitest.py / livetest.py   自动化测试
├─ tests/               回归与基准（ui_smoke / verify_build / bench_ocr_threads / hash_blindspot …）
├─ scripts/             模型转换 / 对比 / 基准测试等开发脚本
├─ build/               打包脚本与图标
├─ requirements.txt
├─ LICENSE              GPL-3.0
├─ THIRD-PARTY-NOTICES.md
├─ licenses/            模型与运行库的许可证文本
```

## 已知限制

- 只抓主显示器（多屏暂不支持）
- 双栏版面会按行合并，可能串行
- 视频字幕为「白字描边 + 复杂背景」时 OCR 偶尔认不出（浮窗会提示「未识别到文字」）
- 小语种翻译质量不均衡（1.8B 模型的固有能力上限）
- 实时翻译受抓屏周期影响：默认 500 ms 抓一次，字幕切换会晚 0.3–0.8 秒；想更灵敏可把
  「设置 → 性能 → 实时抓取间隔」调小（100–200 ms），代价是 CPU 上升
- 变化检测用的是 dHash，对「同位置、字数相近」的字幕换句可能漏判（实测约 5%），
  由 1.2 秒的兜底识别补上，所以最坏晚 1.2 秒
- 1.8B 模型对生僻术语偶有直译（如 `вывод` → “导出”），需要术语表才能根治

<!-- TODO(作者补充): 继续补充你测试中发现的限制与规避方式 -->

## 许可证

本项目以 **GNU General Public License v3.0** 发布，全文见 [LICENSE](LICENSE)。

之所以是 GPL-3.0：界面依赖的 `PySide6-Fluent-Widgets` 为 GPLv3，
按 GPL 的传染性，整体作品必须以 GPLv3 发布。

- **个人/内部使用**：无额外义务
- **分发二进制**：需同时提供对应源码（本仓库）并附带 LICENSE
- **闭源商业分发**：需向相关组件作者取得商业授权，或替换为宽松许可的界面方案

第三方组件的完整清单与许可，见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

## 致谢

- [llama.cpp](https://github.com/ggml-org/llama.cpp) — 本地推理
- [RapidOCR](https://github.com/RapidAI/RapidOCR) / [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) — OCR
- [Silero VAD](https://github.com/snakers4/silero-vad) — 语音活动检测
- [pyannote](https://huggingface.co/pyannote/segmentation-3.0) / [3D-Speaker](https://github.com/modelscope/3D-Speaker) — 说话人分割与嵌入
- [Cohere Labs](https://huggingface.co/CohereLabs) — 语音识别模型
- [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) — 界面控件
- [Tencent Hy-MT3](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) — 翻译模型
