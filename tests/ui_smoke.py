# -*- coding: utf-8 -*-
"""新 UI 冒烟：四页构造、设置页控件、快捷键解析、历史读写、浮窗行为、语音页。

    .venv\\Scripts\\python.exe tests\\ui_smoke.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import history as history_mod  # noqa: E402
import hotkeys as hotkeys_mod  # noqa: E402
import settings as settings_mod  # noqa: E402
import ui_main  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        fn()
        results.append((name, True, ""))
    except Exception as e:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        results.append((name, False, str(e)))


def make_cfg() -> settings_mod.Settings:
    tmp = Path(tempfile.mkdtemp())
    cfg = settings_mod.Settings(tmp / "settings.json")
    cfg.set("hotkeys", dict(settings_mod.DEFAULT_HOTKEYS))
    return cfg


def test_hotkey_parse() -> None:
    assert hotkeys_mod.normalize_combo("ALT + Q") == "alt+q"
    assert hotkeys_mod.normalize_combo("shift+ctrl+t") == "ctrl+shift+t"
    assert hotkeys_mod.is_valid_combo("alt+q")
    assert not hotkeys_mod.is_valid_combo("q")          # 单键不允许
    assert not hotkeys_mod.is_valid_combo("alt")        # 只有修饰键
    assert hotkeys_mod.is_valid_combo("ctrl+f9")


def test_history() -> None:
    tmp = Path(tempfile.mkdtemp()) / "history.json"
    store = history_mod.HistoryStore(tmp, 5)
    rec = history_mod.make_record(
        [{"src": "hello", "dst": "你好", "src_lang": "en", "tgt_lang": "zh"}],
        "en", 12.0, 34.0, 1,
    )
    store.add(rec)
    assert store.count() == 1
    assert store.get(0)["dst"] == "你好"
    assert store.search("你") and not store.search("zzz")
    for i in range(8):
        store.add(history_mod.make_record(
            [{"src": f"s{i}", "dst": f"d{i}", "src_lang": "en", "tgt_lang": "zh"}],
            "en", 1.0, 1.0, 1))
    assert store.count() == 5, store.count()      # limit 生效
    out = tmp.parent / "export.txt"
    assert store.export(out) == 5 and out.exists()
    store.remove(0)
    assert store.count() == 4
    store.clear()
    assert store.count() == 0
    store2 = history_mod.HistoryStore(tmp, 5)
    assert store2.count() == 0


def test_pages() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    cfg = make_cfg()
    win = ui_main.MainWindow(cfg, "http://127.0.0.1:1", 1, "")
    try:
        assert win.capture_page.objectName() == "capturePage"
        assert win.asr_page.objectName() == "asrPage"
        assert win.history_page.objectName() == "historyPage"
        assert win.settings_page.objectName() == "settingsPage"
        # 语音翻译页：识别语言 7 个（无自动判断）、目标语言 6 个；默认 zh / zh
        assert win.asr_page.combo_src.count() == 7, win.asr_page.combo_src.count()
        assert win.asr_page.combo_tgt.count() == 6, win.asr_page.combo_tgt.count()
        src_codes = [win.asr_page.combo_src.itemData(i) for i in range(7)]
        assert "auto" not in src_codes, src_codes
        assert win.asr_page.combo_src.currentData() == cfg.get("asr_language") == "zh"
        assert win.asr_page.combo_tgt.currentData() == cfg.get("speech_target") == "zh"
        assert win.asr_page.pill.text() == "● 未加载", win.asr_page.pill.text()
        win.asr_page.combo_src.setCurrentIndex(1)     # English
        assert cfg.get("asr_language") == "en"
        win.asr_page.combo_src.setCurrentIndex(0)
        assert cfg.get("asr_language") == "zh"
        win.asr_page.combo_tgt.setCurrentIndex(1)     # 英文
        assert cfg.get("speech_target") == "en"
        win.asr_page.combo_tgt.setCurrentIndex(0)     # 中文
        assert cfg.get("speech_target") == "zh"
        # 页面索引映射：0 截图 / 1 语音 / 2 历史 / 3 设置
        assert win._page_target(1) is win.asr_page, "第 1 页应为语音转文字"
        assert win._page_target(2) is win.history_page
        assert win._page_target(3) is win.settings_page
        # 文本翻译并入截图页：输入/输出都在同一页
        assert win.capture_page.txt_in is not None
        assert win.capture_page.txt_out is not None
        # 设置页控件
        sp = win.settings_page
        assert sp.slider_font.value() == cfg.get("font_size")
        assert set(sp.hotkey_edits) == {"capture", "live", "pause", "stop"}
        assert sp.hotkey_edits["capture"].combo() == "alt+q"
        # 改字号应写回配置
        sp.slider_font.setValue(24)
        assert cfg.get("font_size") == 24
        # 透明度只剩一个统一设置
        assert hasattr(sp, "slider_opacity") and not hasattr(sp, "slider_single_op")
        assert sp.slider_opacity.value() == cfg.get("opacity") == 60
        sp.slider_opacity.setValue(70)
        assert cfg.get("opacity") == 70
        sp.slider_opacity.setValue(60)
        # OCR 线程数：5 个候选，默认 4
        assert sp.combo_threads.count() == 5
        assert sp.combo_threads.currentData() == cfg.get("ocr_threads") == 4
        sp.combo_threads.setCurrentIndex(3)          # 6 线程
        assert cfg.get("ocr_threads") == 6
        sp.combo_threads.setCurrentIndex(2)          # 回到 4 线程
        assert cfg.get("ocr_threads") == 4
        # 实时抓取间隔：默认 500ms，可手填
        assert sp.spin_interval.value() == cfg.get("live_interval_ms") == 500
        sp.spin_interval.setValue(800)
        assert cfg.get("live_interval_ms") == 800
        sp.spin_interval.setValue(500)
        # 语音翻译设置：说话人检测 + VAD 三个数值
        assert sp.switch_speaker.isChecked() == cfg.get("speaker_split") is True
        assert abs(sp.spin_vad_thr.value() - cfg.get("vad_threshold")) < 1e-6
        assert sp.spin_vad_sil.value() == cfg.get("vad_min_silence_ms") == 450
        assert sp.spin_vad_max.value() == cfg.get("vad_max_speech_s") == 12
        sp.switch_speaker.setChecked(False)
        assert cfg.get("speaker_split") is False
        sp.switch_speaker.setChecked(True)
        sp.spin_vad_thr.setValue(0.6)
        assert cfg.get("vad_threshold") == 0.6
        sp.spin_vad_thr.setValue(0.5)
        sp.spin_vad_sil.setValue(300)
        assert cfg.get("vad_min_silence_ms") == 300
        sp.spin_vad_sil.setValue(450)
        sp.spin_vad_max.setValue(10)
        assert cfg.get("vad_max_speech_s") == 10
        sp.spin_vad_max.setValue(12)
        # 快捷键改动应写回配置
        sp._on_combo("capture", "ctrl+alt+q")
        assert cfg.hotkeys()["capture"] == "ctrl+alt+q"
        # 冲突检测：设成和 live 一样应被拒绝并回滚
        sp._on_combo("capture", cfg.hotkeys()["live"])
        assert cfg.hotkeys()["capture"] == "ctrl+alt+q"
        # “取消”按钮语义
        win.capture_page.set_translating(True)
        assert win.capture_page.btn_translate.text() == "取消"
        win.capture_page.set_translating(False)
        assert win.capture_page.btn_translate.text() == "翻译"
        # 外部修改 target / ASR 语言时，页面下拉框同步
        cfg.set("target", "en")
        assert win.capture_page.combo.currentData() == "en"
        cfg.set("asr_language", "en")
        cfg.set("speech_target", "fr")
        assert win.asr_page.combo_src.currentData() == "en"
        assert win.asr_page.combo_tgt.currentData() == "fr"
        # 恢复默认设置：性能、语言、快捷键都恢复，窗口/页面状态保留
        cfg.set("window", [11, 22, 1000, 700])
        cfg.set("page", 3)
        sp._reset_settings()
        assert cfg.get("target") == settings_mod.DEFAULTS["target"]
        assert win.capture_page.combo.currentData() == "auto"
        assert cfg.get("asr_language") == "zh" and win.asr_page.combo_src.currentData() == "zh"
        assert cfg.get("speech_target") == "zh" and win.asr_page.combo_tgt.currentData() == "zh"
        assert cfg.get("font_size") == settings_mod.DEFAULTS["font_size"]
        assert cfg.get("live_interval_ms") == 500 and sp.spin_interval.value() == 500
        assert cfg.get("ocr_threads") == 4 and sp.combo_threads.currentData() == 4
        assert cfg.hotkeys()["capture"] == "alt+q"
        assert cfg.get("window") == [11, 22, 1000, 700] and cfg.get("page") == 3
        # 单次/实时/语音浮窗统一使用同一个透明度
        cfg.set("opacity", 70)
        win._show_single_panel({
            "pairs": [{"src": "a", "dst": "b", "src_lang": "en", "tgt_lang": "zh"}],
            "src_lang": "en", "ocr_ms": 0, "tr_ms": 0, "lines": 1,
        })
        assert win._single_panel is not None
        assert win._single_panel._opacity == 70
        win._close_single_panel()
        print("     字号/快捷键联动 OK")
    finally:
        win.close()
        app.processEvents()


def test_asr_audio() -> None:
    """语音转文字的基础件：16k WAV 编码、重采样、multipart、模型定位、页面迁移。"""
    import wave
    from io import BytesIO

    import numpy as np

    import asr
    import audio
    import paths

    # 重采样：48k 六个样本 → 16k 两个样本（盒式平均）
    x = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], dtype=np.float32)
    y = audio.resample(x, 48000, 16000)
    assert len(y) == 2 and abs(y[0] - 2.0) < 1e-6 and abs(y[1] - 5.0) < 1e-6, y

    # WAV 编码：16k / 单声道 / 16bit
    wav = audio.encode_wav(np.zeros(1600, dtype=np.float32), 16000)
    with wave.open(BytesIO(wav)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        assert w.getsampwidth() == 2 and w.getnframes() == 1600

    # multipart
    body, ctype = asr._multipart({"language": "zh"}, "audio.wav", b"RIFF")
    assert "multipart/form-data; boundary=" in ctype
    assert b'name="language"' in body and b"zh" in body
    assert b'filename="audio.wav"' in body and body.endswith(b"--\r\n")

    # 语种表：14 语种（无 auto），且 settings 的校验表与之一致
    assert len(asr.ASR_LANGS) == 14
    assert "auto" not in asr.LANG_CODES
    assert set(asr.LANG_CODES) == set(settings_mod.ASR_LANG_CODES)

    # 旧设置里的 asr_language="auto" 要回退成默认 zh
    import json
    mp = Path(tempfile.mkdtemp()) / "s.json"
    mp.write_text(json.dumps({"asr_language": "auto"}), encoding="utf-8")
    assert settings_mod.Settings(mp).get("asr_language") == "zh"

    # 模型定位：models\asr 下 decoder + mmproj
    decoder, mmproj = paths.find_asr_models()
    assert decoder is not None and mmproj is not None, "找不到语音模型（tests 需要一个 models\\asr）"
    assert "mmproj" in mmproj.name.lower() and "mmproj" not in decoder.name.lower()

    # 旧设置迁移：1.6.6 的 page=1/2 要各后移一位；已带 ui_schema 的不动
    import json
    tmp = Path(tempfile.mkdtemp())
    for old, expected in ((0, 0), (1, 2), (2, 3)):
        f = tmp / f"old_{old}.json"
        f.write_text(json.dumps({"page": old}), encoding="utf-8")
        cfg = settings_mod.Settings(f)
        assert cfg.get("page") == expected, (old, cfg.get("page"))
    f = tmp / "new.json"
    f.write_text(json.dumps({"page": 2, "ui_schema": 2}), encoding="utf-8")
    assert settings_mod.Settings(f).get("page") == 2


def test_vad_segmenter() -> None:
    """VAD 切句状态机（假概率）+ 真实 Silero 模型 + 上下文 prompt 传递。"""
    import numpy as np

    import speech
    import vad as vad_mod

    class FakeVad:
        def __init__(self, probs):
            self.probs = list(probs)

        def reset(self) -> None:
            pass

        def prob(self, _frame) -> float:
            return self.probs.pop(0) if self.probs else 0.0

    frame = 512
    seg = vad_mod.SpeechSegmenter(FakeVad([0.1] * 3 + [0.9] * 6 + [0.1] * 3),
                                  threshold=0.5, min_silence=0.1, min_speech=0.05,
                                  max_speech=1.0, pre_roll=0.064)
    out = seg.feed(np.zeros(frame * 12, dtype=np.float32))
    assert len(out) == 1, out
    # pre_roll 2 帧 + 语音 6 帧，尾部 3 帧静音被裁掉
    assert len(out[0]) == (2 + 6) * frame, len(out[0])

    # 太短的语音段应被丢弃
    seg2 = vad_mod.SpeechSegmenter(FakeVad([0.9] + [0.1] * 3),
                                   threshold=0.5, min_silence=0.1, min_speech=0.2,
                                   max_speech=1.0, pre_roll=0.0)
    assert seg2.feed(np.zeros(frame * 4, dtype=np.float32)) == []

    # 超长段强制切
    seg3 = vad_mod.SpeechSegmenter(FakeVad([0.9] * 40),
                                   threshold=0.5, min_silence=0.1, min_speech=0.05,
                                   max_speech=0.5, pre_roll=0.0)
    got = seg3.feed(np.zeros(frame * 40, dtype=np.float32))
    assert got and abs(len(got[0]) / frame - round(0.5 / 0.032)) <= 1, got

    # 收尾 flush 把未结束的段交出去
    seg4 = vad_mod.SpeechSegmenter(FakeVad([0.9] * 5),
                                   threshold=0.5, min_silence=0.1, min_speech=0.05,
                                   max_speech=5.0, pre_roll=0.0)
    assert seg4.feed(np.zeros(frame * 5, dtype=np.float32)) == []
    tail = seg4.flush()
    assert len(tail) == 1 and len(tail[0]) == 5 * frame

    # 连续说话时：active_audio / cut_active 按换人点切前缀，剩余继续留在当前段
    seg5 = vad_mod.SpeechSegmenter(FakeVad([0.9] * 20), threshold=0.5, min_silence=0.1,
                                   min_speech=0.05, max_speech=5.0, pre_roll=0.0)
    assert seg5.in_speech is False
    seg5.feed(np.zeros(frame * 10, dtype=np.float32))
    assert seg5.in_speech and len(seg5.active_audio()) == frame * 10
    part = seg5.cut_active(frame * 4)
    assert part is not None and len(part) == frame * 4
    assert len(seg5.active_audio()) == frame * 6

    # 真实 Silero 模型能加载，静音概率低
    model = vad_mod.SileroVad()
    p_silence = model.prob(np.zeros(frame, dtype=np.float32))
    assert 0.0 <= p_silence < 0.5, p_silence

    # 上下文：上一句文本会作为 prompt 传给转写接口
    captured = {}
    saved_t, saved_tr = speech.asr.transcribe, speech.translate.translate

    def fake_transcribe(base, wav, language=None, prompt="", **_kw):
        captured["prompt"] = prompt
        return "你好"

    def fake_translate(text, target, base, **_kw):
        return "Hello"

    speech.asr.transcribe = fake_transcribe
    speech.translate.translate = fake_translate
    try:
        worker = speech.SpeechWorker("http://x", "http://y", "zh", "en")
        worker._context = "上一句内容"
        worker._handle(np.zeros(16000, dtype=np.float32))
        assert captured.get("prompt") == "上一句内容", captured
    finally:
        speech.asr.transcribe = saved_t
        speech.translate.translate = saved_tr


def test_diarizer() -> None:
    """说话人分割：设置夹取；真实 diarizer 能加载；turn_cut/split 逻辑；worker 上下文重置。"""
    import json

    import numpy as np

    import diarize
    import speech

    # 设置：默认值 + 越界夹取
    tmp = Path(tempfile.mkdtemp())
    f = tmp / "vad.json"
    f.write_text(json.dumps({
        "vad_threshold": 2, "vad_min_silence_ms": 50,
        "vad_max_speech_s": 99, "speaker_split": "x",
    }), encoding="utf-8")
    cfg2 = settings_mod.Settings(f)
    assert cfg2.get("vad_threshold") == 0.9, cfg2.get("vad_threshold")
    assert cfg2.get("vad_min_silence_ms") == 200
    assert cfg2.get("vad_max_speech_s") == 30
    assert cfg2.get("speaker_split") is True

    # 真实模型能加载；静音不应产生说话人轮次
    d = diarize.Diarizer()
    sr = 16000
    assert d.turns(np.zeros(sr, dtype=np.float32)) == []

    # turn_cut：第一个"确认换人"的边界
    audio = np.zeros(sr * 4, dtype=np.float32)
    d.turns = lambda a: [(0.0, 1.2, 0), (1.2, 2.5, 1), (2.5, 3.6, 0)]  # type: ignore[assignment]
    assert d.turn_cut(audio) == int(round(1.2 * sr))
    # 同一人不切
    d.turns = lambda a: [(0.0, 1.0, 0), (1.2, 3.0, 0)]  # type: ignore[assignment]
    assert d.turn_cut(audio) is None
    # 新说话人持续太短（<0.6s）不切
    d.turns = lambda a: [(0.0, 1.5, 0), (1.5, 1.9, 1)]  # type: ignore[assignment]
    assert d.turn_cut(audio) is None

    # split：整段按说话人切
    d.turns = lambda a: [(0.0, 1.5, 0), (1.5, 3.0, 1)]  # type: ignore[assignment]
    parts = d.split(np.zeros(int(3.0 * sr), dtype=np.float32))
    assert len(parts) == 2, parts
    assert abs(parts[1][0] - int(1.5 * sr)) <= 2
    d.turns = lambda a: [(0.0, 3.0, 0)]  # type: ignore[assignment]
    assert d.split(audio) == [(0, len(audio))]

    # worker：整段按说话人切时第二段清空上下文
    captured = []
    saved_t, saved_tr = speech.asr.transcribe, speech.translate.translate
    speech.asr.transcribe = lambda base, wav, language=None, prompt="", **_kw: (
        captured.append(prompt) or "你好"
    )
    speech.translate.translate = lambda text, target, base, **_kw: "Hello"

    class FakeDiar:
        def split(self, a):
            return [(0, 8000), (8000, 16000)]

        def turn_cut(self, a):
            return None

    try:
        w = speech.SpeechWorker("http://x", "http://y", "zh", "en",
                                speaker_split=True, diarizer=FakeDiar())
        w._context = "上一句"
        w._handle_chunk(np.zeros(16000, dtype=np.float32), w._diarizer)
        assert captured == ["上一句", ""], captured

        # _cut_turns：从当前缓冲切出前面那一轮；切完置 pending_reset（下一段清上下文）
        captured.clear()

        class FakeSeg:
            in_speech = True

            def __init__(self):
                self.buf = np.zeros(16000 * 3, dtype=np.float32)

            def active_audio(self):
                return self.buf

            def cut_active(self, n):
                part = self.buf[:n]
                self.buf = self.buf[n:]
                return part

        class CutDiar:
            def turn_cut(self, a):
                return 16000 if len(a) > 16000 else None

            def split(self, a):
                return [(0, len(a))]

        w._context = "旧"
        w._cut_turns(FakeSeg(), CutDiar())
        assert captured == ["旧", ""], captured
    finally:
        speech.asr.transcribe = saved_t
        speech.translate.translate = saved_tr


def test_speech_panel() -> None:
    """语音翻译浮窗：只显示上一句 + 最新一句，自动覆盖；不影响其它模式的浮窗。"""
    import ui_asr
    from float_panel import ResultPanel

    app = QApplication.instance() or QApplication(sys.argv)
    cfg = make_cfg()
    page = ui_asr.AsrPage(cfg)
    panel = ResultPanel(mode="live")
    page._panel = panel
    try:
        page._on_segment("第一句原文", "First sentence.")
        assert panel.text() == "First sentence."
        assert panel.sub.isHidden(), "第一句没有上一句，小字应隐藏"
        # 0.7 秒内的下一句先排队，不立刻替换
        page._on_segment("第二句原文", "Second sentence.")
        assert panel.text() == "First sentence."
        assert len(page._lines) == 1
        page._last_show = 0.0
        page._pump_lines()
        assert panel.text() == "First sentence.\nSecond sentence."
        assert panel.sub.isHidden()
        page._last_show = 0.0
        page._on_segment("第三句原文", "Third sentence.")
        assert panel.text() == "Second sentence.\nThird sentence."
        assert panel.sub.isHidden()
        # 连续到达的结果只保留最新一条，避免在显示端排队播放过期译文
        page._last_show = 9e18
        page._on_segment("A", "Aline")
        page._on_segment("B", "Bline")
        assert [d for _, d in page._lines] == ["Bline"], page._lines
        page._last_show = 0.0
        page._pump_lines()
        assert panel.text() == "Third sentence.\nBline"
        # 旧 worker 的迟到信号不能污染当前会话
        old_worker = object()
        page._worker = object()
        page._on_segment("旧原文", "旧译文", worker=old_worker)
        page._worker = None
        assert "旧译文" not in panel.text()
        # 原文不再显示在浮窗里
        assert "原文" not in panel.sub.text()
        # 其它模式不变：live 仍是"上一段"语义、single 仍是单次浮窗
        live = ResultPanel(mode="live")
        live.set_prev("上一段译文")
        live.set_text("当前译文")
        assert live.sub.text() == "上一段译文" and live.text() == "当前译文"
        single = ResultPanel(mode="single")
        single.set_source("原句")
        single.set_text("译文")
        assert single.sub.text() == "原句" and single.text() == "译文"
        live.close()
        single.close()
    finally:
        panel.blockSignals(True)
        panel.close()
        page.deleteLater()
        app.processEvents()


def test_float_panel() -> None:
    from float_panel import ResultPanel

    app = QApplication.instance() or QApplication(sys.argv)
    panel = ResultPanel(mode="single", opacity=92, font_size=18, autoclose_sec=0)
    panel.set_pair("英文 → 中文")
    panel.set_source("hello world")
    panel.set_text("你好，世界")
    assert panel.text() == "你好，世界"
    assert panel.sub.isVisibleTo(panel)
    panel.move_near((100, 100, 400, 120), 1.0)
    g = panel.geometry()
    assert g.width() >= 320 and g.x() >= 0
    panel.set_paused(True)
    panel.set_font_size(22)
    panel.set_opacity(70)
    panel.set_status("翻译已暂停")
    assert panel.status_text() == "翻译已暂停"
    assert not panel.status.isHidden(), "状态行应显示"
    panel.set_status("")
    assert panel.status.isHidden(), "传空应隐藏状态行"
    panel.close()

    live = ResultPanel(mode="live", opacity=60, font_size=17, size=(500, 320))
    live.place_over((600, 300, 300, 100))
    assert live.width() >= 320
    live.close()
    print(f"     单次浮窗 {g.width()}x{g.height()} @ ({g.x()},{g.y()})")


def test_float_panel_prev_sizes() -> None:
    """上一句/上一段明显小于正文：实时上段标签与语音两行都按约 0.8 倍。"""
    from float_panel import ResultPanel

    app = QApplication.instance() or QApplication(sys.argv)
    live = ResultPanel(mode="live", font_size=17, latest_bold=True)
    live.set_prev("上一段")
    live.set_text("最新一句")
    assert "font-size:14px" in live.sub.styleSheet(), live.sub.styleSheet()
    assert live.sub.font().pixelSize() == 14, live.sub.font().pixelSize()
    live.close()

    speech = ResultPanel(mode="live", font_size=17, latest_bold=False)
    speech.set_two_lines("上一句", "最新一句")
    assert speech.text() == "上一句\n最新一句"
    html = speech.body.document().toHtml().lower()
    assert "font-size:14px" in html, "语音浮窗上一句没有缩小到约 0.8 倍"
    speech.set_font_size(22)
    html = speech.body.document().toHtml().lower()
    assert "font-size:18px" in html, html[:500]
    assert speech.text() == "上一句\n最新一句"
    speech.close()

    single = ResultPanel(mode="single", font_size=17, latest_bold=False)
    single.set_source("原文")
    single.set_text("译文")
    assert "font-size:" in single.sub.styleSheet() or single.sub.font().pixelSize() >= 11
    single.close()
    app.processEvents()


def test_live_auto_pause_resume() -> None:
    """时间到且画面静止才停 OCR；画面在动不停；一变就恢复。"""
    import time as _time

    from PIL import Image, ImageDraw

    import capture
    from live import STILL_PAUSE, LiveSession, dhash

    def frame(black_left: bool) -> Image.Image:
        # 纯色图的 dHash 恒为 0，必须用有明暗结构的图才测得出"变了"
        im = Image.new("RGB", (100, 40), "white")
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 40, 40] if black_left else [60, 0, 100, 40], fill="black")
        return im

    img1, img2 = frame(True), frame(False)
    saved = capture.grab_region
    try:
        # A. 超时 + 画面静止 → 暂停
        s = LiveSession((0, 0, 100, 40), 1.0, None, "http://127.0.0.1:1", 60, 17)
        s._active_token = 1
        s._prev_hash = dhash(img1)
        s._still_since = _time.monotonic() - (STILL_PAUSE + 1)
        calls: list = []
        s._recognise = lambda img: calls.append(img)
        capture.grab_region = lambda _rect: img1
        s._tick()
        assert not calls, "静止超时后不应再识别"
        assert s.ocr_paused(), "静止超过 60s 应停 OCR"

        # B. 画面变化 → 立刻恢复
        capture.grab_region = lambda _rect: img2
        s._tick()
        assert calls, "画面变化后应立刻恢复识别"
        assert not s.ocr_paused()
        assert s.still_seconds() < 1

        # C. 超时但画面在动 → 不暂停（避免播放中反复停/启）
        s2 = LiveSession((0, 0, 100, 40), 1.0, None, "http://127.0.0.1:1", 60, 17)
        s2._active_token = 1
        s2._prev_hash = dhash(img1)
        s2._still_since = _time.monotonic() - (STILL_PAUSE + 1)
        s2._recognise = lambda img: None
        capture.grab_region = lambda _rect: img2
        s2._tick()
        assert not s2.ocr_paused(), "画面在动时不该自动暂停"
    finally:
        capture.grab_region = saved


def test_overlay_paints() -> None:
    import capture
    from PIL import Image

    from overlay import Overlay

    app = QApplication.instance() or QApplication(sys.argv)
    shot = capture.Shot(Image.new("RGB", (800, 600), "white"), 0, 0, 800, 600)
    ov = Overlay(shot, 1.0)
    assert ov.width() == 800 and ov.height() == 600
    ov.close()


def test_ocr_fallback() -> None:
    """没有检测框时不应再跑第二个引擎（两个引擎共用同一个 det）。"""
    from PIL import Image

    import ocr

    calls: list[str] = []
    saved_run = ocr._run
    saved_lang = ocr._last_auto_lang
    img = Image.new("RGB", (40, 20), "white")
    try:
        ocr._last_auto_lang = "zh"

        def run_none(_img, lang):
            calls.append(lang)
            return [], 0

        ocr._run = run_none
        ocr.recognize_auto(img)
        assert calls == ["zh"], f"零检测框却跑了 {calls}"

        calls.clear()

        def run_boxes(_img, lang):
            calls.append(lang)
            return [], 2      # 有框但没认出字 → 值得换识别模型

        ocr._run = run_boxes
        ocr.recognize_auto(img)
        assert calls == ["zh", "ru"], f"应回退一次，实际 {calls}"

        calls.clear()

        def run_ok(_img, lang):
            calls.append(lang)
            return [ocr.Line("hello world", 0.9, 0, 0, 10, 10)], 1

        ocr._run = run_ok
        ocr._last_auto_lang = "zh"
        ocr.recognize_auto(img)
        assert calls == ["zh"], f"成功时应只跑一次，实际 {calls}"
        assert ocr._last_auto_lang == "zh"
    finally:
        ocr._run = saved_run
        ocr._last_auto_lang = saved_lang


def test_ocr_threads() -> None:
    """线程设置要真的传给两个 session；改值要清缓存；非法值回落默认。"""
    import ocr

    captured: dict = {}
    saved = ocr.RapidOCR

    class Fake:
        def __init__(self, params=None, **_kw):
            captured.clear()
            captured.update(params or {})

        def __call__(self, _arr):
            return type("R", (), {"txts": [], "scores": [], "boxes": None})()

    ocr.RapidOCR = Fake
    try:
        ocr._engines.clear()
        ocr.set_threads(4)
        ocr.engine("zh")
        assert captured.get("EngineConfig.onnxruntime.intra_op_num_threads") == 4
        assert captured.get("EngineConfig.onnxruntime.inter_op_num_threads") == 1

        ocr.set_threads(0)
        assert not ocr._engines, "改线程数应清空引擎缓存"
        ocr.engine("zh")
        assert "EngineConfig.onnxruntime.intra_op_num_threads" not in captured

        ocr.set_threads(999)
        assert ocr.threads() == 4, "非法值应回落默认 4"
    finally:
        ocr.RapidOCR = saved
        ocr.set_threads(4)
        ocr._engines.clear()


def test_live_still_timer() -> None:
    """时间制降频：10s → 2 倍，60s（且画面静止）→ 停 OCR；新内容/改间隔复位。"""
    import time as _time

    from live import STILL_DOUBLE, STILL_PAUSE, LiveSession

    s = LiveSession((0, 0, 100, 40), 1.0, None, "http://127.0.0.1:1", 60, 17,
                    interval_ms=500)
    s._active_token = 1
    s._still_since = _time.monotonic()
    assert s._factor() == 1

    s._still_since = _time.monotonic() - (STILL_DOUBLE + 0.5)
    assert s._factor() == 2, "超过 10s 应翻到 2 倍"

    s._still_since = _time.monotonic() - (STILL_PAUSE + 0.5)
    assert s.still_seconds() >= STILL_PAUSE

    s._on_done(1, "hello", "你好", "")          # 新内容 → 重新计时
    assert s.still_seconds() < 1 and s._factor() == 1

    s._still_since = _time.monotonic() - 5
    s._on_done(1, "hello", "你好", "")          # 同文 → 不重置
    assert s.still_seconds() >= 4.5

    s._still_since = _time.monotonic() - 5
    s._on_done(1, "", "", "")                   # 空结果 → 不重置
    assert s.still_seconds() >= 4.5

    s.set_interval(800)                         # 改间隔 → 复位
    assert s.still_seconds() < 1


def test_live_watchdog() -> None:
    """看门狗只取消旧 worker，不解锁 busy；旧的收尾不能清新一轮。"""
    from PySide6.QtCore import QObject

    from live import BUSY_WATCHDOG, LiveSession

    sess = LiveSession((0, 0, 100, 40), 1.0, None, "http://127.0.0.1:1", 60, 17)
    class DummyWorker:
        def __init__(self):
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    worker = DummyWorker()
    sess._busy = True
    sess._busy_since = 100.0
    sess._worker = worker
    sess._token = 3
    sess._active_token = 3

    sess._watchdog(100.0 + BUSY_WATCHDOG - 1)
    assert sess._busy and sess._active_token == 3, "未超时不该解锁"
    assert not worker.cancelled, "未超时不该取消"

    sess._watchdog(100.0 + BUSY_WATCHDOG + 1)
    assert sess._busy, "旧 worker 未结束前不能解锁，否则会并发两个 OCR"
    assert sess._active_token == 3, "token 保留到旧 worker 真正结束"
    assert worker.cancelled, "超时应发出取消请求"

    dummy = QObject()
    sess._token = 4
    sess._active_token = 4
    sess._busy = True
    sess._on_worker_finished(3, dummy)      # 过期 worker 收尾
    assert sess._busy is True, "旧 worker 不应清掉新一轮的 busy"
    sess._on_worker_finished(4, dummy)      # 当前 worker 收尾
    assert sess._busy is False


def test_settings_validation_and_reset() -> None:
    """运行时 set 也校验；恢复默认覆盖配置项但不挪窗口/页面。"""
    tmp = Path(tempfile.mkdtemp())
    cfg = settings_mod.Settings(tmp / "settings.json")
    cfg.set("font_size", 999)
    assert cfg.get("font_size") == settings_mod.FONT_RANGE[1]
    cfg.set("live_interval_ms", 1)
    assert cfg.get("live_interval_ms") == settings_mod.LIVE_INTERVAL_RANGE[0]
    cfg.set("ocr_threads", 7)
    assert cfg.get("ocr_threads") == 4
    cfg.set("target", "bad")
    assert cfg.get("target") == "auto"
    cfg.set("vad_threshold", 2)
    assert cfg.get("vad_threshold") == 0.9
    cfg.set("asr_language", "xx")
    assert cfg.get("asr_language") == "zh"
    cfg.set("window", ["bad"])
    assert cfg.get("window") is None

    cfg.set("target", "en")
    cfg.set("live_interval_ms", 900)
    cfg.set("ocr_threads", 8)
    cfg.set("asr_language", "en")
    cfg.set("speech_target", "fr")
    cfg.set("font_size", 24)
    cfg.set("window", [15, 25, 1000, 700])
    cfg.set("page", 3)
    cfg.set_hotkey("capture", "ctrl+alt+q")
    cfg.save()
    cfg.reset_defaults()
    assert cfg.get("target") == "auto"
    assert cfg.get("live_interval_ms") == 500
    assert cfg.get("ocr_threads") == 4
    assert cfg.get("asr_language") == "zh"
    assert cfg.get("speech_target") == "zh"
    assert cfg.get("font_size") == 17
    assert cfg.hotkeys() == dict(settings_mod.DEFAULT_HOTKEYS)
    assert cfg.get("window") == [15, 25, 1000, 700], "窗口状态不应被重置"
    assert cfg.get("page") == 3, "当前页面不应被重置"
    reloaded = settings_mod.Settings(cfg.path)
    assert reloaded.get("live_interval_ms") == 500
    assert reloaded.get("ocr_threads") == 4


def test_opacity_migration() -> None:
    """旧的实时/单次两个透明度合并为一个：优先保留用户改过的那个。"""
    import json

    tmp = Path(tempfile.mkdtemp())
    cases = [
        ({"opacity": 50, "opacity_single": 92}, 50),
        ({"opacity_single": 77}, 77),
        ({"opacity": 60, "opacity_single": 80}, 80),
        ({"opacity": 70, "opacity_single": 80}, 70),
        ({"opacity": 50}, 50),
        ({"opacity": 60, "opacity_single": 92}, 60),
    ]
    for i, (raw, expected) in enumerate(cases):
        f = tmp / f"opacity_{i}.json"
        f.write_text(json.dumps(raw), encoding="utf-8")
        cfg = settings_mod.Settings(f)
        assert cfg.get("opacity") == expected, (raw, cfg.get("opacity"))
        cfg.save()
        saved = json.loads(f.read_text(encoding="utf-8"))
        assert "opacity_single" not in saved, saved


def test_service_identity_and_ports() -> None:
    """服务身份校验、端口区间隔离、启动取消、可中断 HTTP。"""
    import http.server
    import threading

    import asr
    import http_client
    import paths
    import server
    import translate
    from cancel import Cancelled

    assert asr.ASR_PORT_PREFERRED > server.paths.DEFAULT_PORT + server.PORT_TRIES, \
        "语音服务与翻译服务端口区间不能重叠"

    expected = Path(tempfile.mkdtemp()) / "model.gguf"
    expected.write_text("x", encoding="utf-8")
    saved_health = translate.health
    saved_find = paths.find_model
    saved_props = server.llama_props
    try:
        translate.health = lambda *_a, **_k: True
        paths.find_model = lambda: expected
        server.llama_props = lambda *_a, **_k: {"model_path": str(expected)}
        assert server.is_translation_service("http://x")
        server.llama_props = lambda *_a, **_k: {"model_path": "other.gguf"}
        assert not server.is_translation_service("http://x")
    finally:
        translate.health = saved_health
        paths.find_model = saved_find
        server.llama_props = saved_props

    cancel = threading.Event()
    cancel.set()
    ok, msg = server.ensure(
        "http://127.0.0.1:1", 1, handle=server.ServerHandle(), cancel=cancel
    )
    assert not ok and msg == "已取消", (ok, msg)

    started = threading.Event()
    release = threading.Event()

    class SlowHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            started.set()
            release.wait(1.0)
            try:
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
            except Exception:  # noqa: BLE001
                pass

        def log_message(self, *_a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_thread.start()
    cancel_ev = threading.Event()
    result: dict = {}

    def call():
        try:
            result["value"] = http_client.request(
                "GET", f"http://127.0.0.1:{srv.server_address[1]}/slow",
                timeout=5, cancel=cancel_ev,
            )
        except Exception as e:  # noqa: BLE001
            result["error"] = e

    try:
        t = threading.Thread(target=call)
        t.start()
        assert started.wait(2.0), "慢请求未到达服务端"
        cancel_ev.set()
        t.join(0.5)
        assert not t.is_alive(), "取消没有中断阻塞中的 HTTP 请求"
        assert isinstance(result.get("error"), Cancelled), result
        assert not any(
            th.name == "lt-http-cancel" for th in threading.enumerate()
        ), "取消监视线程未退出"
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


def test_translate_text_helpers() -> None:
    """长文本分块、截断检测、取消。"""
    import threading

    import translate
    from cancel import Cancelled

    text = "第一句话。第二句话！第三句话？" * 60
    chunks = translate.split_text(text)
    assert len(chunks) > 1
    assert all(len(c) <= translate.MAX_INPUT_CHARS for c in chunks)
    assert "".join(chunks) == text
    assert translate.split_text("short") == ["short"]

    saved = translate._post
    calls: list[dict] = []

    def fake_post(_base, payload, _timeout):
        calls.append(payload)
        return {
            "content": "译文",
            "stop_type": "limit",
            "tokens_predicted": payload["n_predict"],
        }

    translate._post = fake_post
    try:
        dst, truncated = translate.translate_ex("a" * 1200, "zh")
        assert dst and truncated is True
        assert len(calls) >= 3, len(calls)
        assert all(len(c["prompt"]) < 2000 for c in calls)

        cancel = threading.Event()
        cancel.set()
        try:
            translate.translate_ex("hello", "zh", cancel=cancel)
        except Cancelled:
            pass
        else:
            raise AssertionError("取消标志没有生效")
    finally:
        translate._post = saved


def test_http_client_chunked() -> None:
    """手写 HTTP 客户端能解析 chunked 响应。"""
    import http.server
    import threading

    import http_client

    class ChunkHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n")

        def log_message(self, *_a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ChunkHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        data = http_client.request(
            "GET", f"http://127.0.0.1:{srv.server_address[1]}/chunked",
            timeout=3,
        )
        assert data == b"hello world", data
    finally:
        srv.shutdown()
        srv.server_close()


def test_overlay_close_cancels() -> None:
    """Alt+F4/close 也必须发 canceled，且不能重复发。"""
    import capture
    from PIL import Image

    from overlay import Overlay

    app = QApplication.instance() or QApplication(sys.argv)
    shot = capture.Shot(Image.new("RGB", (200, 100), "white"), 0, 0, 200, 100)
    ov = Overlay(shot, 1.0)
    events: list[int] = []
    ov.canceled.connect(lambda: events.append(1))
    ov.show()
    app.processEvents()
    ov.close()
    app.processEvents()
    assert events == [1], events
    ov._cancel()
    assert events == [1], events


def test_live_panel_close_clears_state() -> None:
    """浮窗关闭/会话停止后，MainWindow._live 必须清空，且 stop 幂等。"""
    app = QApplication.instance() or QApplication(sys.argv)
    cfg = make_cfg()
    win = ui_main.MainWindow(cfg, "http://127.0.0.1:1", 1, "")
    try:
        session = object()
        win._live = session
        win._paused_live_for_selection = True
        win._on_live_finished(session)
        assert win._live is None
        assert win._paused_live_for_selection is False
        # 不匹配的旧会话不能误清掉当前会话
        current = object()
        win._live = current
        win._on_live_finished(object())
        assert win._live is current
        win._live = None

        from live import LiveSession

        s = LiveSession((0, 0, 100, 40), 1.0, None, "http://127.0.0.1:1", 60, 17)
        events: list[int] = []
        s.finished.connect(lambda: events.append(1))
        s.stop()
        s.stop()
        assert events == [1], events
    finally:
        win.close()
        app.processEvents()


def test_main_close_closes_overlay() -> None:
    """关闭主窗口时遮罩必须一起关掉，不能留下隐藏的顶层窗口。"""
    import capture
    from PIL import Image

    from overlay import Overlay

    app = QApplication.instance() or QApplication(sys.argv)
    cfg = make_cfg()
    win = ui_main.MainWindow(cfg, "http://127.0.0.1:1", 1, "")
    shot = capture.Shot(Image.new("RGB", (200, 100), "white"), 0, 0, 200, 100)
    ov = Overlay(shot, 1.0)
    ov.show()
    app.processEvents()
    win._overlay = ov
    win._selecting = True
    try:
        win.close()
        app.processEvents()
        assert not ov.isVisible(), "主窗口关闭后遮罩仍可见"
    finally:
        if ov.isVisible():
            ov.close()
        app.processEvents()


def test_bounded_audio_buffer() -> None:
    """录音缓冲有界：溢出丢最旧并置 gap；正常取走不丢数据、无 gap。"""
    import numpy as np

    import audio

    rec = audio.SystemAudioRecorder()
    block = np.zeros(320, dtype=np.float32)
    for _ in range(audio._MAX_BLOCKS + 3):
        rec._enqueue_block(block, 0.02, 0.5)
    assert rec.dropped_blocks == 3, rec.dropped_blocks
    assert rec.dropped_seconds > 0
    pcm, seconds, peak, gap = rec.pop_pcm_info()
    assert gap is True
    assert len(pcm) == audio._MAX_BLOCKS * 320
    assert abs(seconds - audio._MAX_BLOCKS * 0.02) < 1e-6
    assert abs(peak - 0.5) < 1e-6
    pcm2, _s2, _p2, gap2 = rec.pop_pcm_info()
    assert pcm2.size == 0 and gap2 is False

    rec2 = audio.SystemAudioRecorder()
    rec2._enqueue_block(block, 0.02, 0.1)
    rec2._enqueue_block(block, 0.02, 0.2)
    pcm3, _s3, peak3, gap3 = rec2.pop_pcm_info()
    assert len(pcm3) == 640 and gap3 is False and abs(peak3 - 0.2) < 1e-6
    rec2._enqueue_block(block, 0.02, 0.3)
    _p4, _s4, _pk4, gap4 = rec2.pop_pcm_info()
    assert gap4 is False, "正常连续块不应有 gap"


def test_bounded_queue_drop_and_expire() -> None:
    """队列满丢最旧；过期项在 get 时被丢弃。"""
    import time as _time

    import speech

    q = speech._BoundedQueue(2, max_age=0.05)
    for i in range(3):
        q.put(speech._TextItem(i, 1, f"t{i}", _time.monotonic()))
    assert q.dropped_full == 1
    a = q.get(0.1)
    b = q.get(0.1)
    assert a.seq == 1 and b.seq == 2
    assert q.get(0.01) is None
    q.put(speech._TextItem(9, 1, "old", _time.monotonic() - 1.0))
    assert q.get(0.01) is None
    assert q.dropped_expired >= 1
    stats = q.stats()
    assert stats["max_depth"] <= stats["maxsize"]


def test_speech_pipeline_decoupling() -> None:
    """分析线程不被慢 ASR 阻塞；队列丢弃后 ASR 上下文重置；停止可取消。"""
    import json
    import threading
    import time as _time

    import numpy as np

    import speech

    class FakeRec:
        def __init__(self, n):
            self.blocks = [
                (np.zeros(1600, dtype=np.float32), 0.1, 0.1, False)
                for _ in range(n)
            ]
            self.error = None
            self.stopped = False

        def start(self):
            pass

        def stop(self):
            self.stopped = True
            return b"", 0.0

        def pop_pcm_info(self):
            if self.blocks:
                return self.blocks.pop(0)
            return np.zeros(0, dtype=np.float32), 0.0, 0.0, False

    class FakeSeg:
        def __init__(self):
            self.in_speech = False
            self.feed_calls = 0
            self.resets = 0

        def reset(self):
            self.resets += 1

        def feed(self, _pcm):
            self.feed_calls += 1
            return [np.zeros(6400, dtype=np.float32)]

    asr_calls: list[str] = []
    tr_calls: list[str] = []
    events: list[tuple[str, str]] = []
    first_asr_started = threading.Event()
    release_asr = threading.Event()

    def fake_transcribe(base, wav, language=None, prompt="", timeout=None,
                        cancel=None, **_kw):
        asr_calls.append(prompt)
        if len(asr_calls) == 1:
            first_asr_started.set()
            release_asr.wait(2.0)
        return f"text-{len(asr_calls)}"

    def fake_translate(text, target, base, timeout=None, cancel=None, **_kw):
        tr_calls.append(text)
        return f"译文-{text}"

    saved_t, saved_tr = speech.asr.transcribe, speech.translate.translate
    saved_size = speech.SEGMENT_QUEUE_SIZE
    speech.asr.transcribe = fake_transcribe
    speech.translate.translate = fake_translate
    speech.SEGMENT_QUEUE_SIZE = 1       # 让三段在 ASR 处理第一段时发生丢弃
    app = QApplication.instance() or QApplication(sys.argv)
    rec = FakeRec(3)
    seg = FakeSeg()
    log_path = Path(tempfile.mkdtemp()) / "speech_sessions.jsonl"
    worker = speech.SpeechWorker(
        "http://x", "http://y", "zh", "en",
        speaker_split=False, recorder=rec, segmenter=seg, log_path=log_path,
    )
    worker.segment.connect(lambda s, d: events.append((s, d)))
    try:
        worker.start()
        assert first_asr_started.wait(2.0), "ASR 没有开始"
        deadline = _time.monotonic() + 2.0
        while seg.feed_calls < 3 and _time.monotonic() < deadline:
            app.processEvents()
            _time.sleep(0.02)
        assert seg.feed_calls == 3, "分析线程被慢 ASR 阻塞了"
        _time.sleep(0.15)               # 让第 3 段完成入队/淘汰
        release_asr.set()
        deadline = _time.monotonic() + 2.0
        while not tr_calls and _time.monotonic() < deadline:
            app.processEvents()
            _time.sleep(0.02)
        assert tr_calls, "翻译线程没有收到文本"
        deadline = _time.monotonic() + 2.0
        while len(asr_calls) < 2 and _time.monotonic() < deadline:
            app.processEvents()
            _time.sleep(0.02)
        # 第 1 段处理时队列里的第 2 段被第 3 段淘汰，序号出现缺口；
        # 第 3 段应清空上下文，所以 prompt 应为空。
        assert len(asr_calls) >= 2, asr_calls
        assert asr_calls[-1] == "", f"队列丢段后上下文未重置: {asr_calls}"
    finally:
        release_asr.set()
        worker.stop()
        worker.wait(3000)
        app.processEvents()
        speech.asr.transcribe = saved_t
        speech.translate.translate = saved_tr
        speech.SEGMENT_QUEUE_SIZE = saved_size
    assert rec.stopped, "停止后录音器未停止"
    assert not worker.isRunning()
    stats = worker.stats()
    assert stats["segment_queue"]["dropped_full"] >= 1
    assert stats["overloaded"] is True
    assert "segment_queue_full" in stats["overload_reasons"], stats
    assert stats["asr"]["calls"] >= 2, stats
    assert stats["translate"]["calls"] >= 1, stats
    assert stats["segments_emitted"] >= 1, stats
    assert stats["translations_emitted"] >= 1, stats
    assert log_path.exists(), "结构化会话日志未生成"
    row = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert row["event"] == "speech_session"
    assert row["metrics"]["overloaded"] is True


def test_speech_pipeline_stop_during_slow_asr() -> None:
    """停止翻译时取消事件能快速结束卡住的 ASR，不等到超时。"""
    import threading
    import time as _time

    import numpy as np

    import speech

    class FakeRec:
        def __init__(self):
            self.error = None
            self.sent = False

        def start(self):
            pass

        def stop(self):
            return b"", 0.0

        def pop_pcm_info(self):
            if not self.sent:
                self.sent = True
                return np.zeros(1600, dtype=np.float32), 0.1, 0.1, False
            return np.zeros(0, dtype=np.float32), 0.0, 0.0, False

    class FakeSeg:
        in_speech = False

        def reset(self):
            pass

        def feed(self, pcm):
            return [np.zeros(6400, dtype=np.float32)]

    started = threading.Event()

    def slow_transcribe(base, wav, language=None, prompt="", timeout=None,
                        cancel=None, **_kw):
        started.set()
        if cancel is not None and cancel.wait(5.0):
            raise speech.Cancelled()
        return "慢结果"

    saved_t = speech.asr.transcribe
    speech.asr.transcribe = slow_transcribe
    app = QApplication.instance() or QApplication(sys.argv)
    worker = speech.SpeechWorker(
        "http://x", "http://y", "zh", "en",
        speaker_split=False, recorder=FakeRec(), segmenter=FakeSeg(),
    )
    try:
        worker.start()
        assert started.wait(2.0)
        t0 = _time.monotonic()
        worker.stop()
        assert worker.wait(2000), "停止后 worker 未及时退出"
        assert _time.monotonic() - t0 < 1.5
        assert not worker.isRunning()
    finally:
        worker.stop()
        worker.wait(2000)
        speech.asr.transcribe = saved_t
        app.processEvents()


def test_speech_pipeline_asr_translate_parallel() -> None:
    """翻译线程被慢请求占用时，ASR 线程仍可识别下一段。"""
    import threading
    import time as _time

    import numpy as np

    import speech

    class FakeRec:
        def __init__(self, n):
            self.blocks = [
                (np.zeros(1600, dtype=np.float32), 0.1, 0.1, False)
                for _ in range(n)
            ]
            self.error = None

        def start(self):
            pass

        def stop(self):
            return b"", 0.0

        def pop_pcm_info(self):
            if self.blocks:
                return self.blocks.pop(0)
            return np.zeros(0, dtype=np.float32), 0.0, 0.0, False

    class FakeSeg:
        in_speech = False

        def reset(self):
            pass

        def feed(self, _pcm):
            return [np.zeros(6400, dtype=np.float32)]

    asr_calls: list[str] = []
    tr_calls: list[str] = []
    tr_started = threading.Event()
    release_tr = threading.Event()

    def fake_transcribe(base, wav, language=None, prompt="", timeout=None,
                        cancel=None, **_kw):
        asr_calls.append(prompt)
        return f"text-{len(asr_calls)}"

    def fake_translate(text, target, base, timeout=None, cancel=None, **_kw):
        tr_calls.append(text)
        if len(tr_calls) == 1:
            tr_started.set()
            release_tr.wait(2.0)
        return f"译文-{text}"

    saved_t, saved_tr = speech.asr.transcribe, speech.translate.translate
    speech.asr.transcribe = fake_transcribe
    speech.translate.translate = fake_translate
    app = QApplication.instance() or QApplication(sys.argv)
    worker = speech.SpeechWorker(
        "http://x", "http://y", "zh", "en",
        speaker_split=False, recorder=FakeRec(2), segmenter=FakeSeg(),
    )
    try:
        worker.start()
        assert tr_started.wait(2.0), "翻译没有开始"
        deadline = _time.monotonic() + 2.0
        while len(asr_calls) < 2 and _time.monotonic() < deadline:
            app.processEvents()
            _time.sleep(0.02)
        assert len(asr_calls) >= 2, f"ASR 被翻译线程阻塞: {asr_calls}"
    finally:
        release_tr.set()
        worker.stop()
        worker.wait(3000)
        app.processEvents()
        speech.asr.transcribe = saved_t
        speech.translate.translate = saved_tr


def main() -> int:
    check("组合键解析/校验", test_hotkey_parse)
    check("历史读写", test_history)
    check("OCR 语种回退", test_ocr_fallback)
    check("OCR 线程设置", test_ocr_threads)
    check("实时看门狗", test_live_watchdog)
    check("实时降频(时间制)", test_live_still_timer)
    check("四页构造与联动", test_pages)
    check("语音转文字基础件", test_asr_audio)
    check("VAD 切句与上下文", test_vad_segmenter)
    check("说话人分割与设置", test_diarizer)
    check("语音翻译浮窗滚动", test_speech_panel)
    check("浮窗行为", test_float_panel)
    check("浮窗上一句字号", test_float_panel_prev_sizes)
    check("自动暂停/恢复", test_live_auto_pause_resume)
    check("遮罩构造", test_overlay_paints)
    check("设置校验与恢复默认", test_settings_validation_and_reset)
    check("透明度配置迁移", test_opacity_migration)
    check("服务身份与端口", test_service_identity_and_ports)
    check("长文本翻译与取消", test_translate_text_helpers)
    check("可中断 HTTP / chunked", test_http_client_chunked)
    check("遮罩关闭取消信号", test_overlay_close_cancels)
    check("实时浮窗关闭状态", test_live_panel_close_clears_state)
    check("主窗口关闭清理遮罩", test_main_close_closes_overlay)
    check("有界音频缓冲", test_bounded_audio_buffer)
    check("有界队列丢弃/过期", test_bounded_queue_drop_and_expire)
    check("语音流水线解耦", test_speech_pipeline_decoupling)
    check("语音流水线停止取消", test_speech_pipeline_stop_during_slow_asr)
    check("ASR/翻译并行", test_speech_pipeline_asr_translate_parallel)
    print()
    failed = 0
    for name, ok, err in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  -> {err}" if err else ""))
        failed += 0 if ok else 1
    print(f"\n{len(results) - failed}/{len(results)} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
