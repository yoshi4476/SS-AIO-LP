# -*- coding: utf-8 -*-
"""articles/*.md -> site/{cat}/{slug}/index.html 変換 + sitemap.xml 生成。

使い方:
    python scripts/build.py            # 全記事ビルド + sitemap再生成
    python scripts/build.py <slug>     # 指定記事のみビルド + sitemap再生成

記事Markdownの先頭にYAMLフロントマターが必要:
---
title: 記事タイトル（H1・30文字以内目安）
description: メタディスクリプション（120文字以内）
slug: url-slug
category: aio | seo | meo | ai-marketing
date: 2026-07-27
modified: 2026-07-27
eyecatch: /images/url-slug/eyecatch.png   # 省略可
score: 93        # 品質審査スコア(100点満点)。公開の下限（85点）未満・未記載はビルド対象外(公開不可)
faq:
  - q: 質問文
    a: 回答文（40-60字・本文FAQと完全一致させる）
---
※ ファイル名が _ で始まる記事（例: _sample.md）は下書き扱いでスキップ。
"""
import functools
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote as urlquote, urlparse

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import md2html
import entities  # noqa: E402
import render_check  # noqa: E402
import industry_thumbs  # noqa: E402
import desc_fill as DF  # noqa: E402
import table_charts  # noqa: E402
import noindex  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ARTICLES = ROOT / "articles"
SITE = ROOT / "site"
TEMPLATE = ROOT / "templates" / "article.html"

# ---- ナビゲーション ----
# 別のサイトへ移したとき、ここが直書きだと全ページに存在しないページへの
# リンクが並ぶ。site.config.json に nav / footer_nav があればそれを使い、
# 無ければ下の既定を使う（このサイトの表示は変わらない）。
NAV_DEFAULT = [
    {"label": "AIO・LLMO", "url": "/aio/"},
    {"label": "SEO運用", "url": "/seo/"},
    {"label": "AI集客", "url": "/ai-marketing/"},
    {"label": "業種から探す", "url": "/industry/"},
    {"label": "実装ラボ", "url": "/lab/"},
    {"label": "サービス・料金", "url": "/lp/#service", "cta": "nav_service"},
    {"label": "AI導入補助金", "url": "https://lp.7senses.co.jp/",
     "blank": True},
    {"label": "コーポレートサイト", "url": "https://corp.7senses.co.jp/", "blank": True},
    {"label": "無料ツール", "url": "/tools/", "class": "nav-tool", "cta": "nav_tools"},
    {"label": "無料相談", "url": "/lp/", "class": "nav-cta", "cta": "nav_consult"},
]
FOOTER_NAV_DEFAULT = [
    {"label": "はじめての方へ", "url": "/start/"},
    {"label": "業種から探す", "url": "/industry/"},
    {"label": "実測データ（一次データ）", "url": "/data/"},
    {"label": "業種別のAI調査", "url": "/research/"},
    {"label": "無料資料ダウンロード", "url": "/download/"},
    {"label": "記事一覧", "url": "/blog/"},
    {"label": "用語集", "url": "/glossary/"},
    {"label": "比較表から探す", "url": "/compare/"},
    {"label": "無料ツール一覧", "url": "/tools/"},
    {"label": "Webサイト健康診断（11分野・67項目）", "url": "/tools/site-health/"},
    {"label": "URL診断（サイトの14項目を採点）", "url": "/tools/url-check/"},
    {"label": "AI診断（AIにどう紹介されているか）", "url": "/tools/ai-check/"},
    {"label": "AIO診断（AI検索の対応度・30秒）", "url": "/tools/aio-check/"},
    {"label": "口コミ返信文の作成ツール", "url": "/tools/kuchikomi-henshin/"},
    {"label": "マップ集客の整備度チェック（30秒）", "url": "/tools/meo-check/"},
    {"label": "AIO・LLMO運用", "url": "/aio/"},
    {"label": "SEO運用", "url": "/seo/"},
    {"label": "MEO運用", "url": "/meo/"},
    {"label": "AI集客・活用", "url": "/ai-marketing/"},
    {"label": "運営者情報", "url": "/about/"},
    {"label": "監修者プロフィール", "url": "/author/haraguchi/"},
    {"label": "AI導入補助金サポート", "url": "https://lp.7senses.co.jp/", "blank": True},
    {"label": "コーポレートサイト", "url": "https://corp.7senses.co.jp/", "blank": True},
    {"label": "集客支援サービス", "url": "/lp/"},
    {"label": "ご契約前のよくある質問", "url": "/faq/"},
    {"label": "お問い合わせ", "url": "/contact/"},
    {"label": "編集・訂正ポリシー", "url": "/editorial-policy/"},
    {"label": "プライバシーポリシー", "url": "/privacy/"},
    {"label": "特定商取引法に基づく表記", "url": "/tokushoho/"},
]


CTA_DEFAULT = {
    "cta_copy": "読んで終わりにせず、自社の集客改善につなげませんか？",
    "cta_url": "/lp/",
    "cta_label": "SEO・AIO・LLMO集客支援の無料相談へ",
    "cta_sub": "現状分析レポートを無料でお渡ししています",
}


def _conf():
    p = ROOT / "site.config.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass
    return {}


def _cta():
    c = _conf()
    return {k: c.get(k) or v for k, v in CTA_DEFAULT.items()}


def _nav(key, fallback):
    got = _conf().get(key)
    items = got if isinstance(got, list) and got else fallback
    out = []
    for it in items:
        if it["url"].startswith("/data/") and not _data_public():
            continue
        cls = ' class="' + it["class"] + '"' if it.get("class") else ""
        tgt = ' target="_blank" rel="noopener"' if it.get("blank") else ""
        cta = ' data-cta="' + it["cta"] + '"' if it.get("cta") else ""
        out.append('      <a href="' + it["url"] + '"' + tgt + cls + cta + ">"
                   + it["label"] + "</a>")
    return "\n".join(out)


def credit_html(label, link, url, attrs=""):
    """制作表記の1行。リンクにするのは link（社名）の部分だけで、前後の文言はそのまま文字で出す。
    全ページのフッターに置くリンクの文字に狙う語を入れない（リンクスパムのポリシーへの備え。2026-11-15）"""
    i = label.find(link)
    if i < 0:
        i, link = 0, label
    return (f'{label[:i]}<a href="{url}" target="_blank" rel="noopener"{attrs}>{link}</a>'
            f'{label[i + len(link):]}')


def _footer_credit():
    """フッターの制作・顧問の表記（site.config.json の footer_credit）。

    既定値を持たないのは、書き出した一式で別のサイトを作ったとき、このサイトの関係が
    そのまま載るのを防ぐため。手書きの固定ページを含む全ページへの反映は sync_nav.apply_credit"""
    items = _conf().get("footer_credit") or []
    if not items:
        return ""
    rows = "".join(f"<p>{credit_html(it['label'], it.get('link') or it['label'], it['url'])}</p>" for it in items)
    return f'<div class="footer-credit">{rows}</div>'

# ---- サイト設定 ----
# 別のサイトへ移したときは site.config.json を置けば切り替わる。
# 無ければ下の値を使う（このサイトの出力は変わらない）。
_C = _conf()
SITE_URL = _C.get("site_url") or (
    "https://" + _C["domain"] if _C.get("domain") else "https://ai.7senses.co.jp")
SITE_NAME = _C.get("site_name") or "AI集客ラボ"
ORG_NAME = _C.get("org_name") or "セブンセンシズ株式会社"
# 同名の別法人（東京都目黒区・法人番号9120001168304）が存在する。社名だけでは
# 機械が区別できないため、法人番号と所在地を必ず添えて出す。
# sameAs には法人番号がURLに含まれるページだけを入れる（名前しか載らないページを
# 入れると、別法人との混同を自分から強めることになる）。
ORG_NUMBER = "3120001227825"
ORG_ADDRESS = {"postal": "537-0003", "region": "大阪府", "city": "大阪市東成区",
               "street": "神路1丁目7-4 コンフォートビル901・902"}
ORG_TEL = "06-4305-7547"
# ヘッダーの上の細い帯（電話の行。A案 2026-12-07）。文言はフッターの電話の行と同じにする。
# 生成ページ（記事・一覧）はここから、固定ページは sync_nav.py が同じ形を差し込む
UTILITY_HTML = ('  <div class="utility">\n    <div class="utility-in">\n'
                f'      <p class="utility-tel"><a href="tel:{ORG_TEL.replace("-", "")}" data-cta="tel_header">'
                f'TEL {ORG_TEL}（9:00〜20:00 / 土日祝休）</a></p>\n'
                '    </div>\n  </div>')
ORG_SAME_AS = [
    "https://x.com/sevensensece",   # 会社のXアカウント
    f"https://www.houjin-bangou.nta.go.jp/henkorireki-johoto.html?selHouzinNo={ORG_NUMBER}",
    f"https://alarmbox.jp/companyinfo/entities/{ORG_NUMBER}",
    "https://corp.7senses.co.jp/",
    "https://lp.7senses.co.jp/",
    # 旧サイト（別業者が運用）。同じ会社のものだと示しておく。
    # 示さないと、社名の検索で「別の組織」として評価が分かれる
    "https://www.7senses.co.jp/",
    # Googleマップの店舗情報。サイトと地図の店舗が同じ会社だと機械に伝える（地図検索・AI検索の NAP の一致）
    "https://www.google.com/maps?cid=815053100031552916",
    # 公式 YouTube チャンネル。AI検索での可視性と最も相関するのは YouTube での言及なので、
    # チャンネルとサイトが同じ会社だと機械に伝える
    "https://www.youtube.com/channel/UCOwGCk8A1xgUXMsFwQ5QaMw",
]
ORG_GEO = {"@type": "GeoCoordinates", "latitude": 34.6791137, "longitude": 135.555196}
ORG_MAP = "https://www.google.com/maps?cid=815053100031552916"


def organization():
    """全ページ共通の発行者情報。法人番号まで出して実在を機械的に確認できるようにする"""
    return {
        "@type": "Organization", "name": ORG_NAME, "alternateName": "SEVEN SENSES Inc.",
        "url": SITE_URL, "telephone": ORG_TEL,
        "identifier": {"@type": "PropertyValue", "name": "法人番号",
                       "propertyID": "https://www.houjin-bangou.nta.go.jp/",
                       "value": ORG_NUMBER},
        "address": {"@type": "PostalAddress", "addressCountry": "JP",
                    "postalCode": ORG_ADDRESS["postal"],
                    "addressRegion": ORG_ADDRESS["region"],
                    "addressLocality": ORG_ADDRESS["city"],
                    "streetAddress": ORG_ADDRESS["street"]},
        "sameAs": ORG_SAME_AS,
        "location": {"@type": "Place", "geo": ORG_GEO, "hasMap": ORG_MAP},
        # 専門領域。実体（about）と合わせて「この会社はこの領域の専門」と機械に伝える
        "knowsAbout": entities.KNOWS_ABOUT,
    }
# 著者は実在の個人にする。「編集部」を Person として出すと、検索エンジンにもAIにも
# 「誰が書いたか」が伝わらず、E-E-A-T の Experience / Expertise を主張できない。
# 経歴・実績・連絡先は /author/haraguchi/ に集約し、Schema からそこへ紐づける。
# site.config.json の byline。author_name は別の用途（移行時の置換元）で
# 使っているため、記事の署名はここに分けて持つ。
_B = _C.get("byline") or {}
AUTHOR_NAME = _B.get("name") or "原口 優"
AUTHOR_ROLE = _B.get("role") or "セブンセンシズ株式会社 代表取締役／MEO・AI検索対策の実務歴6年"
AUTHOR_BIO = _B.get("bio") or "AIO・SEO・MEOで累計3,200件以上（うちMEO支援「G-ran」で2,000件以上）の集客支援の実務経験をもとに、AIO・LLMO・SEO・MEOの実践情報を発信しています。"
# 経歴・実績の実体があるページへ。無い人を指すと E-E-A-T の主張が空振りする
AUTHOR_URL = _B.get("url") or f"{SITE_URL}/author/haraguchi/"
# 外部の実在プロフィール。サイトの外でも同じ人物だと機械が結び付けられるようにする
AUTHOR_SAME_AS = _B.get("same_as") or ["https://www.linkedin.com/in/yu-haraguchi", "https://note.com/yu_haraguchi", "https://corp.7senses.co.jp/"]
# author_profile.py が台帳（動画・言及・author.json）から束ねた分があれば、それを使う。
# 固定リストのままだと、YouTube や登壇が増えても記事の Person に反映されない
try:
    _AP = json.loads((ROOT / "data" / "author_profile.json").read_text(encoding="utf-8"))
    if _AP.get("same_as"):
        AUTHOR_SAME_AS = list(dict.fromkeys(list(AUTHOR_SAME_AS) + list(_AP["same_as"])))
except Exception:
    pass

CATEGORIES = {
    "aio": ("AIO・LLMO運用", "cat-aio"),
    "seo": ("SEO運用", "cat-seo"),
    "meo": ("MEO運用", "cat-meo"),
    "ai-marketing": ("AI集客・活用全般", "cat-ai"),
}

# privacy/tokushoho は sitemap に載せない（検索で探されるページではない。2026-12-04 に noindex は外した）
# glossary/ は build_sitemap の生成ページのループが出す（ここにも書くと2回載る）
STATIC_PAGES = ["", "aio/", "seo/", "meo/", "ai-marketing/", "about/", "contact/", "download/", "lp/", "blog/", "tools/", "faq/", "tools/site-health/", "tools/site-health/sample/", "tools/url-check/", "tools/ai-check/", "tools/aio-check/", "tools/kuchikomi-henshin/", "tools/meo-check/", "author/haraguchi/", "start/", "editorial-policy/", "lab/", "data/", "research/"]


def jp_date(iso: str) -> str:
    y, m, d = str(iso).split("-")
    return f"{int(y)}年{int(m)}月{int(d)}日"


def article_site(path: Path):
    """記事のcategoryから、どのサイト向けの記事かを判定する（不明ならNone）"""
    try:
        import sites as sites_mod
        m = re.match(r"^---\s*\n(.*?)\n---", path.read_text(encoding="utf-8-sig"), re.S)
        cat = (yaml.safe_load(m.group(1)) or {}).get("category") if m else None
        return sites_mod.find_category_owner(cat) if cat else None
    except Exception:
        return None


@functools.lru_cache(maxsize=1)
def _chart_site():
    """このビルドが描くサイトの設定（グラフの色 = sites/<id>.json の diagram_colors。無ければ図の既定の色）"""
    import sites as sites_mod
    return sites_mod.load_all().get(sites_mod.primary())


def drop_stale_html(slug: str):
    """当サイトに残っている生成HTMLを消す（他サイトへ移した記事の重複公開を防ぐ）"""
    import shutil
    for cat in CATEGORIES:
        stale = SITE / cat / slug
        if stale.exists():
            shutil.rmtree(stale)
            print(f"REMOVED: 重複公開を解消（当サイトの生成HTMLを削除）: {cat}/{slug}/")


def parse_article(path: Path):
    text = path.read_text(encoding="utf-8-sig")  # BOM付き保存にも耐性
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if not m:
        raise ValueError(f"{path.name}: フロントマターがありません")
    meta = yaml.safe_load(m.group(1))
    for key in ("title", "description", "slug", "category", "date"):
        if key not in meta:
            raise ValueError(f"{path.name}: フロントマター '{key}' が必須です")
    if meta["category"] not in CATEGORIES:
        raise ValueError(f"{path.name}: category は {list(CATEGORIES)} のいずれか")
    meta.setdefault("modified", meta["date"])
    _modified_guard(meta, m.group(2))
    # AI検索の対策の記事は、業種の「◯◯のAIO対策」の画像をファイル名で引いてサムネイルにする（industry_thumbs.py）
    import industry_thumbs
    meta["eyecatch"] = industry_thumbs.apply(meta) or meta.get("eyecatch")
    if not meta["eyecatch"]:
        meta.pop("eyecatch")
    return meta, m.group(2)


# 更新日の実体化: 本文が変わっていないのに modified だけ進んだ記事は、前回の
# dateModified のままにする（日付だけ動かしても評価されず、鮮度の信号が薄まる）。
# 本文のハッシュと、そのときの更新日を data/body_hash.json に持つ
_HASH_FILE = ROOT / "data" / "body_hash.json"
try:
    _HASHES = json.loads(_HASH_FILE.read_text(encoding="utf-8")) if _HASH_FILE.is_file() else {}
except Exception:
    _HASHES = {}


def _modified_guard(meta, body):
    import hashlib
    h = hashlib.md5(re.sub(r"\s+", " ", body).encode("utf-8")).hexdigest()
    rec = _HASHES.get(meta["slug"])
    cur = str(meta["modified"])
    if rec and rec.get("hash") == h and rec.get("modified") and str(rec["modified"]) < cur:
        meta["modified"] = rec["modified"]           # 本文が同じなら日付を進めない
        return
    if not rec or rec.get("hash") != h or str(rec.get("modified", "")) < cur:
        _HASHES[meta["slug"]] = {"hash": h, "modified": cur}


_REVIEWS = None


def how_made(slug):
    """この記事の作り方を開示する一文（誰が・どうやって・どう確かめたか）。

    Google は AI を使った制作そのものではなく、読者が知りたい「どう作ったか」を
    隠すことを問題にする。監修日は台帳の記録から出し、記録の無い日付は書かない
    """
    global _REVIEWS
    if _REVIEWS is None:
        import editorial_review
        _REVIEWS = editorial_review.load()
    r = _REVIEWS.get(slug) or {}
    # 一括登録の日付は「記録した日」で、確認した日ではないため出さない
    when = "" if "一括登録" in (r.get("note") or "") else (r.get("at") or "")[:10]
    return ("制作の流れ: 一次情報と出典を集め、AIツールで下書き → 機械検査18項目と3観点の採点"
            "（85点以上のみ公開・公開後も90点を目指して直す）→ 監修者が事実と表現を確認"
            + (f"（{when}）" if when else "") + "。"
            '<a href="/editorial-policy/">編集・訂正ポリシー</a>')


def save_body_hashes():
    try:
        _HASH_FILE.parent.mkdir(exist_ok=True)
        _HASH_FILE.write_text(json.dumps(_HASHES, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8", newline="\n")
    except Exception as e:
        print(f"WARN: 更新日の台帳を書けません（{str(e)[:40]}）")


def render_toc(toc_tokens) -> str:
    """目次。開閉できる形にし、1列（スマホ・タブレット）では畳んだまま本文の前に置く。
    パソコン（横の欄）では直後の小さな処理で開く。1列で全部を開いて本文の前に出すと、記事の答えが目次の下へ押し出される（2026-10-08）"""
    if not toc_tokens:
        return ""
    items = []
    for t in toc_tokens:  # H2のみ（AIO: Query Fan-Out単位）
        items.append(f'<li><a href="#{t["id"]}">{t["name"]}</a></li>')
    return ('<nav class="toc" aria-label="目次"><details>'
            f'<summary class="toc-title">目次<span class="toc-n">{len(items)}項目</span></summary>'
            f'<ol>{"".join(items)}</ol></details></nav>'
            '<script>if(matchMedia("(min-width: 1100px)").matches)'
            'document.currentScript.previousElementSibling.querySelector("details").open=true</script>')


def howto_steps(body_html):
    """本文から手順を取り出す。「ステップN:」「手順N:」の見出しだけを拾う。

    見出しの文言をそのまま名前にし、直後の段落の先頭文を説明にする。
    手順が3つ未満のものは手順記事ではないので出さない（無理に出すと
    「読む記事」まで HowTo になり、構造の意味が薄れる）。
    """
    out = []
    heads = list(re.finditer(
        r"<h[34][^>]*>\s*(?:ステップ|手順|STEP)\s*(\d+)\s*[:：.、]?\s*(.+?)</h[34]>",
        body_html, re.I | re.S))
    for i, m in enumerate(heads):
        name = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        seg = body_html[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(body_html)]
        p = re.search(r"<p[^>]*>(.*?)</p>", seg, re.S)
        text = re.sub(r"<[^>]+>", "", p.group(1)).strip() if p else ""
        text = re.sub(r"\s+", " ", text)[:300]
        if name:
            out.append({"@type": "HowToStep", "position": i + 1,
                        "name": name, **({"text": text} if text else {})})
    return out if len(out) >= 3 else []


def build_json_ld(meta, url, body_text=""):
    cat_name, _ = CATEGORIES[meta["category"]]
    # 記事が扱う実体を公式の場所へ結ぶ（題名・狙う語→about、本文→mentions）
    about, mentions = entities.about_and_mentions(
        f"{meta.get('title', '')} {meta.get('keyword', '')}", re.sub(r"<[^>]+>", " ", body_text or ""))
    graph = [
        {
            "@type": "BlogPosting",
            "headline": meta["title"],
            "description": meta["description"],
            "mainEntityOfPage": url,
            "image": SITE_URL + meta.get("eyecatch", "/images/ogp-default.png"),
            "datePublished": str(meta["date"]),
            "dateModified": str(meta["modified"]),
            "author": {"@type": "Person", "name": AUTHOR_NAME, "url": AUTHOR_URL,
                       "jobTitle": AUTHOR_ROLE, "sameAs": AUTHOR_SAME_AS,
                       "worksFor": organization()},
            "editor": {"@type": "Person", "name": "原口 優", "jobTitle": "代表取締役",
                       "url": f"{SITE_URL}/author/haraguchi/", "sameAs": AUTHOR_SAME_AS},
            "publisher": organization(),
            "inLanguage": "ja",
            **({"about": about} if about else {}),
            **({"mentions": mentions} if mentions else {}),
        },
        {
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "ホーム", "item": SITE_URL + "/"},
                {"@type": "ListItem", "position": 2, "name": cat_name,
                 "item": f"{SITE_URL}/{meta['category']}/"},
                {"@type": "ListItem", "position": 3, "name": meta["title"], "item": url},
            ],
        },
    ]
    steps = howto_steps(body_text or "")
    if steps:
        graph.append({
            "@type": "HowTo",
            "name": meta["title"],
            "description": meta["description"],
            "inLanguage": "ja",
            "step": steps,
        })
    if meta.get("faq"):
        graph.append({
            "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": f["q"],
                 "acceptedAnswer": {"@type": "Answer", "text": f["a"]}}
                for f in meta["faq"]
            ],
        })
    return json.dumps({"@context": "https://schema.org", "@graph": graph},
                      ensure_ascii=False, indent=1)


