# -*- coding: utf-8 -*-
"""翻译层：调用本地 llama-server 的 /completion 接口。

关键约束（实测得出，别改）：
  1. 必须用 <｜hy_begin▁of▁sentence｜><｜hy_User｜>...<｜hy_Assistant｜> 包裹。
     Hy-MT3 的 chat template 就是以 BOS 开头的，缺了它模型会把"翻译指令"当成
     正文的一部分（实测会漏译前半句）；Hy-MT1.5 加了 BOS 也无副作用。
     裸文本会被模型判为无需回答
  2. EOS 已是 120020，服务端会自己停；仍额外传 stop 做双保险
  3. 逐段翻译，保持段落顺序一对一
  4. 提示词必须用"严格模板"（这段话 + 只输出译文 + 换行）：
     实测模型对宽松写法（"把这句话翻译成…："）鲁棒性差，会原样返回原文
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import http_client
import langs
from cancel import Cancelled

BOS = "<\uff5chy_begin\u2581of\u2581sentence\uff5c>"
U = "<\uff5chy_User\uff5c>"
A = "<\uff5chy_Assistant\uff5c>"
EOS_TEXT = "<\uff5chy_place\u2581holder\u2581no\u25812\uff5c>"
EOT_TEXT = "<\uff5chy_EOT\uff5c>"

# 一次请求最多送这么多字符。超过后按句子/空白切开，既避免超出上下文，
# 也避免单次生成达到 n_predict 上限时把后面的段落直接截断。
MAX_INPUT_CHARS = 500
MAX_N_PREDICT = 1024


class TranslateError(RuntimeError):
    pass


def _post(base: str, payload: dict, timeout: float) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/completion",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def health(base: str, timeout: float = 3.0, cancel=None) -> bool:
    try:
        if cancel is None:
            with urllib.request.urlopen(base.rstrip("/") + "/health", timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8")).get("status") == "ok"
        raw = http_client.request(
            "GET", base.rstrip("/") + "/health",
            timeout=timeout, cancel=cancel,
        )
        return json.loads(raw.decode("utf-8")).get("status") == "ok"
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        return False


def _post_cancellable(base: str, payload: dict, timeout: float, cancel) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    raw = http_client.request(
        "POST", base.rstrip("/") + "/completion",
        body=data,
        headers={"Content-Type": "application/json"},
        timeout=timeout,
        cancel=cancel,
    )
    return json.loads(raw.decode("utf-8"))


def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return 0x3000 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF


def _join_source(a: str, b: str) -> str:
    if not a:
        return b
    if not b:
        return a
    if _is_cjk(a[-1]) or _is_cjk(b[0]):
        return a + b
    return a + " " + b


def _sentences(text: str) -> list[str]:
    """按句末标点和换行切分；标点留在句子里。"""
    out: list[str] = []
    for line in text.splitlines():
        buf = ""
        for ch in line:
            buf += ch
            if ch in "。！？!?；;…":
                if buf.strip():
                    out.append(buf.strip())
                buf = ""
        if buf.strip():
            out.append(buf.strip())
    return out


def _hard_wrap(piece: str, limit: int) -> list[str]:
    """单句超过 limit 时优先在空格处切，避免把英文单词从中间劈开。"""
    parts: list[str] = []
    rest = piece.strip()
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit + 1)
        if cut < limit // 3:
            cut = limit
        head, rest = rest[:cut].strip(), rest[cut:].strip()
        if head:
            parts.append(head)
        else:
            break
    if rest:
        parts.append(rest)
    return parts


def split_text(text: str, limit: int = MAX_INPUT_CHARS) -> list[str]:
    """把长文本切成不超过 limit 个字符的块，保留句子顺序。"""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for sentence in _sentences(text):
        if len(sentence) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_hard_wrap(sentence, limit))
            continue
        candidate = _join_source(current, sentence)
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return chunks


def _target_joiner(target: str) -> str:
    return "" if target in ("zh", "ja") else " "


def translate(
    text: str,
    target: str = "en",
    base: str = "http://127.0.0.1:8080",
    timeout: float = 180.0,
    cancel=None,
) -> str:
    """target 用语种 code（zh/en/ja/ru/es/fr）。"""
    return translate_ex(text, target, base, timeout=timeout, cancel=cancel)[0]


def translate_ex(
    text: str,
    target: str = "en",
    base: str = "http://127.0.0.1:8080",
    timeout: float = 180.0,
    cancel=None,
) -> tuple[str, bool]:
    """返回 (译文, 是否有块达到生成上限)。

    长文本按 MAX_INPUT_CHARS 自动分块，逐块翻译后按目标语言拼接。
    """
    text = text.strip()
    if not text:
        return "", False

    target = langs.normalize_target(target) or "en"
    outputs: list[str] = []
    truncated_any = False

    for chunk in split_text(text):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        n_predict = min(MAX_N_PREDICT, max(64, int(len(chunk) * 2.2) + 48))
        payload = {
            "prompt": f"{BOS}{U}把下面这段话翻译成{langs.label(target)}，只输出译文，不要任何解释：\n{chunk}{A}",
            "n_predict": n_predict,
            "temperature": 0.0,
            "top_k": 1,
            "repeat_penalty": 1.05,
            "stop": [EOS_TEXT, EOT_TEXT],
            "stream": False,
        }
        try:
            if cancel is None:
                out = _post(base, payload, timeout)
            else:
                out = _post_cancellable(base, payload, timeout, cancel)
        except Cancelled:
            raise
        except http_client.HttpStatusError as e:
            detail = e.body.decode("utf-8", "ignore")[:300]
            raise TranslateError(f"翻译请求失败: HTTP {e.status} {detail}") from e
        except urllib.error.URLError as e:
            raise TranslateError(
                f"连不上本地推理服务 {base}。请确认程序目录下 runtime 与 models 完整，然后重启本程序（{e.reason}）"
            ) from e
        except Exception as e:  # noqa: BLE001
            raise TranslateError(f"翻译请求失败: {e}") from e

        content = (out.get("content") or "").strip()
        for marker in (EOS_TEXT, EOT_TEXT):
            if marker in content:
                content = content.split(marker)[0].strip()
        if not content:
            raise TranslateError("模型没有返回译文")

        stop_type = str(out.get("stop_type") or "").lower()
        try:
            predicted = int(out.get("tokens_predicted") or 0)
        except Exception:  # noqa: BLE001
            predicted = 0
        truncated = (
            bool(out.get("truncated"))
            or stop_type in ("limit", "length", "max_tokens", "token_limit")
            or predicted >= n_predict
        )
        if truncated:
            truncated_any = True
        outputs.append(content)

    joined = _target_joiner(target).join(outputs).strip()
    return joined, truncated_any


def translate_paragraphs(
    paragraphs: list[str],
    target: str | None = None,
    base: str = "http://127.0.0.1:8080",
    timeout: float = 180.0,
    cancel=None,
) -> list[dict]:
    """返回 [{src, dst, src_lang, tgt_lang}]，段落顺序一一对应。"""
    if not paragraphs:
        return []
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if not health(base, cancel=cancel):
        raise TranslateError(
            f"本地推理服务 {base} 未响应。请确认程序目录下 runtime 与 models 完整，然后重启本程序。"
        )
    fixed_target = langs.normalize_target(target)
    results: list[dict] = []
    for para in paragraphs:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        src_lang = langs.detect(para)
        tgt = fixed_target or langs.choose_target(src_lang)
        dst, truncated = translate_ex(
            para, tgt, base, timeout=timeout, cancel=cancel
        )
        results.append(
            {
                "src": para,
                "dst": dst,
                "src_lang": src_lang,
                "tgt_lang": tgt,
                "truncated": truncated,
            }
        )
    return results
