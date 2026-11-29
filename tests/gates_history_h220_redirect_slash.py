# -*- coding: utf-8 -*-
"""2026-11-29 統合した記事の旧URLが、末尾の「/」なしの形で404になっていた（コーポレート4本・補助金26本）。
Cloudflare Pages の _redirects は「/blog/x/」と「/blog/x」を別の URL として扱うのに、統合の転送は「/」付きの行しか
書いていなかった。コーポレートは「/」なしが正式な形なので、Google の持つ旧URLが転送されず、評価が統合先へ渡らなかった。
転送の行は両方の形で書く。"""
import inspect
import sys
import tempfile
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_redirect_writes_both_slash_forms():
    import site_files as SF
    print("\n■ 転送: 統合した記事の旧URLを、末尾の「/」あり・なしの両方で送る")
    check("「/」付きの旧URLから、両方の形の行を作る",
          SF.missing_redirect_lines("", "/blog/old/", "/blog/new/"),
          ["/blog/old/ /blog/new/ 301", "/blog/old /blog/new/ 301"])
    check("「/」なしの旧URLからも、両方の形の行を作る",
          SF.missing_redirect_lines("", "/blog/old", "/blog/new"),
          ["/blog/old /blog/new 301", "/blog/old/ /blog/new 301"])
    check("既にある形の行は足さない（空白の数が違っても同じ行とみなす）",
          SF.missing_redirect_lines("/blog/old/  /blog/new/  301\n", "/blog/old/", "/blog/new/"),
          ["/blog/old /blog/new/ 301"])
    check("見出しの行（#）は転送元とみなさない",
          len(SF.missing_redirect_lines("# /blog/old /x 301\n", "/blog/old/", "/blog/new/")), 2)
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "_redirects").write_text("# Cloudflare Pages のリダイレクト定義\n", encoding="utf-8")
        f = SF.add_redirect({"id": "zz", "domain": "zz.example", "redirect_host": "cloudflare"}, d,
                            "/blog/old/", "/blog/new/", "統合")
        text = f.read_text(encoding="utf-8") if f else ""
        check("配信先の _redirects に両方の形が書かれる",
              ("/blog/old/ /blog/new/ 301" in text, "/blog/old /blog/new/ 301" in text), (True, True))
        check("同じ転送を2回足しても行が増えない",
              SF.add_redirect({"id": "zz", "domain": "zz.example", "redirect_host": "cloudflare"}, d,
                              "/blog/old/", "/blog/new/", "統合"), None)
    import auto_merge
    check("AI集客ラボの統合（auto_merge）も同じ作り方で書く",
          "missing_redirect_lines" in inspect.getsource(auto_merge), True)
