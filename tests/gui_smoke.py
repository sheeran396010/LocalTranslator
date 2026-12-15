import os
import sys
import traceback

APP = r"E:\Sheeran\LocalTranslator\app"
sys.path.insert(0, APP)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

try:
    from PySide6.QtWidgets import QApplication

    import settings as settings_mod
    import ui_main

    app = QApplication(sys.argv)
    print("QApplication ok")
    cfg = settings_mod.Settings(r"E:\Sheeran\LocalTranslator\tests\tmp_settings.json")
    print("settings ok")
    port, note = ui_main.server.resolve_port(ui_main.DEFAULT_PORT)
    print("port", port, repr(note))
    win = ui_main.MainWindow(cfg, f"http://127.0.0.1:{port}", port, note)
    print("MainWindow ok, title=", win.windowTitle())
    print("note hidden:", win.capture_page.note.isHidden())
    win.close()
    print("closed ok")
except Exception:
    traceback.print_exc()
    sys.exit(1)
