# -*- coding: utf-8 -*-
"""书籍解析：txt / epub -> 统一的「章节 + 段落块」结构。"""
from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import unquote

# ---------------------------------------------------------------- 数据结构


@dataclass
class Block:
    kind: str  # 'h1'..'h6' 或 'p'
    text: str


@dataclass
class Chapter:
    title: str
    blocks: list[Block] = field(default_factory=list)
    href: str = ""
    anchors: dict[str, int] = field(default_factory=dict)  # 锚点 id -> 块序号

    @property
    def char_count(self) -> int:
        return sum(len(b.text) for b in self.blocks)


@dataclass
class Book:
    title: str
    source: str
    kind: str  # 'txt' | 'epub'
    chapters: list[Chapter]
    toc: list[dict] = field(default_factory=list)
    converted: bool = False
    convert_error: str | None = None

    @property
    def total_chars(self) -> int:
        return sum(c.char_count for c in self.chapters)


# ---------------------------------------------------------------- 工具函数

_ENCODINGS = ("utf-8", "gb18030", "big5", "utf-16")
_CJK_CLASS = r"\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f"
_CJK_SPACE_RE = re.compile(rf"(?<=[{_CJK_CLASS}])[ \t]+(?=[{_CJK_CLASS}])")
_WS_RE = re.compile(r"\s+")
_HEADING_TAIL = "。！？；：，、」』）〉》”’…—·.,!?;:)]}…"
_HEADING_MAX = 20


def decode_bytes(data: bytes) -> str:
    """按常见编码猜测解码（utf-8 优先，其次 gb18030 / big5 / utf-16）。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except Exception:
            pass
    # 尊重 xml 声明 / meta charset 中写明的编码
    head = data[:400].decode("ascii", "ignore")
    m = re.search(r'encoding=["\']([\w\-]+)["\']', head, re.I) or re.search(
        r'charset=["\']?([\w\-]+)', head, re.I
    )
    if m:
        enc = m.group(1).lower()
        if enc not in ("utf-8", "utf8"):
            try:
                return data.decode(enc)
            except Exception:
                pass
    for enc in _ENCODINGS:
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "replace")


def norm_text(s: str) -> str:
    """压缩空白，并去掉汉字之间因换行产生的多余空格。"""
    s = s.replace("\u00a0", " ").replace("\u3000", " ")
    s = _WS_RE.sub(" ", s).strip()
    s = _CJK_SPACE_RE.sub("", s)
    return s


def looks_like_heading(s: str) -> bool:
    if not s or len(s) > _HEADING_MAX:
        return False
    if s[-1] in _HEADING_TAIL:
        return False
    if "。" in s or "，" in s:
        return False
    if not re.search(r"[\u2e80-\u9fff]", s):  # 必须含汉字
        return False
    return True


# ---------------------------------------------------------------- txt


def parse_txt(data: bytes, name: str) -> Book:
    text = decode_bytes(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    lines = text.split("\n")
    blank = sum(1 for ln in lines if not ln.strip())
    if blank >= 0.15 * max(1, len(lines)):
        raw_paras = re.split(r"\n[ \t]*\n", text)
    else:  # 几乎没有空行：按行切段
        raw_paras = lines
    paras = [norm_text(p) for p in raw_paras]
    paras = [p for p in paras if p]

    stem = name.rsplit(".", 1)[0] if "." in name else name
    chapters: list[Chapter] = []
    cur: Chapter | None = None
    for p in paras:
        if looks_like_heading(p):
            if cur is None or cur.blocks:
                cur = Chapter(title=p)
                chapters.append(cur)
            else:  # 连续标题：前一个降级为章内小标题
                cur.blocks.append(Block("h2", p))
        else:
            if cur is None:
                cur = Chapter(title=stem)
                chapters.append(cur)
            cur.blocks.append(Block("p", p))

    if not chapters:
        chapters = [Chapter(title=stem, blocks=[Block("p", "(空文件)")])]

    # 书名：若首章标题下还有小标题，则首章标题视为书名
    title = stem
    if chapters and chapters[0].blocks and chapters[0].blocks[0].kind == "h2":
        title = chapters[0].title

    book = Book(title=title, source=name, kind="txt", chapters=chapters)
    book.toc = _toc_from_headings(book)
    return book


def _toc_from_headings(book: Book) -> list[dict]:
    toc: list[dict] = []
    for ci, ch in enumerate(book.chapters):
        heading_blocks = [(bi, b) for bi, b in enumerate(ch.blocks) if b.kind != "p"]
        if heading_blocks:
            for bi, b in heading_blocks:
                level = int(b.kind[1]) if b.kind[1:].isdigit() else 2
                toc.append(
                    {"title": b.text, "chapter": ci, "block": bi, "level": level - 1}
                )
        else:
            toc.append({"title": ch.title, "chapter": ci, "block": 0, "level": 0})
    return toc


# ---------------------------------------------------------------- epub

_BLOCK_TAGS = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "td",
    "th", "tr", "section", "article", "header", "footer", "pre", "figure",
    "figcaption", "dd", "dt", "dl", "table", "ul", "ol", "br", "hr", "center",
    "main", "aside", "nav", "body", "title",
}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


class _HTMLExtractor(HTMLParser):
    """把 (X)HTML 文档抽取为块序列，并记录锚点 id 所在块。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self.anchors: dict[str, int] = {}
        self.doc_title: str | None = None
        self._buf: list[str] = []
        self._kind = "p"
        self._skip = 0
        self._in_title = False
        self._pending_ids: list[str] = []

    # -- 内部
    def _flush(self) -> None:
        text = norm_text("".join(self._buf))
        self._buf = []
        kind, self._kind = self._kind, "p"
        if not text:
            if self._pending_ids:
                idx = max(0, len(self.blocks) - 1)
                for pid in self._pending_ids:
                    self.anchors.setdefault(pid, idx)
                self._pending_ids = []
            return
        self.blocks.append(Block(kind, text))
        idx = len(self.blocks) - 1
        for pid in self._pending_ids:
            self.anchors.setdefault(pid, idx)
        self._pending_ids = []

    # -- HTMLParser 接口
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        a = {k.lower(): v for k, v in attrs}
        if tag in ("script", "style", "head"):
            self._skip += 1
            return
        if tag == "title":
            self._in_title = True
            return
        for key in ("id", "name"):
            if a.get(key):
                self._pending_ids.append(a[key])
        if tag in _BLOCK_TAGS:
            self._flush()
            if tag in _HEADING_TAGS:
                self._kind = tag

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        a = {k.lower(): v for k, v in attrs}
        for key in ("id", "name"):
            if a.get(key):
                self._pending_ids.append(a[key])
        if tag == "br":
            self._flush()

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style", "head"):
            self._skip = max(0, self._skip - 1)
            return
        if tag == "title":
            self._in_title = False
            return
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        if self._in_title:
            t = data.strip()
            if t:
                self.doc_title = t
            return
        if self._skip:
            return
        self._buf.append(data)

    def close(self) -> None:  # type: ignore[override]
        super().close()
        self._flush()


