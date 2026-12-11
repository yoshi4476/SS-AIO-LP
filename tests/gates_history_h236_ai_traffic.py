# -*- coding: utf-8 -*-
"""2026-12-11 Search Console の生成AI（表示・クリック）が API で取れるようになり、GA4・引用の実測・AIクローラーとつないだ（ai_traffic.py）。

それまでは人が月1回 CSV を落とし、月次レポートは公開側の記録しか読まないためお客様の社は常に「未取込」だった。
守ること: 取れない数字を0と書かない／検索全体の数字を生成AIの数字と取り違えない／CSV で API の記録を上書きしない／
お客様の社の id・件数を CI のログに出さない／Google の生成AIと ChatGPT などを足さない。
本物の Search Console・GA4 は使わない。架空の社（client-zz・zz.example）で確かめる"""
import contextlib
import io
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from unittest import mock

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

WS = [(date(2026, 11, 16), date(2026, 11, 22)), (date(2026, 11, 23), date(2026, 11, 29))]


def _post(gen, overall):
    """scope ごとに日別・合計・ページの答えを返す偽の API"""
    def post(domain, body):
        rows = gen if body.get("scope") == "generativeAi" else overall
        rows = [r for r in rows if body["startDate"] <= r["date"] <= body["endDate"]]
        dims = body.get("dimensions") or []
        if dims == ["date"]:
            return [{"keys": [r["date"]], "impressions": r["imp"], "clicks": r["clk"]} for r in rows]
        if dims == ["page"]:
            return [{"keys": ["https://zz.example" + r["page"]], "impressions": r["imp"], "clicks": r["clk"]} for r in rows]
        return [{"impressions": sum(r["imp"] for r in rows), "clicks": sum(r["clk"] for r in rows)}]
    return post


def _r(d, imp, clk, page="/a/"):
    return {"date": d, "imp": imp, "clk": clk, "page": page}


GEN = [_r("2026-11-17", 10, 1), _r("2026-11-24", 30, 0), _r("2026-11-29", 5, 2, "/a/#x")]
ALL = [_r("2026-11-17", 200, 4), _r("2026-11-24", 300, 5), _r("2026-11-29", 100, 2)]


def test_google_numbers():
    import ai_traffic as A
    print("\n■ 生成AIの表示・クリック: 週に分ける・始まる前は未取得・検索全体の数字と取り違えない")
    with mock.patch.object(A, "post", _post(GEN, ALL)):
        w = A.google_weeks("zz.example", WS)
        check("週ごとの表示・クリック・検索全体", [(x["imp"], x["clk"], x["all_imp"]) for x in w], [(10, 1, 200), (35, 2, 400)])
        check("# の付いた URL は同じページとして足す", A.google_pages("zz.example", date(2026, 11, 1), date(2026, 11, 30)),
              {"/a/": {"imp": 45, "clk": 3}})
        check("記録の始まる前（2026-05-18）の週は0ではなく未取得",
              A.google_weeks("zz.example", [(date(2026, 5, 4), date(2026, 5, 10))]), [None])
        check("始まる前の月・まだ確定していない月は None",
              (A.month("zz.example", "2026-04", pages=False), A.month("zz.example", "2026-12", pages=False, today=date(2026, 12, 2))),
              (None, None))
        m = A.month("zz.example", "2026-12", pages=False, today=date(2026, 12, 11))
        check("途中の月は確定した日までで、丸1か月ではない印", (m["through"], m["full"]), ("2026-12-08", False))
    with mock.patch.object(A, "post", _post(ALL, ALL)):
        try:
            A.google("zz.example", *WS[1])
            got = "通した"
        except RuntimeError:
            got = "止めた"
        check("scope が効かず検索全体と同じ数字が返ったら使わない", got, "止めた")

    def denied(domain, body):
        raise A.NoAccess("403")
    with mock.patch.object(A, "post", denied), mock.patch.object(A, "cites", lambda *a: {"sites": {}}), \
            mock.patch.object(A, "crawls", lambda *a: {}):
        d = A.collect(WS, {"client-zz": {"domain": "zz.example", "name": "架空の社"}})
    html = A.weekly_sheets(WS, d, {"client-zz": "架空の社"})[0][1]
    check("権限の無い社は理由つきの未取得で、0 と書かない",
          ("未取得" in html, "Search Console の権限が未設定" in html, '<td class="num">0' in html), (True, True, False))
    check("週次表は5列", html.split("</tr>", 1)[0].count("<th"), 5)


