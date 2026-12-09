# -*- coding: utf-8 -*-
"""2026-12-08・09 コーポレートの新しい記事が、配信の前の重複の門で2日続けて止まった（要対応が毎回出た）。
相手はお客様の社の記事だった。書く AI の作業場は自社の記事だけに絞られ、書いている間の --check では見えないのに、
配信の段では全社の記事と比べていた。食い合いを見る相手は sites.group_of（自社どうし／その社どうし）にそろえる。
サイトをまたいだ担当の重なりは、担当領域の検査（article_territory）と cannibal_check --cross が見る。
"""
import inspect
import sys

from test_gates import check, ROOT


def _art(slug, cat, title):
    return {"slug": slug, "title": title, "desc": "", "cat": cat, "kw": "", "h2": []}


def test_publish_dup_gate_compares_within_group():
    print("\n■ 配信の前の重複の門は、同じ組（自社どうし／その社どうし）の記事とだけ比べる")
    sys.path.insert(0, str(ROOT / "scripts"))
    import cannibal_check as C
    import publish_flow
    import sites as S
    check("配信の前の門は組で絞った相手と比べる（publish_pairs）",
          "cannibal_check.publish_pairs(" in inspect.getsource(publish_flow), True)
    arts = [_art("new-own", "system-dev", "システム開発の費用対効果は？元が取れない3つの落とし穴"),
            _art("zz-old", "zz-system", "架空の業務アプリ開発の費用対効果は？元が取れない4つの落とし穴"),
            _art("own-old", "system-dev", "システム開発の費用対効果は？元が取れない5つの落とし穴"),
            _art("zz-new", "zz-system", "架空の業務アプリ開発の費用対効果は？元が取れない6つの落とし穴")]
    # 組で絞らなければ、自社の新しい記事はお客様の記事（zz-old）とも重複に当たる例にしてある
    check("例の前提: 組をまたぐ相手も似ている", bool(C.find_pairs([arts[0], arts[1]])), True)
    real = (S.group_of, S.load_all)
    try:
        S.group_of = lambda sid: ["client-zz"] if sid == "client-zz" else ["corporate", "ai-lab", "subsidy"]
        S.load_all = lambda: {"corporate": {"categories": {"system-dev": "x"}}, "ai-lab": {}, "subsidy": {},
                              "client-zz": {"categories": {"zz-system": "y"}}}
        own = sorted(o for p in C.publish_pairs("corporate", "new-own", arts)
                     for o in (p["a"]["slug"], p["b"]["slug"]) if o != "new-own")
        zz = sorted(o for p in C.publish_pairs("client-zz", "zz-new", arts)
                    for o in (p["a"]["slug"], p["b"]["slug"]) if o != "zz-new")
    finally:
        S.group_of, S.load_all = real
    check("自社の記事: 自社の似た記事では止まり、お客様の記事では止まらない", own, ["own-old"])
    check("お客様の記事: その社の似た記事では止まり、自社の記事では止まらない", zz, ["zz-old"])
