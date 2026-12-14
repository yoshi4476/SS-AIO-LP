# -*- coding: utf-8 -*-
"""2026-12-14 週次: 統合で取り下げた記事2本（コーポレート・補助金）が、台帳で「公開済み」のまま残っていた。
統合（auto_merge）は AI の作業場の通行証で語を外すため外せないことがあり、応答も見ていなかった。
守ること: 取り下げを配信先へ当てた後、鍵を持つ機械の手順（retract.py）が URL で引いて台帳の語を外し直す"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_retract_retires_ledger_words_by_url():
    import retract as R
    print("\n■ 取り下げた記事の台帳の語を、URL で引いて外す（2026-12-14）")
    kws = [{"site": "corporate", "keyword": "a", "status": "公開済み", "url": "https://x.jp/blog/old-one"},
           {"site": "corporate", "keyword": "b", "status": "公開済み", "url": "https://x.jp/blog/old-one/"},
           {"site": "corporate", "keyword": "c", "status": "公開済み", "url": "https://x.jp/blog/keep"},
           {"site": "corporate", "keyword": "d", "status": "対象外", "url": "https://x.jp/blog/old-one"},
           {"site": "subsidy", "keyword": "e", "status": "公開済み", "url": "https://y.jp/blog/old-one/"}]
    check("その社の、取り下げた URL（末尾の / の有無を問わず）の公開済みの語だけ",
          R.ledger_words(kws, "corporate", {"old-one"}), ["a", "b"])
    src = (ROOT / "scripts" / "retract.py").read_text(encoding="utf-8")
    check("配信先へ当てた（push した）回にだけ外す", "if a.push:\n        retire_ledger(" in src, True)