def post_tile(meta):
    cat_name, cat_class = CATEGORIES[meta["category"]]
    thumb = ""
    if meta.get("eyecatch"):
        thumb = (f'<span class="thumb"><img src="{industry_thumbs.shown(meta["eyecatch"])}" '
                 f'alt="{meta["title"]}のアイキャッチ画像" width="1200" height="675" loading="lazy"></span>')
    return (f'    <li class="{cat_class}"><a href="/{meta["category"]}/{meta["slug"]}/">{thumb}'
            f'<time datetime="{meta["date"]}">{str(meta["date"]).replace("-", ".")}</time>'
            f'<h3>{meta["title"]}<span class="tag">{cat_name.replace("・活用全般", "").replace("運用", "")}</span></h3></a></li>')


def datasets_box(meta):
    """同じカテゴリの一次データへの枠。AIが引用するのは「そこにしか無い数字」なので、記事から必ず辿れるようにする"""
    if not _data_public():
        return ""
    try:
        import data_intake
        items = [d for d in data_intake.public_all() if meta["category"] in d.get("categories", [])]
        # 先頭の3本だけを出すと、残りの集計がどの記事からもリンクされない（2026-11-30 の監査で3ページが被リンク1本）。
        # 記事ごとに始まりをずらす（slug で決めるので、同じ記事は毎回同じ3本）
        import zlib
        k = zlib.crc32(str(meta.get("slug", "")).encode("utf-8")) % len(items) if items else 0
        items = (items[k:] + items[:k])[:3]
    except Exception:
        return ""
    if not items:
        return ""
    import html as _h
    lis = "".join(f'<li><a href="/data/{d["slug"]}/">{_h.escape(d["title"])}</a>（母数{d["n"]:,}{_h.escape(d["n_unit"])}・{_h.escape(d["period"])}）</li>' for d in items)
    return f'<section class="related datasets"><h2>自社の一次データ</h2><ul>{lis}</ul></section>'


def industry_box(meta, all_metas):
    """同じ業種の記事へつなぐ。手法の軸だけだと、読者は自分の業種の全体像に届かない"""
    try:
        import industry_hub
        return industry_hub.box(meta, all_metas, CATEGORIES)
    except Exception:
        return ""


def related_html(meta, all_metas):
    same = [m for m in all_metas if m["slug"] != meta["slug"] and m["category"] == meta["category"]]
    others = [m for m in all_metas if m["slug"] != meta["slug"] and m["category"] != meta["category"]]
    picks = (same + others)[:3]
    head = industry_box(meta, all_metas) + datasets_box(meta)
    if not picks:
        return head
    tiles = "\n".join(post_tile(m) for m in picks)
    return (head + '<section class="related"><h2>あわせて読みたい関連記事</h2>'
            f'<ul class="post-list">\n{tiles}\n  </ul></section>')


# カテゴリ連動の記事末診断バナー（読者→診断→85点以下は無料相談へ、のリード導線）
DIAG_BANNERS = {
    "meo": ("/tools/meo-check/", "マップ集客の整備度チェック（無料・30秒）", "8つの質問で、Googleマップ集客の整備度を100点満点で採点します。"),
    "aio": ("/tools/aio-check/", "AIO診断（無料・30秒）", "AI検索に引用される準備ができているかを100点満点で採点します。"),
    "seo": ("/tools/url-check/", "サイト無料採点（URL入力だけ）", "AIが入れるか・検索に出るか・読み取れるかを14項目・100点満点で自動チェックします。"),
    "ai-marketing": ("/tools/aio-check/", "AIO診断（無料・30秒）", "AI検索に引用される準備ができているかを100点満点で採点します。"),
}


def insert_mid_cta(content, meta):
    """本文の中盤にCTAを1つ差し込む。

    記事末（本文の9割地点）のCTAだけだと、そこまで到達した読者しか見られない。
    実測では、記事67本からのCTA押下が月2回しか発生していなかった。
    読み終える前に離脱する読者のほうが多いので、途中にも置く。

    差し込む位置はH2の切れ目。段落の途中に入れると読みを断ち切る。
    """
    import re as _re
    heads = [m.start() for m in _re.finditer(r"<h2[ >]", content)]
    if len(heads) < 4:
        return content        # 見出しが少ない記事は末尾だけでよい
    # 2つ目の見出しの区切りの後。記事の半ばでは、そこまで読む前に離脱する読者に届かなかった
    pos = heads[2]
    return content[:pos] + scan_box(meta, "mid") + "\n" + content[pos:]


def _hub_slug(meta):
    try:
        import industry_hub
        return industry_hub.detect(meta.get("title", ""), meta.get("keyword", ""), industry_hub.load()[0]) or ""
    except Exception:
        return ""


def _research_box(meta):
    """業種が分かる記事の末尾に、その業種の調査とチェックリストへの案内を置く。調査が無い記事には、
    チェックリストの受け取りへの案内だけを置く（連絡先を残す入口の無い記事を作らない）"""
    try:
        import industry_ai_sources as IAS
        return "\n" + (IAS.research_box(_hub_slug(meta), str(meta.get("title", ""))) or IAS.checklist_box())
    except Exception:
        return ""


def lp_url(meta):
    """記事の申し込みボタンの行き先。医療・不動産・工務店の記事はその業種の LP へ、ほかは全業種の LP へ"""
    import industry_lp
    return industry_lp.url_for(_hub_slug(meta))


def sticky(meta):
    """スマホの固定ボタン（url, data-cta, 文言）。チェックリストがある業種の記事は、その業種のチェックリストへ。
    業種の記事を読む人は「自社で何を直すか」を探しているので、URLを入れる診断より受け取りやすい"""
    try:
        import industry_ai_sources as IAS
        cl = IAS.RESEARCH_TO_CHECKLIST.get(IAS.HUB_TO_RESEARCH.get(_hub_slug(meta), ""), "")
    except Exception:
        cl = ""
    if cl:
        return f"/download/?ind={cl}", f"article_sticky_checklist_{cl}", "チェックリストを受け取る（無料）"
    # AIO・AI検索の記事を読む人は「AIに自社が出るか」を知りたい。URLを入れる診断より、
    # 地域と業種を選ぶだけの AI診断のほうが答えに直結する（F4・2026-10-04）
    if meta.get("category") in ("aio", "ai-marketing"):
        return "/tools/ai-check/", "article_sticky_ai_check", "AIに御社が出るか無料で確かめる"
    return "/lp/#scan-start", "article_sticky_scan", "自社サイトを30秒で診断する"


# 固定の診断ボタンの B案（site.js が半々で差し替え、ab_result.py が試験ごとに数える）。
# どちらも「何が分かるか」を言う形。約束できない所要時間や結果は書かない
STICKY_AB = {
    "article_sticky_ai_check": ("sticky_ai", "ChatGPTやGeminiに御社が出るか見る（無料）"),
    "article_sticky_scan": ("sticky_scan", "自社サイトの直す所を無料で調べる"),
}


# 本文の相談の箱（原稿の <a class="cta-button" href="/lp/">AI検索対策の無料相談…</a>）の行き先と文言。
# 2026-09〜10 の日本の訪問で、箱の表示は A案228・B案171、押下は両方0だった。同じ時期に記事の最初の章の
# URL の入力欄は表示98に対し送信6で、サイトで一番押されたのも URL診断の実行。相談を決めた人向けの重い誘いを、
# その場で現在地が分かる URL診断への入口に替え、文言は半々で出し分けて数える（ab_result.py が試験名で読む）。
# 記事の入力欄の段（inline_tool_*）に混ぜないよう from は付けない。原稿は書き換えない（2026-11）
BODY_SCAN = {"href": "/tools/url-check/", "cta": "article_body_url_check", "key": "body_scan",
             "a": "御社のサイトを30秒で無料診断する", "b": "AIと検索に読まれているか無料で調べる"}


def body_scan_cta(content):
    """当サイトの LP（/lp/・/lp/<業種>/）へ向かう本文の相談ボタンだけを URL診断の入口にする。
    外のサイト（経理・補助金）へのボタンと、印の付いたボタンはそのまま"""
    t = BODY_SCAN
    return re.sub(r'<a\s+class="cta-button"\s+href="/lp/(?:[a-z-]+/)?">[^<]*無料相談[^<]*</a>',
                  f'<a class="cta-button" href="{t["href"]}" data-cta="{t["cta"]}" data-ab="{t["key"]}"'
                  f' data-ab-b="{t["b"]}">{t["a"]}</a>', content)


def sticky_ab(meta):
    key = STICKY_AB.get(sticky(meta)[1])
    return f' data-ab="{key[0]}" data-ab-b="{key[1]}"' if key else ""


# 記事末の呼びかけ。一律の「プロに相談」は重いので、読んだ人が次に知りたいこと（自社がどう見えているか）に寄せる。
# 結果や期間は約束しない
CTA_COPY_IND = {
    "medical": "患者さんがAIや検索で調べたとき、御院が候補に出ているか一緒に確かめませんか？",
    "fudosan": "物件や売却の相談先を探す人に、御社が見つかっているか一緒に確かめませんか？",
    "koumuten": "家づくり・リフォームの相談先を探す人に、御社が見つかっているか一緒に確かめませんか？",
    "shigyou": "相談先を探す経営者に、御事務所が見つかっているか一緒に確かめませんか？",
}
CTA_COPY_CAT = {
    "aio": "ChatGPTやAI Overviewが御社を出典に選んでいるか、一緒に確かめませんか？",
    "seo": "御社のサイトで、どこを直せば検索に出やすくなるか一緒に整理しませんか？",
    "meo": "地図検索で御社がどう見えているか、一緒に確かめませんか？",
    "ai-marketing": "御社の集客のどこにAIを使うと手間が減るか、一緒に整理しませんか？",
}


# 医療・士業の記事に添える監修の範囲。医師・士業の監修者はいないので、いるように見せず、
# 集客の解説であることと、従うべき公的な決まりの在りかを示す（2026-10-04 運用者の判断）
MHLW_AD = "https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/iryou/kokokukisei/index.html"
SCOPE_NOTE = {
    "medical": ('この記事は医療機関の集客・Web施策の解説で、診療内容の助言ではありません。'
                f'広告の表現は<a href="{MHLW_AD}" target="_blank" rel="noopener">厚生労働省の医療広告規制</a>に従ってください。'),
    "shigyou": ("この記事は士業事務所の集客・Web施策の解説で、法律・税務の判断の助言ではありません。"
                "広告の表現は、所属する士業の会の広告に関する規程を確認してください。"),
}


def scope_note(meta):
    import industry_lp
    t = SCOPE_NOTE.get(industry_lp.BY_HUB.get(_hub_slug(meta)))
    return f'<p class="scope-note">{t}</p>' if t else ""


def cta_copy(meta):
    import industry_lp
    k = industry_lp.BY_HUB.get(_hub_slug(meta))
    return CTA_COPY_IND.get(k) or CTA_COPY_CAT.get(meta.get("category"), "AI検索時代の集客、プロに相談してみませんか？")


def lp_label(meta):
    import industry_lp
    k = industry_lp.BY_HUB.get(_hub_slug(meta))
    if k:
        return f'{industry_lp.LPS[k]["name"]}のSEO・AI検索対策を見る'
    return "SEO・AIO・LLMO集客支援の詳細を見る"


# 記事の業種 → 口コミ返信ツールの業種（選んだ状態で開く）
TOOL_IND = {"clinic": "clinic", "shika": "dental", "seikotsuin": "seikotsu", "inshokuten": "food", "biyou": "beauty"}


def tool_box(meta):
    """口コミ返信ツールへの案内。口コミの話をしている章の終わりに置く（読者が返信に困っている場面）"""
    ind = ""
    try:
        import industry_hub
        inds = industry_hub.load()[0]
        ind = TOOL_IND.get(industry_hub.detect(meta.get("title", ""), meta.get("keyword", ""), inds) or "", "")
    except Exception:
        pass
    q = f"?ind={ind}" if ind else ""
    med = ("病院・歯科・整骨院は、守秘義務と医療広告ガイドラインにふれない書き方にそろえます。"
           if ind in ("clinic", "dental", "seikotsu") else "")
    return ('<aside class="scan-box tool-box" aria-label="口コミ返信文の作成ツール">'
            '<p class="sb-kicker">無料・登録不要</p>'
            '<p class="sb-head">口コミへの返信、文面に迷っていませんか？</p>'
            f'<p class="sb-sub">業種と口コミの種類を選ぶだけで、そのまま使える返信案を3つ作ります。{med}</p>'
            f'<p><a class="btn btn-primary" href="/tools/kuchikomi-henshin/{q}" data-cta="article_tool_kuchikomi">返信案を作る（無料）</a></p>'
            '</aside>')


def insert_tool_box(content, meta):
    """本文で口コミを扱っている記事に、口コミ返信ツールへの案内を1つ置く。
    置くのは、見出しに「口コミ」がある最初の章の終わり（次の見出しの手前）。
    途中の診断（heads[2]）と同じ位置になるときは、その次の見出しの手前にずらす"""
    import re as _re
    plain = _re.sub(r"<[^>]+>", "", content)
    if len(_re.findall(r"口コミ|クチコミ", plain)) < 3:
        return content
    heads = [(m.start(), _re.sub(r"<[^>]+>", "", m.group(1))) for m in _re.finditer(r"<h2[^>]*>(.*?)</h2>", content, _re.S)]
    idx = next((i for i, (_, t) in enumerate(heads) if _re.search(r"口コミ|クチコミ", t)), None)
    if idx is None:
        return content
    nxt = [p for i, (p, t) in enumerate(heads) if i > idx and not _re.search(r"よくある質問|まとめ", t)]
    if len(heads) >= 4 and nxt and nxt[0] == heads[2][0]:
        nxt = nxt[1:]
    if not nxt:
        return content
    pos = nxt[0]
    return content[:pos] + tool_box(meta) + "\n" + content[pos:]


# 最初の章に置く「その場で使える入口」。送り先は URL だけで動くツールに限る
# （AI診断は地域・社名・メールが要り「登録不要」と書けない）。文言は運用者に見せた案のまま
INLINE_TOOL = {"tool": "url_check", "path": "/tools/url-check/",
               "head": "御社のサイト、ChatGPTやGoogleのAIに読まれていますか？",
               "sub": "URLを入れると、AIのクローラーが入れるか・内容を読めるかを無料で確かめられます（登録不要）", "button": "確かめる"}


def inline_tool(meta):
    """記事の最初の章の中に置く URL の入力欄。押すと URL診断がその URL で自動で始まる。

    記事のボタンは別ページへの誘導だけで、9/5〜10/2 の3サイト合計で記事の訪問261に対し押下3・問い合わせ0だった。
    読み始めの位置で、ページを移らずに手を出せる入口を1つ置く。from は記事のパスで、ツール側の計測に引き継ぐ
    """
    t = INLINE_TOOL
    page = f'/{meta["category"]}/{meta["slug"]}/'
    return (f'<aside class="inline-tool" aria-label="AIでの見え方の確認" data-tool="{t["tool"]}">'
            f'<p class="it-head">{t["head"]}</p>'
            f'<p class="it-sub">{t["sub"]}</p>'
            f'<form class="it-form" action="{t["path"]}" method="get">'
            f'<input type="hidden" name="src" value="article_inline">'
            f'<input type="hidden" name="from" value="{page}">'
            f'<input type="url" name="url" required inputmode="url" placeholder="https://" aria-label="ホームページのURL">'
            f'<button type="submit" class="btn btn-primary" data-cta="article_inline_{t["tool"]}">{t["button"]}</button>'
            f'</form></aside>')


def insert_inline_tool(content, meta):
    """最初の見出しの直下の1文結論（最初の段落）の後に、入力欄を1つだけ置く。
    最初の章が FAQ・まとめのとき、見出しの直後が段落でないとき、最初の章に別の案内（口コミ返信ツール等）が
    既に入るときは置かない（同じ章に案内が2つ並ぶと本文が途切れる）"""
    import re as _re
    heads = list(_re.finditer(r"<h2[^>]*>(.*?)</h2>", content, _re.S))
    if not heads or _re.search(r"よくある質問|まとめ", _re.sub(r"<[^>]+>", "", heads[0].group(1))):
        return content
    end = heads[1].start() if len(heads) > 1 else len(content)
    if 'class="scan-box' in content[heads[0].end():end] or 'class="inline-tool' in content:
        return content
    m = _re.match(r"\s*<p[ >].*?</p>", content[heads[0].end():end], _re.S)
    if not m:
        return content
    pos = heads[0].end() + m.end()
    return content[:pos] + "\n" + inline_tool(meta) + content[pos:]


# 記事の業種 → LPの業種欄の選択肢（診断を始めたときに業種が選ばれた状態にする。同業平均にも入る）
LP_INDUSTRY = {"shika": "クリニック・歯科医院", "clinic": "クリニック・歯科医院", "seikotsuin": "クリニック・歯科医院",
               "fudosan": "不動産", "koumuten": "工務店・リフォーム", "reform": "工務店・リフォーム",
               "shigyou": "士業・コンサル", "btob": "BtoB・IT", "biyou": "店舗・飲食・美容", "inshokuten": "店舗・飲食・美容"}
SCAN_HEAD = {"aio": "御社のサイトは、AIの回答に使われる状態ですか？",
             "seo": "御社のサイトは、検索に出る設定になっていますか？",
             "meo": "会社情報（電話番号・所在地）は、AIと検索に読める形ですか？",
             "ai-marketing": "御社のサイトは、AIに読まれていますか？"}


