# -*- coding: utf-8 -*-
"""路径与运行参数配置。"""
from __future__ import annotations

import glob
import os
from pathlib import Path

# 项目根目录（ocreader 包的上一级）
ROOT = Path(__file__).resolve().parent.parent

PBOC_DIR = ROOT / "PBOC"
OPENCC_DIR = ROOT / "OpenCC"
FONTS_DIR = ROOT / "Fonts"
FONT_SUBSET_DIR = FONTS_DIR / "subset"   # tools/build_fonts.py 生成的裁剪字体
SAMPLE_DIR = ROOT / "SampleInput"

STATIC_DIR = Path(__file__).resolve().parent / "static"

# 允许通过 URL 访问的字体扩展名
FONT_EXTS = {".ttf", ".otf", ".ttc"}


def find_pboc_json() -> Path:
    """在 PBOC 目录下寻找拟音表 json（取第一个）。"""
    cands = sorted(glob.glob(str(PBOC_DIR / "*.json")))
    if not cands:
        raise FileNotFoundError(f"未在 {PBOC_DIR} 下找到拟音表 json 文件")
    # 优先选择体积最大的（通常是完整音节表）
    cands.sort(key=lambda p: os.path.getsize(p), reverse=True)
    return Path(cands[0])


def list_fonts() -> list[dict]:
    """可供前端使用的字体清单（原始字体 + 子集字体）。"""
    out = []
    for base in (FONTS_DIR, FONT_SUBSET_DIR):
        if not base.is_dir():
            continue
        for p in sorted(base.iterdir()):
            if p.is_file() and p.suffix.lower() in FONT_EXTS:
                out.append(
                    {
                        "name": p.name,
                        "size": p.stat().st_size,
                        "subset": base == FONT_SUBSET_DIR,
                        "url": "/fonts/subset/" + p.name
                        if base == FONT_SUBSET_DIR
                        else "/fonts/" + p.name,
                    }
                )
    return out


def list_samples() -> list[dict]:
    out = []
    if SAMPLE_DIR.is_dir():
        for p in sorted(SAMPLE_DIR.iterdir()):
            if p.suffix.lower() in (".txt", ".epub"):
                out.append({"name": p.name, "size": p.stat().st_size})
    return out
