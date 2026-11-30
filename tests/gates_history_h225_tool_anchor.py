# -*- coding: utf-8 -*-
"""2026-11-30 AI集客ラボで「aio 診断」「aio チェック」「aioチェッカー」「aio 無料診断」の表示が、道具のページ（/tools/aio-check/）と
記事2本に割れ、どれも12〜27位で止まっていた（直近28日）。道具のページへの記事内のリンク175本のうち169本の文字が
「AI検索の対応度チェック（無料・30秒）」で、探される語の「AIO診断」が入っていなかった。
リンクの文字を「AIO診断（無料・30秒）」にそろえ、診断の語は道具のページが受け持つ形にする。
差し替えは tool_links.py --relink（行き先と同じく、以前の文字 RETIRED_ANCHORS から今の文字へ）"""
import sys
import tempfile
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

OLD = "自社サイトがAI検索にどこまで対応できているかは、[AI検索の対応度チェック（無料・30秒）](/tools/aio-check/)で確かめられます。"
OTHER = "[AI検索の対応度チェック（無料・30秒）](/tools/other/)"


def test_aio_tool_anchor_says_aio_shindan():
    import tool_links as T
    check("新しく入れるリンクの文字に「AIO診断」が入る（aio・ai-marketing）",
          all("AIO診断" in T.OFFER[k][1] for k in ("aio", "ai-marketing")), True)
    old_root = T.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "articles").mkdir()
        f = t / "articles" / "zz-a.md"
        f.write_text(f"---\ncategory: aio\n---\n本文。{OLD}\n別の道具は{OTHER}です。\n", encoding="utf-8")
        try:
            T.ROOT = t
            T.relink(write=False)
            check("--write なしでは書き換えない", f.read_text(encoding="utf-8").count("AI検索の対応度チェック"), 2)
            T.relink(write=True)
            s = f.read_text(encoding="utf-8")
            check("道具のページへのリンクの文字だけを差し替える",
                  ("[AIO診断（無料・30秒）](/tools/aio-check/)" in s, OTHER in s, "対応できているかは、" in s), (True, True, True))
            check("新しい文字のリンクを、入っているとみなす（2本目を足さない）", T.has_link(s, "/tools/aio-check/"), True)
        finally:
            T.ROOT = old_root