def scan_box(meta, where):
    """記事の中の「URLを入れるだけの30秒診断」。入れるとLPで自動的に診断が始まる。

    記事のボタンは「無料相談」「支援の詳細を見る」と、相談を決めた人向けの重い誘いしか無く、
    記事を見た人のうちボタンを押したのは約9%だった（GA4・2026-09の28日）。読者の多くはまだ調べている段階なので、
    その場で自社の現在地が分かる、軽い入口にする。見出しは記事の業種かテーマに合わせる。
    """
    try:
        import industry_hub
        inds = industry_hub.load()[0]
        slug = industry_hub.detect(meta.get("title", ""), meta.get("keyword", ""), inds)
        name = next((i["name"] for i in inds if i["slug"] == slug), "") if slug else ""
    except Exception:
        slug, name = None, ""
    name = re.sub(r"（.*?）", "", name)
    head = (f"{name}のサイトは、AIと検索に読まれていますか？" if name
            else SCAN_HEAD.get(meta["category"], SCAN_HEAD["aio"]))
    ind = LP_INDUSTRY.get(slug or "", "")
    hidden = f'<input type="hidden" name="ind" value="{ind}">' if ind else ""
    return (f'<aside class="scan-box scan-{where}" aria-label="30秒のサイト診断">'
            f'<p class="sb-kicker">無料・登録不要・30秒</p>'
            f'<p class="sb-head">{head}</p>'
            f'<p class="sb-sub">URLを入れるだけで、AIのクローラーが入れるか・検索に出る設定か・内容を読み取れるかを14項目で測り、その場で点数と直し方を出します。</p>'
            f'<form class="sb-form" action="/lp/" method="get">{hidden}'
            f'<input type="hidden" name="src" value="article_{where}">'
            f'<input type="url" name="check" required inputmode="url" placeholder="https://example.co.jp" aria-label="ホームページのURL">'
            f'<button type="submit" class="btn btn-primary" data-cta="article_{where}_scan">30秒で診断する</button>'
            f'</form>{_alt_entry(meta, where)}</aside>')


def _alt_entry(meta, where):
    """URLを入れる診断の下に、記事の内容に合ったもう1つの入口を置く。
    記事を見た人がボタンを押す割合は5.5%（2026-10 の28日）。URLを入れるのは手間が大きいので、
    地域と業種を選ぶだけの AI診断（メールで結果も残る）か、マップのチェックを並べる"""
    if meta["category"] == "meo":
        return ('<p class="sb-alt">Googleマップの整備度を測るなら '
                f'<a href="/tools/meo-check/" data-cta="article_{where}_meo_quiz">マップ集客の整備度チェック（8問・30秒）</a></p>')
    return ('<p class="sb-alt">AIに「おすすめは？」と聞いたとき、御社が出てくるかを確かめるなら '
            f'<a href="/tools/ai-check/" data-cta="article_{where}_ai_check">AI診断（地域と業種を入れるだけ・無料）</a></p>')


def diag_banner_html(meta):
    # 記事末もURLを入れる診断にする。内容に合ったもう1つの入口は scan_box が付ける
    return scan_box(meta, "bottom")


def prev_next_html(prev_meta, next_meta):
    if not prev_meta and not next_meta:
        return ""
    parts = ['<nav class="prev-next" aria-label="前後の記事">']
    if prev_meta:
        parts.append(f'<a class="pn" href="/{prev_meta["category"]}/{prev_meta["slug"]}/">'
                     f'<span>← 前の記事</span><strong>{prev_meta["title"]}</strong></a>')
    else:
        parts.append('<span class="pn pn-empty" aria-hidden="true"></span>')
    if next_meta:
        parts.append(f'<a class="pn pn-next" href="/{next_meta["category"]}/{next_meta["slug"]}/">'
                     f'<span>次の記事 →</span><strong>{next_meta["title"]}</strong></a>')
    else:
        parts.append('<span class="pn pn-empty" aria-hidden="true"></span>')
    parts.append('</nav>')
    return "".join(parts)


EYECATCH_SMALL_W = 800


def eyecatch_small(src, site=None):
    """冒頭の画像のスマホ用の版（<名前>-800.webp）の場所。無ければ作る。元が無い・小さい・作れないときは None。
    冒頭の画像は横 1600px（中央値 76KB・100KB 超が 56 本）で、スマホには 2 倍以上大きかった（Google の計測で LCP 2.7 秒。2026-11-12）"""
    site = site or SITE
    f = site / str(src).split("?")[0].lstrip("/")
    if not f.is_file() or f.suffix.lower() not in (".webp", ".jpg", ".jpeg", ".png"):
        return None
    small = f.with_name(f"{f.stem}-{EYECATCH_SMALL_W}.webp")
    if not small.is_file() or small.stat().st_mtime < f.stat().st_mtime:
        try:
            from PIL import Image
            im = Image.open(f).convert("RGB")
            if im.width <= EYECATCH_SMALL_W:
                return None
            im = im.resize((EYECATCH_SMALL_W, round(im.height * EYECATCH_SMALL_W / im.width)), Image.LANCZOS)
            im.save(small, "WEBP", quality=74, method=6)
        except Exception as e:
            print(f"WARN: 冒頭の画像の小さい版を作れませんでした（{f.name}: {str(e)[:40]}）")
            return None
    return "/" + small.relative_to(site).as_posix()


def eyecatch_srcset(src, site=None):
    """冒頭の画像の srcset と sizes（先頭に空白つき）。小さい版が無ければ空文字（これまでどおり1枚だけ出す）"""
    small = eyecatch_small(src, site)
    if not small:
        return ""
    try:
        from PIL import Image
        w = Image.open((site or SITE) / str(src).split("?")[0].lstrip("/")).width
    except Exception:
        return ""
    return f' srcset="{small} {EYECATCH_SMALL_W}w, {str(src).split("?")[0]} {w}w" sizes="(max-width: 860px) 100vw, 980px"'


def _video_embed(content, meta):
    """YouTube に上がった記事動画があれば、本文の先頭に埋め込む（VideoObject つき）"""
    try:
        import video_embed
        content = video_embed.prepend(content, meta, click_to_load=True)
    except Exception as e:
        print(f"WARN: 動画の埋め込みを飛ばしました（{str(e)[:40]}）")
    return _topic_box(_glossary_links(content, meta), meta)


_I18N = None


def _html_escape(s):
    import html as _hm
    return _hm.escape(str(s))


def _i18n():
    """訳した要約（data/i18n/<lang>/<slug>.json）。{lang: {slug: {...}}}"""
    global _I18N
    if _I18N is None:
        try:
            import i18n
            import sites as S
            # 指示のある言語だけ。sites/<id>.json に languages が無ければ多言語ページも hreflang も出さない
            langs = i18n.langs_for(S.primary())
            _I18N = {lg: docs for lg, docs in i18n.translated().items() if lg in langs} if langs else {}
        except Exception:
            _I18N = {}
    return _I18N


def _i18n_live():
    """訳のうち、今回公開する記事の分だけ（カテゴリも一致するもの）。

    訳は data/i18n に残り続けるため、止めた記事・カテゴリを移した記事の訳から
    /en/<cat>/<slug>/ を作ると、存在しない日本語ページを指す要約が並ぶ
    """
    if _LIVE is None:
        return _i18n()
    return {lg: {s: d for s, d in docs.items()
                 if s in _LIVE and d.get("category") == _LIVE[s]["category"]}
            for lg, docs in _i18n().items()}


def _hreflang(meta):
    """日本語の記事の head に、訳した要約ページへの hreflang を足す（訳がある言語だけ）"""
    slug, cat = meta.get("slug", ""), meta.get("category", "")
    langs = [lg for lg, d in _i18n_live().items() if slug in d]
    if not langs:
        return ""
    ja = f"{SITE_URL}/{cat}/{slug}/"
    tags = [f'<link rel="alternate" hreflang="ja" href="{ja}">', f'<link rel="alternate" hreflang="x-default" href="{ja}">']
    tags += [f'<link rel="alternate" hreflang="{ {"en": "en", "zh": "zh-Hans", "ko": "ko"}[lg] }" href="{SITE_URL}/{lg}/{cat}/{slug}/">'
             for lg in langs]
    return "\n" + "\n".join(tags)


_TOPIC_GROUPS = None
# 今回の描画で公開する記事 {slug: meta}。テーマの箱・用語集リンク・訳のページは、
# ここに無い記事（観点の足切り・監修待ち・品質NGで止めた記事）を指してはいけない
_LIVE = None


def _set_live(metas):
    """描画する記事の集合を切り替え、それをもとに作ったキャッシュを捨てる。
    止めた記事が出たあとの2回目の描画で、1回目の束ね・用語を使い回さないため"""
    global _LIVE, _TOPIC_GROUPS, _TERMS
    _LIVE = {m["slug"]: m for m in metas}
    _TOPIC_GROUPS = None
    _TERMS = None


def _topic_box(content, meta):
    """記事末に「このテーマの記事」（ピラーへのリンク＋兄弟3本）。相互リンクが機械で揃う"""
    global _TOPIC_GROUPS
    try:
        import topics as TP
        import sites as S
        if _TOPIC_GROUPS is None:
            # /topics/ のページ（build_extra_pages）と同じ記事の集合で束ねる
            _TOPIC_GROUPS = TP.build(S.primary(), list((_LIVE or {}).values()))
        box = TP.box_html(meta, _TOPIC_GROUPS, lambda m: f"/{m['category']}/{m['slug']}/")
        if not box:
            return content
        # FAQ（よくある質問）の直前に置く。無ければ末尾
        i = content.find("<h2")
        j = content.rfind("よくある質問")
        pos = content.rfind("<h2", 0, j) if (j != -1 and i != -1) else -1
        return content[:pos] + box + content[pos:] if pos > 0 else content + box
    except Exception as e:
        print(f"WARN: テーマの箱を飛ばしました（{str(e)[:40]}）")
        return content


_TERMS = None


def _glossary_links(content, meta):
    """定義ブロックの用語を用語集（/glossary/）へリンクする。内部リンクが機械で増える"""
    global _TERMS
    try:
        import glossary as GL
        import sites as S
        if _TERMS is None:
            _TERMS = {r["term"]: r for r in GL.collect(S.primary(), None if _LIVE is None else set(_LIVE))}
        if len(_TERMS) < 10:
            return content
        return GL.link_terms(content, _TERMS, self_slug=meta.get("slug", ""))
    except Exception as e:
        print(f"WARN: 用語集リンクを飛ばしました（{str(e)[:40]}）")
        return content


def build_article(path: Path, template: str, related: str = "", unpublished_urls=None, prevnext: str = "",
                  noindex_page: bool = False):
    meta, body = parse_article(path)
    cat_name, cat_class = CATEGORIES[meta["category"]]
    url = f"{SITE_URL}/{meta['category']}/{meta['slug']}/"
    # 検索から外した記事（noindex）へのリンクは、文を残して記法だけ外す。原稿は noindex.py --unlink で直してあるが、
    # 週次の道具が後から張り直しても、公開するページには出さない（配信の publish.py も同じ関数を通す）
    body = noindex.unlink(body)[0]

    # 変換ルールは md2html に集約（publish.py と共通化し、サイト間で装飾がずれないようにする）。地図・動画の記号は site/_headers の CSP が許せば iframe
    content, toc_tokens = md2html.convert(body, embeds=SITE)

    # 連鎖隔離の防止: 未公開（BLOCKED）記事への内部リンクはテキスト化して404を出さない。
    # 元のMarkdownは変更しないため、リンク先が公開されれば次回ビルドで自動的にリンクへ戻る。
    if unpublished_urls:
        def _unwrap(m):
            if m.group(1).rstrip("/") + "/" in unpublished_urls:
                print(f"INFO: 未公開記事へのリンクをテキスト化: {meta['slug']} → {m.group(1)}"
                      "（リンク先の公開後、再ビルドで自動復活）")
                return m.group(2)
            return m.group(0)
        content = re.sub(r'<a href="(/[^":]+?)"[^>]*>(.*?)</a>', _unwrap, content)

    # 記事のCTAをA/Bテストの対象にする。
    # 記事を見た544件に対しCTAのクリックは38件で、3サイトとも同じ段階で落ちている。
    # どの文言なら押されるかは推測では決まらないため、半々で出し分けて実測する。
    # 文言は記事ごとに書かず、ここで一括して当てる（350箇所を手で直さないため）。
    content = body_scan_cta(content)
    content = re.sub(
        r'(<a\s+class="cta-button"(?![^>]*data-ab))',
        r'\1 data-ab="article_cta" data-ab-b="自社サイトの現状分析を無料でもらう"',
        content)

    # マーカー数チェック（自動生成記事の装飾漏れ検出。基準: 8箇所以上、推奨12-18）
    marker_count = content.count("<strong>") + content.count("<mark>")
    if marker_count < 8:
        QUALITY_ISSUES.setdefault(meta["slug"], []).append(
            f"マーカー不足（強調{marker_count}箇所・基準8以上）")
        print(f"WARN: マーカー不足: {meta['slug']} は強調が{marker_count}箇所"
              f"（基準8箇所以上・推奨12-18箇所。**太字** か ==マーカー== を追加すること）")

    # リード導線チェック。読んで納得した人の行き先が無いと、記事はそこで終わる。
    # 実際、コーポレートは88本中75本に行き先が無く、記事からの反応がゼロだった。
    # 自己診断・サイト診断・問い合わせのどれか1つは必ず本文に置く。
    if not re.search(r"/diagnosis/|/tools/|/site-audit/|#diagnosis|/contact|/lp/", content):
        QUALITY_ISSUES.setdefault(meta["slug"], []).append("リード導線なし")
        print(f"WARN: リード導線なし: {meta['slug']} には無料診断・問い合わせのリンクが"
              f"ありません（python scripts/tool_links.py --write で入ります）")

    # CTAの本数。CLAUDE.md は「最低2箇所」と決めているのに検査が無く、
    # 公開136本のうち59本（43%）が2箇所未満だった（2026-09-23 実測）。
    # 別工程の採点でも、デザイン観点が11本中11本で足切りになった主因がこれ。
    # 読み終えた人の行き先が1つしか無い記事は、そこで離脱する
    n_cta = content.count("cta-button")
    if n_cta < 2:
        QUALITY_ISSUES.setdefault(meta["slug"], []).append(
            f"CTAが{n_cta}箇所（基準2箇所以上）")
        print(f"WARN: CTA不足: {meta['slug']} は{n_cta}箇所"
              f"（基準2箇所以上。python scripts/tool_links.py --write で入ります）")

    # 文字数チェック（タグ・空白を除いた実文字数で判定）
    # 基準は depth で変わる。全記事を同じ長さに揃えると、それ自体が量産の指紋になる。
    # 一律5,000字で見ていたため、手順や定義だけの quick 記事を誤って警告していた。
    plain = re.sub(r"<[^>]+>", "", content)
    plain = re.sub(r"\s", "", plain)
    need = {"quick": 3000, "standard": 5000, "deep": 8000}.get(
        str(meta.get("depth") or "standard"), 5000)
    if len(plain) < need:
        QUALITY_ISSUES.setdefault(meta["slug"], []).append(
            f"文字数不足（{len(plain):,}字・基準{need:,}字）")
        print(f"WARN: 文字数不足: {meta['slug']} は本文{len(plain):,}字"
              f"（depth: {meta.get('depth') or 'standard'} の基準{need:,}字以上。"
              f"セクション追加・実務情報の深掘りで増強すること）")

    # タグの対応チェック。数が合っていても入れ子が壊れていれば見つからないため、
    # 開始タグを積んで照合する。生成の作業タグ（</content> など）が原稿の末尾に
    # 残っていたことがあり、そのまま公開HTMLに出ていた。
    _VOID = {"br", "img", "hr", "input", "meta", "link", "source", "col",
             "area", "base", "embed", "wbr", "track", "param"}
    _src = re.sub(r"```.*?```", "", content, flags=re.S)
    _stack, _bad = [], []
    for _m in re.finditer(r"<(/?)([a-zA-Z][a-zA-Z0-9]*)([^>]*?)(/?)>", _src):
        _close, _name, _self = _m.group(1), _m.group(2).lower(), _m.group(4)
        if _name in _VOID or _self:
            continue
        if not _close:
            _stack.append(_name)
        elif _stack and _stack[-1] == _name:
            _stack.pop()
        elif _name in _stack:
            while _stack and _stack[-1] != _name:
                _bad.append(f"<{_stack.pop()}> が閉じられていない")
            _stack.pop()
        else:
            _bad.append(f"</{_name}> に対応する開始タグが無い")
    _bad += [f"<{t}> が閉じられていない" for t in _stack]
    for _b in _bad[:4]:
        print(f"WARN: タグの対応が取れていない: {meta['slug']} → {_b}")

    # 画像実在チェック（生成漏れ・パスtypoの検出。生成: python scripts/make_images.py <slug>）
    if meta.get("eyecatch") and not (SITE / meta["eyecatch"].lstrip("/")).exists():
        print(f"WARN: アイキャッチ未生成: {meta['slug']} → {meta['eyecatch']}")
    for src in sorted(set(re.findall(r'<img src="(/images/[^"]+)"', content))):
        if not (SITE / src.lstrip("/")).exists():
            print(f"WARN: 本文画像が存在しない: {meta['slug']} → {src}")
    # 図解の宣言（描かれなかった図・型ごとの項目数・bars の数字が本文に無い・新しい記事の型の重なりと置き忘れ）。
    # 描く側（make_diagram）と同じ判定を使う。以前は flow の項目数だけを見ていて、
    # 他の型の上限や描かれなかった図は素通りした（flow の6個目以降が黙って切られた不具合の続き）
    import make_diagram as _MD
    for _p in _MD.article_problems(meta, body, SITE, meta["slug"]):
        if f"図解: {_p}" not in QUALITY_ISSUES.get(meta["slug"], []):
            QUALITY_ISSUES.setdefault(meta["slug"], []).append(f"図解: {_p}")
            _hint = f"（python scripts/make_images.py {meta['slug']}）" if _p.startswith("画像がありません") else ""
            print(f"WARN: 図解: {meta['slug']} → {_p}{_hint}")

    eyecatch = ""
    if meta.get("eyecatch"):
        # アイキャッチは最初に見える最大の要素（LCP）。優先して読む
        _src = industry_thumbs.shown(meta["eyecatch"])
        eyecatch = (f'<figure class="article-eyecatch"><img src="{_src}"{eyecatch_srcset(_src)} '
                    f'alt="{meta["title"]}" width="1200" height="675" fetchpriority="high" decoding="async"></figure>')
    # 本文の画像は画面に入るまで読まない（モバイルで1.5MB超を先に運んでいた）
    content = re.sub(r'<img src="(/images/[^"]+)"(?![^>]*\bloading=)', r'<img src="\1" loading="lazy" decoding="async"', content)

    html = template
    replacements = {
        "{{TITLE}}": meta["title"],
        "{{TITLE_SHORT}}": meta["title"][:22],
        "{{DESCRIPTION}}": meta["description"],
        "{{CANONICAL}}": url,
        "{{OG_IMAGE}}": SITE_URL + meta.get("eyecatch", "/images/ogp-default.png"),
        "{{SITE_NAME}}": SITE_NAME,
        "{{NAV}}": _nav("nav", NAV_DEFAULT),
        "{{UTILITY}}": UTILITY_HTML,
        "{{FOOTER_NAV}}": _nav("footer_nav", FOOTER_NAV_DEFAULT),
        "{{FOOTER_CREDIT}}": _footer_credit(),
        "{{CAT_NAME}}": cat_name,
        "{{CAT_SLUG}}": meta["category"],
        "{{CAT_CLASS}}": cat_class,
        "{{DATE_PUB}}": str(meta["date"]),
        "{{DATE_MOD}}": str(meta["modified"]),
        "{{DATE_PUB_JP}}": jp_date(meta["date"]),
        "{{DATE_MOD_JP}}": jp_date(meta["modified"]),
        "{{AUTHOR_NAME}}": AUTHOR_NAME,
        "{{AUTHOR_ROLE}}": AUTHOR_ROLE,
        "{{AUTHOR_BIO}}": AUTHOR_BIO,
        "{{HOW_MADE}}": how_made(meta["slug"]),
        "{{JSON_LD}}": build_json_ld(meta, url, content),
        "{{TOC}}": render_toc(toc_tokens),
        "{{EYECATCH}}": eyecatch,
        # 表の数字を同じ数字の横棒グラフにして表の直後に添える（1記事2つまで・検算を通ったものだけ）。
        # 本文の検査（字数・強調・タグ）と構造化データは表だけの本文で済ませ、グラフの文字を数えない
        "{{CONTENT}}": table_charts.add_to_html(
            insert_mid_cta(insert_inline_tool(insert_tool_box(_video_embed(content, meta), meta), meta), meta),
            _chart_site()) + _research_box(meta),
        "{{LP_URL}}": lp_url(meta),
        "{{LP_LABEL}}": lp_label(meta),
        "{{CTA_COPY}}": cta_copy(meta),
        "{{SCOPE_NOTE}}": scope_note(meta),
        **dict(zip(("{{STICKY_URL}}", "{{STICKY_CTA}}", "{{STICKY_LABEL}}"), sticky(meta))),
        "{{STICKY_AB}}": sticky_ab(meta),
        "{{RELATED}}": related,
        "{{DIAG_BANNER}}": diag_banner_html(meta),
        "{{PREVNEXT}}": prevnext,
        "{{TITLE_ENC}}": urlquote(meta["title"]),
        "{{URL_ENC}}": urlquote(url, safe=""),
    }
    for k, v in replacements.items():
        html = html.replace(k, v)
    # 訳した要約ページへの hreflang は head の末尾に置く（JSON-LD の中に入れると parse が壊れる。
    # 実測: 1記事の JSON-LD が「Extra data」で壊れた）
    alt = "" if noindex_page else _hreflang(meta)
    if alt:
        html = html.replace("</head>", alt + "\n</head>", 1)
    if noindex_page:
        # 検索から外した記事: ページは残し（URL を 404 にしない）、head だけ noindex,follow にする
        html = noindex.set_robots(html)

    out = SITE / meta["category"] / meta["slug"] / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return meta, url


