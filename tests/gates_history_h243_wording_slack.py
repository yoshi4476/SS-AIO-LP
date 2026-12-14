# -*- coding: utf-8 -*-
"""2026-12-15 運用者「2点までの下がりは揺れとして採用」。
AI っぽい言い回しの直し（aiwriting）は、指摘の文だけを言い換え、指摘が減ったことを自分の検算（ai_writing.rewrite_guard）で
確かめている。3観点の物差しに言い回しの項目は無く、同じ原稿でも採点は±3点ほど揺れる。それでも「平均が上がったときだけ」
採用していたため、直近2週の19本中13本が、同点や1〜2点の揺れで戻されていた。
言い回しの直しに限り、平均の下がりは2点まで揺れとして採る。下限を新しく割る・基準を満たしていた記事が満たさなくなる直しは
これまでどおり採らない。ほかの本文の直しは、これまでどおり平均が上がったときだけ採る"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def _fake(axes_after, axes_before):
    import quality_loop as QL
    import rubric as R

    def score(slug, ask=None, text=None):
        axes = axes_before if "直す前" in (text or "") else axes_after
        got = R.judge(axes)
        return {"axes": dict(axes), "total": got["total"], "ok": got["ok"], "why": got["why"]}, ""
    QL.score = score


def test_wording_fixes_accept_score_noise_up_to_two_points():
    import auto_rewrite as AR
    import quality_loop as QL
    real = QL.score
    keys = QL.AXIS_KEYS
    ax = lambda *v: dict(zip(keys, v))  # noqa: E731
    slack = AR.WORDING_SLACK
    print("\n■ 言い回しの直し: 2点までの下がりは揺れとして採る")
    check("揺れの幅は2点", slack, 2)
    try:
        _fake(ax(84, 88, 88), ax(85, 88, 88))            # 87→87（同点）
        check("言い回しの直し: 同点は採る", AR.score_gate("x", "直す前", "後", slack=slack)[0], True)
        check("ほかの直し: 同点は採らない（これまでどおり）", AR.score_gate("x", "直す前", "後")[0], False)
        _fake(ax(84, 86, 87), ax(86, 88, 88))            # 87→86
        ok, why, sc = AR.score_gate("x", "直す前", "後", slack=slack)
        check("言い回しの直し: 基準を満たしたまま1〜2点下がるのは採る", (ok, sc["ok"], "揺れ" in why), (True, True, True))
        _fake(ax(60, 80, 70), ax(64, 84, 72))            # 73→70（3点下がる）
        ok, why, _ = AR.score_gate("x", "直す前", "後", slack=slack)
        check("言い回しの直し: 3点以上下がれば採らない", (ok, "下がりました" in why), (False, True))
        _fake(ax(62, 78, 72), ax(60, 80, 70))            # 70→71。抽出性だけ下がる（基準に届かない記事）
        ok, _, sc = AR.score_gate("x", "直す前", "後", slack=slack)
        check("言い回しの直し: 基準に届かない記事で軸が1つ揺れて下がっても、平均が揺れの中なら採る（点は書かない）",
              (ok, sc["ok"]), (True, False))
        check("ほかの直し: 下がった軸があれば採らない（これまでどおり）", AR.score_gate("x", "直す前", "後")[0], False)
        _fake(ax(79, 90, 92), ax(81, 88, 90))            # 86→87 でも一次性が下限80を割る
        ok, why, _ = AR.score_gate("x", "直す前", "後", slack=slack)
        check("言い回しの直し: 下限を新しく割れば採らない", (ok, "下限" in why), (False, True))
        _fake(ax(80, 80, 92), ax(82, 84, 90))            # 85→84。基準を満たしていたのに満たさなくなる（総合85未満）
        ok, why, _ = AR.score_gate("x", "直す前", "後", slack=slack)
        check("言い回しの直し: 基準を満たしていた記事が満たさなくなれば採らない", (ok, "届きません" in why), (False, True))
    finally:
        QL.score = real
    src = (ROOT / "scripts" / "auto_rewrite.py").read_text(encoding="utf-8")
    check("揺れの幅を当てるのは言い回しの直し（aiwriting）だけ",
          'slack=WORDING_SLACK if kind == "aiwriting" else 0' in src, True)
