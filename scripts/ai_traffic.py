# -*- coding: utf-8 -*-
"""AI検索の数字を1つにつなぐ（週次・月次・全社・日次の元）。2026-12-11

つなぐもの（どれも追加の課金なし・いまの鍵のまま）:
  1. Search Console の生成AI（API。2026-12-09 から `scope=generativeAi`）… 表示・クリック・割合・ページ別
  2. GA4 … ChatGPT・Perplexity などからの訪問・着地ページ・問い合わせの送信
  3. 引用の実測（ai_cite_check）… AIの答えに自社が出た語の数と、出たページ
  4. AIクローラーの訪問（ai_crawl_log。自社の3サイトだけ）

    python scripts/ai_traffic.py                # 直近の1週を表示（お客様の社は件数を出さない）
    python scripts/ai_traffic.py --check        # 週次の検査（findings）。月の記録も更新する。印: GENAI_OK=yes/no
    python scripts/ai_traffic.py --sync --from 2026-06   # 月の記録を埋め直す

読み違えやすい所（数字を出す前に必ず守る）:
  - 生成AIの表示・クリックは、検索全体（overall）の**内数**。足さない
  - Google の AI による概要・AIモードからの訪問は、GA4 では普通の Google 検索に入る。GA4 の「AI経由」は ChatGPT など
    Google 以外（と Gemini アプリ）なので、Search Console のクリックと足さない
  - 順位と検索語は出ない。ページ別を足すとサイトの合計を超えることがある（合計はサイト単位で数えた値を使う）
  - データは 2026-05-18 から。確定まで2〜3日かかる。権限の無い社・始まる前の月は「未取得」にし、0 と書かない
"""
import argparse
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

SA = ROOT / "indexing-service-account.json"
START = date(2026, 5, 18)      # 生成AIの記録の始まり（Google の公式文書）
LAG = 3                        # 確定まで待つ日数
SCOPES = ["https://www.googleapis.com/auth/webmasters.readonly"]
API = "https://www.googleapis.com/webmasters/v3/sites/{}/searchAnalytics/query"
PAGE_DAYS = 28                 # ページ別は4週で見る（1週では1ページあたりの数が小さすぎる）
# 生成AIの平均クリック率は約1.5%（5サイト・4週で64/4,231。2026-12-11）。20回で0クリックは普通に起きるので、
# 平均どおりなら95%の確率で1回は開かれる200回を境にする（20回のときは14本を誤って直す対象に挙げていた）
SHOWN_MIN, SEARCH_MIN = 200, 100
# 記事でないページ（診断・著者・LP・業種の一覧）。記事の直し方を勧めない
NOT_ARTICLE = re.compile(r"^/(tools|author|authors|lp|industry|data|tag|category|service|services|works|case|company|about|contact)/")

_SESSION = None


class NoAccess(Exception):
    """Search Console の権限が無い（導入直後のお客様など）。0 ではなく未取得として扱う"""


def session():
    global _SESSION
    if _SESSION is None:
        import gcreds
        from google.auth.transport.requests import AuthorizedSession
        _SESSION = AuthorizedSession(gcreds.load(SA, SCOPES))
    return _SESSION


def post(domain, body):
    """searchanalytics.query を1回。googleapiclient の控え（discovery）に scope が無い版でも効くよう直接呼ぶ"""
    url = API.format(quote(f"https://{domain}/", safe=""))
    err = ""
    for _ in range(2):
        try:
            r = session().post(url, json=body, timeout=60)
        except Exception as e:
            err = str(e)[:120]
            continue
        if r.status_code == 200:
            return r.json().get("rows") or []
        if r.status_code in (403, 404):
            raise NoAccess(str(r.status_code))
        err = f"HTTP {r.status_code} {r.text[:120]}"
    raise RuntimeError(err)


def _body(start, end, scope, dims=(), limit=25000):
    b = {"startDate": start.isoformat(), "endDate": end.isoformat(), "type": "web", "rowLimit": limit}
    if scope != "overall":
        b["scope"] = scope
    if dims:
        b["dimensions"] = list(dims)
    return b


def _pair(rows):
    x = rows[0] if rows else {}
    return {"imp": int(x.get("impressions", 0)), "clk": int(x.get("clicks", 0))}


