# -*- coding: utf-8 -*-
"""本地 HTTP 服务：静态资源 + JSON API。仅监听 127.0.0.1。"""
from __future__ import annotations

import gzip
import json
import mimetypes
import re
import sys
import threading
import time
import traceback
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import config
from .books import apply_conversion, parse_book
from .convert import Converter
from .pboc import PBOC

_CJK_RE = re.compile(
    "[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    "\U00020000-\U0002ffff\U00030000-\U0003ffff]"
)

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".ttc": "font/collection",
}

# JSON 序列化用最紧凑的分隔符；gzip 用 1 级（本地回环，CPU 比带宽贵）
_DUMP = {"ensure_ascii": False, "separators": (",", ":")}
_GZIP_LEVEL = 1

_font_html_cache: tuple[float, str] | None = None


def _font_face_html() -> str:
    """按字体清单生成 @font-face 规则 + 默认字体的 preload 标签。

    字体清单来自 Fonts/subset/manifest.json（tools/build_fonts.py 生成），
    所以往 Fonts/ 里放新字体并重跑脚本后，页面无需改代码即可用上。
    """
    global _font_html_cache
    mf_path = config.FONT_SUBSET_DIR / "manifest.json"
    mtime = mf_path.stat().st_mtime if mf_path.is_file() else -1.0
    if _font_html_cache and _font_html_cache[0] == mtime:
        return _font_html_cache[1]

    mf = config.font_manifest()
    defaults = mf.get("defaults") or {}
    rules: list[str] = []
    preloads: list[str] = []
    for f in mf.get("fonts", []):
        url = "/fonts/subset/" + f["file"]
        weight = int(f.get("weight") or 400)
        rules.append(
            '@font-face{font-family:"%s";src:url("%s") format("truetype");'
            "font-weight:%d;font-style:normal;font-display:swap;}"
            % (f["family"], url, weight)
        )
        if weight == 400 and f["family"] in (defaults.get("body"), defaults.get("ann")):
            preloads.append(
                f'<link rel="preload" as="font" type="font/ttf" href="{url}" crossorigin>'
            )
    html = "\n".join(preloads + ["<style>" + "".join(rules) + "</style>"])
    _font_html_cache = (mtime, html)
    return html


class _FileCache:
    """字体文件字节缓存：避免每次请求都重读几 MB 的 TTF。"""

    def __init__(self, limit: int = 8):
        self.limit = limit
        self._d: "OrderedDict[Path, bytes]" = OrderedDict()
        self.lock = threading.Lock()

    def get(self, path: Path):
        with self.lock:
            data = self._d.get(path)
            if data is not None:
                self._d.move_to_end(path)
            return data

    def put(self, path: Path, data: bytes) -> None:
        with self.lock:
            self._d[path] = data
            self._d.move_to_end(path)
            while len(self._d) > self.limit:
                self._d.popitem(last=False)


_file_cache = _FileCache()


def is_cjk(ch: str) -> bool:
    return bool(_CJK_RE.match(ch))


