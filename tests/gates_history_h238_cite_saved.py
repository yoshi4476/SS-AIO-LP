# -*- coding: utf-8 -*-
"""2026-12-11 有料で測ったAI引用の結果が2通りに消えていた。
  1. 月初（12/1）の20語×5社は、後の工程が時間切れになり、最後の保存も push に1回失敗して残らなかった
  2. 週次（12/7）の5語が、同じ月の記録を丸ごと置き換えた（月次レポートの引用が「2/5語」になった）
守ること: 測った直後に残す／最後の保存は push をやり直す／同じ月の結果は語ごとに合わせる"""
import sys

import yaml

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def _row(kw, cited, answered=True):
    return {"kw": kw, "cited": cited, "answered": answered, "engines": {}}


def test_weekly_citation_run_keeps_the_monthly_result():
    import ai_cite_check as A
    print("\n■ AI引用の実測: 週次の少ない語で、月初の結果を消さない")
    month = {"queries": 4, "asked": 4, "cited": 2,
             "items": [_row("a", True), _row("b", True), _row("c", False), _row("d", False)]}
    week = {"queries": 2, "asked": 3, "cited": 1, "items": [_row("b", False), _row("e", True), _row("a", False, False)]}
    m = A.merge_month(month, week)
    check("語ごとに合わせる（同じ語は新しい方・答えが取れなかった語は前の答えを残す・無い語は足す）",
          ({r["kw"]: r["cited"] for r in m["items"]}, m["cited"], m["queries"], m["asked"]),
          ({"a": True, "b": False, "c": False, "d": False, "e": True}, 2, 5, 5))
    check("最初の回は、測ったままの数", (lambda x: (x["cited"], x["queries"], x["asked"]))(A.merge_month(None, week)), (1, 2, 3))
    src = (ROOT / "scripts" / "ai_cite_check.py").read_text(encoding="utf-8")
    check("記録するときに合わせる", 'measured["sites"][sid] = merge_month(' in src, True)


def test_monthly_citations_are_saved_right_after_measuring():
    print("\n■ 月次: AI引用の実測を測った直後に残す・最後の保存は push をやり直す")
    steps = yaml.safe_load((ROOT / ".github/workflows/monthly-report.yml").read_text(encoding="utf-8"))["jobs"]["report"]["steps"]
    names = [s.get("name", "") for s in steps]
    i = names.index("AI引用の実測")
    check("測った次の工程で残す", names[i + 1], "AI引用の実測をすぐに残す")
    check("鍵を外す工程より前に残す（外した後は push できない）", i + 1 < names.index("改善の実行の前に作業場から鍵を外す"), True)
    for s in (steps[i + 1], steps[names.index("目標値の保存をコミット")]):
        check(f"{s['name']}: push をやり直す", ("for i in 1 2 3" in s["run"], "git rebase --abort" in s["run"]), (True, True))
