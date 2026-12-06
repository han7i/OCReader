# -*- coding: utf-8 -*-
"""路径与运行参数配置。"""
from __future__ import annotations

import glob
import json
import os
import threading
import time
from pathlib import Path

# 项目根目录（ocreader 包的上一级）
ROOT = Path(__file__).resolve().parent.parent

PBOC_DIR = ROOT / "PBOC"
OPENCC_DIR = ROOT / "OpenCC"
FONTS_DIR = ROOT / "Fonts"
FONT_SUBSET_DIR = FONTS_DIR / "subset"   # tools/build_fonts.py 生成的裁剪字体
SAMPLE_DIR = ROOT / "Sample"
CACHE_DIR = ROOT / ".cache"              # 本地缓存（系统字体清单等），可随时删除

STATIC_DIR = Path(__file__).resolve().parent / "static"

# 允许通过 URL 访问的字体扩展名
FONT_EXTS = {".ttf", ".otf", ".ttc"}

SYSTEM_FONT_CACHE = CACHE_DIR / "system-fonts.json"
SYSTEM_FONT_TTL = 7 * 24 * 3600          # 系统字体清单缓存 7 天


def find_pboc_json() -> Path:
    """在 PBOC 目录下寻找拟音表 json（取第一个）。"""
    cands = sorted(glob.glob(str(PBOC_DIR / "*.json")))
    if not cands:
        raise FileNotFoundError(f"未在 {PBOC_DIR} 下找到拟音表 json 文件")
    # 优先选择体积最大的（通常是完整音节表）
    cands.sort(key=lambda p: os.path.getsize(p), reverse=True)
    return Path(cands[0])


# ---------------------------------------------------------------- 字体清单

_manifest_lock = threading.Lock()
_manifest_cache: dict | None = None
_manifest_mtime: float = -1.0


def font_manifest() -> dict:
    """读取 Fonts/subset/manifest.json（由 tools/build_fonts.py 生成）。

    返回 {"fonts": [...], "defaults": {"body": ..., "ann": ...}}。
    清单里的字体文件缺失时自动剔除；清单不存在时按目录里的字体文件现探。
    """
    global _manifest_cache, _manifest_mtime
    mf = FONT_SUBSET_DIR / "manifest.json"
    with _manifest_lock:
        mtime = mf.stat().st_mtime if mf.is_file() else -1.0
        if _manifest_cache is not None and mtime == _manifest_mtime:
            return _manifest_cache

        fonts: list[dict] = []
        defaults: dict[str, str] = {}
        if mf.is_file():
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
                fonts = [f for f in data.get("fonts", []) if (FONT_SUBSET_DIR / f.get("file", "")).is_file()]
                defaults = data.get("defaults") or {}
            except (OSError, ValueError):
                fonts = []
        if not fonts and FONT_SUBSET_DIR.is_dir():
            fonts = _probe_subset_dir()
        if not defaults:
            defaults = {
                "body": next((f["family"] for f in fonts if f["role"] in ("body", "both")), ""),
                "ann": next((f["family"] for f in fonts if f["role"] in ("ann", "both")), ""),
            }
        _manifest_cache = {"fonts": fonts, "defaults": defaults}
        _manifest_mtime = mtime
        return _manifest_cache


def _probe_subset_dir() -> list[dict]:
    """没有 manifest.json 时，直接探测 subset 目录里的字体文件。"""
    from fontTools.ttLib import TTFont

    out = []
    for p in sorted(FONT_SUBSET_DIR.iterdir()):
        if not p.is_file() or p.suffix.lower() not in FONT_EXTS:
            continue
        try:
            f = TTFont(str(p), lazy=True, fontNumber=0)
            cm = f.getBestCmap()
            fam = f["name"].getDebugName(16) or f["name"].getDebugName(1) or p.stem
        except Exception:
            continue
        has_cjk = 0x4E00 in cm
        has_ipa = any(c in cm for c in (0x0250, 0x02C8, 0x1D00, 0x026A))
        role = "both" if (has_cjk and has_ipa) else ("body" if has_cjk else "ann")
        out.append(
            {
                "file": p.name,
                "family": fam,
                "label": fam,
                "role": role,
                "weight": 400,
                "fallback": False,
                "source": "",
                "license": "",
                "chars": len(cm),
                "size": p.stat().st_size,
            }
        )
    return out


def list_fonts() -> list[dict]:
    """可供前端使用的内置字体清单（原始字体 + 子集字体）。"""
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


