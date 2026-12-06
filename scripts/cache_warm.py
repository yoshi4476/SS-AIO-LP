# -*- coding: utf-8 -*-
"""配信の直後に、トップが読む CSS・JS・画像を1回ずつ読み、配信の拠点のキャッシュに載せる。

配信のたびに版の番号（?v=。scripts/asset_version.py）が変わり、新しい番号のファイルは最初の1回だけキャッシュに無く遅い
（2026-12-07、別のサイトで配信の直後の PageSpeed が LCP 3.9秒、その後は 1.7秒）。載るのは Actions の実行環境に近い拠点だけ。
ページが参照しているのに読めないファイルは、それ自体が直すべき不具合なので明細を出す。

  python scripts/cache_warm.py --base https://ai.7senses.co.jp [--page / --page /tools/]
出力: 読めないファイルがあれば WARM_OK=no と明細、無ければ WARM_OK=yes（どちらも終了コード 0）。
ページそのものを読めず確かめられなかったときだけ終了コード 1。
"""
import argparse
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

UA = ("Mozilla/5.0 (Linux; Android 11; moto g power (2022)) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36 cache-warm")
TAG = re.compile(r"<(link|script|img|source)\b[^>]*>", re.I)
ATTR = re.compile(r'\b(href|src|srcset|imagesrcset)="([^"]+)"', re.I)
REL = re.compile(r'rel="(stylesheet|preload|modulepreload|icon|apple-touch-icon)"', re.I)
IMG = re.compile(r"\.(webp|avif|png|jpe?g|svg|ico)(\?|$)", re.I)


def assets_of(html, page_url):
    """ページが最初に読む同じサイトのファイル（stylesheet・script・preload・img・source・icon）の URL の一覧"""
    origin = urlsplit(page_url)[:2]
    urls = []

    def add(v):
        v = v.strip().split()[0] if v.strip() else ""
        if not v:
            return
        u = urljoin(page_url, v)
        if urlsplit(u)[:2] == origin and u != page_url and u not in urls:
            urls.append(u)

    # script の中身と注釈は除く（JS が組み立てる '<source src="…'+m+'.webm">' のような文字列を拾わない）
    html = re.sub(r"(<script\b[^>]*>)[\s\S]*?</script>", r"\1</script>", re.sub(r"<!--[\s\S]*?-->", "", html), flags=re.I)
    for m in TAG.finditer(html):
        tag = m.group(0)
        if m.group(1).lower() == "link" and not REL.search(tag):
            continue
        for attr, val in ATTR.findall(tag):
            if "srcset" in attr.lower():
                for part in val.split(","):
                    add(part)
            else:
                add(val)
    return urls


def get(url, accept, tries=3):
    h = {"User-Agent": UA, "Accept": accept}
    if accept != "text/html":  # ページは中身を読むので圧縮させない（urllib は br を解けない）。ファイルは端末と同じ圧縮の版を載せる
        h["Accept-Encoding"] = "br, gzip"
    req = urllib.request.Request(url, headers=h)
    why = ""
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
                return True, body
        except urllib.error.HTTPError as e:
            why = str(e.code)
        except Exception as e:  # 通信の一時的な失敗は少し待って試し直す
            why = type(e).__name__
        if i < tries - 1:
            time.sleep(3)
    return False, why


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--page", action="append")
    a = ap.parse_args()
    bad, n = [], 0
    for p in a.page or ["/"]:
        page_url = urljoin(a.base, p)
        ok, body = get(page_url, "text/html")
        if not ok:
            print(f"ページを読めません（{p} {body}）")
            return 1
        html = body.decode("utf-8", "replace") if isinstance(body, bytes) else ""
        for u in assets_of(html, page_url):
            n += 1
            ok, why = get(u, "image/avif,image/webp,image/*,*/*" if IMG.search(u) else "*/*")
            if not ok:
                bad.append(f"{urlsplit(u).path} {why}")
    print(f"キャッシュに載せたファイル: {n - len(bad)}/{n}")
    if bad:
        print("WARM_OK=no（ページが参照しているのに読めないファイル）\n" + "\n".join(bad))
    else:
        print("WARM_OK=yes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
