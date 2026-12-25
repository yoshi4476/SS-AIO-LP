# -*- coding: utf-8 -*-
"""2026-12-25 の要対応2件（どちらも書き直しの検算の穴）。
1. 公開前の採点の直しで、新しい記事の長さが全記事の中央値の帯（±10%）に入り、配信の時に初めて量産の指紋で止まった。
   点の無い記事は build.py が描かないので、検算のビルドでは新しい記事の門（scaled_guard・cross_links）が一度も当たらない。
   検算でもその門を見る（直す前から当たっていた理由は数えない）
2. その止まった記事1本の BLOCKED の行で、corporate の自己診断が全件「ビルドが通りません」になり、浮いた枠の書き直しが止まった。
   自己診断と本番の書き直しも、公開前の採点の直しと同じく、直す前から止まっていた行は数えない"""
import sys
import tempfile
from pathlib import Path
from unittest import mock

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

ART = "---\ntitle: 例\nkeyword: 例 方法\n---\n本文{}\n"


def test_new_article_gate_counts_only_new_issues():
    import auto_rewrite as AR
    import build
    import cross_links
    import scaled_guard
    print("\n■ 書き直しの検算: 公開前の記事の門（量産の指紋）を、直す前に無かった理由だけで止める")
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "articles").mkdir()
        p = root / "articles" / "zz-new.md"
        p.write_text(ART.format("AFTER"), encoding="utf-8")

        def sg(slug, arts=None):
            t = p.read_text(encoding="utf-8")
            return ["量産の指紋: 長さが中央値（7,085字）の±10%に入る"] if "AFTER" in t or "BOTH" in t else []

        def run(before, known=frozenset()):
            with mock.patch.object(AR, "ROOT", root), mock.patch.object(scaled_guard, "check", sg), \
                    mock.patch.object(cross_links, "check", lambda slug, arts=None: []), \
                    mock.patch.object(build, "published_slugs", lambda: set(known)):
                return AR.new_article_gate("zz-new", before)
        check("直しで量産の指紋に当たった新しい記事を止める", run(ART.format("BEFORE")).startswith("公開前の記事の門"), True)
        check("止めた後も原稿は直した後の中身のまま（直す前の中身で試した分を戻す）",
              "AFTER" in p.read_text(encoding="utf-8"), True)
        check("直す前から当たっていた理由は数えない（数字が変わっても同じ理由）", run(ART.format("BOTH")), "")
        check("公開済みの記事には当てない（build.py と同じ）", run(ART.format("BEFORE"), {"zz-new"}), "")
    src = (ROOT / "scripts" / "auto_rewrite.py").read_text(encoding="utf-8")
    body = src[src.index("def check("):src.index("def site_of(")]
    check("検算は、ビルドの前に公開前の記事の門を見る",
          0 <= body.index("new_article_gate(slug, b)") < body.index('"scripts/build.py"'), True)


def test_selftest_and_runs_ignore_blocked_lines_of_other_articles():
    import auto_rewrite as AR
    print("\n■ 書き直しの自己診断と本番: ほかの記事が先に止まっている行（BLOCKED）を数えない")
    src = (ROOT / "scripts" / "auto_rewrite.py").read_text(encoding="utf-8")
    st = src[src.index("def selftest("):]
    st = st[:st.index("\ndef ", 1)]
    check("自己診断は直す前の BLOCKED の行を集め、候補の検算と試しの検算の全部に渡す",
          ("pre = blocked_lines()" in st, st.count("blocked_ok=pre")), (True, 3))
    mn = src[src.index("def main("):]
    check("本番の書き直しも、直す前の BLOCKED の行を各候補に渡す",
          "pre = blocked_lines()" in mn and 'x.setdefault("blocked_ok", pre)' in mn, True)
    fake = mock.Mock(stdout="ok\nBLOCKED(公開不可): zz-new: 量産の指紋\nHELD(監修待ち): zz-x\n", returncode=0)
    with mock.patch.object(AR, "sh", lambda *a, **k: fake):
        check("BLOCKED の行だけを集める", AR.blocked_lines(), {"BLOCKED(公開不可): zz-new: 量産の指紋"})
