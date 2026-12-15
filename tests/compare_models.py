"""对比测试：现有 1.5 模型 vs Hy-MT3，并检查是否要加 BOS。

用法：
    python tests/compare_models.py --exe <llama-server.exe> --model <gguf> --port 8090
每次跑完自动收掉服务。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request

BOS = "<\uff5chy_begin\u2581of\u2581sentence\uff5c>"
U = "<\uff5chy_User\uff5c>"
A = "<\uff5chy_Assistant\uff5c>"
EOS_TEXT = "<\uff5chy_place\u2581holder\u2581no\u25812\uff5c>"
EOT_TEXT = "<\uff5chy_EOT\uff5c>"

SAMPLES = [
    ("zh->en", "当这是二手书店收书估价吗！", "英文"),
    ("zh->en", "人工智能正在改变世界，本地推理让隐私更安全。", "英文"),
    ("en->zh", "All inference runs on this machine.", "中文"),
    ("ja->zh", "この街には古い路地がたくさんある。", "中文"),
    ("zh->en", "请把这句话翻译得正式一点：这事我没法答应。", "英文"),
]


def health(base: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(base + "/health", timeout=timeout) as r:
            return json.loads(r.read().decode()).get("status") == "ok"
    except Exception:
        return False


def wait_ready(proc: subprocess.Popen, base: str, timeout: float = 180) -> float:
    t0 = time.perf_counter()
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            raise SystemExit(f"server exited early: {proc.returncode}")
        if health(base):
            return (time.perf_counter() - t0) * 1000
        time.sleep(0.3)
    raise SystemExit("server not ready")


def translate(base: str, text: str, target_name: str, with_bos: bool) -> tuple[str, dict]:
    body = f"{U}把下面这段话翻译成{target_name}，只输出译文，不要任何解释：\n{text}{A}"
    if with_bos:
        body = BOS + body
    payload = {
        "prompt": body,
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
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.loads(r.read().decode())
    content = (out.get("content") or "").strip()
    for m in (EOS_TEXT, EOT_TEXT):
        if m in content:
            content = content.split(m)[0].strip()
    return content, out.get("timings", {})


def run(model: str, exe: str, port: int, tag: str) -> None:
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [exe, "-m", model, "-ngl", "99", "-c", "4096",
         "--host", "127.0.0.1", "--port", str(port), "-np", "1"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        load_ms = wait_ready(proc, base)
        print(f"\n########## {tag} ##########")
        print(f"load: {load_ms:.0f} ms")
        for probe in (False, True):
            print(f"\n--- prompt {'带 BOS' if probe else '不带 BOS'} ---")
            for name, text, tgt in SAMPLES:
                try:
                    out, tm = translate(base, text, tgt, probe)
                    print(f"[{name}] {text}")
                    print(f"   -> {out}")
                    print(f"      gen={tm.get('predicted_n')} tok  {tm.get('predicted_per_second', 0):.0f} tok/s")
                except Exception as e:  # noqa: BLE001
                    print(f"[{name}] ERROR {e}")
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except Exception:  # noqa: BLE001
            proc.kill()


if __name__ == "__main__":
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    run(args["--model"], args["--exe"], int(args.get("--port", "8090")), args.get("--tag", "model"))
