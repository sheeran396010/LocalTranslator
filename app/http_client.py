# -*- coding: utf-8 -*-
"""可中断的本地 HTTP 请求（只支持本机 llama-server 的简单 HTTP/1.1 场景）。

取消时不再依赖“关闭另一个线程正在阻塞的 socket”（Windows 上不可靠），
而是本线程用 select 轮询，每 50ms 检查取消标志，因此取消后能立即返回。
"""
from __future__ import annotations

import select
import socket
import ssl
import time
from urllib.parse import urlsplit

from cancel import Cancelled


class HttpStatusError(RuntimeError):
    def __init__(self, status: int, body: bytes):
        self.status = int(status)
        self.body = body
        super().__init__(f"HTTP {status}")


def _recv(sock: socket.socket, deadline: float, cancel) -> bytes:
    while True:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("请求超时")
        readable, _, _ = select.select([sock], [], [], min(0.05, remaining))
        if not readable:
            continue
        try:
            data = sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            continue
        return data


def _send_all(sock: socket.socket, data: bytes, deadline: float, cancel) -> None:
    view = memoryview(data)
    sent = 0
    while sent < len(data):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise socket.timeout("请求超时")
        try:
            n = sock.send(view[sent:])
            if n == 0:
                raise ConnectionError("连接已关闭")
            sent += n
            continue
        except (BlockingIOError, InterruptedError):
            pass
        _, writable, _ = select.select([], [sock], [], min(0.05, remaining))
        if not writable:
            continue


def _read_chunked(buf: bytearray, sock: socket.socket,
                  deadline: float, cancel) -> bytes:
    def more() -> bytes:
        chunk = _recv(sock, deadline, cancel)
        if not chunk:
            raise ConnectionError("响应提前结束")
        return chunk

    def read_line() -> bytes:
        while True:
            idx = buf.find(b"\r\n")
            if idx >= 0:
                line = bytes(buf[:idx])
                del buf[:idx + 2]
                return line
            buf.extend(more())

    out = bytearray()
    while True:
        line = read_line()
        try:
            size = int(line.split(b";", 1)[0].strip(), 16)
        except ValueError as e:
            raise ValueError(f"无效的 chunk 大小: {line!r}") from e
        if size == 0:
            while True:
                trailer = read_line()
                if not trailer:
                    return bytes(out)
        while len(buf) < size + 2:
            buf.extend(more())
        out.extend(buf[:size])
        if bytes(buf[size:size + 2]) != b"\r\n":
            raise ValueError("chunk 结尾格式错误")
        del buf[:size + 2]


def request(
    method: str,
    url: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    cancel=None,
) -> bytes:
    """发送一次 HTTP 请求并返回响应体。

    cancel 置位时当前线程会在最多约 50ms 内返回 Cancelled；
    4xx/5xx 抛 HttpStatusError。
    """
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    parts = urlsplit(url)
    if not parts.hostname:
        raise ValueError(f"无效的 URL: {url}")
    scheme = (parts.scheme or "http").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"不支持的协议: {scheme}")
    port = parts.port or (443 if scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query

    deadline = time.monotonic() + max(0.1, float(timeout))
    sock = socket.create_connection((parts.hostname, port), timeout=min(timeout, 5.0))
    if scheme == "https":
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.hostname)
    sock.setblocking(False)
    try:
        host_header = parts.hostname
        if parts.port is not None:
            host_header = f"{parts.hostname}:{parts.port}"
        lines = [
            f"{method} {path} HTTP/1.1",
            f"Host: {host_header}",
            "Connection: close",
        ]
        req_headers = dict(headers or {})
        req_headers["Connection"] = "close"
        if body is not None:
            req_headers["Content-Length"] = str(len(body))
        elif method.upper() in ("POST", "PUT", "PATCH"):
            req_headers["Content-Length"] = "0"
        for k, v in req_headers.items():
            lines.append(f"{k}: {v}")
        payload = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        if body:
            payload += body
        _send_all(sock, payload, deadline, cancel)

        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = _recv(sock, deadline, cancel)
            if not chunk:
                raise ConnectionError("连接在响应头之前关闭")
            buf.extend(chunk)
            if len(buf) > 1_000_000:
                raise ConnectionError("响应头过大")
        head, _, rest = bytes(buf).partition(b"\r\n\r\n")
        head_lines = head.split(b"\r\n")
        try:
            status = int(head_lines[0].split()[1])
        except Exception as e:  # noqa: BLE001
            raise ConnectionError(f"无效的 HTTP 状态行: {head_lines[:1]!r}") from e
        resp_headers: dict[str, str] = {}
        for line in head_lines[1:]:
            if b":" in line:
                k, v = line.split(b":", 1)
                resp_headers[k.decode("latin-1").strip().lower()] = v.decode("latin-1").strip()

        body_buf = bytearray(rest)
        if "chunked" in resp_headers.get("transfer-encoding", "").lower():
            response_body = _read_chunked(body_buf, sock, deadline, cancel)
        elif "content-length" in resp_headers:
            size = int(resp_headers["content-length"])
            while len(body_buf) < size:
                chunk = _recv(sock, deadline, cancel)
                if not chunk:
                    raise ConnectionError("响应体提前结束")
                body_buf.extend(chunk)
            response_body = bytes(body_buf[:size])
        else:
            while True:
                chunk = _recv(sock, deadline, cancel)
                if not chunk:
                    break
                body_buf.extend(chunk)
            response_body = bytes(body_buf)

        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if status >= 400:
            raise HttpStatusError(status, response_body)
        return response_body
    finally:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass
