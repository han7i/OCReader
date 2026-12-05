# -*- coding: utf-8 -*-
"""上古汉语音节表（PBOC）加载与索引。

json 结构（数组，每项一个字的一条读音）：
    {
      "字": "夫", "音": "pa", "諧聲域": "PA", "拼音": "pa",
      "推導音韻地位": "幫三C虞平", "推導中古音": "pɣo", "推導普通話": "fū",
      "聲首": "夫", "注釋": "...", "總出現次數": 5467, "見西周": 63,
      "見詩經韻": "√", "見戰國韻": "√", "少見詞出處": "山海經",
      "釋義": ["按語", ["義項一", "義項二"]],
      "en.wiktionary/Chinese/Etymology": "...", "en.wiktionary/Chinese/Descendants": "..."
    }
同一个「字」可能出现多次（多音字），此时全部保留。
"""
from __future__ import annotations

import json
from pathlib import Path


class PBOC:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        with open(self.path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("拟音表 json 顶层应为数组")

        self.entries: dict[str, list[dict]] = {}
        self.domains: dict[str, list[str]] = {}
        for e in data:
            if not isinstance(e, dict):
                continue
            ch = e.get("字")
            if not ch:
                continue
            self.entries.setdefault(ch, []).append(e)
            dom = e.get("諧聲域")
            if dom:
                lst = self.domains.setdefault(dom, [])
                if ch not in lst:
                    lst.append(ch)

        self.total_entries = len(data)
        self.total_chars = len(self.entries)

    # ---------- 查询 ----------
    def get(self, ch: str) -> list[dict]:
        return self.entries.get(ch, [])

    def has(self, ch: str) -> bool:
        return ch in self.entries

    def domain_chars(self, name: str) -> list[str]:
        return self.domains.get(name, [])

    # ---------- 供前端使用的精简索引 ----------
    def compact_index(self) -> dict[str, list[list[str]]]:
        """{字: [[音, 諧聲域], ...]}，用于逐字标注。"""
        out: dict[str, list[list[str]]] = {}
        for ch, es in self.entries.items():
            out[ch] = [[e.get("音") or "", e.get("諧聲域") or ""] for e in es]
        return out

    def stats(self) -> dict:
        multi = sum(1 for v in self.entries.values() if len(v) > 1)
        return {
            "file": self.path.name,
            "entries": self.total_entries,
            "chars": self.total_chars,
            "multi_reading_chars": multi,
            "domains": len(self.domains),
        }
