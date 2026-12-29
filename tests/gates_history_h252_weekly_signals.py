# -*- coding: utf-8 -*-
"""2026-12-29 週次と生存監視の知らせが、直すべきことを隠す・無いものを知らせる・直っても届かない、の再発を止める。
- findings: 動かせなかった検査が「要対応」で直し方を出していても捨て、12週「動かせず」とだけ知らせていた
- 記事動画: 動画の工程の後、外の配信先の記事を配り直す所が無く、差し替え前の動画が残っていた
- 指名検索: 28日の合計が -3% 動いただけで要対応にしていた
- 記事: 書き出しの消えた文（「…です。を聞きました。」）が公開されたままだった"""
import re
import sys
from datetime import date

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

# 文の頭が「を」で始まる日本語は無い。前半だけを機械が消した跡
CUT = re.compile(r"[。！？][ 　]*を[^。\n]{1,40}。")


def test_stuck_check_keeps_its_instruction():
    print("\n■ findings: 動かせなかった検査の直し方（要対応の行）を捨てない")
    import findings as F
    pat = re.compile(r"^要対応:|^\s+×")
    out = "  一覧を取れません\n要対応: 鍵 X が失効しています（401）。作り直してください\nZZ_GH_OK=unknown（401）\nZZ_OK=yes"
    st = F.judge(out, 0, pat)
    det = F.shown_details(st, out, pat)
    check("動かせずのまま、直し方の行を添える", (st, len(det), "作り直して" in "".join(det)), ("動かせず", 1, True))
    check("直し方の無い動かせずは、これまでどおり明細なし", F.shown_details("動かせず", "ZZ_OK=unknown", pat), [])
    check("問題なしには何も添えない", F.shown_details("問題なし", out, pat), [])
    body, *_ = F.compose([("鍵の確認", st, det)], [], {}, "2026-12-29")
    check("知らせの本文に直し方が載る", any("作り直して" in x for x in body), True)


def test_new_video_reaches_external_article():
    print("\n■ 記事動画: 外の配信先の記事にも、付いた・差し替えた動画を届ける")
    import publish_changed as PC
    v = {"new": {"youtube": "a" * 11, "date": "2026-12-25"}, "old": {"youtube": "b" * 11, "date": "2026-12-01"},
         "none": {"date": "2026-12-28"}, "first": {"youtube": "c" * 11, "date": "2026-12-22"}, "bad": None}
    check("直近7日に動画の付いた記事だけを選ぶ（動画の無い行・壊れた行は選ばない）",
          PC.recent_videos(7, date(2026, 12, 29), v), {"new", "first"})
    y = (ROOT / ".github" / "workflows" / "daily-video.yml").read_text(encoding="utf-8")
    up, com, pub = (y.find(x) for x in ("scripts/article_videos.py --write", "記事に埋めてコミット", "publish_changed.py --all --videos-days 7 --push"))
    check("動画を上げて記録した後に配り直す", 0 < up < com < pub, True)
    step = y[y.rfind("- name:", 0, pub):pub]
    check("配信の鍵を渡している", "SITE_PUSH_TOKEN: ${{ secrets.SITE_PUSH_TOKEN }}" in step, True)


def test_brand_noise_is_not_a_finding():
    print("\n■ 指名検索: 1割より小さい減りは知らせない")
    import brand_search as B
    check("-3%（1272→1233）は知らせず、-15% は知らせる。増加・0件も知らせない",
          (B.dropped(1272, 1233), B.dropped(1000, 850), B.dropped(100, 120), B.dropped(0, 0)), (False, True, False, False))


def test_no_sentence_with_its_head_cut_off():
    print("\n■ 記事: 前半の消えた文を公開しない")
    check("悪い例を拾い、良い例を拾わない",
          (bool(CUT.search("起きやすいものです。を聞きました。")), bool(CUT.search("声を聞きました。相談を受けました。"))), (True, False))
    bad = [p.stem for p in sorted((ROOT / "articles").glob("*.md")) if CUT.search(p.read_text(encoding="utf-8-sig"))]
    check("公開側の記事に無い", bad, [])