def trust(gen, overall):
    """scope が効いているか。知らない項目を API が黙って捨てると検索全体の数字が返る。内数が全体と同じ・全体を超えるなら使わない"""
    if gen["imp"] > overall["imp"]:
        return False
    return not (overall["imp"] >= 100 and gen["imp"] == overall["imp"])


def google(domain, start, end):
    """その期間の生成AIの表示・クリックと、検索全体の表示・クリック。データの始まる前の期間は None"""
    start = max(start, START)
    if end < start:
        return None
    gen = _pair(post(domain, _body(start, end, "generativeAi")))
    allv = _pair(post(domain, _body(start, end, "overall")))
    if not trust(gen, allv):
        raise RuntimeError("生成AIの数字が検索全体と同じか超えています（scope が効いていない疑い）")
    return {"imp": gen["imp"], "clk": gen["clk"], "all_imp": allv["imp"], "all_clk": allv["clk"]}


def path_of(url):
    """ページの鍵。genai_import と同じ（/ で始まり / で終わるパス）。# と ? の後ろは同じページとして足す"""
    return (urlsplit(url).path or "/").rstrip("/") + "/"


def google_pages(domain, start, end, scope="generativeAi"):
    """{パス: {"imp", "clk"}}"""
    out = {}
    for x in post(domain, _body(max(start, START), end, scope, ["page"])):
        p = out.setdefault(path_of(x["keys"][0]), {"imp": 0, "clk": 0})
        p["imp"] += int(x["impressions"])
        p["clk"] += int(x["clicks"])
    return out


def google_weeks(domain, ws):
    """週ごとの値。日別を1回で取って週に分ける（週の数だけ呼ばない）。その週のデータが無い（始まる前）なら None"""
    s, e = max(ws[0][0], START), ws[-1][1]
    if e < s:
        return [None] * len(ws)
    got = {}
    for scope in ("generativeAi", "overall"):
        got[scope] = {x["keys"][0]: x for x in post(domain, _body(s, e, scope, ["date"]))}
    out = []
    for ws_, we in ws:
        if ws_ < START:
            out.append(None)
            continue
        days = [(ws_ + timedelta(days=i)).isoformat() for i in range((we - ws_).days + 1)]

        def total(scope, k):
            return int(sum(got[scope].get(d, {}).get(k, 0) for d in days))
        rec = {"imp": total("generativeAi", "impressions"), "clk": total("generativeAi", "clicks"),
               "all_imp": total("overall", "impressions"), "all_clk": total("overall", "clicks")}
        if not trust(rec, {"imp": rec["all_imp"]}):
            raise RuntimeError("生成AIの数字が検索全体と同じか超えています（scope が効いていない疑い）")
        out.append(rec)
    return out


# ── GA4 ────────────────────────────────────────────────

def _ga(prop, start, end, dims, metrics, event=""):
    import gcreds
    from google.analytics.data_v1beta import BetaAnalyticsDataClient
    from google.analytics.data_v1beta.types import (DateRange, Dimension, Filter, FilterExpression, Metric,
                                                    RunReportRequest)
    c = BetaAnalyticsDataClient(credentials=gcreds.load(SA, ["https://www.googleapis.com/auth/analytics.readonly"]))
    req = RunReportRequest(property=f"properties/{prop}", limit=50000,
                           date_ranges=[DateRange(start_date=start.isoformat(), end_date=end.isoformat())],
                           dimensions=[Dimension(name=d) for d in dims], metrics=[Metric(name=m) for m in metrics])
    if event:
        req.dimension_filter = FilterExpression(filter=Filter(
            field_name="eventName", string_filter=Filter.StringFilter(value=event)))
    return [([v.value for v in r.dimension_values], [int(float(v.value)) for v in r.metric_values])
            for r in c.run_report(req).rows]


def _ga_leads(prop, start, end, dims):
    """問い合わせの送信。記録名はサイトで違い（lead_capture・generate_lead）、コーポレートは1回の送信で両方出す。
    lead_reconcile と同じく、足さずに多い方を取る（lead_capture だけだと generate_lead の社が常に0になる）"""
    from lead_reconcile import EVENTS
    out = {}
    for ev in EVENTS:
        for key, (n,) in _ga(prop, start, end, dims, ["eventCount"], event=ev):
            out[tuple(key)] = max(out.get(tuple(key), 0), n)
    return out.items()


