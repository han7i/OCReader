# -*- coding: utf-8 -*-
"""简繁转换封装：使用工作区 OpenCC 目录下的词典（s2t.json + *.ocd2）。"""
from __future__ import annotations

from pathlib import Path


class Converter:
    """简体 -> 繁体。若 opencc 模块不可用，则 available=False 并给出原因。"""

    def __init__(self, opencc_dir: str | Path):
        self.dir = Path(opencc_dir)
        self.available = False
        self.error: str | None = None
        self._cc = None
        self._init()

    def _init(self) -> None:
        cfg = self.dir / "s2t.json"
        if not cfg.exists():
            self.error = f"未找到转换配置：{cfg}"
            return
        try:
            import opencc  # type: ignore
        except Exception as exc:  # pragma: no cover - 取决于运行环境
            self.error = (
                "未安装 opencc 模块，无法进行简繁转换"
                f"（{exc}）。可执行：pip install opencc"
            )
            return
        try:
            self._cc = opencc.OpenCC(str(cfg))
            self.available = True
        except Exception as exc:  # pragma: no cover
            self.error = f"OpenCC 初始化失败：{exc}"

    def s2t(self, text: str) -> str:
        if not self.available or not text:
            return text
        return self._cc.convert(text)

    def info(self) -> dict:
        return {
            "available": self.available,
            "error": self.error,
            "config": str(self.dir / "s2t.json"),
        }
