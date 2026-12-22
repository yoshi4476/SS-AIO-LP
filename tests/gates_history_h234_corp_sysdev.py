# -*- coding: utf-8 -*-
"""2026-12-07 運用者の決定: コーポレートの新しい記事はシステム開発だけ（1日1本・買い手に刺さる語）。
BPO のカテゴリと既存の記事は残し、書き直しの枠で磨く。

- 新しく書く語の入口（kw_fit.judge_new）は kw_require でシステム開発の発注の語だけを通す。
  自分で作る語（作り方・無料ツール・ノーコード）と、経理の語（経理システム 開発 も BPO 側）は新しく書かない
- 既存の BPO の記事の書き直し・配信（kw_fit.judge）は担当領域のまま（書いた記事を配信から外さない）
- システム開発の記事の相談ボタンは相談フォームでシステム開発を選んで開く（sites の cta_by_category）
- 在庫は新しく書ける買い手の語だけで数える（経理の買い手の語が残ると、尽きても積み足さない）
"""
import io
import json
import sys
from contextlib import redirect_stdout
from unittest import mock

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

SYSDEV = "https://corp.7senses.co.jp/contact?s=system-development"


def _cfg():
    return json.loads((ROOT / "sites" / "corporate.json").read_text(encoding="utf-8"))


def test_new_corporate_keywords_are_system_development_only():
    import kw_fit
    print("\n■ コーポレートの新しい記事はシステム開発の発注の語だけ（BPO の既存の記事の判定は変えない）")
    words = ("システム開発 費用 妥当性", "予約システム 開発 外注", "業務システム 開発 依頼先 比較", "アプリ開発 見積もり",
             "経理代行 費用", "記帳代行 おすすめ", "経理システム 開発 費用",
             "予約システム 作り方", "業務アプリ ノーコード 開発", "顧客管理システム 無料 で 作る")
    got = {k: kw_fit.judge_new(k, "corporate")[0] for k in words}
    check("システム開発の発注の語は書く・経理と自分で作る語は新しく書かない", got,
          {"システム開発 費用 妥当性": 0, "予約システム 開発 外注": 0, "業務システム 開発 依頼先 比較": 0,
           "アプリ開発 見積もり": 0, "経理代行 費用": 2, "記帳代行 おすすめ": 2, "経理システム 開発 費用": 2,
           "予約システム 作り方": 2, "業務アプリ ノーコード 開発": 2, "顧客管理システム 無料 で 作る": 2})
    check("既存の BPO の記事（judge）は担当領域のまま",
          [kw_fit.judge(k, "corporate")[0] for k in ("経理代行 費用", "記帳代行 おすすめ")], [0, 0])


def test_corporate_slot_picks_system_development_words():
    import hub_client as HC
    import kw_reach as R
    print("\n■ コーポレートの新しい記事の枠は、台帳の先頭が経理の語でもシステム開発の語を選ぶ")
    led = [{"site": "corporate", "status": "未着手", "keyword": "経理代行 費用", "priority": "B"},
           {"site": "corporate", "status": "未着手", "keyword": "記帳代行 おすすめ", "priority": "B"},
           {"site": "corporate", "status": "未着手", "keyword": "予約システム 開発 費用", "priority": "B"}]
    saved = {k: getattr(HC, k) for k in ("enabled", "_get", "all_kw", "_ai_targets", "_drop_pattern")}
    saved_held = R.held_queries
    try:
        HC.enabled = lambda: True
        HC._get = lambda p: {"ok": True, "keyword": "経理代行 費用", "category": "keiri-bpo", "aim": ""}
        HC.all_kw = lambda strict=False: led
        HC._ai_targets = lambda site: set()
        HC._drop_pattern = lambda site: ""
        R.held_queries = lambda site: {}
        with redirect_stdout(io.StringIO()):
            got = HC.next_kw("corporate")
        check("経理の語を飛ばしてシステム開発の語", (got or {}).get("keyword"), "予約システム 開発 費用")
        led[2]["status"] = "公開済み"
        with redirect_stdout(io.StringIO()):
            got = HC.next_kw("corporate")
        check("悪い例: システム開発の語が尽きたら経理の語は書かない（None。在庫の積み足しを待つ）", got, None)
    finally:
        for k, v in saved.items():
            setattr(HC, k, v)
        R.held_queries = saved_held
    check("主力の目印もシステム開発", bool(__import__("re").search(HC._main_offer_pattern("corporate"), "受託開発 会社")), True)