def ga4_weeks(prop, ws):
    """週ごとの AI 経由の訪問 {"sessions", "engaged", "engines": {表示名: 訪問}, "leads"}"""
    from daily_kpi import ai_label
    out = [{"sessions": 0, "engaged": 0, "engines": {}, "leads": 0} for _ in ws]

    def week(day):
        d = date(int(day[:4]), int(day[4:6]), int(day[6:8]))
        return next((i for i, (s, e) in enumerate(ws) if s <= d <= e), None)
    s, e = ws[0][0], ws[-1][1]
    for (day, src), (n, eng) in _ga(prop, s, e, ["date", "sessionSource"], ["sessions", "engagedSessions"]):
        name, i = ai_label(src), week(day)
        if name and i is not None:
            out[i]["sessions"] += n
            out[i]["engaged"] += eng
            out[i]["engines"][name] = out[i]["engines"].get(name, 0) + n
    for (day, src), n in _ga_leads(prop, s, e, ["date", "sessionSource"]):
        i = week(day)
        if ai_label(src) and i is not None:
            out[i]["leads"] += n
    return out


def ga4_pages(prop, start, end):
    """{パス: {"ses": AI経由の訪問, "leads": 送信, "engines": Counter}}"""
    from daily_kpi import ai_label
    out = defaultdict(lambda: {"ses": 0, "leads": 0, "engines": Counter()})
    for (src, page), (n,) in _ga(prop, start, end, ["sessionSource", "landingPage"], ["sessions"]):
        name = ai_label(src)
        if name and page not in ("", "(not set)"):
            out[path_of(page)]["ses"] += n
            out[path_of(page)]["engines"][name] += n
    for (src, page), n in _ga_leads(prop, start, end, ["sessionSource", "landingPage"]):
        if ai_label(src) and page not in ("", "(not set)"):
            out[path_of(page)]["leads"] += n
    return dict(out)


# ── 引用の実測・AIクローラー ─────────────────────────────

def cites(until=None):
    """いちばん新しい引用の実測 {"date", "sites": {社: {"cited","asked","pages": Counter}}}。until より後の実測は使わない"""
    import client_private as CP
    out = {"date": "", "sites": {}}
    for name in reversed(CP.citation_months()):
        m = CP.load_citations(name).get("measured") or {}
        if until and str(m.get("date") or "9999") > until.isoformat():
            continue
        for sid, rec in (m.get("sites") or {}).items():
            if sid in out["sites"] or not rec.get("queries"):
                continue               # 1語も答えが取れなかった回は引用0ではなく不明
            pages = Counter()
            for it in rec.get("items") or []:
                urls = {u for r in (it.get("engines") or {}).values() for u in (r.get("ours") or [])}
                for p in {path_of(u) for u in urls}:
                    pages[p] += 1
            out["sites"][sid] = {"cited": rec.get("cited", 0), "asked": rec["queries"], "pages": pages,
                                 "date": str(m.get("date") or "")}
        out["date"] = out["date"] or str(m.get("date") or "")
    return out


def crawls(end, days=PAGE_DAYS):
    """{社: Counter(パス: 回数)}。記録の無い社（お客様の社・入口を入れていない社）は入らない"""
    out = defaultdict(Counter)
    try:
        import ai_crawl_log as L
        for r in L.window(L.load(), end, days):
            out[r["site"]][path_of(r["path"])] += int(r.get("n", 0))
    except Exception:
        return {}
    return dict(out)


# ── つなぐ ──────────────────────────────────────────────

NEXT = {"lead": "同じ型を近い語の記事へ広げる", "shown": "冒頭に、答えだけで済まない中身を足す",
        "read": "前半に、その語に合う相談の入口を置く", "search": "見出しの直後に、結論の1文と数字の表を足す"}
WHY = (f"次の一手の見方: 「{NEXT['shown']}」＝AIの答えに{SHOWN_MIN}回以上出て一度も開かれていない／"
       f"「{NEXT['read']}」＝AIから5回以上読まれて問い合わせが無い／"
       f"「{NEXT['search']}」＝検索で{SEARCH_MIN}回以上出るのにAIに使われていない／「{NEXT['lead']}」＝AIから問い合わせが来た")


def action(r):
    """1ページの次の一手。数字から決まるものだけ（感想を書かない）"""
    if NOT_ARTICLE.match(r["page"]) or r["page"].strip("/").count("/") < 1:
        return ""
    if r["leads"]:
        return NEXT["lead"]
    if r["imp"] >= SHOWN_MIN and r["clk"] == 0 and r["ses"] == 0:
        return NEXT["shown"]
    if r["ses"] + r["clk"] >= 5:
        return NEXT["read"]
    if r["imp"] == 0 and r["cite"] == 0 and r["all_imp"] >= SEARCH_MIN:
        return NEXT["search"]
    return ""