LISTING_RE = re.compile(
    r'(<!-- (?:新着)?記事リスト:.*?-->\s*<ul class="post-list[^"]*">).*?(</ul>)', re.S)


def sync_listings(all_metas):
    """トップの新着とカテゴリ一覧の記事リストを自動同期（手動追記を廃止し書き忘れをゼロに）"""
    newest = sorted(all_metas, key=lambda m: (str(m["date"]), m["slug"]), reverse=True)

    def replace(page: Path, metas, label, tile=None):
        if not page.exists():
            return
        html = page.read_text(encoding="utf-8-sig")
        tiles = "\n".join(tile(m, i == 0) if tile else post_tile(m) for i, m in enumerate(metas))
        new_html, n = LISTING_RE.subn(lambda mt: f"{mt.group(1)}\n{tiles}\n  {mt.group(2)}", html)
        if n and new_html != html:
            page.write_text(new_html, encoding="utf-8")
            print(f"SYNC: {label} の記事リストを自動更新（{len(metas)}件）")

    replace(SITE / "index.html", newest[:6], "トップ新着", home_tile)
    for cat in CATEGORIES:
        cat_metas = [m for m in newest if m["category"] == cat]
        replace(SITE / cat / "index.html", cat_metas, f"カテゴリ {cat}")


def sync_home_research():
    """トップの「AIは何を出典に答えているか」の区画（<!-- research:home --> の間）を、業種別の調査の集計から作り直す。
    グラフの数字を手で書くと、調査を足したり聞き直したりしたときに /research/ と食い違う"""
    import industry_ai_sources as IAS
    page = SITE / "index.html"
    if not page.is_file():
        return
    html = page.read_text(encoding="utf-8")
    new = IAS.sync_home(html)
    if new != html:
        page.write_text(new, encoding="utf-8", newline="\n")
        print("SYNC: トップの業種別の調査の図を集計から作り直しました")


# 記事ごとの品質不合格。印字するだけでは公開を止められないため、ここに集める。
# 「まだ公開していない記事」だけを止める（公開済みを取り下げると順位を失う）
QUALITY_ISSUES = {}
PUBLISHED_LEDGER = ROOT / "data" / "published.json"


def _ledger(text):
    """台帳の中身（slug の配列）を集合にする。形が違えば None"""
    import json
    try:
        d = json.loads(text)
    except ValueError:
        return None
    return set(d) if isinstance(d, list) and all(isinstance(s, str) for s in d) else None


def published_slugs():
    """これまでに公開した記事。初回は空を返さず、今ある記事で台帳を作る。

    読めない台帳を「初回」と同じ None にしていたため、壊れた回は新しい記事の門（量産の指紋・監修の記録・品質の警告）が
    全部外れ、最後の save_published がその回の記事だけで台帳を上書きしていた（2026-10-20 の点検）。
    壊れていれば git の HEAD の台帳で続け、それも読めなければビルドを止める（全記事を新しい記事として扱うと、
    公開中の記事が警告1つで取り下げられる）"""
    import subprocess
    here = PUBLISHED_LEDGER.is_file()
    if here:
        got = _ledger(PUBLISHED_LEDGER.read_text(encoding="utf-8", errors="replace"))
        if got is not None:
            return got
    try:
        rel = PUBLISHED_LEDGER.relative_to(ROOT).as_posix()
        r = subprocess.run(["git", "-C", str(ROOT), "show", f"HEAD:{rel}"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        got = _ledger(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError):
        rel, got = PUBLISHED_LEDGER.name, None
    if not here and got is None:
        return None                  # 台帳が無く、git にも無い＝初回。今回は何も止めない
    if got is None:
        raise SystemExit(f"要対応: 公開台帳 {rel} が読めず、git の HEAD の台帳も読めません。どの記事が新しいか決まらないため"
                         "ビルドを止めます（台帳を直すか、git checkout HEAD -- data/published.json で戻してください）")
    print(f"要対応: 公開台帳 {rel} が{'読めない' if here else '見つからない'}ため、git の HEAD の台帳（{len(got)}本）で"
          "続けます。台帳の中身を確かめてください")
    return got


def save_published(slugs):
    import json
    PUBLISHED_LEDGER.parent.mkdir(parents=True, exist_ok=True)
    PUBLISHED_LEDGER.write_text(
        json.dumps(sorted(slugs), ensure_ascii=False, indent=1),
        encoding="utf-8", newline="\n")


def title_has_keyword(title, kw):
    """狙う語がタイトルに入っているか。助詞と記号の違いは同じ語とみなす。

    実測（2026-09-23）で、記事全体が「AIかんたん集客」で書かれているのに
    タイトルだけ「AI集客とは？」の記事があり、表示88回を取りこぼしていた。
    検索結果に出るのはタイトルなので、ここが外れると順位があっても選ばれない。
    """
    if not kw:
        return True
    # 自然文の狙う語（AI検索でそのまま聞かれる形）は、タイトルに丸ごと入れない。
    # 「大阪でmeoとaioの両方を支援してくれる会社を教えてください。」のような語を
    # タイトルに要求すると、読みにくい見出しを強いることになる
    import re as _re
    if (_re.search(r"[？?。]$|教えて|ですか|ください|したい|おすすめの", kw)
            or (len(kw) >= 14 and " " not in kw and "　" not in kw)):
        return True
    drop = "\u3000・･／/（）()｜|【】[]「」、。,.-‐－—ー_ のをにはがともへやかでるな？?！!"
    def norm(s):
        return re.sub(r"\s", "", s.lower().translate({ord(c): None for c in drop}))
    lt, nt, nk = title.lower(), norm(title), norm(kw)
    parts = [w for w in re.split(r"[\s\u3000]+", kw) if len(w) >= 2]
    if any(w.lower() in lt for w in parts):
        return True
    if nk and nk in nt:
        return True
    toks = [x for x in re.split(r"[\s\u3000]+", kw) if len(x) >= 2]
    if not toks:
        return True
    return sum(1 for x in toks if norm(x) in nt) / len(toks) >= 0.7


def quality_checks(all_metas):
    """第6章 SEO実装詳細の機械検査: メタ品質 + カニバリ(タイトル類似80%)ゲート"""
    import difflib
    warns = []
    for m in all_metas:
        # 図解の項目数（flow の6個目以降が黙って切られた件）は、全部の型について build_article が
        # make_diagram.article_problems で見る（公開前の記事は止まる）。ここで二重に数えない
        tl = len(m["title"])
        if not 15 <= tl <= 45:
            warns.append(f"タイトル字数NG: {m['slug']} = {tl}字（基準15〜45字）")
        # 下限は100字。60字で通していたら Bing Webmaster Tools に「短すぎる」と54ページ指摘された（2026-10-05）
        dl = len(str(m["description"]))
        if not DF.MIN <= dl <= DF.GATE_MAX:
            warns.append(f"メタ記述字数NG: {m['slug']} = {dl}字（基準{DF.MIN}〜{DF.GATE_MAX}字）")
    for i in range(len(all_metas)):
        for j in range(i + 1, len(all_metas)):
            r = difflib.SequenceMatcher(None, all_metas[i]["title"], all_metas[j]["title"]).ratio()
            if r >= 0.8:
                warns.append(f"カニバリ疑い: タイトル類似{r:.0%} {all_metas[i]['slug']} ↔ {all_metas[j]['slug']}"
                             "（80%ゲート。タイトル/切り口を差別化するか統合を検討）")

    # 狙う語の重複。タイトル類似だけでは通り抜ける（実際、タイトルは似ていないのに
    # 同じ語を狙って51語・表示484回・クリック0になった記事があった）。
    # 「aio 診断」と「aio診断」は検索エンジンには同じに見えるので、表記ゆれを吸収して比べる。
    import re as _re
    _n = lambda s: _re.sub(r"[\s　・|｜:：\-—?？!！。、,.／/（）()【】\[\]]", "", str(s)).lower()
    bykw = {}
    for m in all_metas:
        k = _n(m.get("keyword", ""))
        if k:
            bykw.setdefault(k, []).append(m["slug"])
    for k, slugs in bykw.items():
        if len(slugs) > 1:
            warns.append(f"カニバリ: 同じ狙う語を{len(slugs)}記事が持っている「{k}」 → "
                         + " / ".join(slugs) + "（1語1記事。統合するか語をずらす）")
    return warns


LINK_WHITELIST = {"/api/lead"}


def sync_data_pages():
    """公開中の一次データのページ（site/data/<slug>/index.html）を、data/datasets の元データから描き直す。

    2026-12-07: 週次（data_auto）が新しい数字でページを書いた後、同じ時間に組み立て直した別の工程と
    同じページで衝突し、自動の解き方が本番側を残した。元データと CSV は新しく、ページだけ11/30の数字のまま
    公開されていた（門「一次データの全ページで値と単位が元データどおり」で発覚）。組み立てのたびに描き直す。
    まだ無いページは作らない（新しく出すのは data_intake の仕事で、一次情報の登録と一覧の更新が伴う）。
    """
    import data_intake as DI
    n = 0
    for ds in DI.public_all():
        p = SITE / "data" / ds["slug"] / "index.html"
        if not p.is_file():
            continue
        new = DI.page_html(ds)
        if new != p.read_text(encoding="utf-8"):
            p.write_text(new, encoding="utf-8", newline="\n")
            n += 1
    return n


def stamp_assets():
    """CSS/JSのURLに内容ハッシュを付ける（キャッシュ事故の防止）

    _headers で /css/* に7日のキャッシュを指定しているため、URLが同じままだと
    「新しいHTML × 古いCSS」の組み合わせになり、レイアウトが崩れたまま表示される。
    中身が変わったときだけURLが変わるようにして、更新を確実に届ける。
    """
    import hashlib
    ver = {}
    # css/ は全部（lp-v2.css が「?v=3」の固定番号で、トップのヒーローを直しても7日間古い見た目のままだった）
    rels = sorted(f"css/{p.name}" for p in (SITE / "css").glob("*.css")) + ["js/site.js"]
    for rel in rels:
        f = SITE / rel
        if f.exists():
            # 改行コードをそろえてから測る。Windows の作業コピー（CRLF）と CI（LF）で版番号が変わり、
            # 中身が同じでも全ページ（300本超）に差分と衝突が出ていた
            ver[rel] = hashlib.md5(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:8]
    if not ver:
        return 0
    n = 0
    for p in SITE.rglob("*.html"):
        t = p.read_text(encoding="utf-8")
        new = t
        for rel, h in ver.items():
            new = re.sub(rf'(["\'])/{re.escape(rel)}(\?v=[0-9a-f]+)?(["\'])',
                         rf'\g<1>/{rel}?v={h}\g<3>', new)
        if new != t:
            p.write_text(new, encoding="utf-8", newline="")
            n += 1
    if n:
        print(f"ASSET: CSS/JSのURLにハッシュを付与（{n}ファイル更新 / "
              + " ".join(f"{k}={v}" for k, v in ver.items()) + "）")
    return n


def link_check():
    """内部リンクの存在検証（404ゼロ保証）"""
    warns = []
    for p in SITE.rglob("*.html"):
        t = p.read_text(encoding="utf-8")
        for href in sorted(set(re.findall(r'href="(/[^"#?]*)"', t))):
            if href in LINK_WHITELIST or href == "/":
                continue
            name = href.rstrip("/").rsplit("/", 1)[-1]
            target = SITE / href.lstrip("/") if "." in name else SITE / href.strip("/") / "index.html"
            if not target.exists():
                warns.append(f"リンク切れ: {p.relative_to(SITE)} → {href}")
    return warns


def prefix_link_check():
    """他サイト（/blog/<slug>/ で配信する社）の原稿に、カテゴリ形式の内部リンクが無いか。

    上の link_check は当サイトの出力しか見ないため、配信先で404になるリンクが素通りしていた
    （実際に81本が /hojokin/ や /keiri-bpo/ の形で入っていた）
    """
    import sites as sites_mod
    warns = []
    for p in sorted(ARTICLES.glob("*.md")):
        src = article_site(p)
        pre = (sites_mod.load_all().get(src) or {}).get("url_prefix") if src else None
        if not pre:
            continue
        t = p.read_text(encoding="utf-8")
        for seg, slug in re.findall(r"\]\(/([a-z0-9-]+)/([a-z0-9-]+)/?(?:#[^)\s]*)?\)", t):
            if seg != pre.strip("/") and sites_mod.find_category_owner(seg) == src:
                warns.append(f"配信先で404: {p.stem} → /{seg}/{slug}/（{pre}/{slug}/ に直す）")
    return warns


def build_feed(article_entries):
    from xml.sax.saxutils import escape
    items = sorted(article_entries, key=lambda e: str(e[0]["modified"]), reverse=True)[:20]
    today = date.today().isoformat()
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<feed xmlns="http://www.w3.org/2005/Atom">',
             f"  <title>{escape(SITE_NAME)}</title>",
             f'  <link href="{SITE_URL}/"/>',
             f'  <link rel="self" href="{SITE_URL}/feed.xml"/>',
             f"  <id>{SITE_URL}/</id>",
             f"  <updated>{today}T00:00:00+09:00</updated>",
             f"  <author><name>{escape(ORG_NAME)}</name></author>"]
    for meta, url in items:
        parts += ["  <entry>",
                  f"    <title>{escape(meta['title'])}</title>",
                  f'    <link href="{url}"/>',
                  f"    <id>{url}</id>",
                  f"    <updated>{meta['modified']}T00:00:00+09:00</updated>",
                  f"    <summary>{escape(meta['description'])}</summary>",
                  "  </entry>"]
    parts.append("</feed>")
    (SITE / "feed.xml").write_text("\n".join(parts) + "\n", encoding="utf-8")


def _data_public():
    try:
        import data_intake
        return data_intake.PUBLIC
    except Exception:
        return True


def ensure_og():
    """全ページの OGP をそろえる。固定ページ（会社概要・問い合わせ等）はHTMLを直書きしており、
    og:description・og:image が無いページや、問い合わせのように OGP が1つも無いページがあった
    （Ahrefs 2026-09-29: OGPが不完全169）。足すのはページ内の title・説明・canonical からだけ"""
    import html as _h
    n = 0
    for f in SITE.rglob("*.html"):
        h = f.read_text(encoding="utf-8", errors="replace")
        if "</head>" not in h or 'content="noindex' in h:
            continue
        t = re.search(r"<title>(.*?)</title>", h, re.S)
        d = re.search(r'<meta name="description" content="([^"]*)"', h)
        c = re.search(r'<link rel="canonical" href="([^"]+)"', h)
        add = []

        def has(p):
            return f'property="{p}"' in h or f'name="{p}"' in h
        if t and not has("og:title"):
            add.append(f'<meta property="og:title" content="{_h.escape(_h.unescape(t.group(1).strip()))}">')
        if d and not has("og:description"):
            add.append(f'<meta property="og:description" content="{d.group(1)}">')
        if c and not has("og:url"):
            add.append(f'<meta property="og:url" content="{c.group(1)}">')
        if not has("og:type"):
            add.append('<meta property="og:type" content="website">')
        if not has("og:site_name"):
            add.append(f'<meta property="og:site_name" content="{SITE_NAME}">')
        if not has("og:locale"):
            add.append('<meta property="og:locale" content="ja_JP">')
        if not has("og:image"):
            add.append(f'<meta property="og:image" content="{SITE_URL}/images/ogp-default.png">')
        if not has("twitter:card"):
            add.append('<meta name="twitter:card" content="summary_large_image">')
        if add:
            f.write_text(h.replace("</head>", "\n".join(add) + "\n</head>", 1), encoding="utf-8", newline="\n")
            n += 1
    if n:
        print(f"OGP: {n}ページに足りないタグを足しました")


def hide_data_pages():
    """一次データを非公開にしている間（data_intake.PUBLIC=False）、ページを消し、
    サイト中の /data/ へのリンクをテキストに変える。固定ページ・ハブ・記事のどこに書かれていても
    404 にしないため、個別に直さず出力の最後でまとめて外す。reco.json はフォームが読むので残す。
    公開している間も、母数の足りない集計（data_intake.hidden_slugs）は同じように外す"""
    import shutil
    d = SITE / "data"
    if _data_public():
        import data_intake
        hide = sorted(data_intake.hidden_slugs())
        no_index = not (d / "index.html").is_file()    # 一覧は data_page.py が週次で作る。作られるまでは一覧へのリンクも外す
        if not hide and not no_index:
            return
        for s in hide:
            if (d / s).is_dir():
                shutil.rmtree(d / s)
        alt = "|".join([re.escape(s) + "/" for s in hide] + (["(?=[\"#?)])"] if no_index else []))
        llms = SITE / "llms.txt"
        if llms.is_file():
            t = llms.read_text(encoding="utf-8")
            u = "\n".join(l for l in t.split("\n") if not re.search(rf"/data/(?:{alt})", l))
            if u != t:
                llms.write_text(u, encoding="utf-8", newline="\n")
        link = re.compile(rf'<a\s[^>]*href="(?:https://ai\.7senses\.co\.jp)?/data/(?:{alt})[^"]*"[^>]*>(.*?)</a>', re.S)
    else:
        for p in (d.iterdir() if d.is_dir() else []):
            if p.is_dir():
                shutil.rmtree(p)
            elif p.name != "reco.json":
                p.unlink()
        llms = SITE / "llms.txt"
        if llms.is_file():
            t = llms.read_text(encoding="utf-8")
            u = re.sub(r"\n## 一次データ[^\n]*\n(?:(?!## )[^\n]*\n?)*", "\n", t)
            u = "\n".join(l for l in u.split("\n") if f"{SITE_URL}/data/" not in l)
            if u != t:
                llms.write_text(u, encoding="utf-8", newline="\n")
        link = re.compile(r'<a\s[^>]*href="(?:https://ai\.7senses\.co\.jp)?/data/(?!reco\.json)[^"]*"[^>]*>(.*?)</a>', re.S)
    n = 0
    for f in SITE.rglob("*.html"):
        h = f.read_text(encoding="utf-8")
        u = link.sub(r"\1", h)
        if u != h:
            f.write_text(u, encoding="utf-8", newline="\n")
            n += 1
    if n:
        print(f"一次データ非公開: {n}ページの /data/ へのリンクをテキストにしました")


def build_sitemap(article_entries):
    today = date.today().isoformat()
    import search_preview as SP
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', SP.urlset_open()]
    for p in STATIC_PAGES:
        # 一次データを非公開にしている間は /data/ が無い。載せたままだと sitemap に404が出る（Ahrefs 2026-09-29）
        # 一覧（data_page.py が週次で作る）がまだ無い間も載せない
        if p == "data/" and (not _data_public() or not (SITE / "data" / "index.html").is_file()):
            continue
        lines.append(f"  <url><loc>{SITE_URL}/{p}</loc><lastmod>{today}</lastmod></url>")
    # 一次データのページ（data_intake.py が作る）。固定の一覧に無くても拾う
    for d in sorted((SITE / "data").glob("*/index.html")):
        lines.append(f"  <url><loc>{SITE_URL}/data/{d.parent.name}/</loc><lastmod>{today}</lastmod></url>")
    # 業種ハブ（industry_hub.py が作る）
    for d in sorted((SITE / "industry").glob("*/index.html")):
        lines.append(f"  <url><loc>{SITE_URL}/industry/{d.parent.name}/</loc><lastmod>{today}</lastmod></url>")
        if (d.parent / "faq" / "index.html").is_file():      # 業種×よくある質問
            lines.append(f"  <url><loc>{SITE_URL}/industry/{d.parent.name}/faq/</loc><lastmod>{today}</lastmod></url>")
    if (SITE / "industry" / "index.html").is_file():
        lines.append(f"  <url><loc>{SITE_URL}/industry/</loc><lastmod>{today}</lastmod></url>")
    # 業種別の調査レポート（industry_ai_sources.py の集計から作る）
    for d in sorted((SITE / "research").glob("*/index.html")):
        lines.append(f"  <url><loc>{SITE_URL}/research/{d.parent.name}/</loc><lastmod>{today}</lastmod></url>")
        if (d.parent / "questions" / "index.html").is_file():      # 調査の質問集
            lines.append(f"  <url><loc>{SITE_URL}/research/{d.parent.name}/questions/</loc><lastmod>{today}</lastmod></url>")
    # 業種別の LP（industry_lp.py が作る）
    for d in sorted((SITE / "lp").glob("*/index.html")):
        lines.append(f"  <url><loc>{SITE_URL}/lp/{d.parent.name}/</loc><lastmod>{today}</lastmod></url>")
    # 用語集・比較表（build_extra_pages が作る）
    for top in ("glossary", "compare", "topics", "area"):
        if (SITE / top / "index.html").is_file():
            lines.append(f"  <url><loc>{SITE_URL}/{top}/</loc><lastmod>{today}</lastmod></url>")
        for d in sorted((SITE / top).glob("*/index.html")):
            lines.append(f"  <url><loc>{SITE_URL}/{top}/{d.parent.name}/</loc><lastmod>{today}</lastmod></url>")
    # 多言語の要約ページ（/en/ /zh/ /ko/）
    for lg in ("en", "zh", "ko"):
        if (SITE / lg / "index.html").is_file():
            lines.append(f"  <url><loc>{SITE_URL}/{lg}/</loc><lastmod>{today}</lastmod></url>")
        for d in sorted((SITE / lg).glob("*/*/index.html")):
            lines.append(f"  <url><loc>{SITE_URL}/{lg}/{d.parent.parent.name}/{d.parent.name}/</loc><lastmod>{today}</lastmod></url>")
    # 記事の画像（アイキャッチ・図解）と埋め込んだ動画も載せる。描いたページから拾うので、
    # 止めた記事・消えた画像・埋め込みの無い動画は載らない
    def exists(p):
        return (SITE / p.lstrip("/")).is_file()
    for meta, url in article_entries:
        f = SITE / urlparse(url).path.strip("/") / "index.html"
        page = f.read_text(encoding="utf-8") if f.is_file() else ""
        lines.append(SP.url_xml(url, meta["modified"], SP.page_images(page, meta["slug"], SITE_URL, exists),
                                SP.page_videos(page)))
    lines.append("</urlset>")
    (SITE / "sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")


BLOG_PAGE = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}｜{site}</title>
<meta name="description" content="{desc}">
<link rel="canonical" href="{url}/blog/">
<meta name="theme-color" content="#071a38">
<meta property="og:type" content="website">
<meta property="og:locale" content="ja_JP">
<meta property="og:title" content="{title}｜{site}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}/blog/">
<meta property="og:site_name" content="{site}">
<meta property="og:image" content="{url}/images/ogp-default.png">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" type="image/png" href="/images/icon-192.png">
<link rel="apple-touch-icon" href="/images/icon-180.png">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="alternate" type="application/atom+xml" title="{site} 新着記事" href="/feed.xml">
<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}gtag('js',new Date());gtag('config','G-X6KNN36L9J');
/* 計測タグ(172KB)は描画の後に読む。先に読むと文字が出るのが遅れる。それまでの出来事は dataLayer に溜まり、読み込み後にまとめて送られる */
window.addEventListener('load',function(){{if(navigator.webdriver)return;setTimeout(function(){{var s=document.createElement('script');s.async=true;s.src='https://www.googletagmanager.com/gtag/js?id=G-X6KNN36L9J';document.head.appendChild(s);}},1200);}});</script>
<link rel="stylesheet" href="/css/style.css">
<script>document.documentElement.classList.add('js');</script>
<script defer src="/js/site.js"></script>
</head>
<body>

