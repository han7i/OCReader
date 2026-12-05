# -*- coding: utf-8 -*-
"""把阅读器包装成独立的桌面软件窗口。

三级降级（任一级不可用就自动落到下一级）：

1. ``native``     pywebview + WebView2：真正的原生窗口，可用系统文件对话框；
2. ``app-window`` Edge / Chrome 的 ``--app`` 模式：没有标签栏和地址栏，
                 独立进程 + 独立配置目录，观感与普通软件一致，零额外依赖；
3. ``browser``    普通浏览器标签页（最后的兜底）。

为什么不用 Streamlit：Streamlit 每次交互都要整页重跑，
而本软件要在一个页面里铺几万个逐字标注（ruby），重跑一次就是几秒，
只会比现在更卡；这里保留原来的前端，只换外壳。
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

APP_DIR_NAME = "OCReader"


def _local_app_data() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        base = str(Path.home() / "AppData" / "Local")
    return Path(base) / APP_DIR_NAME


# ------------------------------------------------------------ 原生窗口（pywebview）


class _Api:
    """暴露给前端 window.pywebview.api 的桥。"""

    def __init__(self) -> None:
        self.ready_flag = threading.Event()

    # 前端加载完成后会调用一次，用来判断 WebView2 是否真的起来了
    def ready(self) -> bool:
        self.ready_flag.set()
        return True

    def pick_file(self) -> str:
        import webview

        wins = webview.windows
        if not wins:
            return ""
        try:
            res = wins[0].create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("文本与电子书 (*.txt;*.epub)", "所有文件 (*.*)"),
            )
        except Exception as exc:  # pragma: no cover
            print(f"[OCReader] 文件对话框失败：{exc}")
            return ""
        if not res:
            return ""
        return res[0] if isinstance(res, (list, tuple)) else str(res)


def run_native(url: str, title: str, width: int, height: int, ready_timeout: float = 15.0) -> bool:
    """用 pywebview 起原生窗口；阻塞到窗口关闭。返回 WebView2 是否成功就绪。"""
    try:
        import webview
    except Exception as exc:
        print(f"[OCReader] 未安装 pywebview（{exc}），改用独立应用窗口。")
        return False

    api = _Api()
    store = _local_app_data() / "webview"
    try:
        store.mkdir(parents=True, exist_ok=True)
    except OSError:
        store = None

    def watchdog() -> None:
        if api.ready_flag.wait(ready_timeout):
            return
        print("[OCReader] WebView2 未在限定时间内就绪，改用独立应用窗口。")
        for w in list(webview.windows):
            try:
                w.destroy()
            except Exception:  # pragma: no cover
                pass

    def on_start() -> None:
        threading.Thread(target=watchdog, daemon=True).start()

    try:
        webview.create_window(
            title,
            url=url,
            js_api=api,
            width=width,
            height=height,
            min_size=(860, 560),
            text_select=True,   # 允许选中复制正文
            background_color="#f6f4ef",
        )
        webview.start(on_start, private_mode=False, storage_path=str(store) if store else None)
    except Exception as exc:
        print(f"[OCReader] 原生窗口启动失败：{exc}")
        return False
    return api.ready_flag.is_set()


# ------------------------------------------------------------ 独立应用窗口（--app）


def find_browser() -> str | None:
    cands = [
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles(x86)%\Microsoft\EdgeWebView\Application\msedge.exe",
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
        r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    ]
    for c in cands:
        p = Path(os.path.expandvars(c))
        if p.is_file():
            return str(p)
    return None


def launch_app_window(url: str, width: int, height: int) -> subprocess.Popen | None:
    """以「应用窗口」方式拉起浏览器；进程独立，关闭它不会影响用户自己的浏览器。"""
    exe = find_browser()
    if not exe:
        return None
    profile = _local_app_data() / "app-profile"
    try:
        profile.mkdir(parents=True, exist_ok=True)
    except OSError:
        profile = Path(os.path.expandvars("%TEMP%")) / "ocreader-profile"
        profile.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--app={url}",
        f"--user-data-dir={profile}",
        f"--window-size={width},{height}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate,MediaRouter,OptimizationHints",
        "--disable-background-networking",
        "--disable-sync",
    ]
    try:
        return subprocess.Popen(args, close_fds=True)
    except OSError as exc:
        print(f"[OCReader] 无法启动应用窗口：{exc}")
        return None


# ------------------------------------------------------------ 统一入口


def open_ui(
    url: str,
    mode: str = "auto",
    title: str = "OCReader · 上古汉语拟音阅读器",
    width: int = 1360,
    height: int = 900,
    closed: "threading.Event | None" = None,
) -> str:
    """打开界面。

    mode: auto | native | app | browser
    native / app 模式会阻塞到窗口关闭；browser 模式立即返回。
    ``closed``：应用窗口模式下用来等待「窗口已关闭」的信号（见下）。
    返回实际使用的模式。
    """
    order = {
        "auto": ("native", "app", "browser"),
        "native": ("native", "app", "browser"),
        "app": ("app", "browser"),
        "browser": ("browser",),
    }.get(mode, ("native", "app", "browser"))

    for m in order:
        if m == "native":
            if run_native(url, title, width, height):
                return "native"
        elif m == "app":
            app_url = url + ("&app=1" if "?" in url else "?app=1")
            proc = launch_app_window(app_url, width, height)
            if proc is not None:
                print("[OCReader] 已打开独立应用窗口（关闭该窗口即退出）。")
                # Edge/Chrome 的启动器进程会立刻退出，真正的浏览器进程是它的子进程，
                # 所以不能 proc.wait()；改由前端在窗口关闭时打 /api/bye 通知服务端。
                if closed is not None:
                    while not closed.wait(1.0):
                        pass
                else:
                    proc.wait()
                return "app"
        else:
            print(f"[OCReader] 已在浏览器中打开：{url}")
            webbrowser.open(url)
            return "browser"

    return "none"


if __name__ == "__main__":  # 便于单独调试
    u = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765/"
    t0 = time.time()
    print(open_ui(u, mode=sys.argv[2] if len(sys.argv) > 2 else "auto"))
    print(f"耗时 {time.time() - t0:.1f}s")