class App:
    """全局状态：拟音表、转换器、已打开的书。"""

    MAX_BOOKS = 6

    def __init__(self, initial_path: str | None = None, initial_convert: bool = True):
        self.pboc = PBOC(config.find_pboc_json())
        self.converter = Converter(config.OPENCC_DIR)
        self.books: "OrderedDict[str, dict]" = OrderedDict()
        self._seq = 0
        self.lock = threading.Lock()
        self._index_cache: dict[str, bytes] = {}
        # 「独立应用窗口」的生命周期管理：
        #   前端每 2 秒打一次 /api/ping；窗口关闭时打 /api/bye。
        #   因为 Edge/Chrome 的启动器进程会立刻退出，不能靠进程判断窗口是否关闭。
        self.bye_event = threading.Event()
        self.watch = False        # 只有「窗口外壳」模式才需要自动退出
        self.last_ping = 0.0
        self._bye_at = 0.0        # 0 表示没有待执行的退出
        self.PING_TIMEOUT = 90.0  # 心跳超时（窗口被最小化时浏览器会节流，留足余量）
        self.BYE_DELAY = 1.5      # 收到 bye 后延迟一点退出，期间若有 ping 说明只是刷新
        self.initial_path = initial_path
        self.initial_convert = initial_convert
        self.initial_book: dict | None = None
        if initial_path:
            try:
                self.initial_book = self.open_path(initial_path, initial_convert)
            except Exception as exc:  # pragma: no cover
                print(f"[OCReader] 打开初始文件失败：{exc}")

    # ---------- 窗口生命周期 ----------
    def note_ping(self) -> None:
        self.last_ping = time.time()
        self._bye_at = 0.0  # 页面还活着（可能只是按了刷新），取消待执行的退出

    def note_bye(self) -> None:
        if not self._bye_at:
            print("[OCReader] 界面窗口已关闭")
        self._bye_at = time.time() + self.BYE_DELAY

    def should_exit(self) -> bool:
        if not self.watch:
            return False
        now = time.time()
        if self._bye_at and now >= self._bye_at:
            return True
        if self.last_ping and now - self.last_ping > self.PING_TIMEOUT:
            print("[OCReader] 界面窗口失去响应，判定为已关闭")
            return True
        return False

    # ---------- 序列化缓存 ----------
    def index_bytes(self) -> bytes:
        """精简索引只序列化一次（前端每次启动都要拉取）。"""
        raw = self._index_cache.get("raw")
        if raw is None:
            raw = json.dumps(self.pboc.compact_index(), **_DUMP).encode("utf-8")
            self._index_cache["raw"] = raw
        return raw

    def entry_bytes(self, ch: str) -> bytes:
        key = "e:" + ch
        raw = self._index_cache.get(key)
        if raw is None:
            raw = json.dumps(
                {"char": ch, "entries": self.pboc.get(ch)}, **_DUMP
            ).encode("utf-8")
            if len(self._index_cache) > 4000:  # 简单上限，避免无限增长
                self._index_cache.clear()
                self._index_cache["raw"] = self.index_bytes()
            self._index_cache[key] = raw
        return raw

    def domain_bytes(self, name: str) -> bytes:
        key = "d:" + name
        raw = self._index_cache.get(key)
        if raw is None:
            raw = json.dumps(
                {"name": name, "chars": self.pboc.domain_chars(name)}, **_DUMP
            ).encode("utf-8")
            self._index_cache[key] = raw
        return raw

    # ---------- 书籍管理 ----------
    def _register(self, book) -> str:
        with self.lock:
            self._seq += 1
            bid = f"b{self._seq}"
            self.books[bid] = book
            while len(self.books) > self.MAX_BOOKS:
                self.books.popitem(last=False)
        return bid

    def get_book(self, bid: str):
        with self.lock:
            book = self.books.get(bid)
            if book is not None:
                self.books.move_to_end(bid)
            return book

    def open_bytes(self, data: bytes, name: str, convert: bool) -> dict:
        book = parse_book(data, name)
        if convert:
            apply_conversion(book, self.converter)
        bid = self._register(book)
        return self.book_meta(bid, book)

    def open_path(self, path: str, convert: bool) -> dict:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"文件不存在：{path}")
        return self.open_bytes(p.read_bytes(), p.name, convert)

    # ---------- 元数据 ----------
    def book_meta(self, bid: str, book) -> dict:
        cached = getattr(book, "_meta_cache", None)
        if cached is not None:
            return cached
        total = annotated = 0
        missing: dict[str, int] = {}
        known = self.pboc.entries
        for ch in book.chapters:
            for b in ch.blocks:
                for c in b.text:
                    if not is_cjk(c):
                        continue
                    total += 1
                    if c in known:
                        annotated += 1
                    else:
                        missing[c] = missing.get(c, 0) + 1
        missing_sorted = sorted(missing.items(), key=lambda kv: -kv[1])[:200]
        meta = {
            "id": bid,
            "title": book.title,
            "source": book.source,
            "kind": book.kind,
            "converted": book.converted,
            "convert_error": book.convert_error,
            "total_chars": total,
            "annotated_chars": annotated,
            "coverage": round(annotated / total, 4) if total else 0.0,
            "missing": [{"c": c, "n": n} for c, n in missing_sorted],
            "missing_total": len(missing),
            "chapters": [
                {"title": c.title, "blocks": len(c.blocks), "chars": c.char_count}
                for c in book.chapters
            ],
            "toc": book.toc,
        }
        try:
            book._meta_cache = meta
        except AttributeError:  # pragma: no cover
            pass
        return meta

    def chapter_payload(self, book, idx: int) -> dict:
        ch = book.chapters[idx]
        return {
            "index": idx,
            "title": ch.title,
            "blocks": [{"k": b.kind, "t": b.text} for b in ch.blocks],
        }

    def chapter_bytes(self, book, idx: int) -> bytes:
        cache = getattr(book, "_chapter_cache", None)
        if cache is None:
            cache = {}
            try:
                book._chapter_cache = cache
            except AttributeError:  # pragma: no cover
                cache = None
        if cache is not None:
            raw = cache.get(idx)
            if raw is not None:
                return raw
        raw = json.dumps(self.chapter_payload(book, idx), **_DUMP).encode("utf-8")
        if cache is not None:
            cache[idx] = raw
        return raw

    def search(self, book, q: str, limit: int = 300) -> dict:
        hits = []
        total = 0
        for ci, ch in enumerate(book.chapters):
            for bi, b in enumerate(ch.blocks):
                start = 0
                while True:
                    pos = b.text.find(q, start)
                    if pos < 0:
                        break
                    total += 1
                    if len(hits) < limit:
                        s = max(0, pos - 14)
                        e = min(len(b.text), pos + len(q) + 14)
                        hits.append(
                            {
                                "chapter": ci,
                                "block": bi,
                                "pos": pos,
                                "before": b.text[s:pos],
                                "match": b.text[pos : pos + len(q)],
                                "after": b.text[pos + len(q) : e],
                            }
                        )
                    start = pos + max(1, len(q))
        return {"query": q, "total": total, "hits": hits}