<header class="site-header">
{utility}
  <div class="inner">
    <a class="brand" href="/">
      <img class="brand-logo" src="/images/company/logo.png" alt="SEVEN SENSES" width="371" height="147">
      <span class="mark">{site}<span class="by">by セブンセンシズ株式会社</span></span>
    </a>
    <button class="nav-toggle" aria-label="メニューを開く" aria-expanded="false"><span></span></button>
    <nav class="global-nav" aria-label="グローバルナビゲーション">
{nav}
    </nav>
  </div>
</header>

<nav class="breadcrumb" aria-label="パンくずリスト">
  <ol>
    <li><a href="/">ホーム</a></li>
    <li aria-current="page">{h1}</li>
  </ol>
</nav>

<section class="hero">
  {kicker}
  <h1>{h1}</h1>
  <p class="lead">{lead}</p>
</section>
{top}
<section class="section" style="padding-top:1rem;">
  <input type="search" id="blogSearch" class="blog-search" placeholder="記事をキーワードで検索（例: 口コミ / AIO / ChatGPT）" aria-label="記事を検索">
  <p id="blogSearchEmpty" class="blog-search-empty">該当する記事が見つかりませんでした。別のキーワードをお試しください。</p>
  <div class="cat-filter" id="catFilter" role="group" aria-label="カテゴリで絞り込む">
    <button type="button" data-target="all" aria-pressed="true">すべて</button>
    <button type="button" data-target="aio" aria-pressed="false">AIO・LLMO運用</button>
    <button type="button" data-target="seo" aria-pressed="false">SEO運用</button>
    <button type="button" data-target="meo" aria-pressed="false">MEO運用</button>
    <button type="button" data-target="ai-marketing" aria-pressed="false">AI集客・活用全般</button>
  </div>
{items}
</section>

<section class="section">
  <div class="cta reveal">
    <p class="cta-copy">{cta_copy}</p>
    <a class="btn btn-primary" href="{cta_url}">{cta_label} <span class="arw">→</span></a>
    <p class="cta-sub">{cta_sub}</p>
  </div>
</section>

<footer class="site-footer">
  <div class="inner">
    <div>
      <img class="footer-logo" src="/images/company/logo-white.png" alt="SEVEN SENSES セブンセンシズ株式会社" width="371" height="147" loading="lazy">
      <div class="brand-f">{site}</div>
      <p style="font-size:.8rem;color:rgba(255,255,255,.6);margin:.5em 0 0;">AIに選ばれる集客を、実務からつくる。</p>
      <p class="addr">運営: セブンセンシズ株式会社<br>〒537-0003 大阪府大阪市東成区神路1丁目7-4 コンフォートビル901・902<br>TEL 06-4305-7547（9:00〜20:00 / 土日祝休）</p>
      <ul class="social-links" aria-label="外部プロフィール"><li><a href="https://x.com/sevensensece" target="_blank" rel="noopener me" aria-label="X（セブンセンシズ株式会社）" data-net="x"><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false" fill="currentColor"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg></a></li><li><a href="https://www.linkedin.com/in/yu-haraguchi" target="_blank" rel="noopener me" aria-label="LinkedIn（原口 優）" data-net="linkedin"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false" fill="currentColor"><path d="M20.45 20.45h-3.56v-5.57c0-1.33-.03-3.04-1.85-3.04-1.86 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05c.47-.9 1.63-1.85 3.36-1.85 3.6 0 4.27 2.37 4.27 5.45v6.29zM5.34 7.43a2.07 2.07 0 1 1 0-4.14 2.07 2.07 0 0 1 0 4.14zM7.12 20.45H3.55V9h3.57v11.45zM22.22 0H1.77C.79 0 0 .77 0 1.72v20.56C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.72V1.72C24 .77 23.2 0 22.22 0z"/></svg></a></li><li><a href="https://note.com/yu_haraguchi" target="_blank" rel="noopener me" aria-label="note（原口 優）" data-net="note"><span>note</span></a></li></ul>
    </div>
    <nav aria-label="フッターナビゲーション">
{footer_nav}
    </nav>
    <div class="copyright">© 2026 SEVEN SENSES Inc. All rights reserved.</div>
    {footer_credit}
  </div>
</footer>