def join(gen, overall, ga, cite, crawl):
    """ページごとに1行。AIに出た順（表示→訪問→引用）。どれにも出ていないページは、検索の表示が多いものだけ残す"""
    out = []
    for p in set(gen) | set(ga) | set(cite) | set(overall):
        r = {"page": p, "imp": gen.get(p, {}).get("imp", 0), "clk": gen.get(p, {}).get("clk", 0),
             "ses": ga.get(p, {}).get("ses", 0), "leads": ga.get(p, {}).get("leads", 0),
             "cite": cite.get(p, 0), "crawl": crawl.get(p) if crawl is not None else None,
             "all_imp": overall.get(p, {}).get("imp", 0)}
        if crawl is not None and r["crawl"] is None:
            r["crawl"] = 0
        r["action"] = action(r)
        if r["imp"] or r["ses"] or r["cite"] or r["action"]:
            out.append(r)
    out.sort(key=lambda r: (-r["imp"], -r["ses"], -r["cite"], -r["all_imp"], r["page"]))
    return out


def collect(ws, conf, pages=True):
    """{社: {"weeks": [...], "ga": [...], "cite", "rows", "why"}}。取れなかったものは None と why（理由）"""
    ct, cr = cites(), crawls(ws[-1][1])
    end = ws[-1][1]
    start = end - timedelta(days=PAGE_DAYS - 1)
    out = {}
    for sid, cfg in sorted(conf.items()):
        rec = {"weeks": None, "ga": None, "cite": ct["sites"].get(sid), "rows": [], "why": []}
        gen, overall, ga = {}, {}, {}
        try:
            rec["weeks"] = google_weeks(cfg["domain"], ws)
            if pages:
                gen, overall = (google_pages(cfg["domain"], start, end, s) for s in ("generativeAi", "overall"))
        except NoAccess:
            rec["why"].append("Search Console の権限が未設定")
        except Exception as e:
            rec["why"].append(f"Search Console から取れず（{str(e)[:40]}）")
        prop = cfg.get("ga4_property_id")
        if not prop:
            rec["why"].append("GA4 が未接続")
        else:
            try:
                rec["ga"] = ga4_weeks(prop, ws)
                if pages:
                    ga = ga4_pages(prop, start, end)
            except Exception as e:
                rec["why"].append(f"GA4 から取れず（{str(e)[:40]}）")
        if pages:
            rec["rows"] = join(gen, overall, ga, (rec["cite"] or {}).get("pages") or {}, cr.get(sid))
        out[sid] = rec
    return out


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _n(v):
    return "未取得" if v is None else f"{v:,}"


def _cite(c):
    return "未計測" if not c else f'{c["cited"]}/{c["asked"]}語'