# ---------------------------------------------------------------- 系统字体

_sys_lock = threading.Lock()
_sys_fonts: list[dict] | None = None
_sys_pending = False


def _read_sys_cache() -> list[dict] | None:
    try:
        data = json.loads(SYSTEM_FONT_CACHE.read_text(encoding="utf-8"))
        if time.time() - float(data.get("t", 0)) < SYSTEM_FONT_TTL:
            fonts = data.get("fonts")
            if isinstance(fonts, list):
                return fonts
    except (OSError, ValueError, TypeError):
        pass
    return None


def _write_sys_cache(fonts: list[dict]) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        SYSTEM_FONT_CACHE.write_text(
            json.dumps({"t": time.time(), "fonts": fonts}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def _scan_system_fonts() -> list[dict]:
    """枚举系统已安装字体（只保留含汉字或 IPA 符号的），按家族名去重。"""
    from fontTools.ttLib import TTFont

    files: list[Path] = []
    if os.name == "nt":
        import winreg

        for hive, sub in (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
        ):
            try:
                key = winreg.OpenKey(hive, sub)
            except OSError:
                continue
            with key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    try:
                        _, val, _ = winreg.EnumValue(key, i)
                    except OSError:
                        continue
                    if not isinstance(val, str):
                        continue
                    p = Path(val) if os.path.isabs(val) else Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / val
                    if p.is_file():
                        files.append(p)
    else:  # 非 Windows：扫常见字体目录
        for d in ("/usr/share/fonts", "/usr/local/share/fonts", str(Path.home() / ".fonts"),
                  "/System/Library/Fonts", "/Library/Fonts"):
            base = Path(d)
            if base.is_dir():
                files.extend(p for p in base.rglob("*") if p.suffix.lower() in FONT_EXTS)

    seen: set[str] = set()
    out: list[dict] = []
    for p in files:
        try:
            f = TTFont(str(p), lazy=True, fontNumber=0)
            cm = f.getBestCmap()
            name = f["name"]
            names = []
            for rec in name.names:
                if rec.nameID in (1, 16):
                    try:
                        s = rec.toUnicode().strip()
                    except Exception:
                        continue
                    if s and s not in names:
                        names.append(s)
            if not names:
                continue
            has_cjk = 0x4E00 in cm
            has_ipa = any(c in cm for c in (0x0250, 0x02C8, 0x1D00, 0x026A))
            if not (has_cjk or has_ipa):
                continue
            key = names[0].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "family": names[0],
                    "names": names,
                    "cjk": has_cjk,
                    "ipa": has_ipa,
                }
            )
        except Exception:
            continue
    out.sort(key=lambda x: (not x["cjk"], x["family"].lower()))
    return out


def system_fonts(block: bool = False) -> tuple[list[dict], bool]:
    """返回 (系统字体清单, 是否仍在后台扫描)。

    首次扫描要读几百个字体文件的 cmap（约数秒），所以放后台线程里跑，
    结果缓存到 .cache/system-fonts.json；前端在 pending 时稍后重取即可。
    """
    global _sys_fonts, _sys_pending
    with _sys_lock:
        if _sys_fonts is not None:
            return _sys_fonts, False
        cached = _read_sys_cache()
        if cached is not None:
            _sys_fonts = cached
            return _sys_fonts, False
        if _sys_pending:
            return [], True
        if not block:
            _sys_pending = True

            def _work() -> None:
                global _sys_fonts, _sys_pending
                fonts = _scan_system_fonts()
                _write_sys_cache(fonts)
                with _sys_lock:
                    _sys_fonts = fonts
                    _sys_pending = False

            threading.Thread(target=_work, name="ocreader-sysfonts", daemon=True).start()
            return [], True

    fonts = _scan_system_fonts()
    _write_sys_cache(fonts)
    with _sys_lock:
        _sys_fonts = fonts
        _sys_pending = False
    return fonts, False


def warm_system_fonts() -> None:
    """服务启动时调用：后台预热系统字体清单。"""
    system_fonts(block=False)


# ---------------------------------------------------------------- 示例文件

def list_samples() -> list[dict]:
    out = []
    if SAMPLE_DIR.is_dir():
        for p in sorted(SAMPLE_DIR.iterdir()):
            if p.suffix.lower() in (".txt", ".epub"):
                out.append({"name": p.name, "size": p.stat().st_size})
    return out
