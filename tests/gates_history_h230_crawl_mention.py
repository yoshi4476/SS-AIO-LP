# -*- coding: utf-8 -*-
"""2026-12-05 AI のクローラーの訪問の記録と、外での言及を見つけて増やす工程の門。

1. functions/_middleware.js は binding（AI_CRAWLS）が無くても・書き込みが落ちても next() の応答をそのまま返す。
   当たった要求だけ1行を書き、IP・クエリは残さない（node で動かす）。配信先へ置く形（./_ai_bots.json を読む）も同じ
2. AI のクローラーの一覧は data/ai_bots.json の1か所から読む（3か所に分かれ、片方だけ古くなっていた）
3. _routes.json は100個以内で、ページだけを Functions に通す。自社の別リポジトリへは配信のたびに置き、お客様の社には置かない
4. ai_crawl_log: JST の1日で集め、積んだ日は取り直さず、表が無い（binding が無い）ことを鍵の誤りと分ける
5. 言及は社名だけでは数えない（同名の別法人がいる）。法人番号・住所・サイト名・自社ドメインのどれかが要る
6. リンクの無い言及だけをリンクの依頼の候補にし、非公開の置き場へ。決まった文型の下書きが検査を通り、承認なしには送れない
架空の社（client-zz・zz.example）で試す。
"""
import contextlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

HARNESS = ROOT / "tests" / "middleware_harness.mjs"
UAS = ["Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; ChatGPT-User/1.0; +https://openai.com/bot",
       "OAI-SearchBot/1.0 (+https://openai.com/searchbot)",
       "Mozilla/5.0 (compatible; Claude-SearchBot/1.0; +Claude-SearchBot@anthropic.com)",
       "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
       "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
       "Mozilla/5.0 (compatible; bingbot/2.0)", ""]


def _node(mw):
    node = shutil.which("node")
    if not node:
        print("  WARN node が無いので middleware の門を飛ばします")
        return None
    r = subprocess.run([node, str(HARNESS), str(mw), json.dumps(UAS)], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    if r.returncode:
        print(r.stderr[-800:])
        return {}
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_middleware_passes_through_and_records_only_bots():
    import ai_bots
    print("\n■ AI のクローラーの記録: binding が無くても素通し・当たった要求だけ1行・IP とクエリは残さない")
    out = _node(ROOT / "functions" / "_middleware.js")
    if out is None:
        return
    check("binding が無くても next() の応答をそのまま返す", out.get("noBinding"), True)
    check("書き込みが例外でも応答は同じ", out.get("throwing"), True)
    check("env も waitUntil も無くても応答は同じ", out.get("noEnv"), True)
    check("当たった要求（PerplexityBot）だけ1行。人の要求は書かない", len(out.get("points") or []), 1)
    p = (out.get("points") or [{}])[0]
    check("書く中身はボット・ホスト・パス（クエリなし）・状態", (p.get("blobs") or [])[:4],
          ["PerplexityBot", "ai.example", "/blog/x/", "404"])
    check("IP を書かない", "cf-connecting-ip" in json.dumps(p).lower() or any("." in b and b.count(".") == 3
                                                                             for b in p.get("blobs", [])), False)
    check("UA の当て方は Python（ai_bots.match）と同じ", out.get("names"), [ai_bots.match(u) for u in UAS])
    import site_files as SF
    with tempfile.TemporaryDirectory() as d:
        fn = Path(d) / "functions"
        fn.mkdir()
        (fn / "_middleware.js").write_text(SF.middleware_for_dest(), encoding="utf-8")
        shutil.copy(ROOT / "data" / "ai_bots.json", fn / "_ai_bots.json")
        out2 = _node(fn / "_middleware.js")
    check("配信先へ置く形（./_ai_bots.json を読む）も同じに動く",
          (out2.get("noBinding"), len(out2.get("points") or []), out2.get("names")),
          (True, 1, [ai_bots.match(u) for u in UAS]))


def test_ai_bot_list_has_one_home():
    print("\n■ AI のクローラーの一覧は data/ai_bots.json の1か所から読む")
    import ai_bots
    import ai_crawler_check as AC
    import aio_check
    import site_files as SF
    check("古い一覧（automation/ai-crawlers.txt）は無い", (ROOT / "automation" / "ai-crawlers.txt").exists(), False)
    check("site_files.AI_AGENTS は require の一覧", list(SF.AI_AGENTS), ai_bots.names("require"))
    check("ai_crawler_check.ROBOTS_AGENTS は require の一覧", list(AC.ROBOTS_AGENTS), ai_bots.names("require"))
    check("ai_crawler_check.CRAWLERS は ua を持つものだけ（一覧から作る）",
          [c[0] for c in AC.CRAWLERS], [b["name"] for b in ai_bots.bots() if b.get("ua")])
    check("aio_check.WANT は robots の一覧（20種）", (aio_check.WANT, len(aio_check.WANT)), (ai_bots.names("robots"), 20))
    check("検索用の AI のクローラーに OAI-SearchBot・PerplexityBot・Claude-SearchBot が入る",
          {"OAI-SearchBot", "PerplexityBot", "Claude-SearchBot"} <= set(ai_bots.names(kind="search")), True)
    src = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "scripts").glob("*.py"))
    check("スクリプトに一覧を直書きしていない（名前を3つ以上並べたタプル・リストが無い）",
          re.findall(r'[\[(]\s*"(?:OAI-SearchBot|GPTBot)",\s*"[A-Za-z-]+",\s*"[A-Za-z-]+"', src), [])
    import export_template as ET
    check("雛形の書き出しに一覧を入れる", "data/ai_bots.json" in ET.COPY_FILES, True)


def test_routes_and_distribution():
    print("\n■ _routes.json はページだけを通し、自社の別リポジトリへ配信のたびに置く（お客様の社には置かない）")
    import site_files as SF
    rt = json.loads((ROOT / "site" / "_routes.json").read_text(encoding="utf-8"))
    check("_routes.json: include は /*・合わせて100個以内・写真と CSS と JS を外す",
          (rt["include"], len(rt["include"]) + len(rt["exclude"]) <= 100,
           {"/images/*", "/css/*", "/js/*"} <= set(rt["exclude"])), (["/*"], True, True))
    check("/api/*・/404 を外していない（既存の Functions を壊さない）",
          [x for x in rt["exclude"] if x.startswith(("/api", "/404"))], [])
    for sid in ("ai-lab", "corporate", "subsidy"):
        cfg = json.loads((ROOT / "sites" / f"{sid}.json").read_text(encoding="utf-8"))
        check(f"自社 {sid} は ai_crawl_log と Pages の project を持つ",
              (cfg.get("ai_crawl_log"), bool(cfg.get("pages_project"))), (True, True))
    with tempfile.TemporaryDirectory() as d:
        dest = Path(d)
        (dest / "public").mkdir()
        (dest / "public" / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
        (dest / "wrangler.jsonc").write_text('{\n  // 静的書き出し\n  "name": "zz",\n  "pages_build_output_dir": "out"\n}\n',
                                             encoding="utf-8")
        cfg = {"id": "corporate", "name": "zz", "type": "nextjs-json", "domain": "zz.example", "ai_crawl_log": True,
               "images_dir": "public/images/blog"}
        got = SF.ensure_crawl_log(cfg, dest)
        names = sorted(p.relative_to(dest).as_posix() for p, _ in got)
        check("自社の配信先に middleware・一覧・_routes.json・binding を置く", names,
              sorted(["functions/_middleware.js", "functions/_ai_bots.json", "public/_routes.json", "wrangler.jsonc"]))
        w = (dest / "wrangler.jsonc").read_text(encoding="utf-8")
        parsed = json.loads(re.sub(r"(?m)^\s*//.*$", "", w))
        check("wrangler.jsonc に binding を足しても読める形のまま",
              parsed.get("analytics_engine_datasets"), [{"binding": "AI_CRAWLS", "dataset": "ai_crawls"}])
        check("2回目は何も変えない（配信のたびにコミットを作らない）", SF.ensure_crawl_log(cfg, dest), [])
        (dest / "functions" / "_middleware.js").write_text("export const onRequest = (c) => c.next();\n", encoding="utf-8")
        check("先方の middleware があれば上書きしない", SF.ensure_crawl_log(cfg, dest), [])
    with tempfile.TemporaryDirectory() as d:
        check("ai_crawl_log の無い社（お客様の社）には置かない",
              SF.ensure_crawl_log({"id": "client-zz", "type": "external-html", "domain": "zz.example"}, Path(d)), [])
    check("末尾がコメントの jsonc は書き換えずに知らせる",
          SF.wrangler_with_binding("wrangler.jsonc", '{\n  "a": 1\n  // x\n}\n'), None)


def test_crawl_log_collects_by_jst_day():
    print("\n■ ai_crawl_log: JST の1日で集め、積んだ日は取り直さず、binding が無いことを鍵の誤りと分ける")
    import ai_crawl_log as L
    check("JST の 12/04 は UTC の 12/03 15:00〜12/04 15:00", L.day_range(date(2026, 12, 4)),
          ("2026-12-03 15:00:00", "2026-12-04 15:00:00"))
    hosts = {"ai.example": "ai-lab"}
    data = [{"bot": "OAI-SearchBot", "host": "ai.example", "path": "/blog/x/", "status": "200", "hits": "3"},
            {"bot": "Googlebot", "host": "ai.example", "path": "/a/", "status": "200", "hits": 5},
            {"bot": "Googlebot", "host": "ai.example", "path": "/b/", "status": "200", "hits": 2},
            {"bot": "GPTBot", "host": "ss-aio-lp.pages.dev", "path": "/", "status": "200", "hits": 4}]
    rows, other = L.to_rows(date(2026, 12, 4), data, hosts)
    check("検索エンジンはサイトの合計・AI はページごと・自社のドメイン以外は件数だけ",
          ([(r["bot"], r["path"], r["n"]) for r in rows], other),
          ([("Googlebot", "*", 7), ("OAI-SearchBot", "/blog/x/", 3)], 4))
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "c.jsonl"
        asked = []

        def q(day, acc, token):
            asked.append(day)
            return data
        n, got, other, no_table = L.collect([date(2026, 12, 4)], "acc", "tok", hosts, out, q)
        check("積んだ行と、その日を積んだ印", (n, got, sorted(L.done_days(L.load(out)))), (2, 1, ["2026-12-04"]))
        check("積んだ日は抜けた日に数えない",
              date(2026, 12, 4) in L.missing_days(L.done_days(L.load(out)), date(2026, 12, 5)), False)

        def q_none(day, acc, token):
            raise L.CfError(422, '{"error":"unknown table ai_crawls"}')
        check("表が無い（binding が無い）は no_table", L.collect([date(2026, 12, 3)], "a", "t", hosts, out, q_none)[3], True)

        def q_auth(day, acc, token):
            raise L.CfError(403, "Authentication error")
        try:
            L.collect([date(2026, 12, 3)], "a", "t", hosts, out, q_auth)
            raised = False
        except L.CfError:
            raised = True
        check("鍵の誤りは例外（終了コード1にする側へ）", raised, True)
        rows = L.load(out)
    ns = L.no_search_visit(rows, {"ai-lab": ["/blog/x/", "/blog/y/", "/blog/z"]}, date(2026, 12, 4))
    check("30日に検索用の AI のクローラーが来ていない記事を数える（末尾の / の有無は同じ）", ns, {"ai-lab": (3, 2)})
    html = L.weekly_html(date(2026, 12, 4), rows, {"ai-lab": ["/blog/x/", "/blog/y/"]}, {"ai-lab": "AIラボ"})
    check("週次レポートの頁にボット別と来ていない記事が出る",
          ("OAI-SearchBot" in html, "来ていない" in html, "30日に満たない" in html), (True, True, True))


PAGE = "<html><head><title>{t}</title></head><body>{b}</body></html>"


@contextlib.contextmanager
def _sandbox():
    import mentions as M
    import outreach as O
    old = (M.STORE, O.STORE_DIR)
    with tempfile.TemporaryDirectory() as d:
        M.STORE, O.STORE_DIR = Path(d) / "mentions.json", Path(d) / "outreach"
        try:
            yield Path(d)
        finally:
            M.STORE, O.STORE_DIR = old


def test_mentions_need_more_than_the_name():
    print("\n■ 言及: 社名だけでは数えない（同名の別法人）。法人番号・住所・サイト名・自社ドメインのどれかが要る")
    import mentions as M
    only_name = PAGE.format(t="x", b="株式会社セブンセンシズ（東京都目黒区）の採用情報")
    other = PAGE.format(t="x", b="セブンセンシズ 法人番号 9120001168304")
    by_site = PAGE.format(t="x", b="AI集客ラボの調査によると")
    by_num = PAGE.format(t="x", b="セブンセンシズ株式会社（法人番号 3120001227825）")
    by_addr = PAGE.format(t="x", b="大阪市東成区 神路1丁目のセブンセンシズ")
    linked = PAGE.format(t="x", b='<a href="https://corp.7senses.co.jp/">セブンセンシズ株式会社</a>')
    old = PAGE.format(t="x", b='AI集客ラボ <a href="https://www.7senses.co.jp/">旧</a>')
    got = [(M.identify(h)["ours"], M.identify(h)["name_only"]) for h in (only_name, other, by_site, by_num, by_addr)]
    check("社名だけ・別法人は数えず、サイト名・法人番号・住所なら数える", got,
          [(False, True), (False, True), (True, False), (True, False), (True, False)])
    check("別法人の法人番号だけのページは other", M.identify(other)["other"], True)
    check("今の3サイトへのリンクはリンクあり、旧サイトだけはリンクなし",
          (M.identify(linked)["linked"], M.identify(old)["linked"]), (True, False))
    check("窓口の推定: mailto → メール、問い合わせのリンク → フォーム",
          (M.find_contact('<a href="mailto:info@zz.example">m</a>', "https://zz.example/a"),
           M.find_contact('<a href="/contact/">お問い合わせ</a>', "https://zz.example/a")),
          (("email", "info@zz.example"), ("form", "https://zz.example/contact/")))
    d = {"items": [], "history": [{"at": "2026-09-23"}, {"at": "2026-09-23"}]}
    M.add_history(d, {"at": "2026-09-23", "third": 1})
    check("同じ日の確認は1行にまとめる", [h["at"] for h in d["history"]], ["2026-09-23"])
    st = [{"state": "unknown", "unknown_since": "2026-09-23"}, {"state": "unknown", "unknown_since": "2026-12-01"}]
    check("8週以上「確かめられない」だけを知らせる", len(M.long_unknown(st, date(2026, 12, 5))), 1)
    check("参照元の計測の引数は外し、ページの引数は残す",
          M.candidates_of([("https://zz.example/a?p=3&utm_source=x&gclid=1#top", "ga4")], set()),
          [("https://zz.example/a?p=3", "ga4")])


def test_discover_to_link_request_needs_approval():
    print("\n■ 言及を見つけ、リンクの無いものだけをリンクの依頼の候補へ。文型の下書きが検査を通り、承認なしには送れない")
    import mentions as M
    import outreach as O
    pages = {
        "https://news.zz.example/a": PAGE.format(t="地域のAI活用 2026", b='AI集客ラボの調査 <a href="/contact/">お問い合わせ</a>'),
        "https://blog.zz.example/b": PAGE.format(t="b", b='<a href="https://ai.7senses.co.jp/">AI集客ラボ</a>'),
        "https://same.zz.example/c": PAGE.format(t="c", b="株式会社セブンセンシズ"),
        "https://client.zz.example/d": PAGE.format(t="d", b="AI集客ラボ"),
    }
    fetched = []

    def get(url):
        fetched.append(url)
        return (200, pages[url]) if url in pages else (404, "")
    srcs = [(u, "ai_cite") for u in pages] + [("https://www.google.com/search?q=x", "ga4"),
                                               ("https://corp.7senses.co.jp/", "ga4")]
    with _sandbox() as tmp:
        side = tmp / "side"
        r = M.discover(srcs, d={"items": [], "history": []}, side=side, get=get, today=date(2026, 12, 5),
                       skip_hosts={"client.zz.example"})
        check("当社の言及2件（リンクなし1件が候補）・社名だけ1件・お客様の社と検索と自社は取りに行かない",
              (r["new"], r["requests"], r["name_only"], r["pending"], sorted(fetched)),
              (2, 1, 1, 1, sorted(["https://news.zz.example/a", "https://blog.zz.example/b", "https://same.zz.example/c"])))
        saved = json.loads(M.STORE.read_text(encoding="utf-8"))
        check("公開の台帳には当社の言及だけ（窓口・下書きは無い）",
              (sorted(x["url"] for x in saved["items"]), any("contact" in x for x in saved["items"])),
              (["https://blog.zz.example/b", "https://news.zz.example/a"], False))
        fetched.clear()
        M.discover(srcs, d=saved, side=side, get=get, today=date(2026, 12, 6), skip_hosts={"client.zz.example"})
        check("取りに行ったページは90日取りに行かない", fetched, [])

        n = O.import_links(side=side)
        d = O.load()
        t = d["targets"][0]
        check("候補を「下書きあり」で取り込む（文型・窓口は推定で確かめが要る）",
              (n, t["kind"], t["status"], t["draft"].get("template"), t["verify_first"], t["contact"]),
              (1, O.LINK_KIND, "drafted", "link_request", True, "https://news.zz.example/contact/"))
        check("下書きは検査を通る（先方のページの URL は書いてよい）",
              O.inspect(t["draft"]["subject"], t["draft"]["body"], O.material(t)), [])
        check("承認なしには送れない", "承認されていない" in O.blockers(d, t, log=[]), True)
        check("2回目の取り込みは何もしない", O.import_links(side=side), 0)
        mat = O.material(t)
        check("リンクの依頼でも見返り・相互リンクは止める",
              bool(O.inspect(t["draft"]["subject"], t["draft"]["body"] + "相互リンクをお願いします", mat)), True)
        check("ほかの依頼ではリンクのお願いを止める（今までどおり）",
              bool(O.QUID.search("リンクをお願いします")), True)


def test_workflows_run_the_new_steps():
    print("\n■ 毎日（daily-kpi）に訪問を集め、週次（weekly-optimize）に言及を探す")
    wf = ROOT / ".github" / "workflows"
    daily = (wf / "daily-kpi.yml").read_text(encoding="utf-8")
    weekly = (wf / "weekly-optimize.yml").read_text(encoding="utf-8")
    check("daily-kpi が ai_crawl_log.py を動かし、鍵は Analytics の読み取り（無ければ API の鍵）",
          ("scripts/ai_crawl_log.py" in daily, "CLOUDFLARE_ANALYTICS_TOKEN" in daily), (True, True))
    line = next(x.strip() for x in daily.splitlines() if x.strip().startswith("python scripts/ai_crawl_log.py") and "--bind" not in x)
    check("集計の失敗が隠れない（パイプや || で終了コードを捨てない）", ("|" in line, ";" in line), (False, False))
    import deploy_marker
    check("一覧が変われば AI集客ラボを配り直す（middleware が束ねるため。配信の起動と指紋の両方）",
          ('"data/ai_bots.json"' in (wf / "deploy.yml").read_text(encoding="utf-8"),
           "data/ai_bots.json" in deploy_marker.FILES), (True, True))
    check("weekly-optimize が mentions.py --discover を動かし、Bing の鍵を渡す",
          ("mentions.py --discover" in weekly, "BING_WEBMASTER_API_KEY: ${{ secrets.BING_WEBMASTER_API_KEY }}" in weekly),
          (True, True))