class Handler(BaseHTTPRequestHandler):
    server_version = "OCReader"
    protocol_version = "HTTP/1.1"

    app: App  # 由 serve() 注入

    # ---------- 基础输出 ----------
    def log_message(self, fmt, *args):  # 静音默认访问日志
        pass

    def _send(
        self,
        data: bytes,
        ctype: str,
        status: int = 200,
        extra: dict | None = None,
        compressible: bool = False,
    ) -> None:
        headers = {"Content-Type": ctype}
        if extra:
            headers.update(extra)
        if compressible and len(data) > 1024 and "gzip" in (
            self.headers.get("Accept-Encoding") or ""
        ):
            data = gzip.compress(data, _GZIP_LEVEL)
            headers["Content-Encoding"] = "gzip"
        headers["Content-Length"] = str(len(data))
        try:
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _json(self, obj, status: int = 200) -> None:
        raw = json.dumps(obj, **_DUMP).encode("utf-8")
        self._json_raw(raw, status)

    def _json_raw(self, raw: bytes, status: int = 200) -> None:
        """直接发送已序列化好的 JSON（配合 App 里的缓存，避免重复序列化）。"""
        self._send(
            raw,
            "application/json; charset=utf-8",
            status,
            {"Cache-Control": "no-store"},
            compressible=True,
        )

    def _error(self, msg: str, status: int = 400) -> None:
        self._json({"error": msg}, status)

    def _serve_file(self, path: Path, cache: str = "no-cache") -> None:
        if not path.is_file():
            self._error("not found", 404)
            return
        ctype = _MIME.get(path.suffix.lower()) or (
            mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        )
        try:
            data = _file_cache.get(path)
            if data is None:
                data = path.read_bytes()
                if path.suffix.lower() in config.FONT_EXTS:
                    _file_cache.put(path, data)
        except OSError as exc:
            self._error(f"读取失败：{exc}", 500)
            return
        self._send(data, ctype, 200, {"Cache-Control": cache})

    def _serve_index(self) -> None:
        """首页：给 css/js 附加文件修改时间戳，避免浏览器使用过期缓存；
        并按 Fonts/subset/manifest.json 注入 @font-face 与默认字体的 preload。"""
        idx = config.STATIC_DIR / "index.html"
        try:
            html = idx.read_text(encoding="utf-8")
        except OSError as exc:
            return self._error(f"读取失败：{exc}", 500)

        def stamp(m: re.Match) -> str:
            name = m.group(2)
            f = config.STATIC_DIR / name
            v = int(f.stat().st_mtime) if f.exists() else 0
            return f'{m.group(1)}="/static/{name}?v={v}"'

        html = re.sub(r'(href|src)="/static/([\w.\-]+)"', stamp, html)
        html = html.replace("<!--FONT_FACES-->", _font_face_html())
        self._send(
            html.encode("utf-8"),
            "text/html; charset=utf-8",
            200,
            {"Cache-Control": "no-cache"},
        )

    # ---------- 路由 ----------
    def do_GET(self) -> None:
        try:
            self._route_get()
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error(f"服务器内部错误：{exc}", 500)

    def do_POST(self) -> None:
        try:
            self._route_post()
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._error(f"服务器内部错误：{exc}", 500)

    def _route_get(self) -> None:
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)
        app = self.app

        if path in ("/", "/index.html"):
            return self._serve_index()
        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            target = (config.STATIC_DIR / rel).resolve()
            if config.STATIC_DIR.resolve() not in target.parents and target != config.STATIC_DIR.resolve():
                return self._error("forbidden", 403)
            return self._serve_file(target)
        if path.startswith("/fonts/"):
            name = path[len("/fonts/") :]
            # 只允许「文件名」或「subset/文件名」，禁止跳出字体目录
            parts = name.split("/")
            if len(parts) > 2 or any(p in ("", "..", ".") for p in parts):
                return self._error("forbidden", 403)
            target = config.FONTS_DIR.joinpath(*parts)
            if target.suffix.lower() not in config.FONT_EXTS:
                return self._error("forbidden", 403)
            return self._serve_file(target, cache="public, max-age=604800")

        if path == "/api/ping":
            app.note_ping()
            return self._json({"ok": True})

        if path == "/api/init":
            return self._json(
                {
                    "pboc": app.pboc.stats(),
                    "converter": app.converter.info(),
                    "fonts": config.list_fonts(),
                    "samples": config.list_samples(),
                    "initial_book": app.initial_book,
                }
            )
        if path == "/api/fonts":
            mf = config.font_manifest()
            sysfonts, pending = config.system_fonts()
            return self._json(
                {
                    "builtin": mf.get("fonts", []),
                    "defaults": mf.get("defaults", {}),
                    "system": sysfonts,
                    "system_pending": pending,
                }
            )
        if path == "/api/pboc/index":
            return self._json_raw(app.index_bytes())
        if path == "/api/pboc/entry":
            ch = (qs.get("c") or [""])[0]
            if not ch:
                return self._error("缺少参数 c")
            return self._json_raw(app.entry_bytes(ch))
        if path == "/api/pboc/domain":
            name = (qs.get("name") or [""])[0]
            return self._json_raw(app.domain_bytes(name))

        m = re.fullmatch(r"/api/book/(b\d+)", path)
        if m:
            book = app.get_book(m.group(1))
            if not book:
                return self._error("书籍未打开或已过期", 404)
            return self._json(app.book_meta(m.group(1), book))

        m = re.fullmatch(r"/api/book/(b\d+)/chapter/(\d+)", path)
        if m:
            book = app.get_book(m.group(1))
            if not book:
                return self._error("书籍未打开或已过期", 404)
            idx = int(m.group(2))
            if not 0 <= idx < len(book.chapters):
                return self._error("章节序号越界", 404)
            return self._json_raw(app.chapter_bytes(book, idx))

        m = re.fullmatch(r"/api/book/(b\d+)/search", path)
        if m:
            book = app.get_book(m.group(1))
            if not book:
                return self._error("书籍未打开或已过期", 404)
            q = (qs.get("q") or [""])[0].strip()
            if not q:
                return self._json({"query": "", "total": 0, "hits": []})
            return self._json(app.search(book, q))

        self._error("not found", 404)

    def _route_post(self) -> None:
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)
        app = self.app

        if path == "/api/bye":
            app.note_bye()
            return self._json({"ok": True})

        if path == "/api/ping":
            app.note_ping()
            return self._json({"ok": True})

        if path == "/api/open":
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            convert = (qs.get("convert") or ["1"])[0] not in ("0", "false", "no")
            src_path = (qs.get("path") or [""])[0]
            sample = (qs.get("sample") or [""])[0]
            try:
                if sample:
                    if "/" in sample or "\\" in sample or ".." in sample:
                        return self._error("非法的示例文件名", 400)
                    meta = app.open_path(str(config.SAMPLE_DIR / sample), convert)
                elif src_path:
                    meta = app.open_path(src_path, convert)
                else:
                    name = (qs.get("name") or ["book.txt"])[0]
                    if not body:
                        return self._error("未收到文件内容")
                    meta = app.open_bytes(body, name, convert)
            except FileNotFoundError as exc:
                return self._error(str(exc), 404)
            except Exception as exc:
                traceback.print_exc()
                return self._error(f"解析失败：{exc}", 400)
            return self._json(meta)

        self._error("not found", 404)


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    """浏览器中断请求（刷新、预加载取消、关窗口）时不再刷一屏 traceback。

    客户端断开连接属于正常现象：socketserver 默认会把整段调用栈打到控制台，
    打开几章书就能刷出十几段 ConnectionResetError。这里只把真正的服务端异常照常打印。
    """

    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def build_server(
    port: int = 8765, initial_path: str | None = None, initial_convert: bool = True
) -> tuple[ThreadingHTTPServer, App, int]:
    app = App(initial_path, initial_convert)
    config.warm_system_fonts()   # 后台扫描系统字体（首次约数秒，之后读缓存）

    class H(Handler):
        pass

    H.app = app
    last_err: Exception | None = None
    for p in range(port, port + 25):
        try:
            srv = QuietThreadingHTTPServer(("127.0.0.1", p), H)
            return srv, app, p
        except OSError as exc:
            last_err = exc
            continue
    raise RuntimeError(f"无法绑定端口 {port}~{port + 24}：{last_err}")
