# -*- coding: utf-8 -*-
"""生成字体子集，把 Fonts/ 下的大字体裁剪到实际用到的字符。

背景：
  * FZSONG_ZhongHuaSongPlane00.TTF 的 cmap 表有畸形区间（"Out of order end range"），
    浏览器 OTS 校验直接拒绝，导致「中华宋」在网页里从来没生效过；
  * Plane02 / Plane15 分别 42MB / 26MB，每次启动都要整份下载 + 解析，拖慢首屏和滚动。

本脚本用 fontTools 重新生成 cmap 并只保留需要的字形，产出到 Fonts/subset/：
  ZHSong-BMP.ttf    —— 拟音表收字 + 标点 + ASCII（来自 Plane00）
  ZHSong-ExtB.ttf   —— 拟音表中落在 U+20000~2FFFF 的字（来自 Plane02）
  ZHSong-ExtF.ttf   —— 拟音表中落在 U+F0000 以上的字（来自 Plane15，通常为空，不生成）
  OCIPA.ttf         —— 拟音 / 谐声域 / 中古音里出现的全部符号（来自 DoulosSIL）

用法：  python tools/build_fonts.py [--force]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "Fonts"
OUT = FONTS / "subset"
PBOC_DIR = ROOT / "PBOC"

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
    for p in sorted((ROOT / "SampleInput").glob("*.txt")):
        try:
            han.update(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            pass
    han.update(EXTRA)
    ipa.update(EXTRA)
    ipa.update("".join(chr(c) for c in range(0x0300, 0x0370)))  # 组合附加符号
    return han, ipa


def do_subset(
    src: Path, dst: Path, chars: set[str], family: str | None = None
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
    if family:
        rename_family(font, family)
    OUT.mkdir(parents=True, exist_ok=True)
    subset.save_font(font, str(dst), opts)
    return len(usable), dst.stat().st_size


def rename_family(font, family: str) -> None:
    """把子集字体的内部家族名改成我们自己的名字。

    Doulos SIL 采用 SIL OFL 1.1，其中声明了保留字体名（Reserved Font Names）
    "Doulos" 与 "SIL"：修改版不得继续使用这些名字。子集属于修改版，
    所以必须改名。版权（nameID 0）与许可（13/14）记录保持原样，
    这是 OFL 对修改版的要求。CSS 里的 @font-face 自己声明家族名，不受影响。
    """
    ps = family.replace(" ", "")
    for rec in font["name"].names:
        if rec.nameID in (1, 4, 16):        # 家族名 / 全名 / 排版家族名
            rec.string = family
        elif rec.nameID == 6:               # PostScript 名
            rec.string = ps
        elif rec.nameID == 3:               # 唯一标识
            rec.string = ps + ";OCReader subset"


def main() -> int:
    force = "--force" in sys.argv
    han, ipa = collect_chars()
    print(f"拟音表 + 样本 + 标点：{len(han)} 个字符；标注符号：{len(ipa)} 个字符")

    planes = [
        ("FZSONG_ZhongHuaSongPlane00.TTF", "ZHSong-BMP.ttf", lambda c: ord(c) <= 0xFFFF),
        ("FZSONG_ZhongHuaSongPlane02.TTF", "ZHSong-ExtB.ttf", lambda c: 0x20000 <= ord(c) <= 0x2FFFF),
        ("FZSONG_ZhongHuaSongPlane15.TTF", "ZHSong-ExtF.ttf", lambda c: ord(c) >= 0xF0000),
    ]
    for src_name, dst_name, pred in planes:
        src = FONTS / src_name
        dst = OUT / dst_name
        want = {c for c in han if pred(c)}
        if not src.exists():
            print(f"[跳过] 缺少 {src_name}")
            continue
        if not want:
            if dst.exists():
                dst.unlink()
            print(f"[跳过] {dst_name}：没有落在该平面的字符")
            continue
        if dst.exists() and not force and dst.stat().st_mtime > src.stat().st_mtime:
            print(f"[已存在] {dst_name}（{dst.stat().st_size / 1024:.0f} KB）")
            continue
        t0 = time.time()
        n, size = do_subset(src, dst, want)
        print(
            f"[生成] {dst_name}：{n} 字，{size / 1024:.0f} KB"
            f"（原 {src.stat().st_size / 1024 / 1024:.1f} MB，{time.time() - t0:.1f}s）"
        )

    src = FONTS / "DoulosSIL-Regular.ttf"
    dst = OUT / "OCIPA.ttf"
    if src.exists():
        if dst.exists() and not force and dst.stat().st_mtime > src.stat().st_mtime:
            print(f"[已存在] OCIPA.ttf（{dst.stat().st_size / 1024:.0f} KB）")
        else:
            t0 = time.time()
            n, size = do_subset(src, dst, ipa, family="OCReader IPA")
            print(
                f"[生成] OCIPA.ttf：{n} 符号，{size / 1024:.0f} KB"
                f"（原 {src.stat().st_size / 1024:.0f} KB，{time.time() - t0:.1f}s）"
            )

    # 自检：子集必须能被严格解析（OTS 拒绝的 cmap 畸形已被 fontTools 重建）
    for p in sorted(OUT.glob("*.ttf")):
        f = TTFont(str(p), lazy=True)
        print(f"  校验 {p.name}: {len(f.getBestCmap())} 个映射，{f['maxp'].numGlyphs} 个字形")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
