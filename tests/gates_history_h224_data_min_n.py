# -*- coding: utf-8 -*-
"""2026-11-30 一次データのページ（/data/）を、母数100以上の集計だけ再公開する（運用者の決定）。
9月に「母数がまだ小さく、実測として読まれると誤解を生む」として全部止めていた。止めていたのはサイト全体で1つの設定
（data_intake.PUBLIC）だけで、母数の大きい集計（表示37,028回・記事456本など）まで外からリンクされない状態だった。
母数100未満の集計は、ページ・一覧・llms.txt・本文のリンク・出典の URL・動画の説明のどこにも出さない"""
import json
import sys
import tempfile
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def ok(cond, name):
    check(name, bool(cond), True)


def _ds(slug, n):
    return {"slug": slug, "title": f"架空の集計{n}", "n": n, "n_unit": "件", "period": "2026-01〜2026-10",
            "categories": ["aio"], "sentence": f"架空の集計で{n}件を数えました。", "description": "架空", "method": "架空",
            "modified": "2026-11-30", "unit": "%", "rows": []}


def test_small_datasets_stay_hidden_and_large_ones_are_public():
    import build
    import data_intake as D
    import facts as F
    import publish
    old = (D.PUBLIC, D.DATASETS, build.SITE)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "ds").mkdir()
        for slug, n in (("zz-big", 500), ("zz-small", 9)):
            (t / "ds" / f"{slug}.json").write_text(json.dumps(_ds(slug, n), ensure_ascii=False), encoding="utf-8")
            (t / "site" / "data" / slug).mkdir(parents=True)
            (t / "site" / "data" / slug / "index.html").write_text("<html></html>", encoding="utf-8")
        (t / "site" / "data" / "reco.json").write_text("{}", encoding="utf-8")
        page = ('<a href="/data/zz-big/">大きい集計</a> <a href="https://ai.7senses.co.jp/data/zz-small/">小さい集計</a>'
                ' <a href="/data/">一覧</a>')
        (t / "site" / "a.html").write_text(page, encoding="utf-8")
        (t / "site" / "llms.txt").write_text("## 一次データ（自社で集計した実測値）\n- [大](https://ai.7senses.co.jp/data/zz-big/): x\n"
                                              "- [小](https://ai.7senses.co.jp/data/zz-small/): y\n", encoding="utf-8")
        try:
            D.PUBLIC, D.DATASETS, build.SITE = True, t / "ds", t / "site"
            ok(D.is_public("zz-big") and not D.is_public("zz-small"),
                  "母数10以上は公開・10未満は公開しない（data_intake.is_public）")
            ok([d["slug"] for d in D.public_all()] == ["zz-big"], "一覧と記事の枠に出すのは公開する集計だけ（public_all）")
            ok("zz-small" not in D.datasets_html() and "zz-big" in D.datasets_html(), "/data/ の一覧に小さい集計を出さない")
            build.hide_data_pages()
            ok((t / "site/data/zz-big/index.html").is_file() and not (t / "site/data/zz-small").exists(),
                  "ビルドの最後に、小さい集計のページだけを消す")
            h = (t / "site" / "a.html").read_text(encoding="utf-8")
            ok('href="/data/zz-big/"' in h and "zz-small" not in h and "小さい集計" in h,
                  "本文の小さい集計へのリンクだけを文字にする")
            ok('href="/data/"' not in h and "一覧" in h, "一覧（/data/）がまだ無い間は、一覧へのリンクも文字にする")
            (t / "site" / "data" / "index.html").write_text("<html></html>", encoding="utf-8")
            (t / "site" / "b.html").write_text('<a href="/data/">一覧</a>', encoding="utf-8")
            build.hide_data_pages()
            ok('href="/data/"' in (t / "site" / "b.html").read_text(encoding="utf-8"), "一覧ができたら、一覧へのリンクは残す")
            llms = (t / "site" / "llms.txt").read_text(encoding="utf-8")
            ok("zz-big" in llms and "zz-small" not in llms, "llms.txt から小さい集計の行だけを外す")
            f = F.hide_private_urls({"source": "当社 一次データ https://ai.7senses.co.jp/data/zz-small/"})
            g = F.hide_private_urls({"source": "当社 一次データ https://ai.7senses.co.jp/data/zz-big/"})
            ok("/data/" not in f["source"] and "/data/zz-big/" in g["source"], "出典の URL は小さい集計だけ外す")
            body = publish.strip_private_links("[小](https://ai.7senses.co.jp/data/zz-small/) [大](https://ai.7senses.co.jp/data/zz-big/)")
            ok("zz-small" not in body and "[小]" not in body and "zz-big" in body, "配信の入口で小さい集計へのリンクだけ外す")
            # 再公開した日の配信で、サイト監査が「説明文が短すぎる」（48〜88字）を10件出した
            short = dict(_ds("zz-big", 500), description="架空の集計です。", method="架空の方法で、自社3サイトの記事を順位ごとに数えました")
            md = D.meta_description(short)
            ok(100 <= len(md) <= 150 and md.startswith("架空の集計です。"), f"説明文は100〜150字（{len(md)}字）")
            for p in sorted((ROOT / "data" / "datasets").glob("*.json")):
                real = json.loads(p.read_text(encoding="utf-8"))
                rd = D.meta_description(real)
                ok(100 <= len(rd) <= 150 and f'content="{rd}"' in D.page_html(real),
                   f"本物の集計 {p.stem} のページの説明文が100〜150字（{len(rd)}字）")
            for slug in ("zz-c", "zz-d", "zz-e"):
                (t / "ds" / f"{slug}.json").write_text(json.dumps(_ds(slug, 300), ensure_ascii=False), encoding="utf-8")
            seen = set()
            for i in range(40):
                seen |= set(__import__("re").findall(r'/data/([\w-]+)/', build.datasets_box({"category": "aio", "slug": f"zz-art-{i}"})))
            ok(seen == {"zz-big", "zz-c", "zz-d", "zz-e"}, f"記事の一次データの枠は、記事ごとにずらして全部の集計を出す（{sorted(seen)}）")
            D.PUBLIC = False
            ok(not D.is_public("zz-big"), "全体を止めたら（PUBLIC=False）母数に関わらず公開しない")
        finally:
            D.PUBLIC, D.DATASETS, build.SITE = old
