# -*- coding: utf-8 -*-
"""2026-12-07 配信の直後に、トップが読むファイルを配信の拠点のキャッシュに載せるようにした（scripts/cache_warm.py）。

- 版の番号（?v=）が変わった直後の最初の1回だけ遅い（別のサイトで、配信の直後の PageSpeed が LCP 3.9秒・その後は 1.7秒）
- 拾うのはページが最初に読む同じサイトのファイルだけ。外のサイト・ページへのリンク・canonical は拾わない
- script の中身は拾わない（トップの JS が '<source src="/videos/lab-hero'+m+'.webm">' を組み立てていて、404 と誤って出た）
- 配信の手順で、送り出しの後に動く
"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_cache_warm():
    import cache_warm as W
    page = "https://zz.example/"
    html = """<link rel="stylesheet" href="css/style.css?v=1">
<link rel="preload" as="image" href="img/hero.webp" imagesrcset="img/hero-640.webp 640w, img/hero-960.webp 960w">
<link rel="canonical" href="https://zz.example/">
<link rel="icon" href="/favicon.ico">
<script src="js/site.js?v=1" defer></script>
<script src="https://www.googletagmanager.com/gtag/js?id=G-X"></script>
<script>v.innerHTML = '<source src="/videos/lab-hero'+m+'.webm">';</script>
<!-- <img src="img/old.webp"> -->
<a href="/tools/">道具</a>
<picture><source type="image/avif" srcset="/img/a-640.avif 640w"><img src="/img/a-640.webp" alt=""></picture>"""
    got = sorted(u.replace(page, "/") for u in W.assets_of(html, page))
    check("キャッシュに載せる: 同じサイトの最初に読むファイルだけを拾う", got, sorted([
        "/css/style.css?v=1", "/img/hero.webp", "/img/hero-640.webp", "/img/hero-960.webp", "/favicon.ico",
        "/js/site.js?v=1", "/img/a-640.avif", "/img/a-640.webp"]))
    wf = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    i, j = wf.find("pages deploy site"), wf.find("scripts/cache_warm.py")
    check("キャッシュに載せる: 配信の手順で送り出しの後に動く", 0 < i < j, True)