def test_join_and_actions():
    import ai_traffic as A
    print("\n■ ページごとに、生成AIの表示・AIからの訪問・問い合わせ・引用・巡回を1行につなぐ")
    gen = {"/aio/shown/": {"imp": 200, "clk": 0}, "/aio/normal/": {"imp": 104, "clk": 0}, "/aio/read/": {"imp": 9, "clk": 4}, "/tools/x/": {"imp": 400, "clk": 0}}
    ga = {"/aio/read/": {"ses": 6, "leads": 0}, "/aio/lead/": {"ses": 2, "leads": 1}}
    rows = {r["page"]: r for r in A.join(gen, {"/aio/none/": {"imp": 500}, "/aio/few/": {"imp": 3}}, ga, Counter({"/aio/read/": 2}), {"/aio/read/": 7})}
    check("1行につながる", tuple(rows["/aio/read/"][k] for k in ("imp", "ses", "cite", "crawl")), (9, 6, 2, 7))
    check("出ていて開かれない／読まれて問い合わせが無い／検索だけに出る／問い合わせが来た、を分ける",
          [rows[p]["action"][:7] for p in ("/aio/shown/", "/aio/read/", "/aio/none/", "/aio/lead/")],
          ["冒頭に、答えだ", "前半に、その語", "見出しの直後に", "同じ型を近い語"])
    check("平均のクリック率（約1.5%）で0回が普通に起きる表示数では、直す対象にしない", rows["/aio/normal/"]["action"], "")
    check("表示の少ないページは並べない", "/aio/few/" in rows, False)
    check("記事でないページ（診断・著者・LP）には記事の直し方を出さない", rows["/tools/x/"]["action"], "")
    check("巡回の記録が無い社は0ではなく空", A.join(gen, {}, {}, {}, None)[0]["crawl"], None)


def test_leads_count_both_events():
    import ai_traffic as A
    print("\n■ AI経由の問い合わせ: generate_lead だけの社を0にせず、両方出る社を2回数えない")
    ev = {"lead_capture": [(("20261124", "chatgpt.com"), 1)],
          "generate_lead": [(("20261124", "chatgpt.com"), 1), (("20261117", "chatgpt.com"), 2), (("20261117", "google"), 9)]}
    pg = {"generate_lead": [(("chatgpt.com", "/a/"), 1)]}

    def ga(prop, s, e, dims, metrics, event=""):
        src = pg if "landingPage" in dims else ev
        return [(list(k), [n]) for k, n in src.get(event, [])]
    with mock.patch.object(A, "_ga", ga):
        check("週ごとの送信（Google 検索からの分は入れない）", [w["leads"] for w in A.ga4_weeks("1", WS)], [2, 1])
        check("ページごとの送信", A.ga4_pages("1", *WS[0])["/a/"]["leads"], 1)