def test_stock_counts_only_writable_buyer_words():
    import hub_client
    import kw_plan
    print("\n■ 在庫は新しく書ける買い手の語だけで数える（経理の買い手の語が残っても積み足しを止めない）")
    rows = [{"site": "corporate", "status": "未着手", "keyword": "経理代行 費用"},
            {"site": "corporate", "status": "未着手", "keyword": "記帳代行 外注"},
            {"site": "corporate", "status": "未着手", "keyword": "システム開発 費用 妥当性"}]
    with mock.patch.object(kw_plan, "todo_count", return_value=3), \
            mock.patch.object(hub_client, "all_kw", lambda strict=False: rows):
        check("買い手の語3件のうち書けるのは1件", kw_plan.stock_for_plan("corporate"), (1, "買い手の語の未着手"))


def test_sysdev_cta_goes_to_sysdev_contact():
    import cta_fill
    import sites
    import tool_links as TL
    print("\n■ システム開発の記事の相談ボタンはシステム開発の相談へ（経理の記事は経理のまま）")
    check("相談の箱（cta_fill.cta_html）", (SYSDEV in cta_fill.cta_html("corporate", "system-dev"),
                                           TL.CORP_CONTACT in cta_fill.cta_html("corporate", "keiri-bpo")), (True, True))
    check("記事の中の相談の文（tool_links.OFFER）", TL.OFFER["system-dev"][0], SYSDEV)
    cfg = _cfg()
    check("社の相談（cta）は経理BPOのまま・分野の相談だけ替える",
          (cfg["cta"]["url"], sites.cta_for(cfg, "system-dev")["url"], sites.cta_for(cfg, "keiri-bpo")["url"]),
          (TL.CORP_CONTACT, SYSDEV, TL.CORP_CONTACT))
    site, cur = cfg["cta"], sites.cta_for(cfg, "system-dev")
    body = (f'<div class="cta-box"><p>{site["note"]}</p>'
            f'<a class="cta-button" href="{site["url"]}">{site["label"]}</a></div>\n'
            '<a class="cta-button" href="https://corp.7senses.co.jp/contact/">ほかの文言</a>\n'
            '<a href="https://corp.7senses.co.jp/contact?s=keiri-bpo">ボタンでないリンク</a>')
    new, n = cta_fill._fit_text(body, site, cur)
    check("書く AI が写した経理の相談ボタンを、行き先・文言・説明ごとシステム開発へ（ボタンでないリンクは触らない）",
          (n, new.count(SYSDEV), cur["label"] in new, cur["note"].rstrip("。") in new,
           "ボタンでないリンク" in new and 'href="https://corp.7senses.co.jp/contact?s=keiri-bpo">ボタンでない' in new),
          (2, 2, True, True, True))
    check("悪い例: もうシステム開発の相談なら数えない", cta_fill._fit_text(new, site, cur)[1], 0)


