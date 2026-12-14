# -*- coding: utf-8 -*-
"""2026-12-14 週次の点検で、同じ題のショートが2本公開されていた（10/10 と 12/05）。上げる前の確かめ（existing）が
直近50本しか見ておらず、間に50本以上あったため、古い方が見えなかった。
守ること: 上げる前に、チャンネルの全部の動画の題と照らす（51本目より前も見る）"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


class _Call:
    def __init__(self, v):
        self.v = v

    def execute(self):
        return self.v


class _FakeYT:
    """2ページ（50本＋3本）のチャンネル。古い方（2ページ目）に同じ題がある"""
    def __init__(self):
        self.vids = {f"v{i}": {"id": f"v{i}", "snippet": {"title": f"題{i}"}, "status": {"privacyStatus": "public"}}
                     for i in range(53)}
        self.vids["v51"]["snippet"]["title"] = "工務店のAI検索 #Shorts"
        self.vids["v52"]["snippet"]["title"] = "非公開の題"
        self.vids["v52"]["status"]["privacyStatus"] = "private"

    def channels(self):
        return type("C", (), {"list": lambda _s, **k: _Call(
            {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}]})})()

    def playlistItems(self):
        ids = list(self.vids)

        def lst(_s, pageToken=None, **k):
            page = ids[50:] if pageToken else ids[:50]
            return _Call({"items": [{"contentDetails": {"videoId": i}} for i in page],
                          **({} if pageToken else {"nextPageToken": "p2"})})
        return type("P", (), {"list": lst})()

    def videos(self):
        vids = self.vids
        return type("V", (), {"list": lambda _s, id, **k: _Call({"items": [vids[i] for i in id.split(",")]})})()


def test_upload_checks_every_channel_video_for_the_same_title():
    import youtube_upload as Y
    print("\n■ YouTube: 上げる前にチャンネルの全部の動画の題と照らす（2026-12-14）")
    yt = _FakeYT()
    check("全部の動画を読む（50本で止めない）", len(Y.channel_videos(yt)), 53)
    check("51本目より前に上げた同じ題を見つける", Y.existing(yt, "工務店のAI検索 #Shorts"), "v51")
    check("差し替え中の古い版は数えない", Y.existing(yt, "工務店のAI検索 #Shorts", skip={"v51"}), None)
    check("非公開にした動画は数えない（上げ直せる）", Y.existing(yt, "非公開の題"), None)
    check("前後の空白の違いでは見逃さない", Y.existing(yt, " 題3 "), "v3")
