# -*- coding: utf-8 -*-
"""股息簿桌面版：一键启动本地服务，并在原生窗口中打开页面。"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

APP_NAME = "股息簿"
WINDOW_TITLE = "股息簿"
APP_ID = "DividendLedger.Desktop"
MUTEX_NAME = "Local\\DividendLedger.SingleInstance"
DEFAULT_PORT = 8000
PORT_RANGE = range(8000, 8020)
IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

_LOG_STREAM = None
_MUTEX_HANDLE = None
_LOCK_FILE = None
_START_MONO = time.monotonic()
_STARTUP_RETRY_SECONDS = 10.0


def _log(message: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    if _LOG_STREAM is not None:
        try:
            _LOG_STREAM.write(line + "\n")
            _LOG_STREAM.flush()
        except Exception:  # noqa: BLE001
            pass
    if not getattr(sys, "frozen", False) and sys.stderr is not None:
        try:
            print(line, file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass


def _resource_base() -> str:
    """静态资源所在目录：开发时为项目根目录，打包后为 PyInstaller 解包目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.abspath(__file__))


def _data_dir() -> str:
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        path = os.path.join(base, "DividendLedger")
    elif IS_MACOS:
        path = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "DividendLedger")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        path = os.path.join(base, "DividendLedger")
    os.makedirs(path, exist_ok=True)
    return path


def _settings_path() -> str:
    return os.path.join(_data_dir(), "settings.json")


def _setup_logging() -> None:
    global _LOG_STREAM
    log_dir = os.path.join(_data_dir(), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "app.log")
    try:
        if os.path.exists(log_path) and os.path.getsize(log_path) > 2 * 1024 * 1024:
            os.replace(log_path, log_path + ".old")
    except OSError:
        pass
    try:
        _LOG_STREAM = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        _LOG_STREAM = None
    if getattr(sys, "frozen", False):
        sink = _LOG_STREAM if _LOG_STREAM is not None else open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = sink
        if sys.stderr is None:
            sys.stderr = sink
    _log("=" * 56)
    _log(f"启动 {APP_NAME} | frozen={getattr(sys, 'frozen', False)} | python={sys.version.split()[0]}")
    _log_pywebview_errors()


