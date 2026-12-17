# -*- coding: utf-8 -*-
"""2026-11-30 公開前の採点で、直しと採点を繰り返して一番高い版・届いた回で合格にしていたので、採点の揺れの高い側を選び、
その回の点が原稿に残っていた（切り分けの8本: 合格の後に本文が変わっていない記事でも、採点し直すと 89→84.7点。平均3.5点）。
直しを挟んだ記事（今の回か前の回）は、選ぶのに使っていない採点をもう1回取り、その点で合否を決めて記録する。
1回目の採点でそのまま届いた記事は選んでいないので、確かめない（費用を増やさない）"""
import json
import tempfile

from test_gates import check
from gates_history_h128_quality_loop import Env, _answer, _art, patched, quiet


def test_confirm_after_selection():
    import quality_loop as QL
    print("\n■ 直して届いた版は、選ぶのに使っていない採点で確かめてから合格にする")
    with tempfile.TemporaryDirectory() as d:
        e = Env(d)
        e.put("zz-aio", _art())
        # 1回目60点台 → 直して95点（選んだ回）→ 確かめは80点台で届かない
        with patched(*e.patches(QL, [_answer(60, 70, 70), _answer(95, 95, 95), _answer(70, 76, 76)])):
            res, out = quiet(QL.run, ["zz-aio"], "new", QL.Budget(None), rounds=1)
        m = e.meta("zz-aio")
        rows = [json.loads(x) for x in e.log.read_text(encoding="utf-8").splitlines()]
        check("確かめで届かなければ合格にしない（改善中のまま・点を書かない）",
              (res, m.get("quality_state"), m.get("score")), ({"improving": 1}, "improving", None))
        conf = [r for r in rows if r.get("action") == "confirm"]
        check("確かめの記録に、選んだ回の点と確かめの点が残る",
              [(r.get("selected"), r.get("total")) for r in conf], [(95, 74)])

    with tempfile.TemporaryDirectory() as d:
        e = Env(d)
        e.put("zz-aio", _art())
        with patched(*e.patches(QL, [_answer(60, 70, 70), _answer(95, 95, 95), _answer(91, 90, 92)])):
            res, out = quiet(QL.run, ["zz-aio"], "new", QL.Budget(None), rounds=1)
        m = e.meta("zz-aio")
        check("確かめで届けば合格にし、記録する点は確かめの点（選んだ回の95ではない）",
              (res, m.get("score"), m.get("score_breakdown")),
              ({"passed": 1}, 91, {"originality": 91, "extractability": 90, "decision": 92}))

    with tempfile.TemporaryDirectory() as d:
        e = Env(d)
        e.put("zz-aio", _art())
        with patched(*e.patches(QL, [_answer(95, 94, 96)])):
            res, out = quiet(QL.run, ["zz-aio"], "new", QL.Budget(None))
        rows = [json.loads(x) for x in e.log.read_text(encoding="utf-8").splitlines()]
        check("1回目でそのまま届いた記事は確かめない（確かめの記録なし。採点は合否の前の2回目（h246）を足して2回）",
              (res, e.calls["ask"], any(r.get("action") == "confirm" for r in rows)), ({"passed": 1}, 2, False))