class _LinkCollector(HTMLParser):
    """抽取导航文档中的 <a href> 列表（保持文档顺序）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._buf: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "a":
            a = {k.lower(): v for k, v in attrs}
            self._href = a.get("href")
            self._buf = []

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        if tag == "a" and self._href is not None:
            self.links.append((self._href, norm_text("".join(self._buf))))
            self._href = None
            self._buf = []

    def handle_data(self, data):
        if self._skip:
            return
        if self._href is not None:
            self._buf.append(data)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _find(el, name):
    for sub in el.iter():
        if _local(sub.tag) == name:
            return sub
    return None


def _findall(el, name):
    return [sub for sub in el.iter() if _local(sub.tag) == name]


def parse_epub(data: bytes, name: str) -> Book:
    import xml.etree.ElementTree as ET

    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())

    # 1) container.xml -> opf 路径
    rootfile = None
    if "META-INF/container.xml" in names:
        croot = ET.fromstring(zf.read("META-INF/container.xml"))
        for el in croot.iter():
            if _local(el.tag) == "rootfile" and el.get("full-path"):
                rootfile = el.get("full-path")
                break
    if not rootfile:
        rootfile = next(
            (n for n in names if n.lower().endswith(".opf")), None
        )
    if not rootfile:
        raise ValueError("epub 中未找到 OPF 包文件")

    base = posixpath.dirname(rootfile)
    opf = ET.fromstring(zf.read(rootfile))

    def resolve(href: str, from_dir: str = base) -> str:
        href = unquote(href.split("#", 1)[0])
        return posixpath.normpath(posixpath.join(from_dir, href)).lstrip("/")

    # 2) 元数据 / manifest / spine
    title = None
    for el in _findall(opf, "title"):
        if el.text and el.text.strip():
            title = el.text.strip()
            break

    manifest: dict[str, dict] = {}
    for item in _findall(opf, "item"):
        iid = item.get("id")
        href = item.get("href")
        if not iid or not href:
            continue
        manifest[iid] = {
            "href": href,
            "path": resolve(href),
            "media": (item.get("media-type") or "").lower(),
            "props": (item.get("properties") or "").lower(),
        }

    spine_ids: list[str] = []
    for ref in _findall(opf, "itemref"):
        idref = ref.get("idref")
        if idref and idref in manifest:
            spine_ids.append(idref)

    if not spine_ids:  # 兜底：按 manifest 顺序取 html
        spine_ids = [
            iid
            for iid, m in manifest.items()
            if m["media"] in ("application/xhtml+xml", "text/html")
        ]

    # 3) 逐章抽取
    nav_paths = {m["path"] for m in manifest.values() if "nav" in m["props"]}
    chapters: list[Chapter] = []
    path_to_chapter: dict[str, int] = {}
    for idref in spine_ids:
        m = manifest[idref]
        path = m["path"]
        if path in nav_paths or path not in names:
            continue
        try:
            raw = zf.read(path)
        except KeyError:
            continue
        ext = _HTMLExtractor()
        try:
            ext.feed(decode_bytes(raw))
            ext.close()
        except Exception:
            pass
        if not ext.blocks:
            continue
        ch = Chapter(
            title=ext.doc_title or "",
            blocks=ext.blocks,
            href=path,
            anchors=ext.anchors,
        )
        first_head = next((b.text for b in ext.blocks if b.kind != "p"), None)
        if first_head:
            ch.title = first_head
        elif not ch.title:
            ch.title = posixpath.basename(path).rsplit(".", 1)[0]
        path_to_chapter[path] = len(chapters)
        chapters.append(ch)

    if not chapters:
        raise ValueError("epub 中未解析出任何正文内容")

    # 4) 目录：优先 nav 文档，其次 ncx，否则用标题块
    toc: list[dict] = []
    nav_item = next((m for m in manifest.values() if "nav" in m["props"]), None)
    if nav_item and nav_item["path"] in names:
        lc = _LinkCollector()
        try:
            lc.feed(decode_bytes(zf.read(nav_item["path"])))
            lc.close()
        except Exception:
            pass
        nav_dir = posixpath.dirname(nav_item["path"])
        for href, text in lc.links:
            if not text:
                continue
            ent = _resolve_toc_href(href, nav_dir, path_to_chapter, chapters)
            if ent:
                toc.append({"title": text, **ent, "level": 0})

    if not toc:
        ncx_item = next(
            (m for m in manifest.values() if "dtbncx" in m["media"]), None
        )
        if ncx_item and ncx_item["path"] in names:
            try:
                ncx = ET.fromstring(zf.read(ncx_item["path"]))
                ncx_dir = posixpath.dirname(ncx_item["path"])
                nav_map = _find(ncx, "navmap")
                if nav_map is not None:
                    _walk_navpoints(
                        nav_map, 0, ncx_dir, path_to_chapter, chapters, toc
                    )
            except Exception:
                pass

    if not toc:
        toc = _toc_from_headings(Book(title="", source=name, kind="epub", chapters=chapters))

    book = Book(
        title=title or (chapters[0].title if chapters else name),
        source=name,
        kind="epub",
        chapters=chapters,
        toc=toc,
    )
    return book


def _resolve_toc_href(href, from_dir, path_to_chapter, chapters):
    if not href:
        return None
    path_part, _, frag = href.partition("#")
    path = posixpath.normpath(
        posixpath.join(from_dir, unquote(path_part))
    ).lstrip("/")
    ci = path_to_chapter.get(path)
    if ci is None:
        # 容忍带目录差异的写法
        base_name = posixpath.basename(path)
        for p, idx in path_to_chapter.items():
            if posixpath.basename(p) == base_name:
                ci = idx
                break
    if ci is None:
        return None
    bi = 0
    if frag:
        bi = chapters[ci].anchors.get(frag, 0)
    return {"chapter": ci, "block": bi}


def _walk_navpoints(parent, level, from_dir, path_to_chapter, chapters, out):
    for np in parent:
        if _local(np.tag) != "navpoint":
            continue
        label = None
        src = None
        children = []
        for sub in np:
            ln = _local(sub.tag)
            if ln == "navlabel":
                t = _find(sub, "text")
                if t is not None and t.text:
                    label = t.text.strip()
            elif ln == "content":
                src = sub.get("src")
            elif ln == "navpoint":
                children.append(sub)
        if label and src:
            ent = _resolve_toc_href(src, from_dir, path_to_chapter, chapters)
            if ent:
                out.append({"title": label, **ent, "level": level})
        if children:
            _walk_navpoints(children, level + 1, from_dir, path_to_chapter, chapters, out)


# ---------------------------------------------------------------- 统一入口


def parse_book(data: bytes, name: str) -> Book:
    low = name.lower()
    if low.endswith(".epub") or data[:4] == b"PK\x03\x04":
        return parse_epub(data, name)
    return parse_txt(data, name)


def apply_conversion(book: Book, converter) -> None:
    """对全书文本执行简 -> 繁转换。"""
    if not converter or not converter.available:
        book.convert_error = (
            converter.error if converter else "转换器不可用"
        )
        return
    book.title = converter.s2t(book.title)
    for ch in book.chapters:
        ch.title = converter.s2t(ch.title)
        for b in ch.blocks:
            b.text = converter.s2t(b.text)
    for ent in book.toc:
        ent["title"] = converter.s2t(ent["title"])
    book.converted = True
