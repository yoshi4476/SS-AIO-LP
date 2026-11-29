# -*- coding: utf-8 -*-
"""2026-11-30 公開後の採点し直し（score_audit.audit_one）が、公開前の採点（quality_loop.score）と別の指示・自由な回答の形・
モデルの指定なしで採点していて、同じ記事が平均10点低く出た（8本の切り分け: モデル 2.2点・指示と回答の形 4.5点・
公開前の点が高い回で残る分 3.5点）。全536本で基準を満たすのが1本という結果が、記事の質ではなく物差しの違いを含んでいた。
採点し直しも公開前と同じ採点（同じ指示・同じモデルの指定・引用の照らし合わせ・境目の2回採点）を使う"""
import sys
import tempfile
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

ARTICLE = """---
title: 架空の記事
slug: zz-one-scorer
score: 95
score_breakdown: {originality: 95, extractability: 95, decision: 95}
---
# 架空の記事

結論として、月に20件を超える相談がある会社は外部委託を先に検討するのがよいです。

## 判断の基準

当社が2025年に受けた相談のうち、社内の担当が1人の会社では更新が3か月で止まりました。
"""

QUOTES = {"originality": "当社が2025年に受けた相談のうち、社内の担当が1人の会社では更新が3か月で止まりました。",
          "extractability": "結論として、月に20件を超える相談がある会社は外部委託を先に検討するのがよいです。",
          "decision": "結論として、月に20件を超える相談がある会社は外部委託を先に検討するのがよいです。"}


def test_audit_uses_the_same_scorer_as_prepublish():
    import json
    import quality_loop as QL
    import score_audit as SA
    print("\n■ 採点し直しは公開前と同じ採点を使う（物差しを1つにする）")
    seen, files = [], []

    def fake(prompt, cwd):
        seen.append(prompt)
        files.extend(q.read_text(encoding="utf-8") for q in Path(cwd).glob("*.md"))
        body = {k: {"score": v, "quote": QUOTES[k], "weaknesses": ["弱い点"]}
                for k, v in (("originality", 70), ("extractability", 90), ("decision", 88))}
        return "```json\n" + json.dumps(body, ensure_ascii=False) + "\n```"

    old = QL.ASK
    QL.ASK = fake
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "zz-one-scorer.md"
            p.write_text(ARTICLE, encoding="utf-8")
            res, why = SA.audit_one("zz-one-scorer", p)
            pre, _ = QL.score("zz-one-scorer", text=ARTICLE)
    finally:
        QL.ASK = old
    check("採点し直しが採点の claude を公開前の採点の口（quality_loop.ASK）から呼ぶ", bool(seen) and bool(res), True)
    check("同じ記事・同じ回答なら、採点し直しと公開前の点が同じ",
          (res or {}).get("axes"), pre["axes"] if pre else None)
    check("採点し直しにも公開前と同じ指示を渡す（「段の間の点」「文のつながりは抽出性で減点しない」）",
          bool(seen) and "段の点にそろえない" in seen[0] and "抽出性の点では減点しない" in seen[0], True)
    check("採点に渡す原稿から点の欄を外す（書かれた点に引きずられない）",
          bool(files) and all("判断の基準" in s and "score: 95" not in s and "score_breakdown" not in s for s in files), True)
    check("合否は rubric.judge と同じ（一次性70は足切り）", ((res or {}).get("ok"), (res or {}).get("total")), (False, 83))
