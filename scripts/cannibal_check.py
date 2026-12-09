# -*- coding: utf-8 -*-
"""カニバリゼーション（検索意図の重複）を機械検出する

使い方:
    python scripts/cannibal_check.py           # 書く前の類似度検査
    python scripts/cannibal_check.py --serp    # 公開後の食い合い（GSC実績）
    python scripts/cannibal_check.py --glossary  # 用語集が記事より上に出る語（知らせるだけ）
    python scripts/cannibal_check.py --cross   # サイトをまたいだ検査

タイトル・説明文・H2見出しの文字バイグラム類似度で、既存記事どうしの重複を検出する。
形態素解析ライブラリなしで日本語の意図重複を判定するため、文字2-gramのDice係数を使う。
KW選定時の重複回避（kw_status.py）からも本モジュールの関数を利用する。
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WARN = 0.50   # これ以上で「要確認」
STRONG = 0.62  # これ以上で「統合候補」（統合そのものは auto_merge が行う）
_NOISE = re.compile(r"[\s　【】\[\]（）()「」『』・、。,.!?！？|｜:：/／〜~\-—+*#\"']")


def bigrams(text):
    t = _NOISE.sub("", str(text)).lower()
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


_HUBS = []


def other_industry(a, b):
    """2つの語・題が、別々の業種を名指ししているか（「歯科 AIO対策 費用」と「整骨院 AIO対策 費用」）。
    業種ごとに記事を載せていく運用（2026-11-15 運用者「いろいろな業種を載せていく」）では、業種違いは
    別の検索で食い合わない。文字の似かたは0.7前後になり、横断の検査が「重複のおそれ」と書く AI へ渡していた。
    同じサイトの中の判定（kw_conflicts）は語のかたまりで見て、すでに業種違いを外している"""
    import industry_hub as IH
    if not _HUBS:
        _HUBS.append(IH.load()[0])
    x, y = IH.detect(a, a, _HUBS[0]), IH.detect(b, b, _HUBS[0])
    return bool(x and y and x != y)


def dice(a, b):
    """2つの文字列の文字バイグラムDice係数（0〜1。1が完全一致）"""
    x, y = bigrams(a), bigrams(b)
    if not x or not y:
        return 0.0
    return 2 * len(x & y) / (len(x) + len(y))


def load_articles():
    arts = []
    for p in sorted((ROOT / "articles").glob("*.md")):
        t = p.read_text(encoding="utf-8-sig")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
        if not m:
            continue
        fm, body = m.groups()

        def fv(k):
            mm = re.search(rf"^{k}:\s*(.+?)\s*$", fm, re.M)
            return mm.group(1).strip('"') if mm else ""

        arts.append({
            "slug": p.stem, "title": fv("title"), "desc": fv("description"),
            "cat": fv("category"), "kw": fv("keyword"),
            "h2": [h.strip() for h in re.findall(r"^##\s+(.+?)\s*$", body, re.M)],
        })
    return arts


def norm_kw(s):
    """狙う語の正規化。表記ゆれ（空白・記号・全半角）を吸収して同一視する

    「aio 診断」と「aio診断」は検索エンジンからは同じ意図に見える。
    分けて数えると、同じ語を2記事が狙っている状態を見逃す。

    全角の英数字もそろえる。管制塔（hub.gs）の normKw_ は変換していたのに
    こちらは素通りしていたため、「ＡＩＯ診断」を管制塔は弾き、
    こちらは通すという食い違いが起きていた。
    """
    import unicodedata
    t = unicodedata.normalize("NFKC", str(s))
    # 「AI Overview」と「AIO」は同じ検索（2026-10-10 の書き手が「ai overview seo 対策」を既存の「aio seo 対策」と
    # 同じ語として自分で退けた。門が見分けていなかった）。管制塔の normKw_ と同じ置き換え
    # 空白を消す前に置き換える（消した後だと「aioverviewseo」の s を複数形として食べた）
    t = re.sub(r"ai\s*overviews?(?![a-z])|ai\s*オーバービュー", "aio", t.lower())
    return _NOISE.sub("", t).lower()


def kw_tokens(s):
    """狙う語を語のかたまりに割る。「it導入補助金 学習塾」→ {it導入補助金, 学習塾}"""
    return {norm_kw(t) for t in re.split(r"[\s　]+", str(s)) if norm_kw(t)}


def kw_conflicts(kw, arts):
    """狙う語が既存記事とぶつかっていないか

    文字の似かたで判定してはいけない。「it導入補助金 学習塾」と
    「it導入補助金 飲食店」は8割方同じ文字だが、業種が違う別記事で、
    食い合わない。カテゴリ共通の語が似ているだけで止めると、
    書けるはずのKWが大量に弾かれる（実データで88件中ほとんどが誤検出だった）。

    食い合うのは、一方の狙う範囲がもう一方に含まれるときだけ。
    """
    n, nt = norm_kw(kw), kw_tokens(kw)
    out = []
    for a in arts:
        if not a.get("kw"):
            continue
        m, mt = norm_kw(a["kw"]), kw_tokens(a["kw"])
        if not m:
            continue
        if m == n or (nt and nt == mt):
            out.append((1.0, a, "完全一致"))
        elif (m in n or n in m) or (nt < mt or mt < nt):
            # 例:「クリニック seo」⊂「クリニック seo コンサルティング」
            out.append((0.9, a, "包含"))
    return sorted(out, key=lambda x: -x[0])


def h2_overlap(a, b):
    """H2見出しの重なり率（構成レベルの重複度）"""
    if not a["h2"] or not b["h2"]:
        return 0.0
    hits = sum(1 for x in a["h2"] if any(dice(x, y) >= 0.6 for y in b["h2"]))
    return hits / min(len(a["h2"]), len(b["h2"]))


# 骨組みの語。パイプラインが全記事に同じ枠を作らせるため、
# ここが一致しても「同じ主題」の証拠にはならない
_FRAME = {
    "とは", "違い", "手順", "方法", "理由", "失敗", "対処", "対処法", "注意", "注意点",
    "選び方", "費用", "相場", "目安", "基準", "判断", "ポイント", "まとめ", "質問",
    "よくある", "ステップ", "つの", "始め方", "進め方", "流れ", "比較", "事例",
    "メリット", "デメリット", "効果", "実装", "設定", "確認", "改善", "解説",
    "必要", "場合", "とき", "ため", "こと", "もの", "以上", "以内", "できる",
}
_TERM = re.compile(r"[ァ-ヶー]{2,}|[一-龥]{2,}|[A-Za-z][A-Za-z0-9\-]{1,}")


def terms(*texts):
    """主題を表す語だけを取り出す。骨組みの語は落とす"""
    out = set()
    for t in texts:
        for x in (t if isinstance(t, (list, tuple)) else [t]):
            for w in _TERM.findall(str(x)):
                w = w.lower()
                if w not in _FRAME and len(w) >= 2:
                    out.add(w)
    return out


def topic_overlap(plan_terms, arts):
    """主題の重なりを、その語の珍しさで重みづけして測る

    同じカテゴリの記事は「AIO」「対策」を全部が持つ。素の一致率で比べると
    どれも高く出て使いものにならない。全記事に出る語の重みを下げ、
    その記事にしかない語（診断・チェックリストなど）で判定する。
    """
    import math
    n = max(len(arts), 1)
    df = {}
    for a in arts:
        for w in terms(a["title"], a["h2"], a.get("kw", "")):
            df[w] = df.get(w, 0) + 1

    def wt(w):
        return math.log((n + 1) / (df.get(w, 0) + 1))

    base = sum(wt(w) for w in plan_terms)
    if base <= 0:
        return []
    out = []
    for a in arts:
        at = terms(a["title"], a["h2"], a.get("kw", ""))
        shared = plan_terms & at
        if not shared:
            continue
        r = sum(wt(w) for w in shared) / base
        if r > 0:
            out.append((round(r, 2), a, sorted(shared, key=lambda w: -wt(w))[:6]))
    return sorted(out, key=lambda x: -x[0])


def _site_name(site):
    """ログに出す社の名前。お客様の社は公開の id（社の id は伏せる語）"""
    import sites as S
    try:
        return S.public_id(S.resolve(site)) if S.is_client(site) else site
    except Exception:
        return "（社）"


def _open(site):
    """この出力に、その社の語・題・URL を出してよいか。お客様の社は、その社の回（--site <id>）だけ出す。
    ほかの社の回・週次の出力は CI のログ（public）とほかの社の AI に渡るので、語の代わりに印を出す（2.1 節）"""
    import sites as S
    try:
        if not site or not S.is_client(site):
            return True
        me = sys.argv[sys.argv.index("--site") + 1] if "--site" in sys.argv[:-1] else ""
        return bool(me) and S.resolve(me) == S.resolve(site)
    except Exception:
        return False


def _t(site, text, kind="語"):
    return text if _open(site) else f"（お客様の{kind}）"


_SLUG_SITE = None


def _art_site(slug):
    """お客様の記事ならその社の id（自社の記事は空）"""
    global _SLUG_SITE
    if _SLUG_SITE is None:
        try:
            import private_store as PS
            _SLUG_SITE = PS.client_slugs()
        except Exception:
            _SLUG_SITE = {}
    return _SLUG_SITE.get(slug, "")


def find_pairs(arts):
    pairs = []
    for i in range(len(arts)):
        for j in range(i + 1, len(arts)):
            a, b = arts[i], arts[j]
            ttl = dice(a["title"], b["title"])
            dsc = dice(a["desc"], b["desc"])
            ov = h2_overlap(a, b)
            score = max(ttl, (ttl + dsc) / 2, ov * 0.9)
            if score >= WARN:
                pairs.append({"a": a, "b": b, "score": round(score, 2),
                              "title_sim": round(ttl, 2), "h2_overlap": round(ov, 2)})
    return sorted(pairs, key=lambda p: -p["score"])


def publish_pairs(site_id, slug, arts=None):
    """配信の前の門で slug と重なる組。相手は同じ組（sites.group_of: 自社どうし／その社どうし）の記事だけ。
    書く AI の作業場はその組の記事だけに絞られる。全社と比べると、書いている間の --check では見えない
    お客様の記事に配信の段でだけ当たり、毎回止まっていた（2026-12-08・09）。組をまたぐ重なりは --cross が見る"""
    import sites as S
    group = set(S.group_of(site_id))
    owner = {c: sid for sid, cfg in S.load_all().items() for c in (cfg.get("categories") or {})}
    arts = load_articles() if arts is None else arts
    me = next((a for a in arts if a["slug"] == slug), None)
    if me is None:
        return []
    pairs = [p for b in arts if b["slug"] != slug and owner.get(b["cat"]) in group for p in find_pairs([me, b])]
    return sorted(pairs, key=lambda p: -p["score"])


def cross_site_check():
    """全サイト横断の重複検査。

    同じ会社が運営する複数サイトが同じ検索意図を狙うと、Googleがどちらも評価しにくくなる。
    管制塔のKW台帳（3サイト分）を突き合わせ、サイトをまたいだ重複だけを抽出する。
    """
    import hub_client
    if not hub_client.enabled():
        print("CROSS_CANNIBAL=skip （HUB_URL未設定のため横断検査を行いません）")
        return []
    try:
        kws = [k for k in hub_client.all_kw(strict=True) if k.get("status") != "対象外"]
    except Exception as e:
        # 読めなかったのを「台帳が空」と扱うと CROSS_CANNIBAL=no（重複なし）と出てしまう
        print(f"CROSS_CANNIBAL=skip （台帳を読めません: {str(e)[:60]}）")
        return []
    if not kws:
        print("CROSS_CANNIBAL=no （台帳にKWがありません）")
        return []

    # 公開済み記事のタイトルも突合対象に加える（台帳に載る前の記事を拾うため）。
    # articles/ は3サイト共通の置き場なので、所属はcategoryから判定する。
    # ここを ai-lab 固定にすると、他サイト向け記事が自サイトの重複として誤検出される。
    import sites as sites_mod
    for a in load_articles():
        kws.append({"site": sites_mod.find_category_owner(a["cat"])
                            or next(iter(sites_mod.load_all()), ""),
                    "keyword": a["title"], "status": "公開済み", "url": "", "_from": "article"})

    # 別リポジトリのサイトは移管前から独自に記事を持っており、台帳に載っていない。
    # 実際に公開されている記事のタイトルも突合対象に入れないと、同テーマを重ねて書いてしまう。
    try:
        import external_index
        for sid, title, url in external_index.all_titles():
            kws.append({"site": sid, "keyword": title, "status": "公開済み",
                        "url": url, "_from": "external"})
    except Exception as e:
        print(f"（外部サイトの記事一覧を取得できずスキップ: {e}）")

    hits = []
    for i in range(len(kws)):
        for j in range(i + 1, len(kws)):
            a, b = kws[i], kws[j]
            if a.get("site") == b.get("site"):
                continue  # 同一サイト内は通常のカニバリ検査が担当する
            s = dice(a.get("keyword", ""), b.get("keyword", ""))
            if s >= WARN and not other_industry(a.get("keyword", ""), b.get("keyword", "")):
                hits.append({"score": round(s, 2), "a": a, "b": b})
    hits.sort(key=lambda h: -h["score"])

    # --- 同一サイト内: これから書くKW × そのサイトの公開済み記事 ---
    # find_pairs は articles/ の中しか見ず、external_dup_check は「書き上がった記事」しか見ない。
    # 別リポジトリのサイトでは、この隙間に「既存記事と同テーマのKWをこれから書く」が落ちる。
    # (2026-08: 補助金サイトで「活用事例」の記事が2本できた実例あり)
    pending = [k for k in kws if k.get("status") not in ("公開済み", "対象外")]
    published = [k for k in kws if k.get("status") == "公開済み"]
    same = []
    for p in pending:
        for q in published:
            if p.get("site") != q.get("site"):
                continue
            s = dice(p.get("keyword", ""), q.get("keyword", ""))
            if s >= WARN and not other_industry(p.get("keyword", ""), q.get("keyword", "")):
                same.append({"score": round(s, 2), "kw": p, "art": q})
    same.sort(key=lambda h: -h["score"])
    print(f"SAME_SITE_DUP_CHECK: 未着手KW {len(pending)}件 × 公開済み {len(published)}件")
    if same:
        print("SAME_SITE_DUP=yes")
        for h in same[:10]:
            st = h['kw']['site']
            print(f"\n  [{h['score']}] {_site_name(st)} 内で重複のおそれ")
            print(f"    これから書くKW: {_t(st, h['kw']['keyword'])}")
            print(f"    既に公開済み  : {_t(st, h['art']['keyword'], '記事')}")
            print(f"                    {_t(st, h['art'].get('url', ''), 'URL')}")
            print("    → 対処: このKWを台帳で「対象外」にするか、切り口を変えて別の検索意図を狙う")
    else:
        print("SAME_SITE_DUP=no")

    print(f"CROSS_CANNIBAL_CHECK: {len(kws)}件のKW・記事を横断検査 / 重複疑い {len(hits)}組")
    if not hits:
        print("CROSS_CANNIBAL=no")
        return []
    print("CROSS_CANNIBAL=yes")
    for h in hits[:15]:
        a, b = h["a"], h["b"]
        print(f"\n[{h['score']}] {_site_name(a['site'])} ×  {_site_name(b['site'])}")
        print(f"  A: {_t(a['site'], a['keyword'])}（{a.get('status', '-')}）")
        print(f"  B: {_t(b['site'], b['keyword'])}（{b.get('status', '-')}）")
        # 公開済み側を残し、未着手側を取り下げるのが原則（既に評価を得ている方を守る）
        done = a if a.get("status") == "公開済み" else (b if b.get("status") == "公開済み" else None)
        if done:
            other = b if done is a else a
            print(f"  → 推奨: {_site_name(other['site'])} の「{_t(other['site'], other['keyword'])}」を取り下げるか、"
                  f"読者と切り口を変える（{_site_name(done['site'])} が先に公開済み）")
        else:
            print("  → 推奨: どちらのサイトで扱うかを sites/*.json の担当領域に沿って決め、"
                  "片方を台帳から削除する")
    return hits


def article_territory(title, body, site_id):
    """書き上がった記事の主題が、どのサイトの担当領域かを判定する。

    カテゴリ検査だけでは「自サイトの正しいカテゴリのまま、他サイトの話題を書く」
    ケースを止められない（例: category=ai-marketing のまま補助金の記事を書く）。
    本文中に出てくる各サイトの所有語を数え、他サイトが主題なら報告する。

    戻り値: (侵食先のサイトID or None, サイト別スコア)
    """
    import sites as sites_mod
    cfgs = sites_mod.load_all()
    # 比べる相手は同じ会社の組だけ（kw_fit と同じ）。別の会社へは記事を移せない。全社と比べていたため、
    # 担当の語の広い社を受けた日に、ほかの社と自社の記事が「その社へ移す」と知らされた（2026-11-18）
    group = set(sites_mod.group_of(site_id)) | {site_id}
    # タイトルは記事の主題を表すため重みを3倍にする
    scores = {sid: sum(3 * title.count(t) + body.count(t) for t in cfg.get("owns", []))
              for sid, cfg in cfgs.items() if sid in group}
    own = scores.get(site_id, 0)
    best = max(scores, key=lambda k: scores[k])
    # 比率と実数の両方で明確に上回る場合だけ侵食とみなす（語数の少ない記事の誤検出を防ぐ）
    if best != site_id and scores[best] > max(own * 1.4, own + 20):
        return best, scores
    return None, scores


def territory_check():
    """担当領域の侵食を検査する。

    サイトごとに「この語を含むテーマは自分の担当」という owns を sites/*.json に定義してある。
    あるサイトの台帳に、他サイトが所有する語を含むKWが入っていたら領域侵食として報告する。
    類似度では拾えない「そもそも扱うべきでないテーマ」を確実に検出するための検査。
    """
    import hub_client
    import sites as sites_mod
    cfgs = sites_mod.load_all()
    owns = {sid: c.get("owns", []) for sid, c in cfgs.items()}
    if not hub_client.enabled():
        print("TERRITORY_CHECK=skip （HUB_URL未設定）")
        return []

    try:
        rows = hub_client.all_kw(strict=True)
    except Exception as e:
        # 読めなかったのを「侵食0件」と扱うと TERRITORY_OK=yes と出てしまう
        print(f"TERRITORY_CHECK=skip （台帳を読めません: {str(e)[:60]}）")
        return []
    bad = []
    for k in rows:
        site, kw = k.get("site"), k.get("keyword", "")
        if site not in owns or k.get("status") == "対象外":
            continue  # 取り下げ済みのKWは書かれないため検査対象から外す
        low = kw.lower()
        # 自サイトの所有語を含むなら、他サイトの語が混ざっていても自サイトのテーマとみなす
        if any(t.lower() in low for t in owns[site]):
            continue
        group = set(sites_mod.group_of(site))
        for other, terms in owns.items():
            if other == site or other not in group:   # 別の会社の担当の語は、この社の台帳の侵食ではない
                continue
            hit = next((t for t in terms if t.lower() in low), None)
            if hit:
                bad.append({"site": site, "keyword": kw, "status": k.get("status", ""),
                            "owner": other, "term": hit})
                break

    print(f"TERRITORY_CHECK: 侵食 {len(bad)}件")
    if not bad:
        print("TERRITORY_OK=yes")
        return []
    print("TERRITORY_OK=no")
    for b in bad:
        print(f"  [{_site_name(b['site'])}] {_t(b['site'], b['keyword'])}（{b['status']}）"
              f" ← 「{_t(b['owner'], b['term'])}」は {_site_name(b['owner'])} の担当領域")
    print(f"\n→ 対処: 上記KWを {_site_name(b['site'])} の台帳から取り下げるか、担当サイトへ移す。"
          "\n  そのまま書くと同じ会社のサイトどうしで検索評価を奪い合う。")
    return bad



def _gsc():
    """GSCへの接続。候補ごとに作り直すと遅い"""
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import gsc_detail as G
        return G.client()
    except Exception:
        return None


def _page_stats(site_ids, sc=None):
    """サイトごとに、ページ別の表示回数をまとめて取る。

    重複の疑いが出るたびにGSCを叩くと遅い。1サイト1回で済ませる。
    取れないときは空を返し、判定は「分からない」に倒す。
    """
    import sites as sites_mod
    from datetime import date, timedelta
    out = {}
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import gsc_detail as G
        sc = sc or G.client()
        if sc is None:
            return out
    except Exception:
        return out
    end = date.today() - timedelta(days=3)
    start = end - timedelta(days=27)
    for sid in site_ids:
        cfg = sites_mod.load_all().get(sid)
        if not cfg:
            continue
        try:
            # 失敗を [] で受けると「どちらも出ていない」で clear に化ける。unknown に倒す
            rows = G.q(sc, cfg["domain"], str(start), str(end), ["page"], 2000,
                       raise_errors=True)
        except Exception:
            continue
        out[sid] = {r["keys"][0].rstrip("/").rsplit("/", 1)[-1]:
                    {"imp": r["impressions"], "pos": r["position"]} for r in rows}
    return out


def _shared_queries(site_id, a_slug, b_slug, limit=5, sc=None):
    """2つのページが同じ検索語に出ているか。出ている語を返す"""
    import sites as sites_mod
    from datetime import date, timedelta
    cfg = sites_mod.load_all().get(site_id)
    if not cfg:
        return []
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import gsc_detail as G
        sc = sc or G.client()
    except Exception:
        return []
    end = date.today() - timedelta(days=3)
    start = end - timedelta(days=27)

    def qs(slug):
        body = {"startDate": str(start), "endDate": str(end),
                "dimensions": ["query"], "rowLimit": 200,
                "dimensionFilterGroups": [{"filters": [
                    {"dimension": "page", "operator": "contains",
                     "expression": f"/{slug}"}]}]}
        try:
            rows = sc.searchanalytics().query(
                siteUrl=f"https://{cfg['domain']}/", body=body).execute().get("rows", [])
        except Exception:
            return None
        return {r["keys"][0]: (r["impressions"], r["position"]) for r in rows}

    a, b = qs(a_slug), qs(b_slug)
    # 取れなかったのを「同じ語に出ていない」と数えると clear に化ける。呼び出し側で unknown にする
    if a is None or b is None:
        return None
    both = set(a) & set(b)
    return sorted(((k, a[k][0] + b[k][0], a[k][1], b[k][1]) for k in both),
                  key=lambda x: -x[1])[:limit]


def judge_overlap(hits):
    """類似度で挙がった候補を、実績で仕分ける。

    タイトルが似ているだけでは食い合いにならない。実際、類似度0.52〜0.53で
    挙がった2組は、どちらも表示が月5〜6回か、そもそも検索結果に出ていなかった。
    実害の無いものを毎日TODOに出すと、本当に対処すべきものが埋もれる。

    verdict は3つ:
      conflict … 同じ語に両方が出ている。取り下げの検討が要る
      clear    … 少なくとも一方が検索結果に出ていない。食い合いようがない
      unknown  … GSCを引けなかった。判断しない
    """
    sc = _gsc()
    stats = _page_stats({h["site"] for h in hits}, sc)
    for h in hits:
        st = stats.get(h["site"])
        if st is None:
            h["verdict"], h["why"] = "unknown", "GSCを引けませんでした"
            continue
        a = st.get(h["mine"]["slug"], {}).get("imp", 0)
        b = st.get(h["theirs"]["slug"], {}).get("imp", 0)
        h["imp"] = (a, b)
        if a == 0 or b == 0:
            who = ("どちらも" if a == 0 and b == 0
                   else ("自作側が" if a == 0 else "既存側が"))
            h["verdict"] = "clear"
            h["why"] = f"{who}検索結果に出ていません（表示 自作{a}回 / 既存{b}回）"
            continue
        shared = _shared_queries(h["site"], h["mine"]["slug"],
                                 h["theirs"]["slug"], sc=sc)
        if shared is None:
            h["verdict"], h["why"] = "unknown", "GSCで検索語を引けませんでした"
            continue
        h["shared"] = shared
        if shared:
            h["verdict"] = "conflict"
            h["why"] = (f"同じ語で両方が出ています（{len(shared)}語・"
                        f"表示 自作{a}回 / 既存{b}回）")
        else:
            h["verdict"] = "clear"
            h["why"] = (f"同じ語には出ていません（表示 自作{a}回 / 既存{b}回）")
    return hits


def external_dup_check():
    """自分が書いた記事と、同じサイトに元からある記事の重複を検査する。

    cross_site_check は「サイトをまたいだ」重複しか見ず、find_pairs は articles/ の中しか見ない。
    別リポジトリのサイト（コーポレート・補助金）は移管前からの記事を持つため、
    この2つの隙間に「同じサイトの既存記事と重複した新記事」が落ちる。
    """
    import sites as sites_mod
    cat2site = {c: sid for sid, cfg in sites_mod.load_all().items()
                for c in cfg.get("categories", {})}
    try:
        import external_index
        ext = external_index.load().get("sites", {})
    except Exception as e:
        print(f"EXTERNAL_DUP_CHECK=skip （外部サイトの記事一覧を取得できません: {e}）")
        return []

    # 配信先の一覧には、この管制塔が書いて配った記事も入る（sitemap を全部拾うため）。それを「元からある記事」と
    # 取り違えると、自社の記事どうしを両向きに取り下げて301の輪になる（2026-10-12 の点検）。自社で書いた記事
    # （作業場所・統合済み・取り下げ済み）は相手の側から外す。自社の記事どうしの重なりは auto_merge が扱う
    ours = {p.stem for p in (ROOT / "articles").glob("*.md")} | {p.stem for p in (ROOT / "articles" / "_merged").glob("*.md")}
    try:
        import client_private as CP
        ours |= {json.loads(x).get("slug", "") for x in CP.read_lines(ROOT / "data" / "retractions.jsonl")}
    except Exception:
        pass
    hits = []
    seen = set()
    for a in load_articles():
        site = cat2site.get(a["cat"])
        if not site or site not in ext:
            continue
        for e in ext[site]:
            if e["slug"] == a["slug"] or e["slug"] in ours or (e["slug"], a["slug"]) in seen:
                continue
            seen.add((a["slug"], e["slug"]))
            s = dice(a["title"], e["title"])
            if s >= WARN:
                hits.append({"score": round(s, 2), "site": site, "mine": a, "theirs": e})
    hits.sort(key=lambda h: -h["score"])

    print(f"EXTERNAL_DUP_CHECK: {len(load_articles())}記事 × 既存記事を突合 / "
          f"タイトルが似ている {len(hits)}組")
    if not hits:
        print("EXTERNAL_DUP=no")
        return []

    # 似ているだけでは食い合いにならない。実績で仕分ける
    hits = judge_overlap(hits[:10])
    real = [h for h in hits if h.get("verdict") == "conflict"]
    print(f"  うち実際に同じ語で並んでいる: {len(real)}組")
    print("EXTERNAL_DUP=yes" if real else "EXTERNAL_DUP=no")

    for h in hits:
        mark = {"conflict": "×", "clear": "―", "unknown": "?"}.get(h.get("verdict"), "?")
        print()
        # お客様の社は、先方の既存記事の題・URL・検索語を CI のログに出さない（伏せる語の一覧に無い。2.1 節）
        if not _open(h["site"]):
            print(f"  {mark} [{h['score']}] {_site_name(h['site'])} の既存記事とタイトルが似ています"
                  f"（お客様の記事のため題・URL は出しません）")
            continue
        print(f"  {mark} [{h['score']}] {h['site']} の既存記事とタイトルが似ています")
        print(f"    自作: {h['mine']['title']}（{h['mine']['slug']}）")
        print(f"    既存: {h['theirs']['title']}")
        print(f"          {h['theirs']['url']}")
        print(f"    判定: {h.get('why', '')}")
        for kw, imp, pa, pb in h.get("shared", [])[:3]:
            print(f"      ・{kw[:30]:<30} 表示{imp:>4}回（自作{pa:.0f}位 / 既存{pb:.0f}位）")
        if h.get("verdict") == "conflict":
            print("    → 対処: 既存記事が先にあるため自作側を取り下げ、既存記事へ301で転送する")
        elif h.get("verdict") == "clear":
            print("    → いまは実害がありません。表示が出てから再判定します")
    return real


def _invader_refuses(front, invader):
    """記事の狙う語を、移す先の社が担当の外（kw_fit の判定2）とするか。移す先が受け取らない語なら、
    本文に移す先の語が多くても領域外として報告しない。「aio 外注」の記事は、担当の語に「外注」を持つ社の領域と
    判定されたが、その社にとって aio は担当の外の文脈だった（2026-10-20）"""
    kw = (re.search(r"^keyword:\s*(.+?)\s*$", front, re.M) or [None, ""])[1].strip("\"'")
    if not kw:
        return False
    try:
        import kw_fit
        return kw_fit.judge_new(kw, invader)[0] >= 2
    except Exception:  # noqa: BLE001  判定が読めなければ従来どおり報告する
        return False


def written_territory_check():
    """公開済み記事の本文を検査し、他サイトの領域を主題にしているものを報告する。

    KW台帳の検査（territory_check）は「これから書くKW」しか見ない。
    書き上がった記事が結果的に他サイトの話題になっているケースは、本文で確認するしかない。
    """
    import sites as sites_mod
    cat2site = {c: sid for sid, cfg in sites_mod.load_all().items()
                for c in cfg.get("categories", {})}
    bad = []
    for p in sorted((ROOT / "articles").glob("*.md")):
        t = p.read_text(encoding="utf-8-sig")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
        if not m:
            continue
        title = (re.search(r"^title:\s*(.+?)\s*$", m.group(1), re.M) or [None, ""])[1]
        cat = (re.search(r"^category:\s*(.+?)\s*$", m.group(1), re.M) or [None, ""])[1]
        site = cat2site.get(cat.strip())
        if not site:
            continue
        invader, scores = article_territory(title.strip('"'), m.group(2), site)
        if invader and not _invader_refuses(m.group(1), invader):
            bad.append((p.stem, site, invader, scores))

    print(f"WRITTEN_TERRITORY_CHECK: {len(list((ROOT / 'articles').glob('*.md')))}記事の本文を検査 "
          f"/ 領域外 {len(bad)}件")
    if not bad:
        print("WRITTEN_TERRITORY_OK=yes")
        return []
    print("WRITTEN_TERRITORY_OK=no")
    for slug, site, invader, scores in bad:
        print(f"\n  {_t(site, slug, '記事')}: {_site_name(site)} に置かれているが、主題は {_site_name(invader)} の領域")
        print(f"    領域スコア { {_site_name(k): v for k, v in scores.items()} }")
        print(f"    → 対処: 記事を取り下げるか、{_site_name(invader)} へ配信し直して旧URLを301で転送する")
    return bad


# ── 公開後の食い合い（GSCの実データ） ───────────────────────
# 上の類似度検査は「書く前」に止めるためのもの。似ていない記事どうしでも、
# 同じ検索語で自社ページが並べば検索エンジンはどれを評価するか決められず、
# どれも上がらない。これは実際に検索された結果を見ないと分からない。
#
# 一覧・カテゴリ・トップは構造上どうしても出るため、下位に沈んでいる限りは
# 数えない。記事どうしの競合と、明確に足を引っ張っている場合だけ挙げる。
LIST_PAGES = ("blog", "glossary", "aio", "seo", "meo", "ai-marketing",
              "diagnosis", "top", "lp")
MIN_IMP = 8        # 表示がこれ未満の語は誤差
GAP = 25           # 1位ページとの順位差がこれ以上なら「足を引っ張っている」


def _slug(url):
    return url.rstrip("/").split("/")[-1] or "top"


# 用語集（/glossary/。2026-09-24 開始）は記事の定義ブロックから機械で作るため、
# 記事と同じ語で表示を取り始めている（実測 2026-10-05: AI集客ラボで60語）。
# _slug だと /glossary/<id>/ が id になり、一覧ページとも記事とも区別できなかった。
# 用語集が記事より上に出る組は知らせるだけにする（noindex・正規URLは機械で変えない）
def is_glossary(url):
    from urllib.parse import urlparse
    return (urlparse(url).path if "//" in url else url).startswith("/glossary/")


def glossary_pairs(rows, article_slugs, min_imp=MIN_IMP):
    """同じ検索語で、用語集のページが記事より上に出ている組。rows は GSC の query×page の行"""
    import collections
    g = collections.defaultdict(list)
    for x in rows:
        g[x["keys"][0]].append(x)
    out = []
    for kw, v in g.items():
        gl = [x for x in v if is_glossary(x["keys"][1])]
        ar = [x for x in v if not is_glossary(x["keys"][1]) and _slug(x["keys"][1]) in article_slugs]
        if not gl or not ar:
            continue
        top_g = min(gl, key=lambda x: x["position"])
        top_a = min(ar, key=lambda x: x["position"])
        if top_g["position"] >= top_a["position"] or top_g["impressions"] + top_a["impressions"] < min_imp:
            continue
        out.append({"kw": kw, "imp": top_g["impressions"] + top_a["impressions"],
                    "glossary": (top_g["keys"][1], top_g["position"], top_g["impressions"]),
                    "article": (_slug(top_a["keys"][1]), top_a["position"], top_a["impressions"])})
    out.sort(key=lambda x: -x["imp"])
    return out


def serp_overlap(days=28, min_imp=MIN_IMP, gl=None):
    """同じ検索語に自社の複数ページが出ている状態を、GSCの実績から拾う。
    gl にリストを渡すと、用語集が記事より上に出る組をそこへ足す（用語集は記事どうしの組から外す）"""
    import collections
    from datetime import date, timedelta
    sys.path.insert(0, str(ROOT / "scripts"))
    import gsc_detail as G
    import sites as S

    sc = G.client()
    end = date.today() - timedelta(days=3)
    start = end - timedelta(days=days - 1)
    out = []
    serp_overlap.failed = False
    for sid, cfg in S.load_all().items():
        try:
            rows = G.q(sc, cfg["domain"], str(start), str(end), ["query", "page"], 5000,
                       raise_errors=True)
        except Exception as e:
            print(f"  {sid}: GSCから取得できません（{str(e)[:50]}）")
            serp_overlap.failed = True
            continue
        if gl is not None:
            slugs = {a["slug"] for a in load_articles() if S.find_category_owner(a["cat"]) == sid}
            gl += [dict(h, site=sid) for h in glossary_pairs(rows, slugs, min_imp)]
        g = collections.defaultdict(list)
        for x in rows:
            if is_glossary(x["keys"][1]):
                continue
            g[x["keys"][0]].append((_slug(x["keys"][1]), x["position"], x["impressions"]))
        for kw, v in g.items():
            if len(v) < 2:
                continue
            tot = sum(p[2] for p in v)
            if tot < min_imp:
                continue
            v.sort(key=lambda y: y[1])
            win = v[0]
            # 足を引っ張っている側だけ挙げる。一覧ページは大きく離れていれば無視する
            drags = [x for x in v[1:]
                     if not (x[0] in LIST_PAGES and x[1] - win[1] >= GAP)]
            if not drags:
                continue
            out.append({"site": sid, "kw": kw, "imp": tot,
                        "win": win, "drag": drags})
    out.sort(key=lambda x: -x["imp"])
    return out


def glossary_report(gl, failed=False):
    """用語集が記事より上に出る組を知らせる。印は GLOSSARY_OK"""
    print(f"GLOSSARY_OVERLAP: 同じ検索語で用語集が記事より上に出ている {len(gl)}語")
    for h in gl[:20]:
        g, a = h["glossary"], h["article"]
        print(f"  要対応: [{_site_name(h['site'])}] 「{_t(h['site'], h['kw'])}」で用語集 {g[1]:.1f}位"
              f"（{_t(h['site'], g[0].split('//')[-1], 'URL')}・表示{g[2]}）が"
              f"記事 {_t(h['site'], a[0], 'URL')} {a[1]:.1f}位（表示{a[2]}）より上")
    if len(gl) > 20:
        print(f"  ほか{len(gl) - 20}語")
    if gl:
        print("  対処: 記事を勝たせるなら用語集の定義から記事へのリンクを確かめ、用語集の扱い"
              "（noindex・正規URL）は人が決める（機械では変えません）")
    print(f"GLOSSARY_OK={'no' if gl else ('unknown' if failed else 'yes')}")


def serp_overlap_check(days=28):
    gl = []
    hits = serp_overlap(days, gl=gl)
    glossary_report(gl, getattr(serp_overlap, "failed", False))
    print()
    print(f"SERP_OVERLAP: 同じ検索語に自社の複数ページが出ている {len(hits)}語")
    if not hits:
        print("SERP_OVERLAP_FOUND=no")
        return hits
    print("SERP_OVERLAP_FOUND=yes")
    for h in hits[:20]:
        w = h["win"]
        print(f"  [{_site_name(h['site'])}] 「{_t(h['site'], h['kw'])}」表示{h['imp']}")
        print(f"      勝たせる  {w[1]:5.1f}位 {_t(h['site'], w[0], 'URL')}")
        for d in h["drag"]:
            print(f"      下げる    {d[1]:5.1f}位 {_t(h['site'], d[0], 'URL')}（表示{d[2]}）")
    if len(hits) > 20:
        print(f"  ほか{len(hits) - 20}語")
    print()
    print("  対処: 勝たせる側へ内部リンクを集め、下げる側からはその語の見出しを外す。"
          "同型の記事なら統合する")
    return hits


def main():
    if "--serp" in sys.argv:
        serp_overlap_check()
        return
    if "--glossary" in sys.argv:
        gl = []
        serp_overlap(gl=gl)
        glossary_report(gl, getattr(serp_overlap, "failed", False))
        return
    if "--cross" in sys.argv:
        cross_site_check()
        print()
        territory_check()
        print()
        written_territory_check()
        print()
        external_dup_check()
        return

    arts = load_articles()
    pairs = find_pairs(arts)
    print(f"CANNIBAL_CHECK: {len(arts)}記事を検査 / 重複疑い {len(pairs)}組")
    if not pairs:
        print("CANNIBAL_FOUND=no")
        return
    print("CANNIBAL_FOUND=yes")
    for p in pairs:
        action = "統合候補（auto_merge が GSC 実績で判断し301つきで統合する。手で原稿を削除しない）" if p["score"] >= STRONG \
            else "差別化（H1・メタ・冒頭結論の切り口を分ける／片方を対象読者で限定する）"
        sa, sb = _art_site(p['a']['slug']), _art_site(p['b']['slug'])
        print(f"\n[{p['score']}] {_t(sa, p['a']['slug'], '記事')}  ×  {_t(sb, p['b']['slug'], '記事')}")
        print(f"  A: {_t(sa, p['a']['title'], '記事')}")
        print(f"  B: {_t(sb, p['b']['title'], '記事')}")
        print(f"  タイトル類似 {p['title_sim']} / H2構成の重なり {p['h2_overlap']}")
        print(f"  → 推奨対処: {action}")
    sys.exit(0)


if __name__ == "__main__":
    main()
