# -*- coding: utf-8 -*-
"""2026-11-30 表示ゼロの記事の統合（retire_stale）の候補に、業種を入れ替えただけの同じ型の記事どうしの組が入っていた
（「工務店のMEO対策」→「クリニックのMEO対策」、「リフォームの集客」→「歯科医院の集客」）。文が似ているだけで主題が違い、
統合すると残る記事の主題がぼやける。両方に業種があり違うときは、統合の相手にしない"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_nearest_skips_other_industry():
    import retire_stale as RS
    a = {"slug": "zz-koumuten-meo", "title": "工務店のMEO対策｜Googleマップで選ばれる手順", "keyword": "工務店 meo対策"}
    other = {"slug": "zz-clinic-meo", "title": "クリニックのMEO対策｜Googleマップで選ばれる手順", "keyword": "クリニック meo対策"}
    same = {"slug": "zz-koumuten-map", "title": "工務店のGoogleマップ集客の始め方", "keyword": "工務店 マップ 集客"}
    best, _ = RS.nearest(a, [a, other], lambda b: True)
    check("業種が違う記事（工務店→クリニック）は統合の相手にしない", best, None)
    best, _ = RS.nearest(a, [a, other, same], lambda b: True)
    check("同じ業種の記事は相手にする", (best or {}).get("slug"), "zz-koumuten-map")
    plain = {"slug": "zz-meo", "title": "MEO対策の手順｜Googleマップで選ばれる方法", "keyword": "meo対策"}
    best, _ = RS.nearest(a, [a, plain], lambda b: True)
    check("業種の記事を、業種の無い一般の記事へ寄せるのはよい", (best or {}).get("slug"), "zz-meo")
    best, _ = RS.nearest(plain, [plain, other], lambda b: True)
    check("一般の記事を、特定の業種の記事へ吸わせない（主題が狭くなる）", best, None)
