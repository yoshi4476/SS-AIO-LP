# -*- coding: utf-8 -*-
"""2026-12-04 運用者「noindex で見えなくなるのが一番だめ。すべてのサイトから外して」。
調べると、自社のサイトとお客様の社に noindex のページ（制作見本・法務・お礼・配信停止）と、200 を返す /404 が残っていた。
公開後の巡回（live_check）は sitemap に載ったページしか noindex を見ず、sitemap に載らないページ（noindex にしたページは
普通そう）は一度も確かめていなかった。本番を、sitemap ＋ そこからのリンク先 ＋ よく noindex にされる場所まで見て知らせる
（scripts/noindex_live.py。週次の findings.py が回す）。AI集客ラボの /404 は functions/404.js が 404 の状態で返す。"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

A = "https://a.example"
C = "https://zz.example"
PAGE = '<html><head><meta charset="utf-8">{meta}</head><body>{body}</body></html>'


def _page(meta="", body=""):
    return PAGE.format(meta=meta, body=body)


def _fake(table):
    def get(url):
        st, hd, body = table.get(url, (404, {}, ""))
        return st, {k.lower(): v for k, v in hd.items()}, body, url
    return get


def _site_a():
    sm = f'<?xml version="1.0"?><urlset><url><loc>{A}/</loc></url><url><loc>{A}/blog/x/</loc></url></urlset>'
    return {
        f"{A}/robots.txt": (200, {}, f"User-agent: *\nAllow: /\nSitemap: {A}/sitemap.xml\n"),
        f"{A}/sitemap.xml": (200, {}, sm),
        f"{A}/": (200, {}, _page('<meta name="robots" content="index, follow, max-snippet:-1">',
                                 f'<a href="/blog/x/">x</a><a href="/privacy/">プライバシー</a><a href="{A}/doc.pdf">pdf</a>')),
        f"{A}/blog/x/": (200, {}, _page('<meta name="robots" content="max-image-preview:large">')),
        # sitemap に載らず、フッターのリンクからだけたどれるページ（属性の順が逆）
        f"{A}/privacy/": (200, {}, _page('<meta content="noindex,follow" name="robots">')),
        # meta は無く、ヘッダーで外しているページ（よく noindex にされる場所）
        f"{A}/tokushoho/": (200, {"X-Robots-Tag": "noindex"}, _page()),
        # 「ページが見つかりません」が 200 で返る
        f"{A}/404": (200, {}, _page("", "<h1>ページが見つかりません</h1>")),
    }


def _site_clean():
    t = {k.replace(A, "https://b.example"): v for k, v in _site_a().items()}
    t["https://b.example/privacy/"] = (200, {}, _page('<meta name="robots" content="index,follow">'))
    t.pop("https://b.example/tokushoho/")
    t.pop("https://b.example/404")
    return t


def test_noindex_flags():
    import noindex_live as NL
    print("\n■ 本番の noindex: meta（robots・googlebot・属性の順）と X-Robots-Tag を見つけ、見え方の指定は数えない")
    cases = [
        (_page('<meta name="robots" content="noindex,follow">'), {}),
        (_page('<meta content="noindex" name="robots">'), {}),
        (_page('<meta name="googlebot" content="none">'), {}),
        (_page('<meta name="robots" content="index, follow, max-snippet:-1, max-image-preview:large">'), {}),
        (_page('<meta name="description" content="noindex の説明">'), {}),
        (_page(), {"x-robots-tag": "noindex"}),
        (_page(), {"x-robots-tag": "max-image-preview:large"}),
    ]
    check("noindex の出どころ", [NL.flags(h, hd) for h, hd in cases],
          [["meta"], ["meta"], ["meta"], [], [], ["X-Robots-Tag"], []])


def test_scan_finds_pages_outside_sitemap():
    import noindex_live as NL
    print("\n■ 本番の noindex: sitemap に載らないページ（リンク先・決まった場所）と 200 を返す /404 も見つける")
    checked, hits = NL.scan(A, _fake(_site_a()))
    check("見つけた場所と中身", sorted(hits), sorted([
        ("/404", "200 を返す 404 のページ"),
        ("/privacy/", "noindex（meta）"),
        ("/tokushoho/", "noindex（X-Robots-Tag）"),
    ]))
    check("確かめたページ数（トップ・記事・リンク先・決まった場所の 200）", checked, 5)
    checked, hits = NL.scan("https://b.example", _fake(_site_clean()))
    check("noindex の無いサイトは 0件", (checked, hits), (3, []))


def test_report_codes_and_client_privacy():
    import noindex_live as NL
    print("\n■ 本番の noindex: 終了コードは 8.7（見つかっても0・印で知らせる）、CI ではお客様の社の場所を出さない")
    table = dict(_site_a(), **_site_clean())
    table.update({k.replace(A, C): v for k, v in _site_a().items()})
    sites = [("own-a", A, False), ("client-zz", C, True)]
    lines, code = NL.run(sites, _fake(table), ci=True)
    out = "\n".join(lines)
    check("見つかったら終了コード0と NOINDEX_LIVE_OK=no", (code, "NOINDEX_LIVE_OK=no" in out), (0, True))
    check("自社は場所を出す", "/privacy/" in out.split("client-zz")[0], True)
    client_part = out.split("■ client-zz")[1]
    check("CI ではお客様の社のドメイン・場所を出さず、公開の id と件数で出す",
          ("zz.example" in out, "/privacy/" in client_part.split("要対応")[0], "client-zz: 3件" in out),
          (False, False, True))
    lines, _ = NL.run([("client-zz", C, True)], _fake(table), ci=False)
    check("手元ではお客様の社の場所も出す（直す人が要る）", "/privacy/" in "\n".join(lines), True)

    lines, code = NL.run([("own-b", "https://b.example", False)], _fake(table), ci=True)
    check("無ければ終了コード0と NOINDEX_LIVE_OK=yes", (code, "NOINDEX_LIVE_OK=yes" in "\n".join(lines)), (0, True))
    lines, code = NL.run([("own-a", A, False)], _fake({}), ci=True)
    check("1ページも取れなければ検査が動かなかったので1（印を出さない）",
          (code, any(l.startswith("NOINDEX_LIVE_OK=") for l in lines)), (1, False))

    import findings
    check("週次の findings.py が回す", any(c[1].startswith("noindex_live.py") for c in findings.CHECKS), True)


FN_TEST = r"""
import { pathToFileURL } from "node:url";
const [file] = process.argv.slice(2);
const F = await import(pathToFileURL(file).href);
const asked = [];
const env = { ASSETS: { fetch: async (u) => { asked.push(new URL(u).pathname);
  return new Response("<h1>ページが見つかりません</h1>", { status: 200, headers: { "content-type": "text/html" } }); } } };
