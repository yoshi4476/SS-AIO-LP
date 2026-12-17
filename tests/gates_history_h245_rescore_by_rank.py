# -*- coding: utf-8 -*-
"""毎日の直しを、狙った語が11〜20位で表示のある記事から選ぶ（2026-12-18 運用者「一番いい方法で全て対応」）。

1ページ目の手前（11〜20位）は、上がればクリックが数倍になる層。今までの順は点数の低さと分類だけで、
順位の近さを見ていなかった。順位は毎日の記録（data/ranks/<site>.json の最新の28日）から読み、GSC を新たに呼ばない。
週次の順位の直し（rank_up・rank_rescue → auto_rewrite）が28日以内に触った記事は、効果を測っている最中なので重ねて直さない。
伸びている記事と対照群は今までどおり触らない。本物の claude は呼ばない。
"""
import contextlib
import sys
import tempfile

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))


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


ROWS = [
    {"kw": "AIO 対策", "url": "https://zz.example/blog/zs-near/", "pos": 13.2, "imp": 40, "clicks": 0},
    {"kw": "aio 対策", "url": "https://zz.example/blog/zs-far/", "pos": 34.0, "imp": 40, "clicks": 0},
    {"kw": "aio 対策", "url": "https://zz.example/blog/zs-thin/", "pos": 14.0, "imp": 2, "clicks": 0},
    {"kw": "別の語", "url": "https://zz.example/blog/zs-other/", "pos": 12.0, "imp": 50, "clicks": 0},
    {"kw": "aio　対策", "url": "https://zz.example/blog/zs-busy/", "pos": 15.0, "imp": 30, "clicks": 0},
]


def _pick(touched=(), rank_up=None, protected=()):
    import article_health as AH
    import gates_history_h128_quality_loop as H
    import quality_loop as QL
    import sites as S
    slugs = ["zs-far", "zs-thin", "zs-other", "zs-near", "zs-busy"]
    with tempfile.TemporaryDirectory() as d:
        e = H.Env(d)
        for s in slugs:
            e.put(s, H._art("score: 92\n").replace("slug: zz-aio", f"slug: {s}"))
        with patched(*e.patches(QL, ["{}"]), (QL, "site_of", lambda s: "client-zz"), (QL, "rows", lambda path=None: []),
                     (QL, "_audit_scores", lambda: {}), (QL, "_well_read", lambda sid: set()),
                     (QL, "control", lambda s, month=None: False), (QL, "_low_scope", lambda sid: False),
                     (QL, "_rank_rows", lambda sid: ROWS), (QL, "_rank_busy", lambda: set(touched) | set(rank_up or ())),
                     (AH, "of", lambda s, sid=None, m=None: "weak"),
                     (AH, "protected", lambda s, kind=None, site=None: s in protected),
                     (S, "load", lambda sid: {})):
            return QL.rescore_targets(5)


def test_rescore_prefers_target_keyword_on_page_two():
    import quality_loop as QL
    print("\n■ 毎日の直しは、狙った語が11〜20位で表示のある記事から（語の大小・全角の空白は同じ語とみなす）")
    got = _pick()
    check("狙った語が11〜20位・表示10回以上の2本と、狙った語が無くページ全体が12位の1本が先", sorted(got[:3]),
          ["zs-busy", "zs-near", "zs-other"])
    check("狙った語が圏外・表示の少ない記事は後（外しはしない）", sorted(got[3:]), ["zs-far", "zs-thin"])
    check("1ページ目の手前の帯", (QL.STRIKE_BAND, QL.STRIKE_MIN_IMP), ((10.5, 20.5), 10))


def test_rescore_skips_articles_under_weekly_rank_work():
    print("\n■ 週次の順位の直しが28日以内に触った記事は、順位で選ぶ枠から外す（効果を測っている最中）")
    got = _pick(touched={"zs-near"})
    check("auto_rewrite（rank_rescue）が触った記事は外す", "zs-near" in got, False)
    check("ほかの11〜20位の記事は先のまま", got[0], "zs-busy")
    got = _pick(rank_up={"zs-busy"})
    check("rank_up が触った記事も外す", ("zs-busy" in got, got[0]), (False, "zs-near"))


def test_rescore_by_rank_keeps_growing_articles_untouched():
    print("\n■ 伸びている記事は、11〜20位でも直さない（2026-10-22 運用者「伸びているものは変えるとまずい」）")
    got = _pick(protected={"zs-near"})
    check("守る記事は入らない", "zs-near" in got, False)


def test_rank_busy_reads_both_weekly_logs():
    import json
    import auto_rewrite as AR
    import client_private as CP
    import quality_loop as QL
    from datetime import date, timedelta
    print("\n■ 週次の順位の直しの記録は、rank_up の台帳と auto_rewrite の台帳の両方から読む")
    old = (date.today() - timedelta(days=40)).isoformat()
    new = (date.today() - timedelta(days=3)).isoformat()
    log = {"zu-new": {"at": new, "site": "client-zz"}, "zu-old": {"at": old, "site": "client-zz"}}
    fix = [json.dumps({"by": "auto_rewrite", "kind": k, "slug": s, "at": at}) for k, s, at in
           [("stuck", "zr-new", new), ("stuck", "zr-old", old), ("quality_loop", "zq-new", new), ("title", "zt-new", new)]]
    with patched((CP, "load_dict", lambda *a, **k: json.loads(json.dumps(log))),
                 (CP, "read_lines", lambda f: list(fix) if f == AR.LOG else [])):
        got = QL._rank_busy()
    check("28日以内の順位の直しだけ（採点の直し自身の行は数えない）", sorted(got), ["zr-new", "zt-new", "zu-new"])


def test_page_rank_is_used_when_target_keyword_is_missing():
    import quality_loop as QL
    print("\n■ 狙った語が記録に無い記事は、ページ全体の順位（表示で重み付け）で見る。狙った語があればそちらが先")
    rows = [{"kw": "a", "url": "https://zz.example/zp/", "pos": 8.0, "imp": 10},
            {"kw": "b", "url": "https://zz.example/zp/", "pos": 20.0, "imp": 30},
            {"kw": "c", "url": "https://zz.example/zq/", "pos": 5.0, "imp": 90},
            {"kw": "狙い", "url": "https://zz.example/zq/", "pos": 40.0, "imp": 30}]
    with patched((QL, "_rank_rows", lambda sid: rows)):
        st = QL._striking("client-zz")
    check("ページ全体の順位は (8×10+20×30)/40=17", round(st[("zp", None)][0], 1), 17.0)
    check("語が無い→ページで11〜20位", QL._page_two(st, "zp", "記録に無い語"), True)
    check("狙った語が40位なら、ページ全体が13.75位でも外す", QL._page_two(st, "zq", "狙い"), False)
    check("表示の無いページは外す", QL._page_two(st, "zz-none", ""), False)
