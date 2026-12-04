# -*- coding: utf-8 -*-
"""本番の noindex のページ（meta と X-Robots-Tag）と、200 を返す 404 のページを見つけて知らせる

2026-12-04 運用者: 「noindex で見えなくなるのが一番だめ。すべてのサイトから外して」。
調べると、自社のサイトとお客様の社に noindex のページ（制作見本・法務・お礼・配信停止）と、200 を返す /404 が残っていた。
公開後の巡回（live_check）は sitemap に載ったページしか noindex を見ないため、sitemap に載らないページ
（noindex にしたページは普通そう）は一度も確かめていなかった。

見る場所: sitemap の全URL（robots.txt の Sitemap: か /sitemap.xml。索引はたどる）、それらのページから同じサイトへ
張ったリンクの先（1段）、よく noindex にされる場所（PROBES）、存在しないはずの URL（200 で返れば 404 の扱いの誤り）。

    python scripts/noindex_live.py               # 全社（お客様の社は非公開のデータが取れた回だけ入る）
    python scripts/noindex_live.py --site ai-lab

終了コード（docs/pipeline/08-weekly.md 8.7）: 見つかった → 0 と NOINDEX_LIVE_OK=no と明細／無い → 0 と
NOINDEX_LIVE_OK=yes／1ページも取れなかった（検査が動かなかった）→ 1。
CI（GITHUB_ACTIONS）ではお客様の社のドメイン・場所を出さない（ログは public。公開の id と件数で出す）。
"""
import argparse
import html as _h
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

UA = {"User-Agent": "Mozilla/5.0 (compatible; ss-aio-noindex-check/1.0)"}
PROBES = ("/404", "/404.html", "/thanks/", "/contact/thanks/", "/privacy/", "/tokushoho/", "/terms/",
          "/external/", "/unsubscribe/", "/samples/")
MAX_PAGES = 4000      # 1サイトで見るページの上限（sitemap ＋ リンクの先）
WORKERS = 6           # お客様の小さなサーバーにも負担にならない数
SHOW = 20             # 1サイトで出す明細の上限
SOFT404 = "200 を返す 404 のページ"
_META = re.compile(r"<meta\b[^>]*>", re.I)
_NOINDEX = re.compile(r"\b(noindex|none)\b", re.I)
_FILE = re.compile(r"\.(?!html?$)[a-z0-9]{2,5}$", re.I)


def fetch(url):
    """(状態, ヘッダー（名前は小文字）, 本文, 転送の後の URL)。通信の失敗は状態0"""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
            hd = {k.lower(): ", ".join(r.headers.get_all(k) or []) for k in set(r.headers.keys())}
            return r.status, hd, r.read().decode("utf-8", "ignore"), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, {}, "", url
    except Exception:
        return 0, {}, "", url


def flags(html, headers):
    """noindex の出どころ（"meta"・"X-Robots-Tag"）。max-snippet などの見え方の指定は数えない"""
    out = []
    for tag in _META.findall(html):
        name = re.search(r'\bname\s*=\s*["\']?([\w-]+)', tag, re.I)
        content = re.search(r'\bcontent\s*=\s*"([^"]*)"|\bcontent\s*=\s*\'([^\']*)\'', tag, re.I)
        if name and content and name.group(1).lower() in ("robots", "googlebot") \
                and _NOINDEX.search(content.group(1) or content.group(2) or ""):
            out.append("meta")
            break
    if _NOINDEX.search(headers.get("x-robots-tag", "")):
        out.append("X-Robots-Tag")
    return out


def _host(netloc):
    return re.sub(r"^www\.", "", netloc.lower().split(":")[0])


def _key(url):
    p = urlparse(url)
    return _host(p.netloc) + (p.path.rstrip("/") or "/")


def _path(url):
    return urlparse(url).path or "/"


def links(html, page_url, host):
    """同じサイトのページへのリンクの先（クエリ・# を外す。PDF・画像などのファイルは見ない）"""
    out = set()
    for href in re.findall(r'<a\b[^>]*?\bhref\s*=\s*["\']([^"\'#]+)', html, re.I):
        p = urlparse(urljoin(page_url, _h.unescape(href.strip())))
        if p.scheme in ("http", "https") and _host(p.netloc) == host and not _FILE.search(p.path):
            out.add(f"{p.scheme}://{p.netloc}{p.path or '/'}")
    return out