</body>
</html>
"""


def page_shell(h1="記事一覧", desc="", more=(), kicker=None, cta=None, top=""):
    """BLOG_PAGE に渡す外枠の値。h1 は title・og:title・パンくずにも入る。

    業種・用語集・テーマなどもこの外枠を使うため、h1 と説明を渡さないと
    どのページも見出しが「記事一覧」になる。
    more はそのページの中身（本数・業種・扱う問い）から作った文で、説明文が100字に届かないときだけ足す。
    kicker は見出しの上の小さな札（省けば見出しから決める）。cta は末尾の相談の帯の差し替え（業種のページは業種のLPへ）。
    top は見出しの下・記事の検索欄より上に置く区画（業種ハブの調査の要点の図）
    """
    desc = re.sub(r"\s+", " ", str(desc or "")).strip()
    # 見出しの下に出す説明。業種・用語・質問集のページでも「記事一覧」の説明文が出ていたので、渡された説明を出す
    lead = desc or "SEO・AIO・LLMOの実践ノウハウを、カテゴリごとに分けて掲載しています。まず新着を見て、気になる領域の見出しから読み進めてください。"
    # 見出しの上の札は日本語でページの種類を書く。英字の飾り（ALL ARTICLES）が比較表・テーマ・調査のページにも出て、
    # 中身と合っていなかった。見出しと同じ言葉になるときは出さない（2026-10-08）
    if kicker is None:
        kicker = ("よくある質問" if "よくある質問" in h1 else "用語集" if h1 == "用語集" or h1.endswith("とは")
                  else "業種別の記事" if h1.endswith("の集客") or h1 == "業種から探す"
                  else "比較表" if "比較" in h1 else "テーマ別の記事" if "テーマ" in h1
                  else "調査" if "調査" in h1 else "記事一覧")
    kicker = f'<span class="kicker">{_html_escape(kicker)}</span>' if kicker and kicker not in h1 else ""
    desc = desc or (
        f"{SITE_NAME}の全記事一覧。医療・不動産・工務店を中心に、SEO・AIO・LLMOの実践ノウハウを新着順に掲載しています。")
    # 説明文は100〜150字（Bing Webmaster Tools が100字未満の54ページを「短すぎる」と指摘。2026-10-05）。
    # 以前は120字で切っていたため、業種ハブの説明が90字台に落ちていた。
    # 足すのはそのページの中身から作った文で、運営者の一文は中身の文で届かないときの最後の手
    desc = DF.extend(desc, list(more) + [
        f"{SITE_NAME}（セブンセンシズ株式会社）が、集客支援の現場で確かめた内容をもとにまとめています。"])
    # 題は種類ごとに補う。一律の付け足しは「記事一覧｜記事と実例のまとめ」のように不自然になった
    title = {"記事一覧": "記事一覧｜SEO・AIO・LLMOの実践記事",
             "用語集": "用語集｜AI検索と集客の用語をわかりやすく解説",
             "業種から探す": "業種から探す｜クリニック・工務店・士業などの集客",
             "比較表から探す": "比較表から探す｜料金・違い・選び方の一覧",
             "テーマから探す": "テーマから探す｜集客の悩み別の記事まとめ"}.get(h1, h1)
    if len(title) > 18:                  # 長い題に足すと検索結果で切れる
        pass
    elif title.endswith("とは"):
        title += "？意味と要点をわかりやすく解説"
    elif title.endswith("の集客"):
        # 手法の名前（SEO・AIO・LLMO）は入れない。業種の専用の記事と同じ語を取り合い、どちらも上がらなかった（2026-11-30）
        title += "｜記事と実例のまとめ"
    elif title.endswith("の記事"):
        title += "まとめ｜集客の手順と実例"
    return dict(site=SITE_NAME, url=SITE_URL, nav=_nav("nav", NAV_DEFAULT), utility=UTILITY_HTML,
                footer_nav=_nav("footer_nav", FOOTER_NAV_DEFAULT),
                footer_credit=_footer_credit(),
                h1=_html_escape(h1), title=_html_escape(title), desc=_html_escape(desc),
                lead=_html_escape(lead), kicker=kicker,
                top=f'<section class="section rsh-top">{top}</section>\n' if top else "",
                **{**_cta(), **(cta or {})})


def industry_cta(slug):
    """業種のページ（業種ハブ・業種のよくある質問）の末尾の相談の帯。業種のLPがあればそちらへ。
    全業種向けの /lp/ だけに送っていたため、業種の話を読んだ人が業種の案内に着かなかった（2026-10-08）"""
    import industry_lp as IL
    k = IL.BY_HUB.get(slug)
    if not k:
        return None
    return {"cta_url": f"/lp/{k}/", "cta_label": f"{IL.LPS[k]['name']}のSEO・AI検索対策（無料診断つき）"}


def strip_list_tools(page):
    """記事の検索欄とカテゴリの絞り込みを外す。記事の一覧（post-list）が無いページ（比較表・テーマ・用語集・
    業種のよくある質問など）では、入力しても何も絞り込まれなかった（2026-10-08）"""
    if 'class="post-list' in page:
        return page
    return re.sub(r'<input type="search" id="blogSearch".*?</div>\n', "", page, count=1, flags=re.S)


_ECHO_HEAD = re.compile(r'<div class="cat-head"><h2>(.*?)</h2>(?:<span class="cnt">[^<]*</span>)?</div>', re.S)
_COUNTED = re.compile(r"\d[\d,]*(?:表|語|問|本|業種|テーマ|エリア)")


def drop_echo_head(page):
    """まとめのページの最初の区画の見出しが、ページの見出し（h1）と同じ言葉なら、その見出しを外す。
    比較表・用語集・テーマ・業種の一覧・業種のよくある質問で、同じ見出しが続けて2回出ていた（2026-10-08）。
    すぐ後の説明の文がページの説明と同じ（数を除く）なら、その文も外す（「…を1か所に集めました」が2回続いていた）"""
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    if not h1:
        return page
    title = re.sub(r"<[^>]+>", "", h1.group(1)).strip()
    m = _ECHO_HEAD.search(page, h1.end())
    if not m or re.sub(r"<[^>]+>", "", m.group(1)).strip() != title:
        return page
    page = page[:m.start()] + page[m.end():]
    lead = re.search(r'<p class="lead">(.*?)</p>', page, re.S)
    hub = re.compile(r'<p class="hub-lead">(.*?)</p>', re.S).match(page, m.start())
    if lead and hub:
        norm = lambda s: re.sub(r"\s", "", _COUNTED.sub("", re.sub(r"<[^>]+>", "", s)))
        said = {norm(x) for x in re.findall(r"[^。]+。", lead.group(1))}
        keep = "".join(x for x in re.findall(r"[^。]+。?", hub.group(1)) if norm(x) not in said)
        page = page[:hub.start()] + (f'<p class="hub-lead">{keep}</p>' if keep.strip() else "") + page[hub.end():]
    return page


def drop_echo_lead(page):
    """最初の区画の説明（hub-lead）が見出しの下の説明（lead）と同じ文なら外す。
    業種ハブで、業種の説明の段落が見出しの下と「◯◯の記事」の下に続けて2回出ていた（2026-10-08）"""
    lead = re.search(r'<p class="lead">(.*?)</p>', page, re.S)
    hub = re.search(r'<p class="hub-lead">(.*?)</p>', page, re.S)
    if lead and hub and re.sub(r"\s", "", lead.group(1)) == re.sub(r"\s", "", hub.group(1)):
        return page[:hub.start()] + page[hub.end():]
    return page


def hub_json_ld(name, url, metas, desc=""):
    """業種ハブの構造化データ。何の集まりで、何が入っているかを機械に渡す"""
    items = [{"@type": "ListItem", "position": i + 1,
              "url": f"{SITE_URL}/{m['category']}/{m['slug']}/",
              "name": m["title"]}
             for i, m in enumerate(metas[:30])]
    graph = [
        {"@type": "CollectionPage", "name": name, "url": url,
         "inLanguage": "ja",
         **({"description": desc} if desc else {}),
         "isPartOf": {"@type": "WebSite", "name": SITE_NAME, "url": SITE_URL},
         "publisher": organization(),
         "mainEntity": {"@type": "ItemList", "numberOfItems": len(metas),
                        "itemListElement": items}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "ホーム", "item": SITE_URL + "/"},
            {"@type": "ListItem", "position": 2, "name": "業種から探す",
             "item": f"{SITE_URL}/industry/"},
            {"@type": "ListItem", "position": 3, "name": name, "item": url}]},
    ]
    return ('<script type="application/ld+json">'
            + json.dumps({"@context": "https://schema.org", "@graph": graph},
                         ensure_ascii=False, indent=1)
            + "</script>")


def build_industry_lps(IH, pairs, g):
    """業種別の LP（/lp/medical/ など）。記事一覧とよくある質問は、その業種の公開済み記事から毎回集める"""
    import industry_lp as IL
    live = {i["slug"]: i["name"] for i, _ in pairs}
    for key, c in IL.LPS.items():
        # LP は SEO・AI検索対策の案内。AIO・SEO の記事を先に並べる（建築事例・開業準備などの記事が先に出ていた）
        metas = sorted((m for s in c["slugs"] for m in g.get(s, [])),
                       key=lambda m: (m.get("category") in ("aio", "seo"), str(m.get("date", ""))), reverse=True)
        c["hub_names"] = [(s, live[s]) for s in c["slugs"] if s in live]
        # 1記事から1問ずつ（新しい記事の質問が並ぶと、医療の LP で整骨院の質問ばかりになった）
        faq, seen = [], set()
        for q, a, m in IH.faq_pairs(metas):
            if m["slug"] not in seen:
                seen.add(m["slug"])
                faq.append((q, a, f"/{m['category']}/{m['slug']}/"))
        # 集客・検索の質問を先に（患者向けの「費用は保険で全額か」などが混ざっていた）
        faq.sort(key=lambda x: not re.search(r"AIO|SEO|LLMO|AI検索|AI|検索|集客|ホームページ|サイト|ポータル", x[0]))
        out = SITE / "lp" / key / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        page = BLOG_PAGE.format(items=IL.body(key, metas, faq, post_tile, SITE_URL),
                                **page_shell(c["h1"], c["desc"]))
        page = page.replace(f"{SITE_URL}/blog/", f"{SITE_URL}/lp/{key}/")
        # 外枠は記事一覧のもの。LP では一覧用の見出し・説明・検索欄・カテゴリの絞り込みを外す
        # （絞り込みに「MEO運用」が出ていた。LP の説明は外枠の説明欄に置く）
        # 最初の画面はトップと同じ作り（lx-hero）にする。外枠の白い見出しでは LP に見えなかった（2026-10-02）
        page = re.sub(r'<section class="hero">.*?</section>', lambda m: IL.hero(key, c), page, count=1, flags=re.S)
        # LP には本文に相談の帯がある。外枠の「読んで終わりにせず…」まで出すと帯が2つ並ぶ
        page = re.sub(r'<section class="section">\s*<div class="cta reveal">.*?</section>\n?', "", page, count=1, flags=re.S)
        page = re.sub(r'<input type="search" id="blogSearch".*?</div>\n', "", page, count=1, flags=re.S)
        page = page.replace("</head>", '<link rel="stylesheet" href="/css/lp-v2.css?v=3">'
                            + IL.json_ld(key, faq, SITE_URL, organization()) + "</head>", 1)
        out.write_text(page, encoding="utf-8", newline="\n")


def build_research_pages(all_metas=()):
    """業種別の調査レポート（/research/<業種>-ai-sources/）。数字は data/research の集計ファイルからだけ作る"""
    import industry_ai_sources as IAS
    made = []
    live = IAS.live_inds()
    for f in sorted((ROOT / "data" / "research").glob("*-summary.json")):
        ind = f.name[:-len("-summary.json")]
        if ind not in IAS.QUESTIONS or "per_answer" not in json.loads(f.read_text(encoding="utf-8")):
            continue
        title, desc, body, ld, csv = IAS.render(ind)
        # この業種の記事（調査 → 記事の入口）。AIO・SEO の記事を先に
        try:
            import industry_hub as _IH
            g = _IH.group(list(all_metas))
            hubs = [h for h, r in IAS.HUB_TO_RESEARCH.items() if r == ind]
            ms = sorted((m for h in hubs for m in g.get(h, [])),
                        key=lambda m: (m.get("category") in ("aio", "seo"), str(m.get("date", ""))), reverse=True)[:6]
            if ms:
                tiles = "\n".join(post_tile(m) for m in ms)
                body = body.replace('<section><h2>引用する場合</h2>',
                                    '<section><span class="ilp-eb">関連する記事</span><h2>この業種の記事</h2>'
                                    f'<ul class="post-list">\n{tiles}\n</ul></section>\n<section><h2>引用する場合</h2>', 1)
        except Exception as e:
            print(f"WARN: 調査ページの記事一覧を作れません（{str(e)[:50]}）")
        try:
            import question_pages as _QP
            body = body.replace('<section><h2>引用する場合</h2>', _QP.link_html(ind) + '<section><h2>引用する場合</h2>', 1)
        except Exception as e:
            print(f"WARN: 質問集へのリンクを入れられません（{str(e)[:50]}）")
        # 近い業種の調査どうしで張る（一覧からの1本だけだった。2026-10-31 Ahrefs）
        _ans = "/research/ai-answers/" if (SITE / "research" / "ai-answers" / "index.html").is_file() else ""
        body = body.replace('<section><h2>引用する場合</h2>',
                            IAS.sibling_html(ind, live, _ans) + '<section><h2>引用する場合</h2>', 1)
        out = SITE / "research" / f"{ind}-ai-sources" / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        page = BLOG_PAGE.format(items=body, **page_shell(title, desc))
        page = page.replace(f"{SITE_URL}/blog/", f"{SITE_URL}/research/{ind}-ai-sources/")
        # 最初の画面はトップ・業種別LPと同じ作り。末尾の帯はその業種のLPと30秒診断へ
        # 調査の数字を見た直後に「御社の地域では？」の入口を置く（末尾の帯だけだと、最後まで読んだ人にしか届かない）
        _aic = {"dental": "dental", "clinic": "clinic", "fudosan": "fudosan", "koumuten": "koumuten", "shigyou": "zeirishi"}.get(ind, "")
        _entry = ('<section class="section" style="padding-top:0"><div style="max-width:1120px;margin:0 auto;padding:18px 22px;'
                  'border-top:2px solid var(--ink,#0d1b33);border-bottom:1px solid var(--rule,#d5dbe5);display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between">'
                  '<p style="margin:0;font-weight:700">この調査は全国の質問です。御社の地域で、AIが何を出典にしているかを確かめませんか。</p>'
                  f'<a class="btn btn-primary" href="/tools/ai-check/{"?ind=" + _aic if _aic else ""}" data-cta="research_top_aicheck_{ind}">'
                  '御社の地域で確かめる（無料）</a></div></section>')
        page = re.sub(r'<section class="hero">.*?</section>', lambda m: IAS.hero(ind) + _entry, page, count=1, flags=re.S)
        page = re.sub(r'<input type="search" id="blogSearch".*?</div>\n', "", page, count=1, flags=re.S)
        page = re.sub(r'<section class="section">\s*<div class="cta reveal">.*?</section>\n?',
                      lambda m: IAS.cta_band(ind), page, count=1, flags=re.S)
        import industry_lp as _IL
        page = page.replace("</head>", '<link rel="stylesheet" href="/css/lp-v2.css?v=3">' + _IL.STYLE + "</head>", 1)
        page = page.replace("</head>", '<script type="application/ld+json">'
                            + json.dumps(ld, ensure_ascii=False) + "</script></head>", 1)
        # 貼れる図はビルドのたびに集計から描き直す（site/ の画像を手で置かない）。描けなければ図の枠を外す
        import research_cite as _RC
        if not _RC.write_png(_RC.industry_spec(IAS.headline(ind)), out.parent / "chart.png"):
            page = _RC.strip_fig(page)
        out.write_text(page, encoding="utf-8", newline="\n")
        (out.parent / "data.csv").write_text(csv, encoding="utf-8-sig", newline="\n")
        made.append(ind)
    # 記事の問いをAIに聞いた調査（/research/ai-answers/）。材料（data/ai_survey/ai-lab）が足りなければ作らない
    answers = None
    try:
        # scripts/research.py（Phase 2 の収集）と同じ名前なので、場所を指定して読む（先に読まれていると取り違える）
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("subsidy_research", ROOT / "scripts" / "subsidy" / "research.py")
        _RS = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_RS)
        answers = _RS.data("ai-lab", SITE_URL)
        if answers:
            # 見出し1はページの枠（page_shell）が題名で出す。ここでも h1 にすると1ページに2つになる
            body = (f'<div class="latest-block"><div class="cat-head"><h2>{_RS.html.escape(answers["h1"])}</h2></div>'
                    f'<p class="hub-lead">{_RS.html.escape(answers["lead"])}</p>{_RS.html_body(answers)}</div>')
            page = BLOG_PAGE.format(items=body, **page_shell(answers["title"], answers["description"]))
            page = page.replace(f"{SITE_URL}/blog/", f"{SITE_URL}{answers['url']}")
            page = re.sub(r'<input type="search" id="blogSearch".*?</div>\n', "", page, count=1, flags=re.S)
            page = page.replace("</head>", '<script type="application/ld+json">'
                                + json.dumps({"@context": "https://schema.org", **_RS.dataset_ld(answers)}, ensure_ascii=False)
                                + "</script></head>", 1)
            out = SITE / answers["url"].strip("/") / "index.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(page, encoding="utf-8", newline="\n")
            (out.parent / "data.csv").write_text(_RS.csv_text(answers), encoding="utf-8", newline="\n")
    except Exception as e:
        print(f"WARN: AIに聞いた調査のページを作れません（{str(e)[:60]}）")
    if made:
        # 全業種の調査の一覧（/research/）。最初に全体の結論、続けて業種を比べられる棒の一覧。
        # 数字は業種ページと同じ headline() からだけ取る（作りは industry_ai_sources.index_page）
        hero, body, ld = IAS.index_page(made, answers, SITE_URL)
        names = [IAS.headline(i)["name"] for i in made if IAS.headline(i)]
        page = BLOG_PAGE.format(items=body, **page_shell(
            "業種別のAI調査", "業種ごとに、AIが何を出典に答えているかを数えた当社の調査の一覧です。",
            [f"{len(names)}業種の調査を載せ、数字は各業種のページに集計の方法と元のデータ（CSV）と一緒に置いています。",
             DF.named("対象は", names, f"など{len(names)}業種です。")]))
        page = page.replace(f"{SITE_URL}/blog/", f"{SITE_URL}/research/")
        page = re.sub(r'<input type="search" id="blogSearch".*?</div>\n', "", page, count=1, flags=re.S)
        page = re.sub(r'\s*<div class="cat-filter" id="catFilter".*?</div>\n', "\n", page, count=1, flags=re.S)
        page = re.sub(r'<section class="hero">.*?</section>', lambda m: hero, page, count=1, flags=re.S)
        page = page.replace('<section class="section" style="padding-top:1rem;">', '<section class="section rsx-sec">', 1)
        page = page.replace("</head>", '<script type="application/ld+json">'
                            + json.dumps(ld, ensure_ascii=False) + "</script></head>", 1)
        (SITE / "research").mkdir(parents=True, exist_ok=True)
        (SITE / "research" / "index.html").write_text(page, encoding="utf-8", newline="\n")
    return made


def build_question_pages():
    """業種別の「AIに聞かれている質問」集（/research/<業種>-ai-sources/questions/）。集計は question_pages.py"""
    import industry_ai_sources as IAS
    import industry_lp as _IL
    import question_pages as QP
    import html
    made = []
    for ind in QP.INDS:
        if not QP.load(ind) or not IAS.headline(ind):
            continue
        title, desc, body = QP.body(ind)
        u = QP.url(ind)
        page = BLOG_PAGE.format(items=body, **page_shell(title, desc))
        page = page.replace(f"{SITE_URL}/blog/", SITE_URL + u)
        page = re.sub(r'<input type="search" id="blogSearch".*?</div>\n', "", page, count=1, flags=re.S)
        name = IAS.headline(ind)["name"]
        page = re.sub(r'<nav class="breadcrumb".*?</nav>', lambda m: (
            '<nav class="breadcrumb" aria-label="パンくずリスト">\n  <ol>\n    <li><a href="/">ホーム</a></li>\n'
            f'    <li><a href="/research/{ind}-ai-sources/">{name}の調査</a></li>\n'
            '    <li aria-current="page">質問集</li>\n  </ol>\n</nav>'), page, count=1, flags=re.S)
        page = re.sub(r'<section class="hero">.*?</section>', lambda m: (
            '<section class="hero"><span class="kicker">調査の質問集</span>'
            f'<h1>{html.escape(title)}</h1><p class="lead">{html.escape(desc)}</p></section>'), page, count=1, flags=re.S)
        page = re.sub(r'<section class="section">\s*<div class="cta reveal">.*?</section>\n?',
                      lambda m: IAS.cta_band(ind), page, count=1, flags=re.S)
        ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "ホーム", "item": SITE_URL + "/"},
            {"@type": "ListItem", "position": 2, "name": f"{name}の調査", "item": f"{SITE_URL}/research/{ind}-ai-sources/"},
            {"@type": "ListItem", "position": 3, "name": "質問集", "item": SITE_URL + u}]}
        page = page.replace("</head>", '<link rel="stylesheet" href="/css/lp-v2.css?v=3">' + _IL.STYLE
                            + '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False) + "</script></head>", 1)
        out = SITE / u.strip("/") / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page, encoding="utf-8", newline="\n")
        made.append(u)
    return made


def build_ranking_page():
    """AIが出典にするサイトの月次ランキング（/research/ranking/）。集計は ai_ranking.py"""
    import ai_ranking as AR
    import industry_lp as _IL
    import html
    got = AR.body()
    if not got:
        return None
    title, desc, body = got
    u = "/research/ranking/"
    # 説明文には集計の方法を足す（本文の冒頭に書いてある方法そのもの）
    page = BLOG_PAGE.format(items=body, **page_shell(title, desc, [
        "毎月1日に業種ごとの質問をGemini（Google検索つき）に聞き、答えの出典になったサイトを数えています。"]))
    page = page.replace(f"{SITE_URL}/blog/", SITE_URL + u)
    page = re.sub(r'<input type="search" id="blogSearch".*?</div>\n', "", page, count=1, flags=re.S)
    page = re.sub(r'<nav class="breadcrumb".*?</nav>', lambda m: (
        '<nav class="breadcrumb" aria-label="パンくずリスト">\n  <ol>\n    <li><a href="/">ホーム</a></li>\n'
        '    <li aria-current="page">AIが出典にするサイトのランキング</li>\n  </ol>\n</nav>'), page, count=1, flags=re.S)
    page = re.sub(r'<section class="hero">.*?</section>', lambda m: (
        '<section class="hero"><span class="kicker">毎月の集計</span>'
        f'<h1>{html.escape(title)}</h1><p class="lead">{html.escape(desc)}</p></section>'), page, count=1, flags=re.S)
    ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "ホーム", "item": SITE_URL + "/"},
        {"@type": "ListItem", "position": 2, "name": "AIが出典にするサイトのランキング", "item": SITE_URL + u}]}
    page = page.replace("</head>", '<link rel="stylesheet" href="/css/lp-v2.css?v=3">' + _IL.STYLE
                        + '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False) + "</script></head>", 1)
    out = SITE / "research" / "ranking" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    import research_cite as _RC
    if not _RC.write_png(AR.chart_spec(), out.parent / "chart.png"):
        page = _RC.strip_fig(page)
    out.write_text(page, encoding="utf-8", newline="\n")
    return u


def build_industry_hubs(all_metas):
    """業種ハブ（/industry/ と /industry/<slug>/）。記事が増えるほど厚くなる"""
    try:
        import industry_hub as IH
    except Exception as e:
        print(f"WARN: 業種ハブを作れません（{str(e)[:50]}）")
        return []
    pairs, g = IH.live(all_metas)
    build_industry_lps(IH, pairs, g)
    made = []
    def by_cat(ms):
        import collections
        n = collections.Counter(m.get("category") for m in ms)
        return "、".join(f"{CATEGORIES[c][0]}{k}本" for c, k in n.most_common() if c in CATEGORIES)

    for ind, metas in pairs:
        out = SITE / "industry" / ind["slug"] / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        # 見出しのすぐ下（記事の検索欄より上）に、その業種の調査の要点の図。調査の無い業種は出さない
        page = BLOG_PAGE.format(items=IH.hub_body(ind, metas, CATEGORIES, post_tile), **page_shell(
            f'{ind["name"]}の集客', ind.get("lead") or f'{ind["name"]}の集客に役立つ記事をまとめています。',
            [(f'{ind["name"]}向けの記事{len(metas)}本を、{by_cat(metas)}に分けて載せています。',
              f'{ind["name"]}向けの記事{len(metas)}本を、カテゴリ別に載せています。')], cta=industry_cta(ind["slug"]),
            top=IH.research_card(ind)))
        page = drop_echo_lead(page)
        page = page.replace(f"{SITE_URL}/blog/", f'{SITE_URL}/industry/{ind["slug"]}/')
        url = f'{SITE_URL}/industry/{ind["slug"]}/'
        page = page.replace("</head>", hub_json_ld(
            f'{ind["name"]}の集客', url, metas, str(ind.get("lead") or "")[:300]) + "</head>", 1)
        made.append((ind, metas))
        out.write_text(page, encoding="utf-8", newline="\n")
        # 業種×よくある質問（/industry/<slug>/faq/）。記事の FAQ を集めるだけで、
        # 質問形のクエリ（AI Overview 表示率64.7%）に答える面が増える
        fq = IH.faq_body(ind, metas, lambda m: f"{SITE_URL}/{m['category']}/{m['slug']}/")
        if fq:
            import json as _json
            fhtml, fld = fq
            fo = SITE / "industry" / ind["slug"] / "faq" / "index.html"
            fo.parent.mkdir(parents=True, exist_ok=True)
            qs = [x["name"] for x in fld["mainEntity"]]
            # 主な質問は字数の短いものから（長い質問1つで150字を使い切らない）
            fpage = BLOG_PAGE.format(items=fhtml, **page_shell(
                f'{ind["name"]}のよくある質問',
                f'{ind["name"]}の集客について、記事{len(metas)}本で答えたよくある質問{len(qs)}問をまとめています。',
                ["答えは各記事に書いたものと同じで、質問から根拠の記事へ進めます。",
                 DF.named("主な質問は", sorted(qs, key=len), "です。")], cta=industry_cta(ind["slug"])))
            fpage = drop_echo_head(strip_list_tools(fpage.replace(f"{SITE_URL}/blog/", f'{SITE_URL}/industry/{ind["slug"]}/faq/')))
            fpage = fpage.replace("</head>", '<script type="application/ld+json">'
                                  + _json.dumps(fld, ensure_ascii=False) + "</script></head>", 1)
            fo.write_text(fpage, encoding="utf-8", newline="\n")
    # 記事が改善中になって本数を割った業種のページは消す。残すと一覧から外れたまま孤立する
    # （2026-10-21 飲食店: 5本→4本で /industry/inshokuten/ がトップから辿れなくなった）
    import shutil
    live_slugs = {i["slug"] for i, _ in pairs}
    for i in IH.load()[0]:
        d = SITE / "industry" / i["slug"]
        if i["slug"] not in live_slugs and (d / "index.html").is_file():
            shutil.rmtree(d, ignore_errors=True)
    if made:
        out = SITE / "industry" / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        flat = [m for _, ms in pairs for m in ms]
        names = "、".join(i["name"] for i, _ in pairs)
        page = BLOG_PAGE.format(items=IH.index_body(pairs, g), **page_shell(
            "業種から探す", "業種ごとに、集客・SEO・AIO・LLMOの記事をまとめています。",
            [(f"{names}の{len(pairs)}業種、記事{len({m['slug'] for m in flat})}本を業種別に並べています。",
              f"{len(pairs)}業種、記事{len({m['slug'] for m in flat})}本を業種別に並べています。")]))
        page = drop_echo_head(strip_list_tools(page.replace(f"{SITE_URL}/blog/", f"{SITE_URL}/industry/")))
        page = page.replace("</head>", hub_json_ld(
            "業種から探す", f"{SITE_URL}/industry/", flat,
            "業種ごとに、集客・SEO・AIO・LLMOの記事をまとめています。") + "</head>", 1)
        out.write_text(page, encoding="utf-8", newline="\n")
    # llms.txt に業種の目次を出す。AIクローラーはここを読んで全体像を掴む
    lt = SITE / "llms.txt"
    if made and lt.is_file():
        head = "## 業種から探す"
        body = "\n".join(
            f'- [{i["name"]}の集客]({SITE_URL}/industry/{i["slug"]}/): '
            f'{i["lead"].split("。")[0]}。（{len(v)}本）' for i, v in made)
        t = lt.read_text(encoding="utf-8")
        block = f"{head}\n{body}\n"
        if head in t:
            t = re.sub(rf"{head}\n(?:- .*\n)*", block, t, count=1)
        else:
            t = t.replace("## 主要ページ", block + "\n## 主要ページ", 1)
        lt.write_text(t, encoding="utf-8", newline="\n")
    print(f"業種ハブ: {len(made)}件（{'、'.join(i['name'] for i, _ in made)}）")
    return made


def build_extra_pages(all_metas):
    """用語集（/glossary/）・比較表（/compare/）・診断レコメンド（/data/reco.json）。

    どれも記事にあるものを集めるだけで、新しい文は作らない。記事が増えるほど厚くなる。
    """
    import json as _json
    try:
        import glossary as GL
        import compare_pages as CP
        import sites as S
    except Exception as e:
        print(f"WARN: 用語集・比較表を作れません（{str(e)[:50]}）")
        return
    sid = S.primary()
    # 実際に公開する記事だけを出典にする（止めた記事の用語・表を載せると404へリンクする）
    only = {m["slug"] for m in all_metas}

    made_paths = set()

    def page(path, items, title, url, desc="", more=()):
        out = SITE / path / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        kicker = {"glossary": "用語集", "compare": "比較表", "topics": "テーマ別の記事",
                  "area": "エリア別の記事"}.get(path.split("/")[0])
        p = BLOG_PAGE.format(items=items, **page_shell(title, desc or f"{SITE_NAME}の「{title}」のページです。", more,
                                                       kicker=kicker))
        p = drop_echo_head(strip_list_tools(p.replace(f"{SITE_URL}/blog/", url)))
        out.write_text(p, encoding="utf-8", newline="\n")
        made_paths.add(out.parent)

    def sweep():
        """今回作らなかった古いページを消す。残すと sitemap に載り続け、主題が変わった
        テーマページが並ぶ（実測: 5テーマなのに14ページ残った）"""
        import shutil
        for top in ("glossary", "compare", "topics", "area"):
            base = SITE / top
            if not base.is_dir():
                continue
            for d in base.iterdir():
                if d.is_dir() and d not in made_paths and (d / "index.html").is_file():
                    shutil.rmtree(d, ignore_errors=True)
            if base not in made_paths and (base / "index.html").is_file():
                shutil.rmtree(base, ignore_errors=True)
        # 多言語の要約ページは、指示のある言語以外を残さない（指示が外れたら消える）
        for lg in ("en", "zh", "ko"):
            base = SITE / lg
            if base.is_dir() and lg not in _i18n():
                shutil.rmtree(base, ignore_errors=True)
            elif base.is_dir():
                # 指示のある言語でも、公開しなくなった記事の要約（/en/<cat>/<slug>/）は残さない
                for d in base.glob("*/*/index.html"):
                    if d.parent not in made_paths:
                        shutil.rmtree(d.parent, ignore_errors=True)
                if base not in made_paths and (base / "index.html").is_file():
                    (base / "index.html").unlink()

    # 用語集
    terms = GL.collect(sid, only)
    if len(terms) >= 10:
        rel_all = GL.related_all(terms)
        # 1語1ページはやめ、1ページにまとめる（旧URLは _redirects で該当箇所へ送る）
        page("glossary", GL.index_html(terms, site_url=SITE_URL, rel_all=rel_all), "用語集", f"{SITE_URL}/glossary/",
             f"{SITE_NAME}の記事で定義した用語{len(terms)}語の意味を、1ページにまとめた用語集です。",
             [(f"定義は{len({t['slug'] for t in terms})}本の記事の定義ブロックそのままで、各用語から元の記事へ進めます。",
               "定義は記事の定義ブロックそのままで、各用語から元の記事へ進めます。"),
              DF.named("たとえば", [t["term"] for t in sorted(terms, key=lambda t: len(t["term"]))], "などを載せています。")])
        rd = SITE / "_redirects"
        cur = rd.read_text(encoding="utf-8") if rd.is_file() else ""
        cur = re.sub(r"\n# 用語集（1語1ページ → 1ページ）.*?# /用語集\n", "\n", cur, flags=re.S)
        rd.write_text(cur.rstrip("\n") + "\n\n# 用語集（1語1ページ → 1ページ）。旧URLはまとめたページの該当箇所へ\n"
                      + "\n".join(GL.redirects(terms)) + "\n# /用語集\n", encoding="utf-8", newline="\n")
        print(f"用語集: {len(terms)}語（1ページ）")
    # 比較表
    cats = CP.collect(sid, only)
    made = []
    live_cats = [c for c, rows in cats.items() if len(rows) >= 3 and c in CATEGORIES]
    for cat, rows in cats.items():
        if cat not in live_cats:
            continue
        name = CATEGORIES[cat][0]
        # ほかのカテゴリの比較表へも結ぶ（一覧からしかリンクされず、被リンク1本だった。Ahrefs 2026-09-29）
        sib = "".join(f'<li><a href="/compare/{c}/">{_html_escape(CATEGORIES[c][0])}の比較表</a></li>'
                      for c in live_cats if c != cat)
        sib = f'<div class="latest-block"><div class="cat-head"><h2>ほかの比較表</h2></div><ul class="hub-list">{sib}</ul></div>' if sib else ""
        page(f"compare/{cat}", CP.page_html(name, rows, lambda r, c=cat: f"{SITE_URL}/{c}/{r['slug']}/") + sib,
             f"{name}の比較表", f"{SITE_URL}/compare/{cat}/",
             f"{name}の記事にある比較表{len(rows)}表を1か所に集めました。",
             [f"表は{len({r['slug'] for r in rows})}本の記事に載せたものそのままで、表ごとに出典の記事へ進めます。",
              # 同じ長さの見出しは表の並びの順（集合で重複を除くと順が実行ごとに変わり、同じ原稿から違うページができた）
              DF.named("主な表は", sorted(dict.fromkeys(r['h2'] for r in rows if r['h2']), key=len), "です。")])
        made.append((cat, name, len(rows)))
    if made:
        page("compare", CP.index_html(made), "比較表から探す", f"{SITE_URL}/compare/",
             "記事の比較表をカテゴリごとに集め、違いと費用を見比べられる入口です。",
             [(f"{'、'.join(n for _, n, _ in made)}の{len(made)}カテゴリ、計{sum(c for _, _, c in made)}表を載せています。",
               f"{len(made)}カテゴリ、計{sum(c for _, _, c in made)}表を載せています。"),
              "各カテゴリのページでは、表を記事に載せたままの形で並べ、表ごとに出典の記事へ進めます。"])
        print(f"比較表: {', '.join(f'{n}{c}表' for _, n, c in made)}")
    # テーマ（ピラー↔クラスター）。主題ごとに「まず読む1本」と掘り下げる記事を束ねる
    groups = []
    try:
        import topics as TP
        groups = TP.build(sid, all_metas)
        for g in groups:
            page(f"topics/{g['slug']}", TP.page_html(g, lambda m: f"{SITE_URL}/{m['category']}/{m['slug']}/"),
                 f"{g['name']}の記事", f"{SITE_URL}/topics/{g['slug']}/",
                 f"テーマ「{g['name']}」の記事{len(g['members'])}本。まず読む1本は「{g['pillar']['title']}」です。",
                 [DF.named("掘り下げる記事は", sorted((m["title"] for m in g["members"] if m is not g["pillar"]), key=len),
                           f"など{len(g['members']) - 1}本です。", most=2)])
        if groups:
            n_tp = len({m['slug'] for g in groups for m in g['members']})
            page("topics", TP.index_html(groups), "テーマから探す", f"{SITE_URL}/topics/",
                 "同じ主題の記事を束ね、まず読む1本と掘り下げる記事に分けたテーマの一覧です。",
                 [(f"{'、'.join(g['name'] for g in groups)}の{len(groups)}テーマ、記事{n_tp}本を載せています。",
                   f"{len(groups)}テーマ、記事{n_tp}本を載せています。"),
                  "テーマごとに、まず読む1本の題名と記事の本数を並べています。"])
            print(f"テーマ: {len(groups)}件（{', '.join(g['name'] for g in groups[:6])}…）")
    except Exception as e:
        print(f"WARN: テーマの束ねを飛ばしました（{str(e)[:50]}）")
    # エリアハブ（/area/<slug>/）。訪日客は業種より先にエリアで探す。5本たまったエリアだけ
    area_pairs = []
    try:
        import area_hub as AH
        area_pairs, area_g = AH.live(all_metas)
        for a, ms in area_pairs:
            page(f"area/{a['slug']}", AH.page_html(a, ms, lambda m: f"{SITE_URL}/{m['category']}/{m['slug']}/"),
                 f"{a['name']}の記事", f"{SITE_URL}/area/{a['slug']}/",
                 f"{a['name']}に関する記事{len(ms)}本をまとめています。",
                 [f"題名か狙う語に「{a['name']}」を含む記事だけを集めています。",
                  DF.named("主な記事は", sorted((m["title"] for m in ms), key=len), "です。", most=2)])
        if area_pairs:
            n_ar = len({m['slug'] for _, ms in area_pairs for m in ms})
            page("area", AH.index_html(area_pairs, area_g), "エリアから探す", f"{SITE_URL}/area/",
                 "エリアごとに記事をまとめています。",
                 [(f"{'、'.join(a['name'] for a, _ in area_pairs)}の{len(area_pairs)}エリア、記事{n_ar}本を載せています。",
                   f"{len(area_pairs)}エリア、記事{n_ar}本を載せています。"),
                  "題名か狙う語にエリア名を含む記事だけを、エリアごとに束ねています。"])
            print(f"エリアハブ: {len(area_pairs)}件（{'、'.join(a['name'] for a, _ in area_pairs)}）")
    except Exception as e:
        print(f"WARN: エリアハブを飛ばしました（{str(e)[:50]}）")
    # 多言語の要約ページ（/en/ /zh/ /ko/）。訳は i18n.py が週次で作る（ここでは置くだけ）
    n_i18n = 0
    try:
        import i18n as I18N
        lang_attr = {"en": "en", "zh": "zh-Hans", "ko": "ko"}
        live_i18n = _i18n_live()
        for lg, docs in live_i18n.items():
            if not docs:
                continue
            for slug, d in docs.items():
                cat = d.get("category", "")
                if cat not in CATEGORIES:
                    continue
                ja = f"{SITE_URL}/{cat}/{slug}/"
                path = f"{lg}/{cat}/{slug}"
                page(path, I18N.page_html(d, ja, lg), d["title"], f"{SITE_URL}/{path}/", d.get("description"))
                out = SITE / path / "index.html"
                t = out.read_text(encoding="utf-8")
                alts = [f'<link rel="alternate" hreflang="ja" href="{ja}">',
                        f'<link rel="alternate" hreflang="x-default" href="{ja}">'] + [
                    f'<link rel="alternate" hreflang="{lang_attr[o]}" href="{SITE_URL}/{o}/{cat}/{slug}/">'
                    for o in live_i18n if slug in live_i18n[o]]
                t = t.replace('<html lang="ja">', f'<html lang="{lang_attr[lg]}">', 1)
                t = t.replace("</head>", "\n".join(alts) + "\n</head>", 1)
                out.write_text(t, encoding="utf-8", newline="\n")
                n_i18n += 1
            names = {"en": "Articles in English", "zh": "中文文章", "ko": "한국어 기사"}
            lis = "".join(f'<li><a href="/{lg}/{d["category"]}/{s}/"><strong>{_html_escape(d["title"])}</strong>'
                          f'<span class="cnt">{str(d.get("date", ""))[:7]}</span></a></li>'
                          for s, d in sorted(docs.items(), key=lambda kv: str(kv[1].get("date", "")), reverse=True)
                          if d.get("category") in CATEGORIES)
            page(lg, f'<div class="latest-block" data-cat="new"><div class="cat-head"><h2>{names[lg]}</h2>'
                     f'<span class="cnt">{len(docs)}</span></div><ul class="hub-list">{lis}</ul></div>',
                 names[lg], f"{SITE_URL}/{lg}/")
            t = (SITE / lg / "index.html").read_text(encoding="utf-8").replace('<html lang="ja">', f'<html lang="{lang_attr[lg]}">', 1)
            (SITE / lg / "index.html").write_text(t, encoding="utf-8", newline="\n")
        if n_i18n:
            print(f"多言語の要約: {n_i18n}ページ")
    except Exception as e:
        print(f"WARN: 多言語ページを飛ばしました（{str(e)[:60]}）")
    sweep()
    # 入口が孤立しないように、業種の入口（/industry/・ナビから届く）から用語集・比較表・テーマへリンクする
    idx = SITE / "industry" / "index.html"
    if idx.is_file():
        links = "".join(f'<li><a href="/{top}/"><strong>{name}</strong><span class="cnt">{n}</span></a></li>'
                        for top, name, n in (("glossary", "用語集", f"{len(terms)}語" if len(terms) >= 10 else ""),
                                             ("compare", "比較表から探す", f"{len(made)}カテゴリ" if made else ""),
                                             ("topics", "テーマから探す", f"{len(groups)}テーマ" if groups else ""),
                                             ("area", "エリアから探す", f"{len(area_pairs)}エリア" if area_pairs else ""),
                                             ("en", "English", f"{len(_i18n_live().get('en', {}))}" if _i18n_live().get("en") else ""),
                                             ("zh", "中文", f"{len(_i18n_live().get('zh', {}))}" if _i18n_live().get("zh") else ""),
                                             ("ko", "한국어", f"{len(_i18n_live().get('ko', {}))}" if _i18n_live().get("ko") else ""))
                        if n)
        if links:
            t = idx.read_text(encoding="utf-8")
            block = ('<div class="latest-block" data-cat="new"><div class="cat-head"><h2>ほかの探し方</h2></div>'
                     f'<ul class="hub-list">{links}</ul></div>')
            if "ほかの探し方" not in t and '<footer class="site-footer">' in t:
                t = t.replace('<footer class="site-footer">', f'<section class="section">{block}</section>\n<footer class="site-footer">', 1)
                idx.write_text(t, encoding="utf-8", newline="\n")
    # 診断の自動返信が読む「弱い項目 → まず読む記事」（管制塔の GAS が UrlFetch で取る）
    reco = {}
    for kind, cat in (("meo", "meo"), ("ai", "ai-marketing"), ("aio", "aio"), ("seo", "seo")):
        ms = sorted([m for m in all_metas if m.get("category") == cat],
                    key=lambda m: str(m.get("date", "")), reverse=True)[:3]
        reco[kind] = [{"title": m["title"], "url": f"{SITE_URL}/{cat}/{m['slug']}/"} for m in ms]
    reco["hojokin"] = [{"title": "AI導入補助金の記事一覧", "url": "https://lp.7senses.co.jp/blog/"}]
    (SITE / "data").mkdir(exist_ok=True)
    (SITE / "data" / "reco.json").write_text(_json.dumps(reco, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def build_blog_index(all_metas):
    """記事一覧をカテゴリごとに区切って出す。

    全記事を日付順に並べるだけだと、読者が「自分の知りたい領域」にたどり着けない。
    カテゴリごとの塊にして、各見出しからカテゴリページへも入れるようにする。
    """
    newest = sorted(all_metas, key=lambda m: str(m["date"]), reverse=True)
    blocks = [
        '<div class="latest-block" data-cat="new">'
        '<div class="cat-head"><h2>新着</h2>'
        f'<span class="cnt">全{len(newest)}本</span></div>'
        f'<ul class="post-list">\n{chr(10).join(post_tile(m) for m in newest[:6])}\n</ul></div>'
    ]
    for cat, (name, cls) in CATEGORIES.items():
        metas = [m for m in newest if m["category"] == cat]
        if not metas:
            continue
        tiles = "\n".join(post_tile(m) for m in metas)
        blocks.append(
            f'<div class="latest-block {cls}" data-cat="{cat}">'
            f'<div class="cat-head"><h2>{name}</h2>'
            f'<span class="cnt">{len(metas)}本</span>'
            f'<a class="more" href="/{cat}/">このカテゴリを見る →</a></div>'
            f'<ul class="post-list">\n{tiles}\n</ul></div>')
    out = SITE / "blog" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(BLOG_PAGE.format(items="\n".join(blocks), **page_shell()),
                   encoding="utf-8")


def sync_llms(entries):
    """llms.txt の記事の行を、今回公開する記事に合わせる。記事以外の行（業種・主要ページ・一次データ）は触らない。

    記事の行は公開時に足すだけで、止めた記事・原稿の無くなった記事の行が残り、
    AIクローラーに404を案内していた。タイトルを直した記事も古い題名のままだった
    """
    lt = SITE / "llms.txt"
    if not entries or not lt.is_file():
        return
    live = {url: meta for meta, url in entries}
    art = re.compile(r"^- \[(.*?)\]\((" + re.escape(SITE_URL) + r"/(?:"
                     + "|".join(re.escape(c) for c in CATEGORIES) + r")/[^/()\s]+/)\)(.*)$")
    t = lt.read_text(encoding="utf-8")
    out, dropped, renamed, have = [], [], 0, set()
    for ln in t.split("\n"):
        m = art.match(ln)
        if m and m.group(2) not in live:
            dropped.append(m.group(2))
            continue
        if m:
            have.add(m.group(2))
        if m and m.group(1) != live[m.group(2)]["title"]:
            ln = f'- [{live[m.group(2)]["title"]}]({m.group(2)}){m.group(3)}'
            renamed += 1
        out.append(ln)
    # 公開する記事で行が無いものを「## 主要コンテンツ」の末尾に足す。
    # 消すだけだと、監修待ち（HELD）で一度消えた行が承認の後も戻らない
    added = [f'- [{meta["title"]}]({url}): {meta.get("description", "")}'
             for url, meta in live.items() if url not in have]
    if added:
        head = next((i for i, ln in enumerate(out) if ln.strip() == "## 主要コンテンツ"), None)
        if head is None:
            out += ["", "## 主要コンテンツ"] + added
        else:
            end = next((i for i in range(head + 1, len(out)) if out[i].startswith("## ")), len(out))
            while end > head + 1 and not out[end - 1].strip():
                end -= 1          # 節の間の空行は残す
            out[end:end] = added
    if dropped or renamed or added:
        lt.write_text("\n".join(out), encoding="utf-8", newline="\n")
        print(f"SYNC: llms.txt の記事の行を整理（公開しない記事 {len(dropped)}行を削除・題名の差し替え {renamed}行"
              f"・行の無い記事 {len(added)}行を追加）")
        for u in dropped[:10]:
            print(f"   削除: {u}")


def prune_orphan_articles(entries, unparsable):
    """原稿の無くなった記事の生成HTML（site/<cat>/<slug>/）を消す。

    カテゴリ変更・_conflicted への隔離・削除をすると、原稿は無いのに古いHTMLが
    配信され続ける（sitemap からは消えるため、誰も気づかない）。
    消すのは「かつて記事として生成したフォルダ」だけ: index.html 1枚だけを持ち、
    その中身が記事テンプレート（<main class="article" と BlogPosting）であるもの。
    カテゴリ一覧・固定ページ・画像は条件に合わないので消えない。
    カテゴリを移した記事は、旧URLから新URLへ 301 を _redirects に足す
    """
    import shutil
    if not entries:
        return []
    live = {(m["category"], m["slug"]) for m, _ in entries}
    moved_to = {m["slug"]: m["category"] for m, _ in entries}
    victims = []
    for cat in CATEGORIES:
        base = SITE / cat
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            # フロントマターが一時的に壊れただけの記事は、直れば戻るので消さない
            if not d.is_dir() or (cat, d.name) in live or d.name in unparsable:
                continue
            files = [f for f in d.rglob("*") if f.is_file()]
            if [f.name for f in files] != ["index.html"]:
                continue
            t = files[0].read_text(encoding="utf-8", errors="replace")
            if '<main class="article ' not in t or '"BlogPosting"' not in t:
                continue
            victims.append((cat, d))
    if not victims:
        return []
    # 一度に大量に消えるのは、判定か原稿の置き場のほうが壊れている。消さずに知らせる
    if len(victims) > max(10, len(entries) // 5):
        print(f"WARN: 原稿の無い記事フォルダが{len(victims)}件あります。多すぎるため消しません"
              "（articles/ の置き場やビルドの判定を確かめてください）: "
              + ", ".join(f"{c}/{d.name}" for c, d in victims[:5]))
        return []
    print(f"REMOVED: 原稿の無くなった記事の生成HTMLを削除（{len(victims)}件）")
    for cat, d in victims:
        print(f"   {cat}/{d.name}/"
              + (f" → /{moved_to[d.name]}/{d.name}/ へ301" if d.name in moved_to else ""))
    rd = SITE / "_redirects"
    # 記事のあるURLを転送元にした行は外し、足さない（aio→seo→aio と移すと転送の輪になっていた。2026-10-20。drop_live_sources）
    live_urls = {f"/{c}/{s}/" for c, s in live}
    have, dropped = drop_live_sources(rd.read_text(encoding="utf-8") if rd.is_file() else "", live_urls)
    srcs = {ln.split()[0] for ln in have.splitlines() if ln.strip() and not ln.startswith("#")} | live_urls
    add = [f"/{cat}/{d.name}/  /{moved_to[d.name]}/{d.name}/  301" for cat, d in victims
           if d.name in moved_to and f"/{cat}/{d.name}/" not in srcs]
    if add or dropped:
        head = "" if (not add or "# build.py: カテゴリを移した記事" in have) else "# build.py: カテゴリを移した記事。旧URLの評価を新URLへ引き継ぐ（自動で追記）\n"
        rd.write_text((have.rstrip("\n") + "\n" if have.strip() else "") + head + "".join(a + "\n" for a in add), encoding="utf-8", newline="\n")
    for _, d in victims:
        shutil.rmtree(d)
    return [f"{c}/{d.name}" for c, d in victims]


def main():
    template = TEMPLATE.read_text(encoding="utf-8")
    only = sys.argv[1] if len(sys.argv) > 1 else None
    entries, warns = [], []

    # 隔離フォルダに公開済みの記事が入っていたら知らせる。
    # 公開してランクインしていた10本が、2度にわたり誤って隔離された。
    # 気づかないとサイトから静かに消えるため、ビルドのたびに見る。
    conflicted = ARTICLES / "_conflicted"
    if conflicted.is_dir():
        live = [f.stem for f in conflicted.glob("*.md")
                if (SITE / "sitemap.xml").read_text(encoding="utf-8").find(f"/{f.stem}/") >= 0]
        if live:
            print(f"!! 公開済みの記事が隔離されています（{len(live)}本）: "
                  + ", ".join(live[:5]) + ("…" if len(live) > 5 else ""))
            print("   articles/ へ戻してください。隔離は新規記事にだけ使います")

    llms = (SITE / "llms.txt").read_text(encoding="utf-8")

    # 品質審査ゲート: score(100点満点) が公開の下限（rubric.PASS_TOTAL）未満・未審査はアップロードしない。
    # 90 を直接書いていたので、下限を85へ下げた後も85〜89点で合格した記事がサイトに出ず404になった（2026-10-21）
    import rubric
    QUALITY_GATE = rubric.PASS_TOTAL
    paths, all_metas, blocked, blocked_metas = [], [], [], []
    unparsable = set()             # フロントマターが読めなかった記事。生成済みHTMLは消さない
    client_skip = 0                # お客様の社の記事（slug・社は CI のログに出さず、本数だけ出す。2026-10-10）
    for p in sorted(ARTICLES.glob("*.md")):
        if p.name.startswith("_"):
            continue
        # 他サイト向けの記事は publish.py が配信済み。ここで「不正」と扱うと
        # 救済処理が当サイトのカテゴリへ書き換えてしまい、2ドメインに同じ記事が出る
        import sites as sites_mod
        owner = article_site(p)
        if owner and owner != sites_mod.primary():
            if sites_mod.is_client(owner):
                client_skip += 1
            else:
                print(f"SKIP(他サイト): {p.stem} → {owner} へ配信済み")
            drop_stale_html(p.stem)
            continue
        # 1記事の不正フロントマターで全ビルドを止めない（不正記事はBLOCKED扱いで続行）
        try:
            meta, _body = parse_article(p)
        except Exception as e:
            blocked.append(f"{p.stem}: フロントマター不正（{e}）")
            unparsable.add(p.stem)
            print(f"BLOCKED(公開不可): {p.stem}: フロントマター不正 → {e}")
            continue
        sc = meta.get("score")
        import rubric
        # 公開前の別工程の採点で基準に届かず、直している途中の記事（quality_state: improving）。BLOCKED と分けるのは、
        # 救済の工程が BLOCKED を「直して score を更新する」対象として拾い、AI が自分で点数を書いてしまうため。
        # 直して採点し直すのは scripts/quality_loop.py（2026-10-20 運用者の決定）
        if rubric.improving(meta):
            print(f"IMPROVING(品質の改善中): {meta['slug']} → 別工程の採点が基準に届くまで公開しません"
                  "（python scripts/quality_loop.py --pending が直し続けます）")
            blocked_metas.append(meta)
            continue
        # 採点の前の門だけを見る回（publish_flow --check が、点数の無い新しい記事を名指ししたときだけ）は点数を問わない
        _pre = rubric.prescore(meta)
        if not isinstance(sc, (int, float)) and not _pre:
            blocked.append(f"{meta['slug']}: 未審査（score が数値で記載されていない: {sc!r}）")
            blocked_metas.append(meta)
            continue
        if not _pre and sc < QUALITY_GATE:
            blocked.append(f"{meta['slug']}: {sc}点 < 基準{QUALITY_GATE}点")
            blocked_metas.append(meta)
            continue
        # 足切り: score_breakdown がある場合、1観点でも下限未満なら不合格（合計点で壊滅観点を隠さない）。
        # 規則は rubric に1か所だけ置く（配信側も rubric.gate_ok で同じ判定をする）
        weak = rubric.weak_axes(meta)
        if weak:
            th, full = rubric.cutoff(meta.get("score_breakdown") or {})
            blocked.append(f"{meta['slug']}: 観点足切り {weak}（各{th}/{full}以上が必要）")
            blocked_metas.append(meta)
            continue
        # score: .nan（「90未満」の比較が偽になる）・内訳の欠けや文字・内訳の平均が90未満も止める（2026-10-20。rubric.gate_why）
        _why = rubric.gate_why(meta)
        if _why:
            blocked.append(f"{meta['slug']}: {_why}")
            blocked_metas.append(meta)
            continue
        # 当社の採択率・支援社数、当社が申請書類を作成・代行すると読める文は公開しない（publish.py と同じ判定）
        import legal_claims
        _legal = legal_claims.find(p.read_text(encoding="utf-8"))
        if _legal:
            blocked.append(f"{meta['slug']}: 表示の決まりに当たる文（{_legal[0][0]}: {_legal[0][1][:40]}）")
            blocked_metas.append(meta)
            continue
        # 入れてはいけない HTML（ld+json 以外の script・on 属性・iframe・外部への form・javascript: の URL・自動の転送）。
        # 変換も雛形も生の HTML をそのまま通すので、外の文章の指示に従った AI が入れると読者の画面で動く。
        # 書き直しで入れられることもあるので公開済みの記事も止める（publish.py・score_check と同じ html_safety）
        import html_safety
        _danger = html_safety.article_problems(meta, _body)
        if _danger:
            blocked.append(f"{meta['slug']}: 入れてはいけない HTML（{html_safety.describe(_danger)}）")
            blocked_metas.append(meta)
            continue
        if not title_has_keyword(str(meta.get("title") or ""),
                                 str(meta.get("keyword") or "")):
            QUALITY_ISSUES.setdefault(meta["slug"], []).append(
                f"狙う語がタイトルに無い（{meta.get('keyword')}）")
        paths.append(p)
        all_metas.append(meta)
    if client_skip:
        print(f"SKIP(他サイト): お客様の社の記事 {client_skip}本（配信済み。slug はログに出しません）")
    for b in blocked:
        print(f"BLOCKED(公開不可): {b} → 修正・再審査後に score を更新してください")
    # 検索から外した記事（noindex: true。担当領域の外と運用者が決めたもの）。ページは描いて URL を残すが、
    # 一覧・関連・前後・テーマ・業種ハブ・まとめのページ・sitemap・llms.txt・feed には出さない（all_metas から外す）
    hidden_metas = [m for m in all_metas if noindex.on(m)]
    all_metas = [m for m in all_metas if not noindex.on(m)]
    path_of = {}
    for p in paths:
        s = re.search(r"^slug:\s*(\S+)", p.read_text(encoding="utf-8-sig")[:3000], re.M)
        path_of[s.group(1).strip().strip("'\"") if s else p.stem] = p

    # 隔離記事の生成済みHTMLを物理削除（過去ビルドの残骸が配信されるのを防ぐ）
    unpublished_urls = set()
    for meta in blocked_metas:
        unpublished_urls.add(f"/{meta['category']}/{meta['slug']}/")
        stale = SITE / meta["category"] / meta["slug"]
        if stale.exists():
            import shutil
            shutil.rmtree(stale)
            print(f"REMOVED: 隔離記事の生成HTMLを削除: {stale.relative_to(SITE)}/")

    # これまでに公開した記事。台帳が無い初回は何も止めず、台帳だけ作る
    _known = published_slugs()
    late_blocked = set()          # 品質検査で止めた記事。一覧からも外す

    # 前後ナビ用の時系列順（公開日→slugで安定ソート）
    ordered = sorted(all_metas, key=lambda m: (str(m["date"]), m["slug"]))
    pos = {m["slug"]: i for i, m in enumerate(ordered)}

    def render_all(metas, skip):
        """記事を描画して (meta, url) を集める。skip の記事は描かない。

        前後ナビの並びは、渡された metas から作り直す。止めた記事を含んだ並びを
        使い回すと、隣の記事から「次の記事」として404へリンクが残る
        """
        seq = sorted(metas, key=lambda m: (str(m["date"]), m["slug"]))
        idx = {m["slug"]: i for i, m in enumerate(seq)}
        _set_live(metas)
        out = []
        for path in paths:
            slug = parse_article(path)[0]["slug"]
            if slug in skip or slug not in idx:
                continue
            meta = next(m for m in metas if m["slug"] == slug)
            i = idx[meta["slug"]]
            prev_meta = seq[i - 1] if i > 0 else None
            next_meta = seq[i + 1] if i < len(seq) - 1 else None
            meta, url = build_article(path, template, related_html(meta, metas),
                                      unpublished_urls=unpublished_urls,
                                      prevnext=prev_next_html(prev_meta, next_meta))
            out.append((meta, url))
        return out

    rendered = render_all(all_metas, set())
    # 新しい記事だけに当てる門: 量産の指紋（scaled_guard）と監修の記録（editorial_review）
    import editorial_review as _ER
    _reviews = _ER.load()
    _new = [m["slug"] for m, _ in rendered if _known is not None and m["slug"] not in _known]
    _corpus = _cl_corpus = None
    if _new:
        import cross_links as _CL
        import scaled_guard as _SG
        _corpus = _SG.corpus()
        _cl_corpus = _CL.corpus()
    for meta, url in rendered:
        # 「警告ゼロが公開条件」を実際に守らせる。ただし止めるのは未公開の記事だけ。
        # 公開済みを後から取り下げると、取れている順位まで失う
        issues = list(QUALITY_ISSUES.get(meta["slug"]) or [])
        is_new = _known is not None and meta["slug"] not in _known
        if is_new:
            issues += _SG.check(meta["slug"], _corpus)
            # 本文のサイト間リンク（1記事1本・各サイト2割まで。2026-11-15 運用者の承認）
            issues += _CL.check(meta["slug"], _cl_corpus)
        if is_new and not issues and not _ER.reviewed(meta["slug"], _reviews):
            # 品質の門は通ったが、監修の記録が無い。BLOCKED と分けるのは、救済の工程が
            # BLOCKED を「書き直す対象」として拾うため（監修待ちは書き直しても解けない）
            print(f"HELD(監修待ち): {meta['slug']} → 確認したら "
                  f"python scripts/editorial_review.py --approve {meta['slug']}")
            stale = SITE / meta["category"] / meta["slug"]
            if stale.exists():
                import shutil
                shutil.rmtree(stale)
            unpublished_urls.add(f"/{meta['category']}/{meta['slug']}/")
            late_blocked.add(meta["slug"])
            continue
        if issues and is_new:
            blocked.append(f"{meta['slug']}: " + " / ".join(issues))
            print(f"BLOCKED(公開不可): {meta['slug']}: " + " / ".join(issues)
                  + " → 直してから再度ビルドしてください")
            stale = SITE / meta["category"] / meta["slug"]
            if stale.exists():
                import shutil
                shutil.rmtree(stale)
            unpublished_urls.add(f"/{meta['category']}/{meta['slug']}/")
            late_blocked.add(meta["slug"])
            continue
        entries.append((meta, url))
        if url not in llms:
            warns.append(f"llms.txt 未追記: {meta['title']} -> {url}")
        if only and meta["slug"] == only:
            print(f"built: {url}")

    # 止めた記事を一覧・関連・業種ハブから外す。残すと内部リンクが404になる。
    # 先に描いた記事は、止めた記事への関連リンクを持ったままなので描き直す
    if late_blocked:
        all_metas = [m for m in all_metas if m["slug"] not in late_blocked]
        print(f"再描画: {len(late_blocked)}本を止めたため、関連リンクを作り直します")
        entries = render_all(all_metas, late_blocked)
    hidden_entries = [build_article(path_of[m["slug"]], template, related_html(m, all_metas),
                                    unpublished_urls=unpublished_urls, noindex_page=True) for m in hidden_metas]
    if hidden_entries:
        print(f"noindex: 検索から外した記事 {len(hidden_entries)}本（ページは残し、一覧・sitemap・llms.txt から外す）")
    sync_llms(entries)
    prune_orphan_articles(entries + hidden_entries, unparsable)
    build_blog_index(all_metas)
    build_research_pages(all_metas)  # 先に作る（LP と業種ハブが、調査ページがあればリンクする）
    build_question_pages()  # 調査の質問集（集計は data/research/<業種>-questions.json）
    build_ranking_page()  # AIが出典にするサイトの月次ランキング（data/research/ranking/<年-月>.json）
    build_industry_hubs(all_metas)
    build_extra_pages(all_metas)
    import tools_catalog
    tools_catalog.apply(SITE)  # 無料ツールのパンくず・構造化データ・相互リンクを一覧から
    import page_enrich
    page_enrich.apply(SITE)  # 無料ツール・資料ダウンロードに写真・使い方・わかること・FAQ・次に読む記事
    import season_feature
    season_feature.apply(SITE)  # 業種ごとの「今の時期の特集」（暦は data/season_calendar.json）
    industry_thumbs.apply_share_images(SITE, SITE_URL)  # 業種LP・業種ページの共有画像を業種の画像に
    industry_thumbs.apply_scene_bands(SITE)  # 業種・調査・ツール・よくある質問の冒頭の下に現場の写真
    industry_thumbs.apply_shelf_bands(SITE)  # 用語集・テーマ・比較表の見出しの下に、写真の棚から内容に合う写真
    hide_data_pages()
    ensure_og()
    # 制作・顧問の表記は全ページのフッターに出す。手書きの固定ページや、既存ページを写して作る
    # ページ（FAQ・集約ページ）も、出力の最後でまとめて揃える
    import sync_nav
    n = sync_nav.apply_credit(SITE)
    if n:
        print(f"フッターの制作表記: {n}ページを揃えました")
    import search_preview
    n = search_preview.apply_dir(SITE)  # 画像・動画・抜粋を検索結果で大きく出してよいと伝える（noindex は触らない）
    if n:
        print(f"robots の見え方の指定: {n}ページ")
    build_sitemap(entries)
    save_body_hashes()
    build_feed(entries)
    sync_listings(all_metas)
    sync_home_research()
    # 一覧が全部そろってから、同じ一覧で同じ画像は2回までにそろえる（一覧・業種・LP・関連記事のどれで作っても）
    n = industry_thumbs.limit_repeats(SITE)
    if n:
        print(f"一覧の画像: 同じ画像が3回以上並ぶ一覧を {n}ページで直しました")
    warns += quality_checks(all_metas)
    sync_data_pages()   # 版の印より前に描き直す（描き直したページにも新しい印が付く）
    stamp_assets()
    warns += link_check()
    warns += prefix_link_check()
    print(f"OK: {len(entries)}記事 / blog一覧 + sitemap.xml + feed.xml 更新")
    for w in warns:
        print(f"WARN: {w}")
    if not warns:
        print("品質検査: メタ字数・カニバリ・内部リンク404 すべてクリア")
    # ここまでの検査は全部、原稿（Markdown）だけを見ている。
    # 「原稿は正しいが変換すると壊れる」崩れは、出力を見ないと分からない。
    # 実際、表がパイプ記号のまま出る・** がそのまま表示される崩れを長く見逃した
    render_warns = render_check.scan(sorted((ROOT / "site").rglob("index.html")))
    if render_warns:
        fixes = {n: f for n, _, f in render_check.SYMPTOMS}
        for name, hits in sorted(render_warns.items(), key=lambda x: -len(x[1])):
            print(f"WARN: 描画 — {name}（{len(hits)}ページ / 例: "
                  f"{hits[0][0].parent.name}）→ {fixes[name]}")
    else:
        print("描画検査: 生成HTMLに崩れなし")
    # 症状を並べる検査は「こちらが知っている壊れ方」しか見つけられない。
    # ここでは中身を見ず、原稿と出力で塊の数だけを突き合わせる。
    # 知らない壊れ方でも、変換に失敗すれば数は合わなくなる
    gaps = 0
    for md in sorted((ROOT / "articles").glob("*.md")):
        t = md.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"^score:\s*(9[0-9]|100)\s*$", t, re.M):
            continue
        out = list((ROOT / "site").glob(f"*/{md.stem}/index.html"))
        if not out:
            continue
        # 描くときに外した記事へのリンクを外す（build_article と同じ）ので、原稿の側も同じに数える
        body = noindex.unlink(re.sub(r"^---\s*\n.*?\n---\s*\n", "", t, flags=re.S))[0]
        g = render_check.structure_gap(
            body, out[0].read_text(encoding="utf-8", errors="replace"))
        if g:
            gaps += 1
            print(f"WARN: 取りこぼし — {md.stem}: "
                  + " / ".join(f"{n} 原稿{a}→出力{b}" for n, a, b in g))
    if not gaps:
        print("取りこぼし検査: 原稿に書いたものは全て出力に出ています")

    # サイト監査（Ahrefs の Site Audit と同じ観点）を、記事以外のページも含めて出力に当てる。
    # 記事ごとの検査だけでは、用語集・業種・固定ページの外枠の欠けを外部の監査で初めて知った（2026-09-29）
    try:
        import seo_audit
        rows, _ = seo_audit.local()
        from collections import Counter as _C
        cnt = _C((sev, kind) for sev, kind, _p, _d in rows if sev != "お知らせ")
        ex = {}
        for sev, kind, p, d in rows:
            ex.setdefault((sev, kind), f"{p}{'（' + d + '）' if d else ''}")
        for (sev, kind), n in sorted(cnt.items()):
            print(f"WARN: サイト監査 {sev} — {kind} {n}件（例: {ex[(sev, kind)]}）")
        if not cnt:
            print("サイト監査: 致命的・警告なし（Ahrefs 相当の観点）")
    except Exception as e:
        print(f"WARN: サイト監査を動かせません（{str(e)[:60]}）")

    # 公開できた記事を台帳に残す。次回からは、ここに無い記事が不合格なら止まる
    # 前回の台帳との和集合で残す。今回たまたま外れた記事（隔離・フロントマターの一時的な誤り）を
    # 台帳から落とすと、戻ったときに新規扱いになり、警告1つで HTML ごと取り下げられる。
    # 原稿が無くなった slug（統合で _merged/ へ移したもの等）だけは外す
    alive = {f.stem for f in ARTICLES.rglob("*.md") if "_merged" not in f.parts}
    # 採点の前の門だけを見た記事（publish_flow --check の点数の無い1本）は公開していないので台帳に載せない。
    # 載せると次から「新しい記事」でなくなり、量産の指紋・監修の記録の門が外れる（2026-10-20）
    import os
    import rubric
    _pre_slug = os.environ.get(rubric.PRESCORE_ENV, "")
    save_published({s for s in (_known or set()) if s in alive}
                   | {m["slug"] for m, _ in entries + hidden_entries if m["slug"] != _pre_slug})
    if _known is None:
        print(f"公開台帳を作りました（{len(entries)}本）。"
              "次のビルドからは、品質検査に落ちた新規記事は公開されません")
    still = {s: v for s, v in QUALITY_ISSUES.items()
             if _known and s in _known}
    if still:
        print(f"要対応: 公開済みで品質検査に落ちている記事 {len(still)}本"
              "（取り下げず、直す対象として扱います）")
        for s, v in list(still.items())[:6]:
            print(f"   {s}: " + " / ".join(v))

    # 本番の転送（site/_redirects）の行き先は、サイトの中（/ で始まる）か自社のドメインだけ。外の指示に従った AI が
    # 相談先などを外へ転送できたため、外れた行はここで外して知らせる（デプロイの seo_audit --gate も同じ判定で止める）。
    # ビルドを失敗で終えると、その行を人が消すまで全部の記事の枠・救済が止まった（2026-10-12 の点検）
    import html_safety
    for n, src, dst in html_safety.drop_bad_redirects(SITE / "_redirects"):
        print(f"要対応: site/_redirects {n}行目 {src} → {dst[:80]} を外しました"
              "（転送先は / で始まるサイトの中の場所か、自社のドメインだけ。誰が書いたかを確かめてください）")


def drop_live_sources(text, live_urls):
    """_redirects の行のうち、いま記事のあるURLを転送元にしたものを外す。返すのは (残した本文, 外した行の数)。

    カテゴリを aio→seo→aio と2回移すと「/aio/x/ → /seo/x/」が残ったまま「/seo/x/ → /aio/x/」を足し、
    公開中の記事が転送の輪になっていた（2026-10-20 の点検）。Cloudflare Pages は _redirects をページより先に当てるので、
    記事のあるURLを転送元にした行は全部外す。prune_orphan_articles の行の位置を変えないよう、ここに置く
    （配信の仕組みの表 data/capabilities.json が build.py の行番号を根拠にしている）"""
    keep = [ln for ln in text.splitlines()
            if not (ln.strip() and not ln.lstrip().startswith("#") and ln.split()[0] in live_urls)]
    n = len(text.splitlines()) - len(keep)
    if n:
        print(f"   公開中の記事を転送元にしていた行を {n}件外しました（転送の輪を作らない）")
    return "\n".join(keep) + ("\n" if keep else ""), n


# トップの新着（A案）: 1本目は表紙の記事として大きく（PC は左の7割・スマホは画面の幅）、残りは目次の小さな写真
# （PC 136px・スマホ 112px）。sizes を表示の幅に合わせないと、スマホで小さな写真にも 1600px の元の写真を読む。
# data/capabilities.json が build.py の行番号を根拠にしているので、行の位置を変えないよう末尾に置く
HOME_TILE_SIZES = ("(max-width: 960px) 100vw, 700px", "(max-width: 760px) 112px, (max-width: 960px) 100vw, 136px")


def home_tile(meta, first):
    """トップの新着の1本。post_tile と同じ作りに、冒頭の画像の小さい版（-800）の srcset と表示の幅を足す"""
    tile = post_tile(meta)
    src = industry_thumbs.shown(meta["eyecatch"]) if meta.get("eyecatch") else ""
    small = eyecatch_small(src) if src else None
    if not small:
        return tile
    try:
        from PIL import Image
        w = Image.open(SITE / str(src).split("?")[0].lstrip("/")).width
    except Exception:
        return tile
    sizes = HOME_TILE_SIZES[0 if first else 1]
    return tile.replace(f'<img src="{src}" ',
                        f'<img src="{src}" srcset="{small} {EYECATCH_SMALL_W}w, {str(src).split("?")[0]} {w}w" sizes="{sizes}" ', 1)


if __name__ == "__main__":
    main()