def _log_pywebview_errors() -> None:
    """把 pywebview 内部错误（如 WebView2 初始化失败）写入 app.log，便于排查白屏。"""
    if _LOG_STREAM is None:
        return
    logger = logging.getLogger("pywebview")
    for handler in logger.handlers:
        if getattr(handler, "_dividend_log_handler", False):
            return
    handler = logging.StreamHandler(_LOG_STREAM)
    handler._dividend_log_handler = True  # type: ignore[attr-defined]
    handler.setFormatter(logging.Formatter("[%(asctime)s] [pywebview] %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    handler.setLevel(logging.WARNING)
    logger.addHandler(handler)
    if logger.level == logging.NOTSET or logger.level > logging.WARNING:
        logger.setLevel(logging.WARNING)


def _message_box(text: str, error: bool = False) -> None:
    _log(("错误提示: " if error else "提示: ") + text.replace("\n", " "))
    if IS_WINDOWS:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.MessageBoxW(None, text, APP_NAME, 0x10 if error else 0x40)
        except Exception:  # noqa: BLE001
            pass
        return
    if IS_MACOS:
        icon = "stop" if error else "note"
        script = (
            "on run argv\n"
            f'display dialog (item 1 of argv) buttons {{"好"}} default button 1 with title (item 2 of argv) with icon {icon}\n'
            "end run"
        )
        try:
            subprocess.run(["osascript", "-e", script, text, APP_NAME], capture_output=True, timeout=60)
        except Exception:  # noqa: BLE001
            pass


def _acquire_mutex() -> bool:
    """保证只运行一个桌面实例：Windows 用命名互斥体，macOS 用文件锁。"""
    global _MUTEX_HANDLE
    if not IS_WINDOWS:
        return _acquire_posix_lock()
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        err = ctypes.get_last_error()
        if not handle:
            return True
        if err == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception as exc:  # noqa: BLE001
        _log(f"创建单实例互斥体失败，跳过检查: {exc}")
        return True


def _acquire_posix_lock() -> bool:
    global _LOCK_FILE
    try:
        import fcntl

        fh = open(os.path.join(_data_dir(), "app.lock"), "a+", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        _LOCK_FILE = fh
        return True
    except Exception as exc:  # noqa: BLE001
        _log(f"创建单实例锁失败，跳过检查: {exc}")
        return True


def _focus_running_window() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        for _ in range(8):
            hwnd = user32.FindWindowW(None, WINDOW_TITLE)
            if hwnd:
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                return True
            time.sleep(0.25)
    except Exception as exc:  # noqa: BLE001
        _log(f"唤起已有窗口失败: {exc}")
    return False


def _load_saved_port() -> int | None:
    try:
        with open(_settings_path(), "r", encoding="utf-8") as fh:
            port = int(json.load(fh).get("port"))
        if 1024 <= port <= 65535:
            return port
    except Exception:  # noqa: BLE001
        pass
    return None


def _save_port(port: int) -> None:
    try:
        with open(_settings_path(), "w", encoding="utf-8") as fh:
            json.dump({"port": port}, fh)
    except OSError:
        pass


def _candidate_ports(cli_port: int | None = None) -> list[int]:
    if cli_port:
        return [cli_port]
    ports: list[int] = []
    saved = _load_saved_port()
    if saved:
        ports.append(saved)
    for port in PORT_RANGE:
        if port not in ports:
            ports.append(port)
    return ports


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _is_ledger_server(port: int) -> bool:
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/meta", headers={"User-Agent": "DividendLedger-Desktop"})
        with urllib.request.urlopen(req, timeout=1.2) as resp:
            if not (resp.headers.get("Server") or "").startswith("DividendDesk/"):
                return False
            payload = json.loads(resp.read().decode("utf-8"))
        return bool(payload.get("ok")) and isinstance(payload.get("data"), dict) and "markets" in payload["data"]
    except Exception:  # noqa: BLE001
        return False


def _load_server_module():
    base = _resource_base()
    if base not in sys.path:
        sys.path.insert(0, base)
    import server  # noqa: PLC0415 - 延迟导入，确保日志与缓存目录已就绪

    server.BASE_DIR = base
    server.STATIC_DIR = os.path.join(base, "static")
    return server


def _warm_up_safely(server_module) -> None:
    try:
        server_module._warm_up()  # noqa: SLF001
    except Exception as exc:  # noqa: BLE001
        _log(f"后台预热失败（不影响使用）: {exc}")


def _prepare_backend(cli_port: int | None = None):
    """返回 (port, httpd, thread)。复用已有服务时 httpd/thread 为 None。"""
    server_module = _load_server_module()
    for port in _candidate_ports(cli_port):
        if _port_in_use(port):
            if _is_ledger_server(port):
                _log(f"检测到股息簿服务已在端口 {port} 运行，直接复用")
                _save_port(port)
                return port, None, None
            _log(f"端口 {port} 被其他程序占用，尝试下一个端口")
            continue
        try:
            httpd = server_module.QuietHTTPServer(("127.0.0.1", port), server_module.Handler)
        except OSError as exc:
            _log(f"端口 {port} 无法绑定: {exc}")
            continue
        thread = threading.Thread(
            target=httpd.serve_forever,
            kwargs={"poll_interval": 0.25},
            name="dividend-http",
            daemon=True,
        )
        thread.start()
        _save_port(port)
        _log(f"本地服务已启动: http://127.0.0.1:{port}")
        return port, httpd, thread
    raise RuntimeError("没有可用的本地端口（已尝试 8000–8019）")


def _stop_backend(httpd, thread) -> None:
    if httpd is None:
        return
    try:
        _log("正在停止本地服务")
        httpd.shutdown()
        httpd.server_close()
        if thread is not None:
            thread.join(timeout=3)
    except Exception as exc:  # noqa: BLE001
        _log(f"停止本地服务时出错: {exc}")


def _fit_window(work_w: int, work_h: int, origin_x: int, origin_y: int) -> tuple[int, int, int, int]:
    width = min(work_w, max(960, min(1480, int(work_w * 0.92))))
    height = min(work_h, max(640, min(940, int(work_h * 0.92))))
    x = origin_x + max(0, (work_w - width) // 2)
    y = origin_y + max(0, (work_h - height) // 2)
    _log(f"工作区 {work_w}x{work_h}，窗口 {width}x{height} @({x},{y})")
    return width, height, x, y


def _window_bounds() -> tuple[int, int, int, int]:
    """按屏幕可用工作区计算窗口大小与居中位置（使用逻辑像素，避免超出屏幕）。"""
    if IS_WINDOWS:
        try:
            from ctypes import wintypes

            class _RECT(ctypes.Structure):
                _fields_ = [
                    ("left", wintypes.LONG),
                    ("top", wintypes.LONG),
                    ("right", wintypes.LONG),
                    ("bottom", wintypes.LONG),
                ]

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
            user32.SystemParametersInfoW.restype = wintypes.BOOL
            rect = _RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
                work_w = rect.right - rect.left
                work_h = rect.bottom - rect.top
                if work_w > 0 and work_h > 0:
                    return _fit_window(work_w, work_h, rect.left, rect.top)
        except Exception as exc:  # noqa: BLE001
            _log(f"读取工作区失败: {exc}")
    elif IS_MACOS:
        try:
            from AppKit import NSScreen

            frame = NSScreen.mainScreen().visibleFrame()
            work_w, work_h = int(frame.size.width), int(frame.size.height)
            if work_w > 0 and work_h > 0:
                # pywebview 的窗口坐标以屏幕左上角为原点，这里只横向偏移 Dock 占位
                return _fit_window(work_w, work_h, int(frame.origin.x), 0)
        except Exception as exc:  # noqa: BLE001
            _log(f"读取工作区失败: {exc}")
    return 1280, 800, 80, 40


def _attach_startup_hooks(window, url: str) -> None:
    """窗口在页面就绪后再显示，避免启动时先看到白屏；记录耗时，加载异常时重试导航并兜底显示窗口。"""
    loaded = threading.Event()
    warmup_started = threading.Event()
    shown_window = threading.Event()

    def show_window() -> None:
        if shown_window.is_set():
            return
        shown_window.set()
        try:
            window.show()
        except Exception as exc:  # noqa: BLE001
            _log(f"显示窗口失败: {exc}")

    def start_warmup() -> None:
        if warmup_started.is_set():
            return
        warmup_started.set()
        server_module = sys.modules.get("server")
        if server_module is not None:
            threading.Thread(target=_warm_up_safely, args=(server_module,), name="dividend-warmup", daemon=True).start()

    def on_loaded() -> None:
        if loaded.is_set():
            return
        loaded.set()
        _log(f"页面加载完成，耗时 {time.monotonic() - _START_MONO:.2f}s，显示窗口")
        show_window()
        start_warmup()

    def watchdog() -> None:
        if loaded.wait(_STARTUP_RETRY_SECONDS):
            return
        _log(f"页面 {_STARTUP_RETRY_SECONDS:.0f}s 内未加载完成，先显示窗口并尝试重新载入")
        show_window()
        try:
            window.load_url(url)
        except Exception as exc:  # noqa: BLE001
            _log(f"重新载入失败: {exc}")
            return
        if not loaded.wait(_STARTUP_RETRY_SECONDS):
            _log("重新载入后页面仍未加载完成")

    window.events.loaded += on_loaded
    threading.Thread(target=watchdog, name="dividend-startup-watchdog", daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="股息簿桌面版")
    parser.add_argument("--port", type=int, default=None, help="指定本地服务端口（默认 8000）")
    parser.add_argument("--debug", action="store_true", help="开启 WebView 调试模式")
    args = parser.parse_args(argv)

    _setup_logging()
    cache_dir = os.path.join(_data_dir(), "cache")
    os.makedirs(cache_dir, exist_ok=True)
    os.environ.setdefault("DIVIDEND_CACHE_DIR", cache_dir)
    if IS_WINDOWS:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:  # noqa: BLE001
            pass

    if not _acquire_mutex():
        _log("已有实例在运行")
        if not _focus_running_window():
            _message_box("股息簿已经在运行中。")
        return 0

    httpd = None
    thread = None
    try:
        port, httpd, thread = _prepare_backend(args.port)
        url = f"http://127.0.0.1:{port}/"
        import webview  # noqa: PLC0415

        # pywebview 默认禁止下载，开启后“导出持仓备份”会弹出系统“另存为”对话框
        webview.settings["ALLOW_DOWNLOADS"] = True
        base = _resource_base()
        icon_name = "app.icns" if IS_MACOS else "app.ico"
        icon_path = os.path.join(base, "assets", icon_name)
        storage_path = os.path.join(_data_dir(), "webview")
        os.makedirs(storage_path, exist_ok=True)
        width, height, x, y = _window_bounds()
        _log(f"打开应用窗口 {width}x{height} -> {url}，耗时 {time.monotonic() - _START_MONO:.2f}s")
        window = webview.create_window(
            WINDOW_TITLE,
            url,
            width=width,
            height=height,
            x=x,
            y=y,
            min_size=(940, 620),
            background_color="#f7f3ea",
            text_select=True,
            zoomable=True,
            confirm_close=False,
            hidden=True,
        )
        _attach_startup_hooks(window, url)
        if IS_WINDOWS:
            gui = "edgechromium"
        elif IS_MACOS:
            gui = "cocoa"
        else:
            gui = None
        webview.start(
            gui=gui,
            debug=args.debug,
            private_mode=False,
            storage_path=storage_path,
            icon=icon_path if os.path.isfile(icon_path) else None,
        )
        _log("窗口已关闭")
        return 0
    except Exception as exc:  # noqa: BLE001
        import traceback  # noqa: PLC0415

        _log("启动失败:\n" + traceback.format_exc())
        if IS_WINDOWS:
            hint = "如果系统缺少 Microsoft Edge WebView2 运行时，请安装后重试。"
        elif IS_MACOS:
            hint = "请确认已通过 pip install -r requirements.txt 安装 pywebview 的 macOS 依赖（pyobjc）。"
        else:
            hint = ""
        _message_box(f"股息簿启动失败：{exc}\n\n{hint}".rstrip(), error=True)
        return 1
    finally:
        _stop_backend(httpd, thread)
        _log("应用退出")


if __name__ == "__main__":
    sys.exit(main())
