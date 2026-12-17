# -*- coding: utf-8 -*-
"""公開を決める採点を独立した3人にする（2026-12-18 運用者「一番いい方法で全て対応」→「すすめて」）。

それまでは境目の記事だけを、Claude の点（1〜2回の平均）と別の AI（ChatGPT・契約の Codex）の点の平均で決め直していた。
平均は1人の外れた点に引っぱられる（Claude が81・82点でも、別の AI が60点なら平均70点で落ちる）。
新しい記事は全部、Claude 2回と別の AI の3人の軸ごとの中央値で決める。Codex が使えない回は Claude 2回の平均のまま（止めない）。
本数と時間には上限がある（配信の時間を残す）。本物の claude・codex は呼ばない。
"""
import contextlib
import io
import json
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


def _ax(o, e, d):
    return {"originality": o, "extractability": e, "decision": d}


def _other(o, e, d):
    return {"axes": _ax(o, e, d), "quotes": {k: "引用" for k in _ax(0, 0, 0)}, "weak": {k: [] for k in _ax(0, 0, 0)}}


def test_median_of_three_is_not_pulled_by_one_outlier():
    import cross_score as X
    print("\n■ 3人の中央値は、1人の外れた点に引っぱられない（平均なら逆の結論になる2つの例）")
    runs = [_ax(82, 88, 86), _ax(81, 88, 86)]
    got = X.combine(_ax(82, 88, 86), _other(60, 88, 86), runs)
    check("Claude 82・81、別の AI 60 → 一次性は中央値81で届く", (got["axes"]["originality"], got["ok"], got["judges"]),
          (81, True, 3))
    runs = [_ax(79, 88, 86), _ax(79, 88, 86)]
    got = X.combine(_ax(79, 88, 86), _other(95, 88, 86), runs)
    check("Claude 79・79、別の AI 95 → 中央値79で届かない（平均なら87で通っていた）", (got["axes"]["originality"], got["ok"]),
          (79, False))
    got = X.combine(_ax(82, 88, 86), _other(60, 88, 86), None)
    check("Claude の採点が1回分しか無い記録は、今までどおり2つの AI の平均", (got["axes"]["originality"], got["judges"]), (71, 2))


def test_new_article_gets_two_claude_runs_before_the_decision():
    import gates_history_h128_quality_loop as H
    import quality_loop as QL
    print("\n■ 公開前の記事は、合否の前に Claude の採点を2回にして、2回分の点を台帳に残す（3人目は cross_score）")
    with tempfile.TemporaryDirectory() as d:
        e = H.Env(d)
        e.put("zz-aio", H._art())
        with patched(*e.patches(QL, [H._answer(95, 94, 96), H._answer(91, 92, 94)])):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                res = QL.run(["zz-aio"], "new", QL.Budget(None))
        rows = [json.loads(x) for x in e.log.read_text(encoding="utf-8").splitlines()]
        last = [r for r in rows if r.get("action") == "pass"][-1]
        check("2回採点して平均で合格", (res, e.calls["ask"], last["total"]), ({"passed": 1}, 2, 94))
        check("合格の行に2回分の点", last.get("runs"), [_ax(95, 94, 96), _ax(91, 92, 94)])
        check("2回目の行を残す", any(r.get("action") == "second" for r in rows), True)


def test_published_rescore_does_not_add_the_extra_run():
    import gates_history_h128_quality_loop as H
    import quality_loop as QL
    print("\n■ 公開済みの記事の採点し直しには、合否の前の2回目を足さない（時間を直しに使う）")
    with tempfile.TemporaryDirectory() as d:
        e = H.Env(d)
        e.put("zz-aio", H._art("score: 92\n"))
        with patched(*e.patches(QL, [H._answer(95, 94, 96)])):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                QL.run(["zz-aio"], "rescore", QL.Budget(None))
        check("採点は1回", e.calls["ask"], 1)


def test_cross_score_takes_all_new_articles_within_caps():
    import cross_score as X
    import quality_loop as Q
    print("\n■ 2人目の AI は、この回の新しい記事を全部（境目から・本数の上限まで）。時間が無ければ始めない・Codex が無ければ止めない")
    base = {"site": "zz", "run": "7", "mode": "new", "at": "2026-12-18 10:00"}
    ledger = [{**base, "slug": f"zz-{i}", "action": "pass", "axes": _ax(o, 90, 90)}
              for i, o in enumerate([95, 96, 81, 97, 82])]
    with patched((Q, "rows", lambda path=None: ledger), (Q, "path_of", lambda s: ROOT / "CLAUDE.md"),
                 (Q, "_in_sites", lambda s, sites: True)):
        got = [s for s, _ in X.targets(run_id="7")]
    check("上限の本数まで・境目（81・82点）が先", (len(got), sorted(got[:2])), (X.MAX_PER_RUN, ["zz-2", "zz-4"]))
    ran = []
    with patched((X, "targets", lambda sites=(): [("zz-1", ledger[1])]), (X, "minutes_used", lambda now=None: 200),
                 (X, "score_other", lambda slug, ask=None: ran.append(slug) or (None, ""))):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            X.main([])
    check("時間を過ぎたら別の AI を呼ばない", ran, [])
    with patched((X, "targets", lambda sites=(): [("zz-1", ledger[1])]), (X, "minutes_used", lambda now=None: 0),
                 (X, "ASK", lambda p, cwd: None)):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = X.main([])
    check("Codex が無い回は終了コード0で、合否は Claude のまま", (rc, "promoted 0 demoted 0" in buf.getvalue()), (0, True))
