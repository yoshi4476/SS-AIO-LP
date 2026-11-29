# -*- coding: utf-8 -*-
"""2026-11-29 公開の判定が、点の基準を見ずに「85点以上か」だけを見ていた。公開中536本のうち390本は、前の基準（旧6観点）か
内訳の無い点（書いた AI の自己採点）で、別工程が今の基準で採点し直すと92〜97点の記事が60点前後だった。
運用者の決定: 前の基準の点で公開してよいのは既に公開した記事だけ（採点し直すまで公開を続け、quality_loop --rescore が
先に採点し直す）。新しい記事は今の基準の点が無いと公開しない。
2026-11-30 追記: 全536本の採点し直しで基準を満たしたのは1本だけで、検索の表示はすべて基準を割る記事が集めていた。
運用者の決定で、公開済みの記事は届かなくても外さず、公開のまま直し続ける（6回で外す処理を取り除いた）"""
import inspect
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_legacy_score_does_not_pass_new_articles():
    import rubric as R
    print("\n■ 公開の判定: 前の基準の点で公開してよいのは既に公開した記事だけ（新しい記事は今の基準の点が要る）")
    old6 = {"design": 18, "seo": 19, "editorial": 18, "expert": 19, "persona": 19, "aio": 20}
    now3 = {"originality": 88, "extractability": 90, "decision": 90}
    later = "2026-12-01"
    check("前の基準の点の記事は、締めの日までの公開なら通る",
          R.gate_why({"score": 95, "score_breakdown": old6, "date": R.LEGACY_UNTIL}), "")
    check("前の基準の点の新しい記事は止める",
          bool(R.gate_why({"score": 95, "score_breakdown": old6, "date": later})), True)
    check("内訳の無い点（書いた AI の自己採点）の新しい記事も止める",
          bool(R.gate_why({"score": 92, "date": later})), True)
    check("今の基準の点の新しい記事は通る",
          R.gate_why({"score": 89, "score_breakdown": now3, "date": later}), "")
    check("見分け: 3観点の内訳は今の基準、旧6観点と内訳なしは前の基準",
          (R.legacy_score({"score_breakdown": now3}), R.legacy_score({"score_breakdown": old6}), R.legacy_score({})),
          (False, True, True))


def test_rescore_takes_legacy_first_and_keeps_published():
    import quality_loop as QL
    print("\n■ 採点し直し: 前の基準の点の記事を先頭にし（対照群でも外さない）、届かなくても公開から外さない")
    src = inspect.getsource(QL.rescore_targets)
    check("採点し直しの順で前の基準の点の記事を先頭にする（並びの最初の鍵）",
          "legacy_score" in src and "append((not legacy," in src, True)
    proc = inspect.getsource(QL.process)
    check("公開済みの記事を、届かないことを理由に改善中にしない（process が改善中にするのは公開前の記事だけ）",
          (proc.count("mark_improving(") == 1 and "if not published:\n        since = mark_improving(slug)" in proc
           and "retire_legacy" not in proc), True)
