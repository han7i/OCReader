#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""OCReader 启动入口。

用法：
    python run.py                        # 启动并打开独立软件窗口（原生窗口 → 应用窗口 → 浏览器，自动降级）
    python run.py SampleInput/莊子.txt     # 启动并直接打开指定文件
    python run.py --mode browser         # 强制用普通浏览器标签页
    python run.py --mode app             # 强制用 Edge/Chrome 的应用窗口（无标签栏、无地址栏）
    python run.py --port 9000 --no-browser
"""
from __future__ import annotations

import argparse
import sys
import threading
import time

from ocreader import desktop
from ocreader.server import build_server


def main() -> int:
    ap = argparse.ArgumentParser(description="OCReader 上古汉语拟音标注阅读器")
    ap.add_argument("file", nargs="?", help="启动后直接打开的 txt / epub 文件")
    ap.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765，被占用时自动顺延）")
    ap.add_argument(
        "--mode",
        choices=("auto", "native", "app", "browser"),
        default="auto",
        help="界面外壳：auto=自动降级（默认），native=pywebview 原生窗口，"
        "app=Edge/Chrome 应用窗口，browser=普通浏览器标签页",
    )
    ap.add_argument("--no-browser", action="store_true", help="只启动服务，不打开任何界面")
    ap.add_argument("--no-convert", action="store_true", help="打开初始文件时不进行简繁转换")
    ap.add_argument("--width", type=int, default=1360, help="窗口宽度")
    ap.add_argument("--height", type=int, default=900, help="窗口高度")
    args = ap.parse_args()

    try:
        srv, app, port = build_server(args.port, args.file, not args.no_convert)
    except Exception as exc:
        print(f"[OCReader] 启动失败：{exc}", file=sys.stderr)
        return 1

    url = f"http://127.0.0.1:{port}/"
    st = app.pboc.stats()
    print("[OCReader] 已启动")
    print(f"  拟音表   : {st['file']}（{st['chars']} 字 / {st['entries']} 条读音）")
    conv = app.converter.info()
    print(f"  简繁转换 : {'可用' if conv['available'] else '不可用 —— ' + str(conv['error'])}")
    print(f"  访问地址 : {url}")

    # 服务放后台线程；主线程负责界面外壳（窗口关闭即退出）
    srv_thread = threading.Thread(
        target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True
    )
    srv_thread.start()

    # 应用窗口模式下由前端心跳/bye 决定何时退出
    app.watch = True

    def monitor() -> None:
        while not app.bye_event.wait(0.5):
            if app.should_exit():
                app.bye_event.set()
                return

    threading.Thread(target=monitor, daemon=True).start()

    try:
        if args.no_browser:
            print("  仅服务模式，按 Ctrl+C 退出")
            while True:
                time.sleep(3600)
        else:
            used = desktop.open_ui(
                url,
                mode=args.mode,
                width=args.width,
                height=args.height,
                closed=app.bye_event,
            )
            if used in ("native", "app"):
                print(f"[OCReader] 界面已关闭（{used}），正在退出…")
            elif used == "browser":
                print("[OCReader] 在浏览器标签页中打开，关闭本窗口或按 Ctrl+C 退出")
                while not app.bye_event.wait(1.0):
                    pass
            else:
                print(f"[OCReader] 没有可用的界面外壳，请手动访问 {url}（Ctrl+C 退出）")
                while True:
                    time.sleep(3600)
    except KeyboardInterrupt:
        print("\n[OCReader] 已退出")
    finally:
        srv.shutdown()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
