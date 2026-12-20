# -*- coding: utf-8 -*-
"""股息簿本地服务：静态页面 + 行情/分红/截图识别接口（仅依赖 Python 标准库）。"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import market

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
MAX_BODY = 16 * 1024 * 1024

try:
    import ocr_holdings
except Exception as _ocr_import_error:  # noqa: BLE001 - 识别组件缺失时接口返回提示
    ocr_holdings = None
    OCR_IMPORT_ERROR = str(_ocr_import_error)
else:
    OCR_IMPORT_ERROR = ""


class QuietHTTPServer(ThreadingHTTPServer):
    """浏览器提前断开连接时不打印无意义的堆栈。"""

    daemon_threads = True
    request_queue_size = 128  # 首屏会并发打开多条连接（静态资源 + 多个接口），默认 5 容易排队

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class ApiError(Exception):
    def __init__(self, status: int, message: str, code: str = "error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class Handler(BaseHTTPRequestHandler):
    server_version = "DividendDesk/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003 - 精简访问日志
        if self.path.startswith("/api/"):
            sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    # ------------------------------------------------------------------ 响应工具
    def _send(self, status: int, body: bytes, content_type: str, cache: str = "no-store", extra: dict | None = None):
        if len(body) >= 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "").lower():
            if content_type.startswith(("application/json", "application/javascript", "text/", "image/svg")):
                body = gzip.compress(body, compresslevel=6)
                self._gzip = True
            else:
                self._gzip = False
        else:
            self._gzip = False
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        if self._gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _ok(self, data):
        self._send_json(200, {"ok": True, "data": data})

    def _fail(self, status: int, message: str, code: str = "error"):
        self._send_json(status, {"ok": False, "error": {"code": code, "message": message}})

    def _read_body(self) -> bytes:
        length_hdr = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_hdr)
        except ValueError:
            raise ApiError(400, "请求长度无效", "bad_request")
        if length <= 0:
            return b""
        if length > MAX_BODY:
            raise ApiError(413, "图片过大，请压缩到 10MB 以内再上传", "payload_too_large")
        data = self.rfile.read(length)
        return data

    def _read_json(self) -> dict:
        raw = self._read_body()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError(400, "请求格式不正确", "bad_request")
        if not isinstance(payload, dict):
            raise ApiError(400, "请求格式不正确", "bad_request")
        return payload

    # ------------------------------------------------------------------ GET
    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path == "/api/meta":
                refresh = (query.get("refresh") or ["0"])[0] == "1"
                meta = market.get_meta(refresh=refresh)
                platform = os.environ.get("DIVIDEND_PLATFORM", "web")
                meta["platform"] = platform
                meta["capabilities"] = {
                    "ocr": ocr_holdings is not None,
                    "exportBridge": platform == "android",
                }
                self._ok(meta)
                return
            if path == "/api/universe":
                force = (query.get("refresh") or ["0"])[0] == "1"
                rows = market.get_universe(force=force)
                self._ok({"count": len(rows), "list": rows})
                return
            if path == "/api/stock":
                code = (query.get("code") or [""])[0]
                if not code:
                    raise ApiError(400, "缺少股票代码", "bad_request")
                refresh = (query.get("refresh") or ["0"])[0] == "1"
                try:
                    data = market.get_stock(code, refresh=refresh)
                except market.StockNotFound as exc:
                    raise ApiError(404, str(exc), "stock_not_found")
                except market.DataSourceError as exc:
                    raise ApiError(502, str(exc), "upstream_unavailable")
                self._ok(data)
                return
            if path == "/api/screener":
                params = {key: values[0] for key, values in query.items() if values}
                try:
                    data = market.screen_stocks(params)
                except market.DataSourceError as exc:
                    raise ApiError(502, str(exc), "upstream_unavailable")
                self._ok(data)
                return
            if path.startswith("/api/"):
                raise ApiError(404, "接口不存在", "not_found")
            self._serve_static(path)
        except ApiError as exc:
            self._fail(exc.status, exc.message, exc.code)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._fail(500, f"服务内部错误：{exc}", "internal_error")

    # ------------------------------------------------------------------ POST
    def do_POST(self):  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/ocr":
                self._handle_ocr()
                return
            raise ApiError(404, "接口不存在", "not_found")
        except ApiError as exc:
            self._fail(exc.status, exc.message, exc.code)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._fail(500, f"服务内部错误：{exc}", "internal_error")

    def _handle_ocr(self):
        if ocr_holdings is None:
            if os.environ.get("DIVIDEND_PLATFORM") == "android":
                raise ApiError(503, "安卓版暂不支持截图识别，请使用「手动添加」录入持仓。", "ocr_unavailable")
            raise ApiError(
                503,
                "截图识别组件未安装或加载失败，请运行 pip install -r requirements.txt 后重启；也可以先使用手动录入。",
                "ocr_unavailable",
            )
        payload = self._read_json()
        image = payload.get("image")
        if not isinstance(image, str) or not image.strip():
            raise ApiError(400, "缺少图片数据", "bad_request")
        raw_b64 = image.strip()
        if "," in raw_b64 and raw_b64.lower().startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            image_bytes = base64.b64decode(raw_b64, validate=False)
        except Exception:  # noqa: BLE001
            raise ApiError(400, "图片数据无法解析", "bad_request")
        if not image_bytes:
            raise ApiError(400, "图片为空", "bad_request")
        if len(image_bytes) > 10 * 1024 * 1024:
            raise ApiError(413, "图片过大，请压缩到 10MB 以内再上传", "payload_too_large")
        try:
            result = ocr_holdings.recognize_holdings(image_bytes)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            raise ApiError(422, f"截图识别失败：{exc}", "ocr_failed")
        self._ok(result)

    # ------------------------------------------------------------------ 静态文件
    def _serve_static(self, path: str):
        if path in ("/", ""):
            rel = "index.html"
        else:
            rel = path.lstrip("/")
        normalized = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not normalized.startswith(STATIC_DIR + os.sep) and normalized != STATIC_DIR:
            raise ApiError(403, "禁止访问", "forbidden")
        if os.path.isdir(normalized):
            normalized = os.path.join(normalized, "index.html")
        if not os.path.isfile(normalized):
            # 前端路由兜底（不存在资源则返回 404）
            if "." not in os.path.basename(rel):
                normalized = os.path.join(STATIC_DIR, "index.html")
            else:
                raise ApiError(404, "文件不存在", "not_found")
        ctype = mimetypes.guess_type(normalized)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(normalized, "rb") as fh:
            body = fh.read()
        if os.path.basename(normalized).startswith("sample-"):
            cache = "public, max-age=3600"
        else:
            cache = "no-cache"
        self._send(200, body, ctype, cache=cache)


def _warm_up():
    """后台预热股票列表与 OCR 引擎，缩短首次请求耗时。"""
    try:
        market.get_universe()
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"[warmup] 股票列表加载失败: {exc}\n")
    try:
        market.get_fx_rates()
    except Exception:  # noqa: BLE001
        pass
    if ocr_holdings is not None:
        ocr_holdings.warm_up()


def main():
    parser = argparse.ArgumentParser(description="股息簿本地服务")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")), help="端口，默认 8000")
    parser.add_argument("--no-warmup", action="store_true", help="跳过启动预热")
    args = parser.parse_args()

    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("image/webp", ".webp")
    if not args.no_warmup:
        threading.Thread(target=_warm_up, daemon=True).start()

    server = QuietHTTPServer((args.host, args.port), Handler)
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    print(f"股息簿已启动: http://{display_host}:{args.port}")
    if OCR_IMPORT_ERROR:
        print(f"[提示] 截图识别组件未就绪: {OCR_IMPORT_ERROR}")
    print("按 Ctrl+C 停止服务")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止服务...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