def test_monthly_record():
    import ai_traffic as A
    import genai_import as G
    import sites as S
    print("\n■ 月の記録: お客様の社は非公開の置き場へ・API の記録を CSV で上書きしない・ログに社の id と件数を出さない")
    fake = {"ai-lab": {"id": "ai-lab", "domain": "own.example"},
            "client-zz": {"id": "client-zz", "domain": "zz.example", "public_id": "c0zz"}}
    api = _post([_r("2026-11-17", 77, 3)], [_r("2026-11-17", 900, 9)])

    def post(domain, body):
        if domain == "own.example":
            raise A.NoAccess("403")
        return api(domain, body)
    with tempfile.TemporaryDirectory() as td:
        pub = Path(td) / "g.json"
        buf = io.StringIO()
        with mock.patch.object(S, "load_all", lambda: fake), mock.patch.object(S, "is_client", lambda s: s == "client-zz"), \
                mock.patch.object(S, "public_id", lambda s: (fake.get(s) or {}).get("public_id") or s), \
                mock.patch.object(G, "STORE", pub), mock.patch.dict(os.environ, {"SS_PRIVATE_DIR": td}), \
                mock.patch.object(A, "post", post), mock.patch.object(A, "last_months", lambda n, *a: ["2026-11"]), \
                mock.patch.object(A, "date", type("D", (date,), {"today": classmethod(lambda c: date(2026, 12, 11))})), \
                contextlib.redirect_stdout(buf):
            rc = A.check()
            rec = G.load().get("2026-11", {}).get("client-zz") or {}
            csv = Path(td) / "x.csv"
            csv.write_text("上位のページ,表示回数\nhttps://zz.example/a/,5\n", encoding="utf-8")
            G.ingest(csv, write=True, site="client-zz", month="2026-11")
            after = G.load()["2026-11"]["client-zz"]["total"]
        out = buf.getvalue()
        check("お客様の社の表示・クリックが記録に入る", (rec.get("total"), rec.get("clicks"), rec.get("source")), (77, 3, "api"))
        check("CSV を後から取り込んでも API の値のまま", after, 77)
        check("公開側の記録にお客様の社を書かない", "client-zz" in (pub.read_text(encoding="utf-8") if pub.is_file() else ""), False)
        check("取れない社があれば要対応と GENAI_OK=no（終了コードは0）・ログに社の id も件数も出さない",
              ("要対応: ai-lab" in out, "GENAI_OK=no" in out, rc, "client-zz" in out, "77" in out), (True, True, 0, False, False))


def test_reports_use_it():
    import daily_kpi as K
    import ai_traffic as A
    import monthly_report as M
    print("\n■ 日次・月次・全社・週次・検査が同じ ai_traffic を読む")
    with mock.patch.object(A, "day", lambda d, x: {"imp": 12, "clk": 1, "all_imp": 90, "all_clk": 2}):
        r = K.genai_row("zz.example", "2026-12-08", "推定（…）／実測: 引用3/12語（Gemini）")
    check("日次の AIO計測は実測の表示・クリックを書き、引用の実測は残す",
          (r["aio_est"], "表示12・クリック1" in r["aio_note"], "引用3/12語" in r["aio_note"], "推定" in r["aio_note"]), (12, True, True, False))
    with mock.patch.object(A, "day", lambda d, x: None):
        check("取れない日は推定のまま（0 で上書きしない）", K.genai_row("zz.example", "2026-12-08", "x"), {})
    rec = {"imp": 50, "clk": 2, "all_imp": 1000, "all_clk": 9, "through": "2026-11-30", "full": True, "pages": {"/a/": {"imp": 50, "clk": 0}}}
    with mock.patch.object(M, "DEMO", False), mock.patch.object(M, "_GENAI", {}), mock.patch.object(M, "SITE_ID", "client-zz"), \
            mock.patch.object(M, "site_cfg", lambda: {"domain": "zz.example"}), mock.patch.object(M, "ga4_property", lambda: None), \
            mock.patch.object(A, "month_or_stored", lambda s, d, ym: rec if ym == "2026-11" else None):
        html = M.genai_sheet_html("2026-11")
        none = M.genai_sheet_html("2026-10")
    check("月次はお客様の社でも表示・クリック・割合・ページを出す（常に未取込だった）",
          (">50<" in html, ">2<" in html, "5.0%" in html, "/a/" in html), (True, True, True, True))
    check("数字が無い月は頁ごと出さない（0 と書かない）", none, "")
    old = [f for f in ("monthly_report", "findings", "genai_import", "weekly_report")
           if any(w in (ROOT / "scripts" / f"{f}.py").read_text(encoding="utf-8")
                  for w in ("APIから取れない）", "月1回CSVを取り込み", "**APIからは取れません"))]
    check("「API から取れない」という古い説明がレポートと検査に残らない", old, [])
    check("週次・全社・検査が ai_traffic を呼ぶ",
          [f for f in ("weekly_report", "group_report", "findings") if "ai_traffic" not in (ROOT / "scripts" / f"{f}.py").read_text(encoding="utf-8")], [])
