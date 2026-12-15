from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, r"E:\Sheeran\LocalTranslator\tests")
from compare_models import A, BOS, EOS_TEXT, EOT_TEXT, U, health, wait_ready  # noqa: E402

CASES = [
    ("zh->en 段落", "人工智能正在改变世界。本地推理让隐私更安全，因为所有数据都留在你的电脑上，"
                    "不会上传到任何服务器。这对处理敏感文档特别有用。", "英文"),
    ("es->zh", "La inferencia local protege tu privacidad, pero consume bastante memoria de la GPU.", "中文"),
    ("en->zh 段落", "Screenshot translation works by capturing a region of the screen, running OCR on it, "
                     "and then passing the recognized text to a local model. No network is involved.",
     "中文"),
    ("zh->ja", "这台机器上的翻译模型完全在本地运行。", "日语"),
]


def translate(base: str, text: str, target: str) -> tuple[str, dict]:
    payload = {
        "prompt": f"{BOS}{U}把下面这段话翻译成{target}，只输出译文，不要任何解释：\n{text}{A}",
        "n_predict": 512,
        "temperature": 0.0,
        "top_k": 1,
        "repeat_penalty": 1.05,
        "stop": [EOS_TEXT, EOT_TEXT],
        "stream": False,
    }
    req = urllib.request.Request(
        base + "/completion",
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        out = json.loads(r.read().decode())
    content = (out.get("content") or "").strip()
    for m in (EOS_TEXT, EOT_TEXT):
        if m in content:
            content = content.split(m)[0].strip()
    return content, out.get("timings", {})


if __name__ == "__main__":
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    model, exe, port = args["--model"], args["--exe"], int(args.get("--port", "8090"))
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [exe, "-m", model, "-ngl", "99", "-c", "4096",
         "--host", "127.0.0.1", "--port", str(port), "-np", "1"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_ready(proc, base)
        for name, text, tgt in CASES:
            t0 = time.perf_counter()
            out, tm = translate(base, text, tgt)
            dt = (time.perf_counter() - t0) * 1000
            print(f"\n### {name}  ({dt:.0f} ms, gen={tm.get('predicted_n')} tok)")
            print(f"SRC: {text}")
            print(f"DST: {out}")
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except Exception:  # noqa: BLE001
            proc.kill()
