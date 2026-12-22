# -*- coding: utf-8 -*-
"""2026-12-23 表示ゼロの記事の統合（retire_stale）の候補を見直した。
1. 登録の問題で表示ゼロの記事が入っていた。12/04 に noindex を外した後、Google がまだ見に来ておらず、
   記録が「noindex」「404」のままの記事（3サイトで24本）。中身ではなく登録の問題なので、統合で消さない（reindex が通知する）
2. 主題の違う組が入っていた（「歯医者の集客」→「家事代行の集客」、「士業の集客代行」→「造園の集客代行」、
   「ものづくり補助金は製造業で」→「ものづくり補助金は自動車整備業も」）。業種の見分け（industries.json）に無い業種だった。
   題の頭の主題（「〜の」）が違う組と、社の設定の業種の語が両方にあって重ならない組は、統合の相手にしない"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_stale_merge_skips_index_issues_and_other_subjects():
    import retire_stale as RS
    print("\n■ 表示ゼロの統合: 登録の問題の記事と、主題の違う組を外す")
    cache = {"https://zz.example/a/": {"state": "noindex タグによって除外されました"},
             "https://zz.example/b/": {"state": "見つかりませんでした（404）"},
             "https://zz.example/c/": {"state": "URL が Google に認識されていません"},
             "https://zz.example/d/": {"state": "検出 - インデックス未登録"},
             "https://zz.example/e/": {"state": "クロール済み - インデックス未登録"},
             "https://zz.example/f/": {"state": "送信して登録されました"}}
    got = [RS.index_issue(f"https://zz.example/{k}/", cache) for k in "abcdefg"]
    check("noindex・404・未認識・未クロールは登録の問題（統合しない）・クロール済みで未登録と登録済みと記録無しは統合してよい",
          got, [True, True, True, True, False, False, False])
    check("末尾の / の有無が違っても同じURLとみなす", RS.index_issue("https://zz.example/a", cache), True)

    vocab = {"例業甲", "例業乙"}
    a = {"slug": "zz-1", "title": "例屋の集客はポータル任せで失敗？3つの理由", "keyword": "例屋 集客"}
    b = {"slug": "zz-2", "title": "例店の集客方法は？ポータル任せで失敗する3つの理由", "keyword": "例店 集客 方法"}
    same = {"slug": "zz-3", "title": "例屋の集客で選ばれる5つの手順", "keyword": "例屋 集客 手順"}
    general = {"slug": "zz-4", "title": "集客をポータル任せにすると失敗する3つの理由", "keyword": "集客 ポータル 失敗"}
    check("題の頭の主題が違う組（例屋の〜→例店の〜）は相手にしない", RS.other_subject(a, b, vocab), True)
    check("題の頭の主題が同じ組は相手にしてよい", RS.other_subject(a, same, vocab), False)
    check("主題の記事を一般の記事へ寄せるのはよい", RS.other_subject(a, general, vocab), False)
    c = {"slug": "zz-5", "title": "例の補助金は例業甲でどう使う？", "keyword": "例の補助金 例業甲"}
    d = {"slug": "zz-6", "title": "例の補助金は例業乙も対象｜設備の上限", "keyword": "例の補助金 例業乙"}
    check("業種の語が両方にあって重ならない組は相手にしない", RS.other_subject(c, d, vocab), True)
    check("片方にしか業種の語が無ければ相手にしてよい", RS.other_subject(c, general, vocab), False)
    best, _ = RS.nearest(a, [a, b, same], lambda x: True, vocab=vocab)
    check("nearest も主題の違う記事を飛ばす", (best or {}).get("slug"), "zz-3")
    src = (ROOT / "scripts" / "retire_stale.py").read_text(encoding="utf-8")
    body = src[src.index("def stale("):src.index("# ---- 台帳の語への付け替え")]
    check("stale は登録の問題の記事を候補から外す", "index_issue(" in body, True)
