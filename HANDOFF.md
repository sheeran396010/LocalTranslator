# HANDOFF · 猫抓翻译（LocalTranslator）

> 面向接手改代码的人（或 AI）。目标：**十分钟内知道这东西是什么、代码在哪、怎么跑、别踩哪些坑**。
> 面向用户的介绍看 `README.md`，版本变化看 `CHANGELOG.md`，这份只讲"接手需要知道的"。
>
> 最后更新：2026-12-22 ｜ 版本 **1.6.20.1**
>
> 近期改动（1.6.20）：应用名改为「猫抓翻译」，换正式图标（`build/app_icon.png` →
> `build/app.ico` 七档多帧）；exe 名仍是 `LocalTranslator.exe`。细节见 `CHANGELOG.md`。

---

## 1. 一句话

Windows 桌面端本地截图翻译：框选屏幕区域 → OCR → 本地大模型翻译 → 结果显示在悬浮窗。
全程离线，翻译模型是腾讯 **Hy-MT3-1.8B（GGUF, Q4_K_M）**，用本机 CUDA 跑。

## 2. 现在的东西在哪

| 用途 | 路径 | 说明 |
|---|---|---|
| **源码工程** | `E:\Sheeran\LocalTranslator\` | 唯一可信源，改这里 |
| 构建虚拟环境 | `E:\Sheeran\LocalTranslator\.venv\` | Python 3.12.14，已装齐依赖 + PyInstaller 6.22.3 |
| 构建输出 | `E:\Sheeran\LocalTranslator\dist\LocalTranslator\` | 每次 build 覆盖，不含 runtime/models |
| **已安装副本（用户在用）** | `D:\TOOLS\LocalTranslator\` | exe + `_internal` 来自工程，`runtime`/`models`/`settings.json` 是本地资产 |
| 旧版备份 | `D:\TOOLS\LocalTranslator\_backup_1.5.0\`、`_backup_1.5.2\` | 含 exe 与 `_internal`，可整目录换回 |
| 模型 | `D:\TOOLS\LocalTranslator\models\Hy-MT3-1.8B-Q4_K_M.gguf` | 1.29 GB；旧的 Hy-MT1.5 在 `models\_backup\` |
| llama.cpp 运行时 | `D:\TOOLS\LocalTranslator\runtime\` | `llama-server.exe` + CUDA 13.5 DLL，来自上游 **b13331**（v1.1.1，2026-12-15）；旧版在 `runtime_backup_b13171\`、`runtime_backup_b11734\`，可整目录换回 |

> 注意：`dist\` 里没有 `runtime`/`models`（用 `-SkipRuntime -SkipModel` 构建的）。
> 想单独跑 dist 版本，要设环境变量 `LT_SERVER` / `LT_MODEL` 指向上面那两个。

## 3. 模块地图

`app/` 下 29 个文件，按"能不能脱离 Qt 跑"分三层：

**纯逻辑层（不依赖 Qt，可单独测）**

| 文件 | 职责 | 关键点 |
|---|---|---|
| `paths.py` | 找 exe 目录 / llama-server / 模型 | 只认 `LT_SERVER`/`LT_MODEL` 环境变量 + 程序目录 + 上一级，**不要再写死绝对路径** |
| `capture.py` | mss 抓屏、按物理像素裁切 | `Shot(image, left, top, w, h)` |
| `ocr.py` | RapidOCR 封装 | 见 §6.2，参数与线程数都是实测调出来的 |
| `layout.py` | OCR 碎行 → 段落 | 按行距/句末标点/列对齐合并 |
| `langs.py` | 六语种映射 + 脚本检测 | `LANGS`、`OCR_PROFILE`、`detect()` |
| `audio.py` | 系统声音采集（WASAPI loopback）、有界环形缓冲、块级重采样/断档标记 | `pop_pcm_info()` 返回 gap；最多保留 30 秒 |
| `speech.py` | 语音翻译流水线：录音→分析线程（VAD/说话人）→ASR（QThread）→翻译线程 | 有界队列、过期丢弃；见 §6.8 |
| `vad.py` | Silero VAD v6（ONNX）流式切句 | `SileroVad` / `SpeechSegmenter`；模型 `app\vad\silero_vad.onnx` |
| `diarize.py` | 实时说话人分割（sherpa-onnx pyannote 分割 + CAM++ 嵌入，换人切句） | 模型 `app\spk\pyannote_segmentation_3_0.onnx`、`campplus_zh_en_16k.onnx`；依赖 `sherpa-onnx` |
| `asr.py` | 语音模型 llama-server 管理 + `/v1/audio/transcriptions` 客户端 | 端口 8182 起，模型在 `models\asr\` |
| `translate.py` | 调 llama-server `/completion`，长文本分块与截断检测 | 见 §6.1，**提示词有硬约束** |
| `server.py` | 拉起/回收 llama-server、端口探测、/props 身份校验 | `resolve_port()` / `ensure()` |
| `cancel.py` | 取消异常 `Cancelled` | 可中断 HTTP 见 `http_client.py` |
| `http_client.py` | 本地 HTTP/1.1 客户端（select + 非阻塞 socket） | 取消 50ms 内返回；不再留后台请求线程 |
| `history.py` | 历史记录仓库（内存 + `history.json`） | `HistoryStore`，上限可配 |
| `hotkeys.py` | 全局热键（Win32 `RegisterHotKey`） | 见 §6.5，**不是 keyboard 库了** |

**UI 层（PySide6 + qfluentwidgets）**

| 文件 | 职责 |
|---|---|
| `ui_main.py` | 主窗口：四页装配、线程、单次框选流程、快捷键分发、设置联动、单实例 |
| `ui_capture.py` | 截图翻译页（左工具栏 + 右"原文/译文"双栏，即原文本翻译的位置） |
| `ui_history.py` | 历史页（框选翻译记录） |
| `ui_settings.py` | 设置页：浮窗外观 / 快捷键录制 / **性能（抓取间隔、OCR 线程数）** / 其他 |
| `float_panel.py` | **结果浮窗**（单次/实时共用 `ResultPanel`，含底部状态行） |
| `overlay.py` | 全屏定格 + 拖拽框选 |
| `live.py` | 实时翻译轮询与会话（`LiveSession` + `RecogniseWorker`） |
| `ui_asr.py` | 语音翻译页（系统声音 → 识别 → 翻译 → 浮窗） |

**入口 / 调试**

| 文件 | 职责 |
|---|---|
| `main.py` | 入口：`--selftest` 走无界面自检，否则 `ui_main.run_gui()`；控制台接管逻辑在这里 |
| `selftest.py` | 复用 `main.run_selftest()` |
| `uitest.py` / `livetest.py` | 旧的界面自动化脚本，**依赖假截图，未跟上 1.6 重构，大概率已经失效** |
| `run.cmd` / `run.ps1` | 源码启动脚本 |

## 4. 跑起来 / 打包 / 测试

### 4.1 从源码跑（调试用）

```powershell
$env:LT_SERVER = "D:\TOOLS\LocalTranslator\runtime\llama-server.exe"
$env:LT_MODEL  = "D:\TOOLS\LocalTranslator\models\Hy-MT3-1.8B-Q4_K_M.gguf"
E:\Sheeran\LocalTranslator\.venv\Scripts\python.exe E:\Sheeran\LocalTranslator\app\main.py
```

自检（不开界面，跑通 服务/OCR/四语种翻译）：

```powershell
.venv\Scripts\python.exe app\main.py --selftest
# 结果同时写 selftest_report.txt，退出码 0=PASS 1=服务不可用 2=样本失败 3=异常
```

> 自检读的是**进程内默认设置**（`ocr.DEFAULT_THREADS=4`），不读 `settings.json`；
> 所以它不能用来验证"设置页改线程数是否生效"，那条用 `ui_smoke` 的单测覆盖。

### 4.2 打包

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build\build.ps1 -SkipRuntime -SkipModel
# 输出 dist\LocalTranslator\{LocalTranslator.exe,_internal,使用说明.txt}
```