def test_bpo_categories_remain_and_new_articles_use_sysdev():
    print("\n■ BPO のカテゴリは消えていない・新しい記事の分野はシステム開発")
    cfg = _cfg()
    check("カテゴリ", [c in cfg["categories"] for c in ("system-dev", "keiri-bpo", "keiri-jitsumu", "backoffice")],
          [True] * 4)
    check("新しい記事の分野と主力", (cfg["new_article_category"], cfg["main_category"]), ("system-dev", "system-dev"))
    pf = (ROOT / "scripts" / "publish_flow.py").read_text(encoding="utf-8")
    check("配信の前に新しい記事の category をそろえる（new_slugs の中だけ・cta_fill より前）",
          (pf.index("if slug in new_slugs:") < pf.index('cfg.get("new_article_category")') < pf.index("cta_fill.py")),
          True)
    src =(ROOT / "scripts" / "site_brief.py").read_text(encoding="utf-8")
    check("執筆の案内に分野の相談と新しい記事の分野を出す", ("cta_by_category" in src, "new_article_category" in src),
          (True, True))


def test_month_budget_adds_only_in_that_month():
    import rakko
    print("\n■ ラッコ: その月だけ足す枠（rakko_budget_month）は、その月の目的の枠だけを増やす（社と全体の上限は変えない）")
    cfg = {"rakko_budget_month": {"2026-12": {"volume": 15}}}
    with mock.patch.object(rakko, "_site_cfg", return_value=cfg):
        with mock.patch.object(rakko, "this_month", return_value="2026-12"):
            check("足した月", (rakko.budget_split("x")["volume"], rakko.site_cap("x")), (45.0, 150.0))
        with mock.patch.object(rakko, "this_month", return_value="2027-01"):
            check("悪い例: 翌月には効かない", rakko.budget_split("x")["volume"], 30.0)
    check("コーポレートの足した枠は12月の一括検索数1回分（最低料金）だけ",
          _cfg()["rakko_budget_month"], {"2026-12": {"volume": rakko.BULK_MIN}})


def test_manufacturing_is_an_industry():
    print("\n■ 業種に製造業（システム開発のページの「製造業・卸売業」）")
    cfg = _cfg()
    check("起点と主要クエリの業種", ("製造業" in cfg["kw_seeds"]["industries"], "製造業" in cfg["key_queries"]["industries"],
                            "製造業" in cfg["key_queries"]["industry_terms"]), (True, True, True))
    groups = (len(cfg["key_queries"]["industries"]) + 1) * len(cfg["key_queries"]["services"])
    check("主要クエリの上限は 組の数×3（1組3語は必ず残す）", cfg["key_queries"]["max"], groups * 3)


def test_targets_are_writable_buyer_words():
    import kw_fit
    import kw_intent
    import kw_plan
    print("\n■ 狙う語（kw_seeds.targets）はシステム開発の買い手の語で、ラッコを使わずに台帳へ足せる")
    t = _cfg()["kw_seeds"]["targets"]
    # 2026-12-07 運用者の決定: ラッコの検索数が空だった10語を外した（31語→21語）。外した語を戻さない
    check("20語以上", len(t) >= 20, True)
    empty = {"システム開発 外注 流れ", "システム開発 外注 メリット デメリット", "システム開発 ベンダー 比較", "在庫管理システム 開発会社",
             "販売管理システム 開発費用", "社内システム 開発 費用", "社内システム 開発会社", "起業 アプリ開発 外注",
             "システム改修 見積 妥当性", "システム改修 依頼書"}
    check("検索数が空と分かった語を狙う語に戻さない", sorted(empty & set(t)), [])
    check("全部が新しく書ける語", [k for k in t if kw_fit.judge_new(k, "corporate")[0]], [])
    check("全部が買い手の語", [k for k in t if not kw_intent.is_buyer(k)], [])
    toks = lambda k: set(k.lower().split())
    check("語順・語尾だけ違う組が無い（台帳で同じ検索として弾かれる）",
          [(a, b) for a in t for b in t if a != b and toks(a) <= toks(b)], [])
    src = (ROOT / "scripts" / "kw_plan.py").read_text(encoding="utf-8")
    check("sheet_fill は狙う語も足す", "targets = own_targets(S)" in src and "words += [t for t in targets" in src, True)