def sitemap_urls(base, get=fetch):
    """sitemap の全URL。robots.txt の Sitemap: を先に使い、無ければ /sitemap.xml。索引（sitemapindex）はたどる"""
    st, _, body, _ = get(base + "/robots.txt")
    maps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", body) if st == 200 else []
    maps = maps or [base + "/sitemap.xml"]
    seen, urls = set(), []
    while maps and len(seen) < 50:
        m = maps.pop(0)
        if m in seen:
            continue
        seen.add(m)
        st, _, body, _ = get(m)
        if st != 200:
            continue
        locs = [_h.unescape(x) for x in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)]
        if "<sitemapindex" in body:
            maps += locs
        else:
            urls += locs
    return list(dict.fromkeys(urls))[:MAX_PAGES]


def scan(base, get=fetch):
    """1サイトを見る。(200 で取れたページ数, [(場所, 何)])"""
    base = base.rstrip("/")
    host = _host(urlparse(base).netloc)
    done, hits, found = set(), [], set()
    checked = 0

    def visit(batch, collect):
        nonlocal checked
        with ThreadPoolExecutor(WORKERS) as ex:
            for u, (st, hd, body, final) in zip(batch, ex.map(get, batch)):
                if st != 200 or _host(urlparse(final).netloc) != host or _key(final) in done:
                    continue
                done.add(_key(final))
                checked += 1
                k = flags(body, hd)
                if k:
                    hits.append((_path(final), f"noindex（{'・'.join(k)}）"))
                if _path(u).rstrip("/") in ("/404", "/404.html") or "/ss-noindex-probe-" in u:
                    hits.append((_path(u), SOFT404))
                if collect:
                    found.update(links(body, final, host))

    first = list(dict.fromkeys([base + "/"] + sitemap_urls(base, get)))
    visit(first, True)
    probes = [base + p for p in PROBES] + [f"{base}/ss-noindex-probe-{uuid.uuid4().hex[:8]}/"]
    seen, rest = {_key(u) for u in first}, []
    for u in probes + sorted(found):
        if _key(u) not in seen:
            seen.add(_key(u))
            rest.append(u)
    visit(rest[:max(len(probes), MAX_PAGES - len(first))], False)
    return checked, hits


def run(sites, get=fetch, ci=None):
    """sites: [(表に出す名前, https://ドメイン, お客様か)]。(出す行, 終了コード)"""
    ci = bool(os.environ.get("GITHUB_ACTIONS")) if ci is None else ci
    lines, counts, dead, total, n = [], [], [], 0, 0
    for label, base, client in sites:
        checked, hits = scan(base, get)
        total += checked
        if not checked:
            dead.append(label)
            lines.append(f"■ {label}: 本番を取得できません（noindex を確かめられませんでした）")
            continue
        lines.append(f"■ {label}: {checked}ページを確認・問題 {len(hits)}件")
        n += len(hits)
        if hits:
            counts.append(f"{label}: {len(hits)}件")
        if client and ci:
            kinds = {}
            for _, what in hits:
                kinds[what] = kinds.get(what, 0) + 1
            lines += [f"   × {what} {n}件" for what, n in sorted(kinds.items())]
            if hits:
                lines.append(f"   （お客様の社のため場所はログに出しません。手元で python scripts/noindex_live.py --site {label}）")
        else:
            lines += [f"   × {p}: {what}" for p, what in sorted(hits)[:SHOW]]
            if len(hits) > SHOW:
                lines.append(f"   ほか {len(hits) - SHOW}件")
    if not total:
        lines.append("1ページも取得できず、検査が動きませんでした（通信かサイトの設定を確かめる）")
        return lines, 1
    if counts:
        lines.append(f"要対応: 本番に noindex のページか 200 を返す 404 のページがあります（{'・'.join(counts)}）。"
                     "検索から外れるため、どのサイトにも置かない（運用者の決定 2026-12-04）")
    if dead:
        lines.append(f"要対応: 本番を取得できず noindex を確かめられないサイトがあります（{'・'.join(dead)}）")
    n += len(dead)
    lines.append(f"NOINDEX_LIVE_OK={'no' if n else 'yes'}（{n}件）")
    return lines, 0


def main():
    import sites as sites_mod
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="", help="社の id か公開の id")
    a = ap.parse_args()
    want = sites_mod.resolve(a.site) if a.site else ""
    sites = [(cfg.get("public_id") or sid, "https://" + cfg["domain"], sites_mod.is_client(sid))
             for sid, cfg in sites_mod.load_all().items() if cfg.get("domain") and (not want or sid == want)]
    if not sites:
        print(f"見るサイトがありません（{a.site or '全社'}）")
        return 1
    lines, code = run(sites)
    print("\n".join(lines), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
