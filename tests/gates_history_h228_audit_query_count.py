# -*- coding: utf-8 -*-
"""2026-12-01 お客様の社の月次レポートが照合で止まった。レポートは当社の社名で検索された語を表から外して「取得できた検索語 ◯語」と
書くのに、照合（report_audit）は外す前の語数と比べて「本文に見当たりません」とした（誤りの無いレポートを送らなかった）。
外す処理を1か所（monthly_report.drop_operator_queries）にし、レポートと照合の両方がそれを通す"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_client_report_and_audit_drop_the_same_queries():
    import monthly_report as M
    mark = M._sites_mod.OPERATOR_MARKS[0]
    qs = [{"q": f"{mark} 口コミ"}, {"q": "受発注システム 比較"}, {"q": "zz 在庫管理"}]
    keep = M.issuer
    try:
        M.issuer = lambda: {"operator": False}
        check("お客様名義では当社の社名の語を外す", [q["q"] for q in M.drop_operator_queries(qs)],
              ["受発注システム 比較", "zz 在庫管理"])
        rows = [{"keys": [q["q"]]} for q in qs]
        check("照合の GSC の行（keys）にも同じ外し方を当てられる",
              len(M.drop_operator_queries(rows, lambda r: r["keys"][0])), 2)
        M.issuer = lambda: {"operator": True}
        check("当社名義では外さない", len(M.drop_operator_queries(qs)), 3)
    finally:
        M.issuer = keep
    audit = (ROOT / "scripts" / "report_audit.py").read_text(encoding="utf-8")
    check("照合の検索語数も同じ外し方を通す", "drop_operator_queries" in audit, True)
    main = (ROOT / "scripts" / "monthly_report.py").read_text(encoding="utf-8")
    check("レポートの表も同じ関数で外す（外し方を2か所に書かない）",
          'd["queries"] = drop_operator_queries(' in main, True)