`build.ps1` 参数：`-SkipRuntime` / `-SkipModel` / `-RuntimeSource` / `-ModelSource` / `-Dist`。
构建前会检查 `LocalTranslator.exe` 是否在运行（**会锁 dist 导致失败**），并顺手杀掉 llama-server。

装到 `D:\TOOLS\LocalTranslator` 的最小步骤（保留用户 runtime/models/settings）：

```powershell
Copy-Item dist\LocalTranslator\_internal\* "D:\TOOLS\LocalTranslator\_internal" -Recurse -Force   # 注意通配符：目标已存在时，不带 * 会嵌套成 _internal\_internal
Copy-Item dist\LocalTranslator\LocalTranslator.exe "D:\TOOLS\LocalTranslator\" -Force
```

### 4.3 测试

| 脚本 | 用途 | 命令要点 |
|---|---|---|
| `tests/ui_smoke.py` | UI 冒烟 28 项：原 25 项 + 可中断 HTTP、chunked 响应、浮窗上一句字号、透明度迁移 | 自动 offscreen，无需真机 |
| `tests/verify_build.py` | 成品 exe 验收 4 项：孤儿进程 / 端口顺延 / 单实例 / 双击自检控制台 | `--exe <路径>`；会反复起停 GUI，跑 2–3 分钟 |
| `tests/smoke_p0.py` | 源码级 4 项：无开发机路径 / 端口 / 单实例 / 快捷键失败处理 | 自带 offscreen，直接跑 |
| `tests/bench_ocr_threads.py` | OCR 线程数基准（2/4/6/8/默认 × 4 种图，测 wall/CPU/持续占用） | 约 4 分钟 |
| `tests/hash_blindspot.py` | dHash 盲区量化：相似字幕两句的汉明距离（9×8 vs 16×16） | 秒级，改 `HASH_*` 后复跑 |
| `tests/compare_models.py` | 两个模型 + 有无 BOS 的 A/B 对比 | `--exe --model --port` |
| `tests/paragraph_test.py` | 段落/多语种长文本抽查 | 同上 |
| `tests/gguf_info.py` | 打印 GGUF 元数据（架构、模板、EOS） | `gguf_info.py <file.gguf>` |
| `tests/gui_smoke.py` | 只构造主窗口，验证启动不炸 | offscreen |

