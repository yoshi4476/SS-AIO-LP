# -*- coding: utf-8 -*-
"""食い合いの検査は、統合・取り下げで 301 にした旧URLを「すでに順位を持つページ」に数えない（2026-12-21 運用者「統合の検査の誤判定も直して」）。

Search Console の実績は直近90日なので、統合して転送した旧URLの行がしばらく残る。2026-12-21 に、9/28 に統合済みで
転送先が審査中の記事そのものの旧URLを相手に「着手禁止（2）」と判定し、統合の検算が止まった（今の題のままでも止まった）。
今も生きている記事（_merged から戻した記事）と、転送していないURLは今までどおり相手に数える。
"""
import contextlib
import sys
import tempfile
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


@contextlib.contextmanager
def patched(*items):
    old = [(o, n, getattr(o, n)) for o, n, _ in items]
    try:
        for o, n, v in items:
            setattr(o, n, v)
        yield
    finally:
        for o, n, v in old:
            setattr(o, n, v)


def test_redirected_pages_are_not_owners():
    import kw_guard as KG
    print("\n■ 食い合いの検査: 301 にした旧URLの古い実績では止めない")
    kw = "門の試験用の語 ぜっとぜっと"

    def rows(page):
        def fn(_sid):
            fn.failed = fn.denied = ""
            return [{"keys": [kw, "https://ai.7senses.co.jp" + page], "position": 20.0, "impressions": 50, "_site": "ai-lab", "_own": True}]
        return fn

    with patched((KG, "gsc_rows", rows("/aio/zz-old-merged/")), (KG, "retired", lambda: ({"zz-old-merged"}, set()))):
        lv, rs = KG.judge(kw, "ai-lab")
    check("統合済み（_merged にだけある）記事の旧URLは相手に数えない", (lv, [r[0] for r in rs if r[0] == "禁止"]), (0, []))

    with patched((KG, "gsc_rows", rows("/aio/zz-moved")), (KG, "retired", lambda: (set(), {"/aio/zz-moved/"}))):
        lv, _ = KG.judge(kw, "ai-lab")
    check("_redirects で転送している旧URL（末尾の / の有無を問わず）も数えない", lv, 0)

    with patched((KG, "gsc_rows", rows("/aio/zz-live/")), (KG, "retired", lambda: (set(), set()))):
        lv, rs = KG.judge(kw, "ai-lab")
    check("転送していないページの実績では今までどおり着手禁止", (lv, any(r[0] == "禁止" for r in rs)), (2, True))


def test_merge_check_stops_only_when_overlap_gets_worse():
    import auto_merge as M
    print("\n■ 統合の検算: 食い合いの検査は、統合の前より悪くなったときだけ止める")
    asked = []

    def before(rc):
        def fn():
            asked.append(rc)
            return rc
        return fn
    check("着手可（0）は通す（統合の前の題は聞かない）", (M.guard_ng(0, before(2)), asked), ("", []))
    check("統合の前の題でも同じ要差別化（1）なら通す", M.guard_ng(1, before(1)), "")
    check("統合で着手可（0）から要差別化（1）に悪くなったら止める", bool(M.guard_ng(1, before(0))), True)
    check("着手禁止（2）・判定不能（3）は前の題に関係なく止める",
          (bool(M.guard_ng(2, before(2))), bool(M.guard_ng(3, before(3)))), (True, True))


def test_retired_reads_merged_retractions_and_redirects():
    import kw_guard as KG
    print("\n■ 食い合いの検査: 転送済みの一覧は _merged・取り下げの台帳・_redirects から作り、生きている記事は外す")
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "articles" / "_merged").mkdir(parents=True)
        for p in ("articles/live.md", "articles/_merged/old.md", "articles/_merged/live.md"):
            (d / p).write_text("---\n---\n", encoding="utf-8")
        (d / "data").mkdir()
        (d / "data" / "retractions.jsonl").write_text('{"site": "corporate", "slug": "gone-corp", "from": "/blog/gone-corp/"}\n'
                                                      '{"site": "corporate", "slug": "live", "from": "/blog/live/"}\n', encoding="utf-8")
        (d / "site").mkdir()
        (d / "site" / "_redirects").write_text("# 統合\n/aio/moved/ /aio/x/ 301\n/aio/moved /aio/x/ 301\n/old/* /new/:splat 301\n",
                                               encoding="utf-8")
        with patched((KG, "ROOT", d)):
            slugs, paths = KG.retired()
    check("統合済み・取り下げ済みの slug（今も生きている記事は除く）", sorted(slugs), ["gone-corp", "old"])
    check("_redirects の転送元（末尾に / をそろえる・ワイルドカードは除く）", sorted(paths), ["/aio/moved/"])