def weekly_sheets(ws, data, names, top=10):
    """週次レポートの節の中身。[(見出し, HTML)]。1つ目が5列の週次表、2つ目以降が社ごとのページ表"""
    first = []
    rows = ""
    for i, (s, e) in enumerate(ws):
        g = [r["weeks"][i] for r in data.values() if r["weeks"] and r["weeks"][i]]
        a = [r["ga"][i] for r in data.values() if r["ga"]]
        imp, clk = (sum(x["imp"] for x in g), sum(x["clk"] for x in g)) if g else (None, None)
        ses = sum(x["sessions"] for x in a) if a else None
        last = i == len(ws) - 1
        tot = [r["cite"] for r in data.values() if r["cite"]]
        cite = (f'{sum(c["cited"] for c in tot)}/{sum(c["asked"] for c in tot)}語' if tot else "未計測") if last else "—"
        rows += (f'<tr><td>{s.month}/{s.day}〜{e.month}/{e.day}</td><td class="num">{_n(imp)}</td>'
                 f'<td class="num">{_n(clk)}</td><td class="num">{_n(ses)}</td><td class="num">{cite}</td></tr>')
    head = ('<th>Google生成AIの表示</th><th>そのクリック</th><th>ChatGPTなどからの訪問</th><th>AIの答えでの引用</th>')
    first.append(f'<h3>全{len(data)}サイトの合計（週ごと）</h3><table><tr><th style="width:20%">週</th>{head}</tr>{rows}</table>')
    rows, why, dates = "", [], set()
    for sid, r in data.items():
        w = r["weeks"][-1] if r["weeks"] else None
        share = f'（検索の{w["imp"] / w["all_imp"] * 100:.0f}%）' if w and w["all_imp"] >= 100 else ""
        ga = r["ga"][-1] if r["ga"] else None
        eng = "・".join(f"{k}{v}" for k, v in sorted((ga or {}).get("engines", {}).items(), key=lambda x: -x[1])[:3])
        lead = f'・問い合わせ{ga["leads"]}' if ga and ga["leads"] else ""
        rows += (f'<tr><td>{esc(names.get(sid, sid))}</td><td class="num">{_n(w and w["imp"])}{share}</td>'
                 f'<td class="num">{_n(w and w["clk"])}</td>'
                 f'<td class="num">{_n(ga and ga["sessions"])}{f"（{esc(eng)}{lead}）" if eng else ""}</td>'
                 f'<td class="num">{_cite(r["cite"])}</td></tr>')
        if r["why"]:
            why.append(f'{names.get(sid, sid)}: {"、".join(r["why"])}')
        if r["cite"]:
            dates.add(r["cite"]["date"])
    first.append(f'<h3>サイト別（{ws[-1][0].month}/{ws[-1][0].day}〜{ws[-1][1].month}/{ws[-1][1].day}）</h3>'
                 f'<table><tr><th style="width:20%">サイト</th>{head}</tr>{rows}</table>')
    if why:
        first.append(f'<p class="note">取れなかったもの: {esc("／".join(why))}。空欄は0ではありません。</p>')
    first.append('<p class="note">Googleの生成AI（AIによる概要・AIモード）の表示とクリックは Search Console の実測で、検索全体の内数です。'
                 'そこからの訪問は GA4 では普通の Google 検索に入るため、ChatGPT などからの訪問とは足しません。'
                 f'引用は月1回の実測（{esc("・".join(sorted(dates)) or "まだありません")}）で、AIに聞いた語のうち自社が出典に出た語の数です。</p>')
    out = [("AI検索の週次表", "".join(first))]
    for sid, r in data.items():
        if not r["rows"]:
            continue
        crawl = any(x["crawl"] is not None for x in r["rows"])
        picked = r["rows"][:top]
        todo = [x for x in r["rows"][top:] if x["action"]]
        picked += sorted(todo, key=lambda x: (-x["imp"], -x["all_imp"]))[:4]
        body = "".join(
            f'<tr><td>{esc(x["page"][:44])}</td><td class="num">{x["imp"]:,}</td><td class="num">{x["clk"]}</td>'
            f'<td class="num">{x["ses"]}</td><td class="num">{x["leads"]}</td><td class="num">{x["cite"]}</td>'
            + (f'<td class="num">{x["crawl"] or 0}</td>' if crawl else "") + f'<td>{esc(x["action"])}</td></tr>' for x in picked)
        out.append((f'AI検索に出ているページ: {names.get(sid, sid)}',
                    f'<p class="note">直近{PAGE_DAYS}日。「問い合わせ」は、AIから来た訪問での送信の数（GA4）です。{esc(WHY)}</p>'
                    '<table><tr><th>ページ</th><th style="width:8%">AIの表示</th><th style="width:8%">クリック</th>'
                    '<th style="width:8%">AIからの訪問</th><th style="width:8%">問い合わせ</th><th style="width:8%">引用した語</th>'
                    + ('<th style="width:8%">AIの巡回</th>' if crawl else "")
                    + f'<th style="width:27%">次の一手</th></tr>{body}</table>'))
    return out


# ── 月（月次・全社レポート）──────────────────────────────

def _edge(ym):
    y, m = map(int, ym.split("-"))
    return date(y, m, 1), date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)


def last_months(n, today=None):
    t = today or date.today()
    out, y, m = [], t.year, t.month
    for _ in range(n):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y}-{m:02d}")
    return out[::-1]


def month(domain, ym, pages=True, today=None):
    """1か月の生成AIの数字。{"imp","clk","all_imp","all_clk","pages","through"}。始まる前の月・まだ確定日が無い月は None"""
    s, e = _edge(ym)
    end = min(e, (today or date.today()) - timedelta(days=LAG))
    if end < max(s, START):
        return None
    rec = google(domain, s, end)
    if rec is None:
        return None
    rec["through"] = end.isoformat()
    rec["full"] = s >= START and end == e
    rec["pages"] = google_pages(domain, s, end) if pages else {}
    return rec


