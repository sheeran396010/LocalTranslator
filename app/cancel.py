# -*- coding: utf-8 -*-
"""取消异常。

真正的可中断 HTTP 实现在 ``http_client.py``：取消时会关闭底层 socket，
不会留下等待超时的守护请求线程。
"""
from __future__ import annotations


class Cancelled(RuntimeError):
    """调用方主动取消，不应当作为失败提示给用户。"""