> 在 DSH 沙箱里跑 `verify_build.py` 时，把 `TMP`/`TEMP` 指到工作区内（如 `E:\Sheeran\lt_temp`），
> 否则子进程可能写不了临时目录（自检已有降级逻辑，但报告位置会变）。

**模拟键鼠（2026-12-15 实测可用）**：`SetCursorPos` / `mouse_event` 在这台机器上返回 0、光标不动，
但 **`SendInput`（鼠标绝对移动+点击、键盘按键与 Unicode 字符）完全可用**，
全局快捷键（RegisterHotKey）也能被模拟的 Alt+Q 触发。脚本在 `E:\Sheeran\lt_work\`：
`e2e_sendinput.py`（鼠标走完整语音流程）、`kb_text.py`（键盘打字）、`hotkey_test.py`（Alt+Q）。
注意窗口坐标：app 会把 `settings.json` 的 `window` 存成逻辑坐标（本机 150% 缩放，逻辑 1000×653 = 物理 1500×980），
窗口若被存到屏幕外，点侧栏会落空。

## 5. 数据与配置

| 文件 | 位置 | 内容 |
|---|---|---|
| `settings.json` | 程序目录（不可写时退 `%LOCALAPPDATA%\LocalTranslator`） | 目标语言、浮窗字号/统一透明度、自动关闭、历史条数、**实时抓取间隔**、**OCR 线程数**、**语音识别语言**（7 选 1，无 auto）、**语音翻译目标语言**、快捷键、页面（0 截图/1 语音翻译/2 历史/3 设置）、窗口几何 |
| `history.json` | 与 settings 同目录 | 框选翻译历史（最新在前），上限 = `history_max` |

默认值在 `settings.py` 的 `DEFAULTS`；范围/候选常量由 UI 与校验共用：

| 常量 | 值 | 用途 |
|---|---|---|
| `OPACITY_RANGE` | 25–95 | 浮窗透明度 |
| `FONT_RANGE` | 12–32 | 浮窗字号 |
| `AUTOCLOSE_RANGE` | 0–60 | 单次浮窗自动关闭秒数 |
| `HISTORY_RANGE` | 20–2000 | 历史条数 |
| `OCR_THREAD_CHOICES` | 0/2/4/6/8 | 0 = 交给 ORT；**默认 4** |
| `LIVE_INTERVAL_RANGE` | 100–5000 | 实时抓取间隔 ms，**默认 500** |

`settings.json` 手工写坏不会崩（整体回落默认值），但也意味着**格式错了会静默丢配置**。

## 6. 必须记住的坑

### 6.1 提示词：句首 BOS 不能少（`translate.py:22`、`:66`）

两代模型都要求 `<｜hy_User｜>…<｜hy_Assistant｜>` 包裹，但 **Hy-MT3 的 chat template 以
`<｜hy_begin▁of▁sentence｜>` 开头**。实测缺 BOS 时，模型会把"把下面这段话翻译成…"当成正文，
例如「请把这句话翻译得正式一点：这事我没法答应。」会漏掉前半句。旧模型（Hy-MT1.5）对 BOS 不敏感。

其余固定参数：`temperature=0`、`top_k=1`、`repeat_penalty=1.05`、
`n_predict = min(1024, max(64, len*2.2 + 48))`、stop 用 `120020` 对应的两个特殊 token 文本。
长文本在 `translate.py` 内按约 `MAX_INPUT_CHARS=500` 字符分块，返回 `truncated` 标记；
文本翻译页发现截断会弹 InfoBar 提示，不要把提示当普通状态文字删掉。

### 6.2 OCR 参数是实测调出来的（`ocr.py:24–37`）

- `Det.limit_type="max"`：默认 `min` 会把窄条裁剪放大到短边 736，单行耗时 244ms → 1226ms。
- `Det.limit_side_len=960`：降 480 时 12px 正文直接全丢。
- `Global.use_cls=False`：方向分类纯浪费（约 450ms）。
- 送检前裁掉纯色边距（`trim_uniform_border`），大面积才裁（`TRIM_MIN_PIXELS`）。
- 语种：默认 `PP-OCRv6/ch` 覆盖中英日西法；俄语切 `PP-OCRv5 + cyrillic`（`langs.OCR_PROFILE`）。
- 语种回退：两个引擎**只换 Rec、共用同一个 Det**。所以 `recognize_auto` 只在
  "检测到框但没认出字"（`_run()` 返回的 `n_boxes > 0`）时才换引擎重试；
  一个框都没有的帧（字幕间隙、空白画面）直接返回，省掉一次整帧 OCR。
- **线程数（1.6.2 起是设置项，默认 4，别随手改成"不限制"）**：本机 4P+4E（12 逻辑核）。
  不限制时 ORT 开到 12 线程，跨到 E 核 + 线程池同步开销，结果**又慢又费**；
  4 线程（正好 4 个 P 核）最优：字幕条 217→134ms、CPU/次 2297→891ms；
  在 1400×400 区域、每分钟 2 次识别时，默认线程约 11.6 核（≈96% 总 CPU），4 线程约 4.0 核。
  `ocr.set_threads()` 会把线程数同时写给 **Det 与 Rec** 两个 session
  （`EngineConfig.onnxruntime.intra_op_num_threads`，`inter_op=1`），改值后清空引擎缓存。
  数据与复测：`tests/bench_ocr_threads.py`。

### 6.3 实时翻译去抖与降频（`live.py:27–41`）

**抓屏周期**来自设置 `live_interval_ms`（默认 500ms，100–5000 可调）：每 N 毫秒抓一次屏、
算 16×16 dHash，汉明 ≤3 视为"未变"。它只决定"多久看一眼"，**不等于 OCR 周期**。

**识别门限**（两条路）：

- 画面变了 → 门限 = `间隔 × 倍数`；
- 画面没变 → 兜底 = `max(门限, 1.2s × 倍数)`。
  所以静止画面在 500ms 间隔下实际是每 1.5s 一次（1.2s 向上量化到 500ms 网格），
  把间隔设成 200ms 才会严格 1.2s。

**降频（时间制，1.6.6 起，已删除计数机制）**：
`_still_since` 记录上次"出现新内容"的时刻，`still_seconds()` <10s 为 1×、≥10s ×2（最高两倍）；
≥60s **且这一拍画面确实没变**（`not changed`）才停掉 OCR，浮窗底部显示「翻译已暂停」
（`ResultPanel.set_status()`）。暂停后抓屏与 dHash 继续跑，画面一变立即恢复并重新计时。
同文/空结果不重置计时；新内容、改抓取间隔、暂停后恢复都会重置。
常量：`STILL_DOUBLE=10.0 / STILL_PAUSE=60.0`；兜底用 `IDLE_INTERVAL=1.2`。
"画面在动就不暂停"是刻意的——否则播放中会反复暂停/恢复。
与抓取间隔解耦，实测 10s 翻倍、60s 暂停（200ms 与 500ms 间隔一致）。

**兜底识别不能删**：dHash 对"同位置、字数相近"的两句字幕会算出相同/极近的哈希
（实测换人名、换数字汉明 = 0；16×16 下仍有约 5% 的组合落在容差内，9×8 时是 32%），
只靠变化触发会漏句。量化脚本：`tests/hash_blindspot.py`。

单次识别超过 15s 视为卡死：`_watchdog()` **只向该 worker 发取消请求，不提前解锁 `_busy`**。
等它真正 finished 后才允许下一轮，避免两个 OCR/翻译并发。`stop()` 会取消并最多等 2 秒；
仍未结束的 worker 放进 `_DETACHED_WORKERS` 保留引用直到 finished，不能在运行中销毁 QThread。
token 只负责丢弃过期结果；`stop()` 会把 `_active_token` 清零。

### 6.4 浮窗（`float_panel.py`）

- 单次：贴着选区（右→左→下），带"原文"小字，可自动关闭，**不加**截屏排除。
- 实时：盖在监听区旁，用 `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` 从截屏里排除，
  否则会拍到自己形成死循环。
- 两个模式共用 `ResultPanel`，靠 `mode` 区分行为；手动暂停只改边框颜色（琥珀色）。
- 底部状态行 `set_status(text)` 默认隐藏，目前只用于自动暂停的「翻译已暂停」。
- 上一句字号：实时翻译的“上一段”标签与语音翻译浮窗正文中的上一句都使用
  `max(10, round(font_size * 0.8))`（默认 17px → 14px）。语音翻译仍保持正文两行、
  无白线和上方小字；只有第一行通过 `QTextCharFormat` 缩小。
- 单次/实时/语音浮窗的透明度统一由 `settings.json` 的 `opacity` 控制（25–95，默认 60）；
  旧的 `opacity_single` 在加载时迁移后丢弃。

### 6.5 快捷键：RegisterHotKey，不是键盘钩子（`hotkeys.py`）

原实现用 `keyboard` 库（`SetWindowsHookEx`）。在目标机器上被安全软件**静默拦截**：
`add_hotkey` 不报错，但连 `keyboard.on_press` 都收不到事件。现在改成：

- `HotkeyManager.attach(主窗口)` 后 `apply(mapping)`，用 `RegisterHotKey` 注册；
- `QAbstractNativeEventFilter` 收 `WM_HOTKEY(0x0312)` → 发 `triggered(action)`；
- 失败有错误码（`1409` = 已被其它程序占用），通过 `failed(dict)` 让界面提示；
- **录制快捷键时必须先 `stop()` 注销**，否则按下的组合会同时触发动作；
- `stop()` 只注销、保留事件过滤器。

改这块要小心：`apply()` 返回值是失败 action 的 **list**，而 `failed` 信号发的是 **dict**，
两个消费点别混（曾经因此崩过一次，见 `ui_main._on_hotkeys_failed`）。

### 6.6 自检的控制台（`main.py`）

`--windowed` 打包后没有控制台。`_ensure_console()` 按优先级接管：
已被重定向到文件/管道 → 沿用；能挂父控制台 → 挂上；都不行 → `AllocConsole` 自己开一个。
输出走 `WriteConsoleW`（UTF-16），**不要再用 `print` + CONOUT$**，936 代码页下会乱码。

"双击启动"时结束会停留等按键；被脚本调用时立即返回。判定依据是父进程名，
可用 `LT_SELFTEST_PAUSE=1/0` 强制开关（测试用）。

### 6.7 其它容易踩的

- **端口**：8080 被占自动顺延 8081…8100；复用前必须 `/props` 模型文件名匹配，不能只看 `/health`。
  语音服务固定从 8182 起（独立区间）。共享 `ServerHandle` 的 `ensure()` 由 `lock` 串行化。
- **单实例**：命名互斥体 `LocalTranslator_SingleInstance`，第二个实例只唤起窗口后退出。
- **页面记忆**：必须在 `show()` 之后用 `QTimer.singleShot(0, win.restore_page)`，构造期 `switchTo` 会被覆盖。
- **qfluentwidgets 的 `SpinBox` 在这套主题下数值不渲染**，设置页用的是原生 `QSpinBox` + 深色样式（`ui_settings.SPIN_QSS`）。
- **设置页底色**：`QScrollArea` 的视口默认画主题的"内容色"（比页面深），必须把 scroll/viewport/host
  都设成透明，否则设置页像贴了一块更暗的板（1.6.3 修过）。
- **界面文案策略**：用户明确要求"删除所有提示性文字"，所以界面上只有功能标签（原文/译文/按钮名）；
  动态状态（如「翻译已暂停」）是用户点名要的，可以写。
- **历史只记框选翻译**，实时翻译的每句不入库（设计如此，见 §7）。
- 模型查找只扫 `models\` **第一层**的 `*.gguf`，取修改时间最新的；子目录（如 `_backup\`）不会被选中。

### 6.8 语音翻译流水线（1.6.17 起）

`SpeechWorker` 不再在一条循环里串行做全部工作，而是：

- **录音线程**：`audio.SystemAudioRecorder` 采集 48k 声音，在录音线程内转 16k 单声道，
  写入最多 30 秒的环形缓冲。溢出丢最旧块并置 gap；`pop_pcm_info()` 返回
  `(pcm, seconds, peak, gap)`，旧接口 `pop_pcm()` 仍返回前三项。
- **分析线程**（`SpeechWorker._analysis_loop`）：每 0.05 秒取一次音频，只运行
  `SpeechSegmenter`（VAD）与 `Diarizer`（pyannote + CAM++），绝不发 HTTP；输出
  语音段放入有界队列。遇到 audio gap 会 `seg.reset()` 并标记下一段清空上下文。
- **ASR**（`SpeechWorker` QThread 本体，`_asr_loop`）：单消费者，从语音段队列取段，
  维护 120 字符上下文 prompt；序号出现缺口（队列满丢弃或过期）或段标记 reset 时
  清空上下文。ASR 成功后**立即**更新上下文并送入文本队列（不等翻译成功）。
- **翻译线程**（`_translate_loop`）：消费文本队列，调用翻译并发出 `segment` 信号。
  ASR 与翻译拆开后，翻译慢不会挡住下一段 ASR。
- 队列：`speech._BoundedQueue`，线程安全、满时丢最旧、`get()` 时丢弃过期项
  （按 item.created_at）。参数：语音段队列 8 段 / 过期 4 秒；文本队列 6 条 /
  过期 3 秒。ASR 请求超时 30s、翻译 20s（此前 600s/180s）。
- `stop()` 会设置取消事件并关闭队列；分析线程用 `cancel.wait(0.05)` 唤醒，
  ASR/翻译/健康检查的 HTTP 通过 `http_client.request(..., cancel=...)` 取消：
  select 非阻塞轮询（50ms）检查取消标志并关闭 socket，不再留下守护请求线程。
  不使用 `terminate()` 作为正常停止。
- `SpeechWorker.stats()` 返回会话级指标：ASR/翻译调用次数、错误数、平均/p95 耗时、
  ASR 处理音频秒数、RTF、队列等待、上下文重置次数、队列峰值/丢弃/过期、录音丢弃；
  只供诊断/测试，不显示在界面。会话结束时写一行 JSON 到 `speech_sessions.jsonl`
  （与 settings.json 同目录，事件 `speech_session`，超过约 1.5MB 滚动到 `.1`）。
- `overloaded` 与 `overload_reasons` 显式标记音频/队列过载原因。
- **兼容路径**：直接调用 `_handle_chunk()`/`_cut_turns()`（`_seg_queue is None`）时
  仍同步走 `_handle()`，旧测试可继续用；生产运行走队列。
- **UI**：`AsrPage` 用 `worker` 引用校验结果/错误信号，旧会话迟到信号被忽略；
  `MAX_QUEUED_LINES=1`，只保留最新待显示译文（0.7 秒最小停留仍保留，
  上一句为上次实际显示的译文）；成功显示会清除“翻译失败”状态行。
- **取消的边界**：客户端请求线程和 socket 会在约 50ms 内结束；llama-server 是否立即
  停止正在进行的生成取决于服务端对断连的处理，但本应用不会再有后台 HTTP 线程残留。
  非取消路径（例如离线的 `translate._post` / `health` 无 cancel 调用）仍保留旧的阻塞
  urllib 实现以兼容测试与脚本。

## 7. 需求背景（为什么长这样）

1.6.0 的界面是照用户五条要求重做的，改 UI 前先读这一段，避免"优化"回去：

1. 侧栏四页：**截图翻译 / 语音翻译 / 历史 / 设置**（1.6.7 起在截图翻译下面加了语音页）；
2. 文本翻译与截图翻译同页，**占原来历史列表的位置**（左输入右输出）；
3. 两种截图模式的结果**都进浮窗**，框选的浮窗贴着选区；
4. **删掉所有提示性文字**与按钮上的快捷键后缀；
5. 设置页集中放浮窗外观 + **可自定义快捷键**。

后续几轮用户又加了这些要求（同样不要回退）：

6. 设置页要有**性能**分组：OCR 线程数（默认 4）、实时抓取间隔（默认 500ms，可手填）；
7. 实时降频必须"保守"，只在**视频暂停且没关翻译**时生效：10 秒翻倍、60 秒暂停，
   并且**画面在动时不能自动暂停**；
8. 设置页底色要与其它页一致。

历史只记框选是第 1 条的原话（"框选翻译的历史记录"），实时结果入不入库待定。

## 8. 已知问题 / 下一步候选

- **已完成并接入应用：语音转文字（Cohere Transcribe 2.0 Nano）**（2026-12-15，b13331；1.6.7 起侧栏「语音转文字」页，ui_asr.py / udio.py / sr.py，识别源=电脑声音）
  模型在 `C:\Users\xi\Desktop\temp\llamacpp\`（`cohere-transcribe-2.0-nano-BF16.gguf` +
  `mmproj-cohere-transcribe-2.0-nano-BF16.gguf`），音频 `C:\Users\xi\Desktop\temp.flac`
  （48 kHz 立体声 24-bit / 4.52 s，内容"你好呀，can you hear me?"）。
  **结论：服务端可用，CLI 不可用。**
  - `llama-server.exe -m <decoder> --mmproj <mmproj> -c 8192` 后用
    `POST /v1/audio/transcriptions`（multipart，`file=temp.flac`，可选 `language`、`prompt`）；
  - 实测：不指定语言 → `"你好呀,卡仪还要批评米?"`；`language=en` → `"你好呀,kan you hear me?"`；
    `language=en&prompt=hello` → `"你好呀? Can you hear me?"`（最接近）；耗时 0.1–0.2 s；
  - `llama-mtmd-cli.exe -p ... --audio ...` 单轮模式会 abort（`ucrtbase.dll 0xc0000409`，
    静音 WAV 也崩，属上游实验功能缺陷）；chat 模式能出字但错乱，不要用；
  - 复现脚本：`E:\Sheeran\lt_work\asr_server_test.py`。

- **dHash 盲区仍在**（16×16 下约 5% 的"同位置相似句"落在容差内），靠 1.2s 兜底补；
  想彻底解决要换判据（逐像素差分 / 区域小 OCR 比对），但会引入噪声敏感。
- 实时结果不入历史（可加，注意频率）。
- 仍是**主屏单显示器**，多屏需要改 `capture.grab_primary` 与 `Overlay` 的屏幕选择。
- 目标语言仍限六种：模型支持 102 种，卡在 **OCR 模型**（补 PP-OCRv5 latin/korean/arabic 等才能扩）。
- 孤立短句的术语偶有直译（`вывод`→"导出"、`inferencia`→"推断"），根治要术语表。
- 托盘图标 / 最小化到托盘 / 开机自启：都没做。
- 浮窗缺"置顶、鼠标穿透、贴边吸附"。
- `uitest.py`、`livetest.py` 是 1.5 时代的产物，重构后大概率跑不通，用之前先修。
- 性能参考（本机 3060 Laptop / i5-12450H）：
  - 早期运行时 b13171（CUDA 13.5）的参考数据：模型加载到 /health 就绪 **1.8 s**，显存占用 **2.68 GB**（含桌面基础占用约 0.95 GB）
  - OCR（4 线程）：字幕条 135–200ms，宽条 170–250ms，俄语（双引擎）400–600ms；
  - 单次合计 0.8–1.0s；翻译首请求 600–720ms，热态约 100ms；
  - 实时模式：静止时 1.5s/次（10s 后 2.5s/次，60s 后停），CPU 约占 0.5 核；
    画面持续变化时约 1s/次（受 OCR 耗时限制），CPU 约 2.4 核。

### 8.1 升级 llama.cpp 运行时的步骤（已验证一次）

1. 从 github.com/ggml-org/llama.cpp/releases 取最新**有 Windows 资产**的 nightly（`llama-bXXXXX-bin-win-cuda-13.5-x64.zip`）
   和**配套**的 `cudart-llama-bin-win-cuda-13.5-x64.zip`（cublas/cublasLt/cudart 三个 DLL），
   用 release API 里的 `digest`（sha256）核对。
2. 解包后把 cudart 的三个 DLL 放到 bin 目录，先 `llama-server.exe --version` 看构建号。
3. **先 A/B 再替换**：用同一模型、同一提示词分别起旧/新 server（不同端口），
   各跑 4–5 句（中/英/西/俄 + 一句带 BOS 敏感的前缀句），逐字对比译文；
   本仓库留在 `lt_work/ab_translate.py` 的做法可复用。
4. 替换：`runtime` → `runtime_backup_b<旧号>`，新文件放进 `runtime\`。
5. 跑 `LocalTranslator.exe --selftest`（4/4）+ `tests/verify_build.py`。
6. **网络提示**：这台机器直连 GitHub release CDN 只有 5–7 KB/s（并行 24 路分段约 250 KB/s，662 MB 要 40 分钟）；
   FlClash 节点不通时别浪费时间，WARP 单连接约 0.11 MB/s。可用 `lt_work/fetch_parallel.py` 断点续传。

## 9. 约定

- 版本号改两处：`app/paths.py:APP_VERSION` 与 `build/version_info.txt`（`filevers`/`prodvers`/两个字符串）。
  改完顺手在 `CHANGELOG.md` 顶部加一节。
- 文件编码 UTF-8（无 BOM），换行 `\n`；`build/*.ps1` 保持**纯 ASCII**（PowerShell 5.1 按 ANSI 解析）。
- 许可证：程序 GPL-3.0（qfluentwidgets 是 GPLv3 传染），模型 Hy-MT3 为 Apache-2.0。
  对外分发二进制时必须同时提供对应源码。
- 新增依赖：进 `requirements.txt` 并在干净 venv 里装一遍再打包，避免 `--collect-all` 漏文件。
- 改 PowerShell 命令里的中文长文本时，别用双引号字符串（会截断），用 Python 脚本改文件。

## 10. 最小心智模型

```
截图(mss) → 裁切 → OCR(RapidOCR, ONNX CPU, 默认 4 线程) → 行合并成段(layout)
        → 逐段翻译(llama-server HTTP) → 结果浮窗(ResultPanel) + 历史(HistoryStore)

实时：每 live_interval_ms(默认 500ms) 抓同一块区域 → dHash 判变化
      → 变化/兜底(1.2s×倍数)/超时才 OCR+翻译 → 更新同一个浮窗
      → 10s 无新内容 ×2，60s 无新内容且画面静止则暂停（画面一变立刻恢复）
```

任何一步换成"新的实现"之前，先确认它没有破坏 §6 里那几条实测结论。