def to_record(rec):
    """genai_impressions.json の1件の形。total・pages は CSV の取り込みと同じ"""
    return {"total": rec["imp"], "clicks": rec["clk"], "all_total": rec["all_imp"],
            "pages": {p: v["imp"] for p, v in sorted(rec["pages"].items(), key=lambda x: -x[1]["imp"])},
            "page_clicks": {p: v["clk"] for p, v in rec["pages"].items() if v["clk"]},
            "imported": date.today().isoformat(), "source": "api"}


def month_or_stored(sid, domain, ym):
    """レポート用。API → 取れなければ記録（CSV の取り込みを含む）→ 無ければ None。
    返す形は month() と同じ（記録から戻したときは stored=True。CSV の記録にはクリックが無いので None）"""
    try:
        rec = month(domain, ym)
        if rec:
            return rec
    except Exception:
        pass
    try:
        import genai_import as G
        x = (G.load().get(ym) or {}).get(sid)
    except Exception:
        x = None
    if not x:
        return None
    clicks = x.get("page_clicks") or {}
    return {"imp": x.get("total", 0), "clk": x.get("clicks"), "all_imp": x.get("all_total"), "all_clk": None,
            "through": _edge(ym)[1].isoformat(), "full": True, "stored": True,
            "pages": {p: {"imp": n, "clk": clicks.get(p, 0)} for p, n in (x.get("pages") or {}).items()}}


def sync(yms, sids=None, today=None):
    """月の記録（genai_impressions.json）を API の数字で書く。丸1か月そろった月だけ。返す: (書いた件数, {社: 理由})"""
    import genai_import as G
    import sites as S
    store, n, why = G.load(), 0, {}
    for sid, cfg in S.load_all().items():
        if sid == "sample" or (sids and sid not in sids):
            continue
        for ym in yms:
            if str(cfg.get("start_date") or "")[:7] > ym:
                continue                    # 始める前の月は数字が無いのが正しい
            try:
                rec = month(cfg["domain"], ym, today=today)
            except NoAccess:
                why[sid] = "Search Console の権限がありません"
                break
            except Exception as e:
                why[sid] = str(e)[:80]
                break
            if rec and rec["full"]:
                store.setdefault(ym, {})[sid] = to_record(rec)
                n += 1
    if n:
        G._save(store)
    return n, why


def day(domain, d):
    """1日の生成AIの表示・クリック（日次KPI用）。取れなければ None"""
    try:
        return google(domain, d, d)
    except Exception:
        return None


def check():
    """週次の検査。取れない社があれば 要対応:。月の記録（先月・先々月）も書く"""
    import sites as S
    n, why = sync(last_months(2))
    for sid, cfg in S.load_all().items():
        if sid in why:
            print(f"要対応: {S.public_id(sid)} の生成AIの表示・クリックを Search Console から取れません（{why[sid]}）")
    print(f"生成AIの表示・クリック: 先月・先々月の記録を {n}件 更新しました（Search Console の API）")
    print(f"GENAI_OK={'no' if why else 'yes'}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--sync", action="store_true")
    ap.add_argument("--from", dest="since", default="", help="--sync で埋める最初の月（YYYY-MM）")
    a = ap.parse_args()
    if a.check:
        return check()
    if a.sync:
        yms = [m for m in last_months(16) if m >= (a.since or "2026-06")]
        n, why = sync(yms)
        print(f"{yms[0]}〜{yms[-1]}: {n}件 記録しました" + (f"／取れなかった社 {len(why)}" if why else ""))
        return 0
    import sites as S
    import weekly_report as W
    ws = W.weeks(1)
    for sid, r in collect(ws, S.load_all(), pages=False).items():
        w, g = (r["weeks"] or [None])[-1], (r["ga"] or [None])[-1]
        if S.is_client(sid):           # CI のログは public。お客様の社の数字は出さない
            print(f"  {S.public_id(sid)}: {'取得しました' if w else '取れませんでした'}")
            continue
        print(f"  {sid}: 生成AIの表示 {_n(w and w['imp'])}・クリック {_n(w and w['clk'])}"
              f"／AI経由の訪問 {_n(g and g['sessions'])}／引用 {_cite(r['cite'])}"
              + (f"／{'、'.join(r['why'])}" if r["why"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
