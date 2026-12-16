# -*- coding: utf-8 -*-
"""2026-12-15 お客様の社の月次レポートが2社とも送られなかった。
1. 照合（report_audit）は PDF から抜いた文字で「ただし同じ期間に」を探すが、PDF では「ただし同じ」と「期間に」の間で改行され、
   添えてある改善を「添えられていません」とした（レポートは正しかった）。語を探すときは空白と改行を除いた文字で見る
2. 月次の「主要キーワードの順位推移」は週ごとの検索語から作り、当社の代表の名前で検索された語がお客様名義のレポートに出て、
   発行が止まった。表と同じ外し方（monthly_report.drop_operator_queries）をこのグラフにも通す"""
import sys
import types

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_audit_finds_phrases_across_pdf_line_breaks():
    import report_audit as A
    wrapped = "検索クリック（15 → 3） が下がりました。ただし同じ\n期間に 表示回数 が改善しています。"
    check("改行をまたいだ「ただし同じ期間に」を見つける", A.context_issues(wrapped, None), [])
    check("改善を添えていなければ止める", A.context_issues("検索クリック が下がりました。", None),
          ["下がった指標に、同じ期間の改善が添えられていません"])
    check("途中の月の但し書きも改行をまたいで見つける",
          A.context_issues("この号は途中経過\nです。", "2026-12-12"), [])
    check("途中の月で但し書きが無ければ止める", A.context_issues("この号は月の途中の数字です。", "2026-12-12"),
          ["途中経過であることが書かれていません"])


def test_client_own_address_is_not_a_leak():
    """お客様の社の所在地が当社と同じ区（当社の印「東成区」）で、レポートの末尾のお客様自身の住所を当社の情報とみなし、
    発行が止まった（2026-12-16）。お客様名義の発行元（社名・住所・URL）は外してから当社の印を探す"""
    import monthly_report as M
    ward = [m for m in M._sites_mod.OPERATOR_MARKS if m.endswith("区")][0]
    own = {"operator": False, "name": "株式会社ZZ", "address": f"〒000-0000 大阪府大阪市{ward}9-9-9", "urls": "https://zz.example"}
    keep_issuer, keep_cfg = M.issuer, M.site_cfg
    try:
        M.issuer = lambda: own
        M.site_cfg = lambda: {}
        check("お客様自身の住所の区は当社の印に当たらない", M.issuer_leaks(f"<p>{own['address']}</p>"), [])
        check("本文に当社の印が別に出ていれば止める", M.issuer_leaks(f"<p>{own['address']}</p><p>{ward}の当社</p>"), [ward])
    finally:
        M.issuer, M.site_cfg = keep_issuer, keep_cfg


def test_monthly_rank_chart_drops_operator_queries():
    import monthly_report as M
    mark = M._sites_mod.OPERATOR_MARKS[1]
    fake = types.ModuleType("weekly_report")
    fake.weeks = lambda n: [(types.SimpleNamespace(month=11, day=d), None) for d in (2, 9, 16)]
    fake.sc_client = lambda: None

    def query(sc, domain, s, e, dims=None):
        if not dims:
            return [{"impressions": 10}]
        return [{"keys": [mark], "position": 1.0}, {"keys": ["zz 在庫管理 外注"], "position": 8.0}]
    fake.query = query
    fake.svg_rank = lambda labels, series, title: " / ".join(sorted(series))
    keep_mod, keep_issuer = sys.modules.get("weekly_report"), M.issuer
    sys.modules["weekly_report"] = fake
    try:
        M.issuer = lambda: {"operator": False}
        chart, _ = M.weekly_blocks("zz.example", 3)
        check("お客様名義の順位推移に当社の名前の語を載せない", mark in chart, False)
        check("お客様の語は残す", "zz 在庫管理 外注" in chart, True)
        M.issuer = lambda: {"operator": True}
        chart, _ = M.weekly_blocks("zz.example", 3)
        check("当社名義では外さない", mark in chart, True)
    finally:
        M.issuer = keep_issuer
        if keep_mod is None:
            sys.modules.pop("weekly_report", None)
        else:
            sys.modules["weekly_report"] = keep_mod
