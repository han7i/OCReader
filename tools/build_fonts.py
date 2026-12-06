# -*- coding: utf-8 -*-
"""生成字体子集，把 Fonts/ 下的大字体裁剪到实际用到的字符，并写出 manifest.json。

背景：
  * 原始字体动辄 25~50MB，每次启动都要整份下载 + 解析，拖慢首屏和滚动；
  * 「中华宋」的 cmap 表有畸形区间（"Out of order end range"），浏览器 OTS 校验直接拒绝，
    放到网页里从来没生效过；而且它是商业字体，不适合随项目分发。

本脚本用 fontTools 裁剪字形，产出到 Fonts/subset/：
  OCBody.ttf      —— 正文默认：BabelStone Han（Arphic Public License，可商用可改）
                     收录 CJK 基本区 + 扩展 A + 拟音表收字 + 标点
  OCRare.ttf      —— 生僻字补字：花园明朝 B（SIL OFL / 花园字体许可）
                     只收 BabelStone 没覆盖到的拟音表用字
  OCKai.ttf       —— 楷体备选：霞鹜文楷 Regular（SIL OFL 1.1）
  OCKai-Bold.ttf  —— 霞鹜文楷 Medium，登记为 OCReader Kai 的 700 字重
  OCIPA.ttf       —— 标注默认：Doulos SIL（SIL OFL 1.1），收录全部拟音 / 谐声域符号

同时写出 Fonts/subset/manifest.json，前端据此生成 @font-face 与字体下拉列表。
把新字体丢进 Fonts/ 再重跑本脚本，也会自动生成对应的子集并出现在下拉列表里。

用法：  python tools/build_fonts.py [--force]
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "Fonts"
OUT = FONTS / "subset"
PBOC_DIR = ROOT / "PBOC"
SAMPLE_DIR = ROOT / "Sample"

# 显式配置的字体源。family 是我们自己的名字（许可要求修改版不得沿用原字体名）。
SOURCES = [
    {
        "src": "BabelStoneHan.ttf",
        "out": "OCBody.ttf",
        "family": "OCReader Body",
        "label": "BabelStone Han 巴贝斯通汉",
        "role": "body",
        "chars": "cjk",
        "license": "Arphic Public License",
    },
    {
        "src": "HanaMinB.ttf",
        "out": "OCRare.ttf",
        "family": "OCReader Rare",
        "label": "花园明朝 B（生僻字补字）",
        "role": "body",
        "chars": "rare",
        "license": "SIL OFL 1.1 / 花园字体许可",
        "license_text": (
            "The Hanazono font is dual-licensed under the Hanazono Font License and the "
            "SIL Open Font License 1.1. Copyright 2008-2017 GlyphWiki Project. "
            'Reserved Font Names "Hanazono Font", "HanaMinA", "HanaMinB", "花園フォント", '
            '"花園明朝A", "花園明朝B".'
        ),
        "license_url": "https://glyphwiki.org/hanazono/",
        "fallback": True,
    },
    {
        "src": "LXGWWenKai-Regular.ttf",
        "out": "OCKai.ttf",
        "family": "OCReader Kai",
        "label": "霞鹜文楷",
        "role": "body",
        "chars": "cjk",
        "license": "SIL OFL 1.1",
    },
    {
        "src": "LXGWWenKai-Medium.ttf",
        "out": "OCKai-Bold.ttf",
        "family": "OCReader Kai",
        "label": "霞鹜文楷 Medium",
        "role": "body",
        "chars": "cjk",
        "weight": 700,
        "license": "SIL OFL 1.1",
    },
    {
        "src": "DoulosSIL-Regular.ttf",
        "out": "OCIPA.ttf",
        "family": "OCReader IPA",
        "label": "Doulos SIL（IPA 标注）",
        "role": "ann",
        "chars": "ipa",
        "license": "SIL OFL 1.1",
    },
]

# 不参与子集化的字体：中华宋是商业字体（个人免费、商用与再分发需授权），
# 且 Plane00 的 cmap 畸形会被浏览器直接拒绝。
EXCLUDE = {
    "FZSONG_ZhongHuaSongPlane00.TTF",
    "FZSONG_ZhongHuaSongPlane02.TTF",
    "FZSONG_ZhongHuaSongPlane15.TTF",
}

FONT_EXTS = {".ttf", ".otf", ".ttc"}

# 标点、符号、数字圈号等正文里常见但拟音表里没有的字符
EXTRA = (
    "".join(chr(c) for c in range(0x20, 0x7F))          # ASCII
    + "".join(chr(c) for c in range(0xA0, 0x100))       # Latin-1 补充
    + "".join(chr(c) for c in range(0x2000, 0x2070))    # 通用标点
    + "".join(chr(c) for c in range(0x2460, 0x2474))    # ①~⑳
    + "".join(chr(c) for c in range(0x3000, 0x3040))    # CJK 标点
    + "".join(chr(c) for c in range(0xFF00, 0xFFF0))    # 全角
    + "　〇〈〉《》「」『』【】〔〕—…·※◦●○■□▲△▼▽◆◇★☆"
)

# 正文「常用字」底集：CJK 基本区 + 扩展 A + 部首/兼容汉字 + 标点。
# 不收扩展 B 以后（那些字交给 OCRare / 系统字体兜底），体积可控。
CJK_BASE = (
    "".join(chr(c) for c in range(0x2E80, 0x3000))      # CJK 部首补充 + 康熙部首 + IDC
    + "".join(chr(c) for c in range(0x3400, 0x4DC0))    # 扩展 A
    + "".join(chr(c) for c in range(0x4E00, 0xA000))    # 基本区
    + "".join(chr(c) for c in range(0xF900, 0xFB00))    # 兼容汉字
    + EXTRA
)

# 标注里可能出现 IPA / 组合符号的字段
IPA_FIELDS = ("音", "諧聲域", "推導中古音", "拼音", "推導普通話")


def pick_pboc() -> Path:
    cands = sorted(PBOC_DIR.glob("*.json"), key=lambda p: p.stat().st_size, reverse=True)
    if not cands:
        raise FileNotFoundError(f"未在 {PBOC_DIR} 下找到拟音表 json")
    return cands[0]


def collect_chars() -> tuple[set[str], set[str]]:
    """返回 (汉字集合, 标注符号集合)。"""
    path = pick_pboc()
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    han: set[str] = set()
    ipa: set[str] = set()
    for e in data:
        if not isinstance(e, dict):
            continue
        ch = e.get("字")
        if ch:
            han.update(ch)
        for k in IPA_FIELDS:
            v = e.get(k)
            if isinstance(v, str):
                ipa.update(v)
    # 样本文件里出现过的字也一并收进来，避免示例文本混排两种字体
    if SAMPLE_DIR.is_dir():
        for p in sorted(SAMPLE_DIR.glob("*.txt")):
            try:
                han.update(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                pass
    han.update(EXTRA)
    ipa.update(EXTRA)
    ipa.update("".join(chr(c) for c in range(0x0300, 0x0370)))  # 组合附加符号
    return han, ipa


def do_subset(
    src: Path,
    dst: Path,
    chars: set[str],
    family: str,
    weight: int = 400,
    license_text: str = "",
    license_url: str = "",
) -> tuple[int, int]:
    opts = subset.Options()
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    opts.name_legacy = True
    opts.notdef_outline = True
    opts.recalc_bounds = True
    opts.drop_tables += ["DSIG", "vhea", "vmtx"]
    opts.hinting = False          # 屏显小字号下 hinting 反而发虚，且拖慢光栅化
    opts.desubroutinize = True

    font = subset.load_font(str(src), opts)
    cmap = font.getBestCmap()
    usable = {c for c in chars if ord(c) in cmap}
    sub = subset.Subsetter(opts)
    sub.populate(text="".join(sorted(usable)))
    sub.subset(font)
    rename_family(font, family, weight)
    ensure_license(font, license_text, license_url)
    OUT.mkdir(parents=True, exist_ok=True)
    subset.save_font(font, str(dst), opts)
    return len(usable), dst.stat().st_size


def ensure_license(font, license_text: str, license_url: str) -> None:
    """原字体没写许可字段时补上。

    花园明朝 B 的 name 表里只有版权一行，没有许可声明（nameID 13/14）。子集是修改版，
    再分发时必须带着许可信息，所以这里按 SOURCES 里的配置补齐；原字体已有声明的保持原样。
    """
    if not license_text and not license_url:
        return
    name = font["name"]
    have = {rec.nameID for rec in name.names}
    for nid, value in ((13, license_text), (14, license_url)):
        if not value or nid in have:
            continue
        name.setName(value, nid, 3, 1, 0x409)   # Windows / Unicode BMP / en-US（UTF-16BE，能存中文）
        try:
            value.encode("mac_roman")           # Mac Roman 记录只能放 ASCII，含中文就跳过
        except UnicodeEncodeError:
            continue
        name.setName(value, nid, 1, 0, 0)       # Mac / Roman / English


def rename_family(font, family: str, weight: int = 400) -> None:
    """把子集字体的内部家族名改成我们自己的名字。

    Doulos SIL / 霞鹜文楷采用 SIL OFL 1.1，其中声明了保留字体名（Reserved Font Names）：
    修改版不得继续使用这些名字。BabelStone Han 采用 Arphic Public License，同样要求
    修改版改名且不得出现 "BabelStone"。子集属于修改版，所以必须改名。
    版权（nameID 0）与许可（13/14）记录保持原样，这是两份许可对修改版的要求。
    CSS 里的 @font-face 自己声明家族名，不受影响。
    """
    ps = family.replace(" ", "")
    if weight >= 600:
        ps += "-Bold"
    sub = "Bold" if weight >= 600 else "Regular"
    for rec in font["name"].names:
        if rec.nameID in (1, 16):              # 家族名 / 排版家族名
            rec.string = family
        elif rec.nameID == 2:                  # 子家族名
            rec.string = sub
        elif rec.nameID == 4:                  # 全名
            rec.string = family + (" " + sub if weight >= 600 else "")
        elif rec.nameID == 6:                  # PostScript 名
            rec.string = ps
        elif rec.nameID == 3:                  # 唯一标识
            rec.string = ps + ";OCReader subset"
    try:
        font["OS/2"].usWeightClass = weight
        fs = font["OS/2"].fsSelection & ~(1 | (1 << 5))   # 清掉 italic / bold 位
        fs |= (1 << 5) if weight >= 600 else (1 << 6)     # BOLD 或 REGULAR
        font["OS/2"].fsSelection = fs
        font["head"].macStyle = 1 if weight >= 600 else 0
    except KeyError:
        pass


def probe_font(path: Path) -> dict | None:
    """读出字体的家族名与能力（是否含汉字 / IPA 符号），供自动发现使用。"""
    try:
        f = TTFont(str(path), lazy=True, fontNumber=0)
        cm = f.getBestCmap()
        name = f["name"]
        fam = name.getDebugName(16) or name.getDebugName(1) or path.stem
        lic = name.getDebugName(13) or ""
        return {
            "family": fam,
            "has_cjk": 0x4E00 in cm,
            "has_ipa": any(c in cm for c in (0x0250, 0x02C8, 0x1D00, 0x026A)),
            "license": lic.splitlines()[0][:120] if lic else "",
        }
    except Exception:
        return None


def discover_extra() -> list[dict]:
    """Fonts/ 下未显式配置、也未被排除的字体：自动生成子集。"""
    known = {s["src"] for s in SOURCES} | EXCLUDE
    extra: list[dict] = []
    if not FONTS.is_dir():
        return extra
    for p in sorted(FONTS.iterdir()):
        if not p.is_file() or p.suffix.lower() not in FONT_EXTS or p.name in known:
            continue
        info = probe_font(p)
        if not info:
            print(f"[跳过] {p.name}：无法解析")
            continue
        roles = []
        if info["has_cjk"]:
            roles.append("body")
        if info["has_ipa"]:
            roles.append("ann")
        if not roles:
            print(f"[跳过] {p.name}：既无汉字也无 IPA 符号")
            continue
        slug = re.sub(r"[^A-Za-z0-9]+", "", p.stem)[:16] or f"Extra{len(extra) + 1}"
        extra.append(
            {
                "src": p.name,
                "out": f"OC{slug}.ttf",
                "family": f"OCReader {slug}",
                "label": info["family"],
                "role": roles[0] if len(roles) == 1 else "both",
                "chars": "cjk" if "body" in roles else "ipa",
                "license": info["license"],
            }
        )
    return extra


def main() -> int:
    force = "--force" in sys.argv
    han, ipa = collect_chars()
    print(f"拟音表 + 样本 + 标点：{len(han)} 个字符；标注符号：{len(ipa)} 个字符")

    # 「生僻字补字」字体只收常用底集之外、且拟音表 / 样本里真的用到的字
    rare = {c for c in han if ord(c) not in range(0x2E80, 0xA000) and ord(c) not in range(0xF900, 0xFB00)}

    jobs = SOURCES + discover_extra()
    manifest_fonts: list[dict] = []
    for job in jobs:
        src = FONTS / job["src"]
        dst = OUT / job["out"]
        if not src.exists():
            print(f"[跳过] 缺少 {job['src']}")
            continue
        if job["chars"] == "cjk":
            want = set(CJK_BASE) | han
        elif job["chars"] == "rare":
            want = rare
        else:
            want = ipa
        weight = job.get("weight", 400)
        if dst.exists() and not force and dst.stat().st_mtime > src.stat().st_mtime:
            print(f"[已存在] {job['out']}（{dst.stat().st_size / 1024:.0f} KB）")
            n = len(TTFont(str(dst), lazy=True).getBestCmap())
        else:
            t0 = time.time()
            n, size = do_subset(
                src,
                dst,
                want,
                job["family"],
                weight,
                job.get("license_text", ""),
                job.get("license_url", ""),
            )
            print(
                f"[生成] {job['out']}：{n} 字，{size / 1024 / 1024:.1f} MB"
                f"（原 {src.stat().st_size / 1024 / 1024:.1f} MB，{time.time() - t0:.1f}s）"
            )
        manifest_fonts.append(
            {
                "file": job["out"],
                "family": job["family"],
                "label": job["label"],
                "role": job["role"],
                "weight": weight,
                "fallback": bool(job.get("fallback")),
                "source": job["src"],
                "license": job.get("license", ""),
                "chars": n,
                "size": dst.stat().st_size,
            }
        )

    # 自检：子集必须能被严格解析（OTS 拒绝的 cmap 畸形已被 fontTools 重建）
    for item in manifest_fonts:
        p = OUT / item["file"]
        f = TTFont(str(p), lazy=True)
        print(f"  校验 {p.name}: {len(f.getBestCmap())} 个映射，{f['maxp'].numGlyphs} 个字形")

    defaults = {
        "body": next((f["family"] for f in manifest_fonts if f["role"] in ("body", "both")), ""),
        "ann": next((f["family"] for f in manifest_fonts if f["role"] in ("ann", "both")), ""),
    }
    manifest = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "fonts": manifest_fonts,
        "defaults": defaults,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[清单] Fonts/subset/manifest.json（{len(manifest_fonts)} 个字体，默认正文 {defaults['body']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
