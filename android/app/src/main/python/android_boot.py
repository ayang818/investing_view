# -*- coding: utf-8 -*-
"""Android（Chaquopy）启动脚本：配置环境并以后台线程运行股息簿本地服务。"""

from __future__ import annotations

import os
import threading

_httpd = None


def start_server(port=8000, cache_dir=""):
    """启动本地 HTTP 服务并返回实际端口。"""
    global _httpd
    os.environ["DIVIDEND_PLATFORM"] = "android"
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        os.environ["DIVIDEND_CACHE_DIR"] = cache_dir

    import server  # noqa: PLC0415 - 延迟导入，确保环境变量与路径已就绪

    base = os.path.dirname(os.path.abspath(server.__file__))
    server.BASE_DIR = base
    server.STATIC_DIR = os.path.join(base, "static")

    httpd = server.QuietHTTPServer(("127.0.0.1", int(port)), server.Handler)
    _httpd = httpd
    threading.Thread(
        target=httpd.serve_forever,
        kwargs={"poll_interval": 0.25},
        name="dividend-http",
        daemon=True,
    ).start()
    threading.Thread(target=server._warm_up, name="dividend-warmup", daemon=True).start()
    return int(port)


def stop_server():
    """关闭本地 HTTP 服务（App 退出时调用）。"""
    global _httpd
    httpd, _httpd = _httpd, None
    if httpd is None:
        return
    try:
        httpd.shutdown()
        httpd.server_close()
    except Exception:  # noqa: BLE001
        pass
