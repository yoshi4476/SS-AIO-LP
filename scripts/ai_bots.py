# -*- coding: utf-8 -*-
"""AI のクローラーの一覧（data/ai_bots.json）を読む入口。

**なぜ1か所か**: 一覧が automation/ai-crawlers.txt（20種）・site_files.AI_AGENTS（8種）・ai_crawler_check（6種）の
3か所に分かれ、新しいクローラーを1つに足すと他が古いまま残った（2026-12-05 に1つにまとめた）。
訪問の記録（functions/_middleware.js）も同じファイルを読む。
"""
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "data" / "ai_bots.json"
# ai_crawler_check の表示の区分（回答に効くか）。kind → 表示
KIND_LABEL = {"search": "回答", "user": "回答", "training": "学習", "engine": "検索", "token": "印"}


@lru_cache(maxsize=1)
def bots():
    return tuple(json.loads(FILE.read_text(encoding="utf-8"))["bots"])


def names(flag=None, kind=None):
    """flag（robots / require）が真のもの、kind（search など）が一致するものの名前（並びは一覧のまま）"""
    return [b["name"] for b in bots()
            if (flag is None or b.get(flag)) and (kind is None or b.get("kind") == kind)]


def match(ua):
    """UA → 当たったクローラーの名前（無ければ None）。functions/_middleware.js と同じ当て方（小文字で含むか・上から順）"""
    s = (ua or "").lower()
    for b in bots():
        if b.get("match") and b["match"] in s:
            return b["name"]
    return None


def kind_of(name):
    return next((b.get("kind") for b in bots() if b["name"] == name), None)
