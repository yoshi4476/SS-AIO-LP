# -*- coding: utf-8 -*-
"""2026-11-30 業種のまとめのページの題が「<業種>の集客｜SEO・AIO・LLMOの記事と実例」で、その業種の LLMO・AIO の専用の記事と
同じ語を取り合っていた（直近28日。「クリニック llmo」まとめ34.8位・記事28.6位、「歯科 llmo対策」まとめ18.6位・記事17.2位、
「不動産 llmo」はまとめ43.6位で、専用の記事は上位4ページに入らなかった）。
まとめは業種の記事への入口なので、題に手法の名前を入れず、手法の語はそれぞれの専用の記事が受け持つ"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_industry_hub_title_leaves_method_words_to_articles():
    import build
    t = build.page_shell(h1="歯科医院の集客")["title"]
    check("業種のまとめの題に手法の名前（SEO・AIO・LLMO）を入れない",
          (t.startswith("歯科医院の集客"), any(w in t for w in ("SEO", "AIO", "LLMO"))), (True, False))
