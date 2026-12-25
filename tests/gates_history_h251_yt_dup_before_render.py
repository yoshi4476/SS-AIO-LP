# -*- coding: utf-8 -*-
"""2026-12-24・25 の記事動画は、通常の動画を約7〜8分かけて描いた後、上げる段（upload の existing）で
「同じ題の動画がすでにあります」と気づいて捨てていた（12/25 はショートも同じ）。
守ること: 題が決まったところで（描く前に）上げる先のチャンネルに同じ題があるかを見る。あれば描かずにその動画を
台帳に戻し、1日の枠は次の候補に回す。作り直しなら古い版を下げてから記録し、下げられなければ記録しない（翌日また描かずに下げる）"""
import inspect
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def _vid(i, title, privacy="public", dur="PT4M33S", at="2026-12-22T16:00:00Z"):
    return {"id": i, "snippet": {"title": title, "publishedAt": at}, "status": {"privacyStatus": privacy},
            "contentDetails": {"duration": dur}}


def test_same_title_is_found_before_render():
    import youtube_upload as Y
    print("\n■ YouTube: 描く前に同じ題を確かめる（2026-12-26）")
    check("上げる題は upload と同じ作り方（ショートは #Shorts を付ける）",
          Y.final_title("x", short_title="工務店のAI検索"), "工務店のAI検索 #Shorts")
    check("題は100字で切る", len(Y.final_title("x", title="あ" * 120)), 100)
    check("長さを秒にする", (Y._seconds("PT4M33S"), Y._seconds("PT1H2S"), Y._seconds("")), (273, 3602, 0))
    old_site, old_listed = Y.site_of, dict(Y._LISTED)
    try:
        Y.site_of = lambda slug: "client-zz"
        Y._LISTED["client-zz"] = [_vid("v1", "古い版の題"), _vid("v2", "同じ題"), _vid("v3", "非公開の題", "private")]
        got = Y.already_up("zz-sample", title="同じ題")
        check("同じ題があれば id・秒・日本時間の公開日を返す", got, {"id": "v2", "sec": 273, "date": "2026-12-23"})
        check("差し替え中の古い版は数えない", Y.already_up("zz-sample", title="古い版の題", replacing=["v1"]), None)
        check("非公開にした動画は数えない", Y.already_up("zz-sample", title="非公開の題"), None)
        Y._LISTED.pop("client-zz")
        orig = Y.creds
        Y.creds = lambda *a, **k: None
        try:
            check("鍵が無ければ確かめずに描く（None）", Y.already_up("zz-sample", title="同じ題"), None)
        finally:
            Y.creds = orig
    finally:
        Y.site_of = old_site
        Y._LISTED.clear()
        Y._LISTED.update(old_listed)


def test_plan_skips_rows_already_on_the_channel():
    import article_videos as AV
    print("\n■ 記事動画: 同じ題がある記事は描かず、枠を次の候補に回す")
    on = {"b"}
    make, _ = AV.plan_long([{"slug": s, "site": "ai-lab"} for s in "abc"], 2,
                           lambda s: {"decision": "make", "reason": "", "title": s}, lambda r: r["slug"] in on)
    check("同じ題のある記事は枠を使わず、次の候補で埋める", [r["slug"] for r in make], ["a", "c"])
    main = inspect.getsource(AV.main)
    check("作り直しの列も描く前に照らす", "if not taken(r):" in main, True)
    check("描く（DV.make）より前に照らす", 0 <= main.find("taken(r)") < main.find("DV.make(duo, out)"), True)
    sh = inspect.getsource(AV.shorts)
    check("ショートも描く（DS.make）より前に照らす", 0 <= sh.find("YT.already_up(") < sh.find("DS.make("), True)
    rs = inspect.getsource(AV.make_research)
    check("調査の動画も描く（DV.make）より前に照らす", 0 <= rs.find("YT.already_up(") < rs.find("DV.make("), True)


class _YT:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def set_privacy(self, vid, status, site=None):
        if self.fail:
            raise RuntimeError("HttpError 403")
        self.calls.append((vid, status, site))

    @staticmethod
    def site_of(slug):
        return "client-zz"


def test_adopt_lowers_old_version_with_the_same_channel_key():
    import article_videos as AV
    import video_make as VM
    print("\n■ 記事動画: 描かずに台帳へ戻す。作り直しは古い版をその社の鍵で下げてから記録する")
    orig = VM.from_article
    VM.from_article = lambda slug: {"segments": [{"say": "10件のうち3件"}]}
    try:
        got = {"id": "new", "sec": 273, "date": "2026-12-23"}
        led = {"zz-sample": {"site": "client-zz", "youtube": "old", "format": "slides"}}
        yt = _YT()
        AV.adopt(led, {"slug": "zz-sample", "site": "client-zz", "redo": True}, got, yt)
        check("チャンネルにある動画を台帳に戻す", (led["zz-sample"]["youtube"], led["zz-sample"]["sec"]), ("new", 273))
        check("今の数字を控える（翌日また作り直しの列に入らない）", led["zz-sample"]["nums"], ["10", "3"])
        check("古い版はその社の鍵で限定公開に下げる", yt.calls, [("old", "unlisted", "client-zz")])
        check("下げた古い版を記録する", led["zz-sample"]["retired"], ["old"])
        led = {"zz-sample": {"site": "client-zz", "youtube": "old", "format": "slides"}}
        try:
            AV.adopt(led, {"slug": "zz-sample", "site": "client-zz", "redo": True}, got, _YT(fail=True))
            raised = False
        except RuntimeError:
            raised = True
        check("下げられなければ止め、台帳は変えない（翌日また描かずに下げにいく）",
              (raised, led["zz-sample"]["youtube"]), (True, "old"))
    finally:
        VM.from_article = orig