const r = await F.onRequest({ request: new Request("https://x.example/404"), env });
console.log(JSON.stringify({ status: r.status, body: await r.text(), type: r.headers.get("content-type"),
  robots: r.headers.get("x-robots-tag"), asked }));
"""


def test_ai_lab_404_url_returns_404():
    print("\n■ AI集客ラボ: /404 の URL は 404 の状態で返し（200 で返すと「見つかりません」が検索に載る）、noindex は書かない")
    page = (ROOT / "site" / "404.html").read_text(encoding="utf-8")
    check("site/404.html に noindex が無い", "noindex" in page, False)
    fn = ROOT / "functions" / "404.js"
    check("functions/404.js がある", fn.is_file(), True)
    node = shutil.which("node")
    if not node or not fn.is_file():
        check("node がある（無いと確かめられない）", bool(node), True)
        return
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "t.mjs"
        p.write_text(FN_TEST, encoding="utf-8")
        r = subprocess.run([node, str(p), str(fn)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
    got = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else {"err": r.stderr[-300:]}
    check("状態は 404・中身は 404.html のまま・noindex のヘッダーを付けない",
          (got.get("status"), got.get("body"), got.get("type"), got.get("robots")),
          (404, "<h1>ページが見つかりません</h1>", "text/html", None))
