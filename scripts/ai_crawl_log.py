# -*- coding: utf-8 -*-
"""AI のクローラーが自社の3サイトのどのページに来たかを、日ごとに data/ai_crawls.jsonl へ積む（2026-12-05）。

**なぜ要るか**: AI 検索に載るには、まず検索用の AI のクローラー（OAI-SearchBot・PerplexityBot・Claude-SearchBot など）が
ページを取りに来る必要がある。robots.txt と UA で「入れるか」は ai_crawler_check が見ているが、「実際に来たか」は
見えていなかった。7senses.co.jp の DNS は GMO で Cloudflare にゾーンが無いため、ゾーンのログ・AI Crawl Control・Logpush は
使えない。そこで Pages の入口（functions/_middleware.js）が UA の当たった要求だけを Workers Analytics Engine に書き、
ここが SQL API で前日分を集める。

    python scripts/ai_crawl_log.py              # 前日（JST）と、抜けた日（7日前まで）を集めて積む
    python scripts/ai_crawl_log.py --day 2026-12-04
    python scripts/ai_crawl_log.py --report     # 直近7日のボット別・サイト別と、30日来ていない記事の数
    python scripts/ai_crawl_log.py --bind       # Pages の binding（AI_CRAWLS）があるかを読むだけ
    python scripts/ai_crawl_log.py --bind --apply   # 無い project に binding を足す（運用者が手で1回。CI では呼ばない）

鍵: CLOUDFLARE_ACCOUNT_ID と CLOUDFLARE_ANALYTICS_TOKEN（Account Analytics: Read）。無ければ CLOUDFLARE_API_TOKEN を試す。
--bind --apply は Pages: Edit の鍵（CLOUDFLARE_API_TOKEN）を使う。
印: AI_CRAWL_OK=yes / no（binding が無く記録が無い）/ unset（鍵が無い）。集計が動かなかったときだけ終了コード1（8.7）。
自社の3サイトだけ（sites/<id>.json の ai_crawl_log。お客様の社には入れない）。IP は記録していない。
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import ai_bots  # noqa: E402

OUT = ROOT / "data" / "ai_crawls.jsonl"
API = "https://api.cloudflare.com/client/v4/accounts/{acc}"
DATASET = "ai_crawls"
BINDING = "AI_CRAWLS"
JST = timezone(timedelta(hours=9))
BACKFILL_DAYS = 7
UA = "Mozilla/5.0 (compatible; ss-aio-pipeline/1.0)"


class CfError(Exception):
    def __init__(self, status, text):
        super().__init__(f"HTTP {status} {text[:160]}")
        self.status, self.text = status, text


def env(name):
    v = os.environ.get(name, "").strip()
    if v:
        return v
    try:
        import notify_indexnow as NI
        return (NI.load_env().get(name) or "").strip()
    except Exception:
        return ""


def own_sites():
    """{ドメイン: サイトの id}（記録を入れた自社のサイトだけ）"""
    import sites as S
    return {c["domain"]: sid for sid, c in S.load_all().items()
            if c.get("ai_crawl_log") is True and not S.is_client(sid) and c.get("domain")}


def _call(method, url, token, body=None, ctype="application/json"):
    data = body.encode("utf-8") if isinstance(body, str) else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": ctype, "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raise CfError(e.code, e.read().decode("utf-8", "ignore")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise CfError(0, type(e).__name__) from None


def day_range(day):
    """JST の1日 → Analytics Engine の timestamp（UTC）で比べる [始め, 終わり)"""
    s = datetime(day.year, day.month, day.day, tzinfo=JST).astimezone(timezone.utc)
    e = s + timedelta(days=1)
    return s.strftime("%Y-%m-%d %H:%M:%S"), e.strftime("%Y-%m-%d %H:%M:%S")


def sql_for(day):
    s, e = day_range(day)
    return (f"SELECT blob1 AS bot, blob2 AS host, blob3 AS path, blob4 AS status, SUM(_sample_interval) AS hits "
            f"FROM {DATASET} WHERE timestamp >= toDateTime('{s}') AND timestamp < toDateTime('{e}') "
            f"GROUP BY blob1, blob2, blob3, blob4 FORMAT JSON")


def query(day, acc, token):
    d = _call("POST", API.format(acc=acc) + "/analytics_engine/sql", token, sql_for(day), ctype="text/plain")
    return d.get("data") or []


def to_rows(day, data, hosts):
    """SQL の行 → 積む行。検索エンジン（kind=engine）はページごとにすると量が多いので、サイトと状態ごとの合計（path "*"）。
    自社のドメイン以外（*.pages.dev の版の URL など）は数えず、件数だけ返す"""
    agg, other = Counter(), 0
    for r in data:
        host = str(r.get("host") or "").lower()
        sid = hosts.get(host)
        n = int(float(r.get("hits") or 0))
        if not sid:
            other += n
            continue
        bot = str(r.get("bot") or "")
        path = str(r.get("path") or "/") if ai_bots.kind_of(bot) != "engine" else "*"
        agg[(sid, bot, path, str(r.get("status") or ""))] += n
    rows = [{"date": day.isoformat(), "site": s, "bot": b, "path": p, "status": st, "n": n}
            for (s, b, p, st), n in sorted(agg.items())]
    return rows, other


def load(path=OUT):
    if not Path(path).is_file():
        return []
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def done_days(rows):
    return {r["date"] for r in rows if r.get("done")}


def append(rows, path=OUT):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("a", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def missing_days(have, today):
    """前日から BACKFILL_DAYS 日前まで、まだ積んでいない日（古い順）"""
    return [today - timedelta(days=i) for i in range(BACKFILL_DAYS, 0, -1)
            if (today - timedelta(days=i)).isoformat() not in have]


def collect(days, acc, token, hosts, path=OUT, q=query):
    """日ごとに集めて積む。返り値 (積んだ行数, 集めた日数, ほかのホストの件数, 表が無かったか)"""
    total = got = other_all = 0
    no_table = False
    for d in days:
        try:
            data = q(d, acc, token)
        except CfError as e:
            # 書き込みが1回も無いと表が無い（binding が無い・まだ来ていない）。鍵の誤りとは分ける
            if e.status in (400, 422) and re.search(r"(?i)unknown table|does not exist|not found", e.text):
                no_table = True
                break
            raise
        rows, other = to_rows(d, data, hosts)
        append(rows + [{"date": d.isoformat(), "done": True, "rows": len(rows)}], path)
        total += len(rows)
        got += 1
        other_all += other
    return total, got, other_all, no_table


# ---------------------------------------------------------------- 週次の集計

def window(rows, end, days):
    start = (end - timedelta(days=days - 1)).isoformat()
    return [r for r in rows if not r.get("done") and start <= r["date"] <= end.isoformat()]


def norm(path):
    p = re.sub(r"/index\.html$", "/", path or "/")
    return p.rstrip("/") or "/"


def no_search_visit(rows, pages, end, days=30):
    """{サイト: (記事の数, 検索用の AI のクローラーが days 日1回も来ていない記事の数)}。pages は {サイト: [パス]}"""
    search = set(ai_bots.names(kind="search"))
    seen = defaultdict(set)
    for r in window(rows, end, days):
        if r["bot"] in search:
            seen[r["site"]].add(norm(r["path"]))
    return {s: (len(ps), sum(1 for p in ps if norm(p) not in seen[s])) for s, ps in pages.items()}


def article_paths(domain, fixed=()):
    """本番の sitemap の末端のページ（下にページを持つ一覧・トップ・固定ページを除く）のパス"""
    import urllib.parse
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://{domain}/sitemap.xml",
                                                           headers={"User-Agent": UA}), timeout=30) as r:
            locs = re.findall(r"<loc>\s*(.*?)\s*</loc>", r.read().decode("utf-8", "ignore"))
    except Exception:
        return None
    paths = [norm(urllib.parse.urlsplit(u).path) for u in locs]
    parents = {p for p in paths if any(q != p and q.startswith(p.rstrip("/") + "/") for q in paths)}
    skip = {norm(x) for x in fixed} | {"/"}
    return sorted({p for p in paths if p not in parents and p not in skip})


def summary(rows, end, pages=None):
    """週次レポートの材料。{"bots": Counter, "sites": Counter, "kinds": Counter, "blocked": n, "since": 最初の日,
    "nosearch": {サイト: (記事, 来ていない)}}"""
    wk = window(rows, end, 7)
    out = {"bots": Counter(), "sites": Counter(), "kinds": Counter(), "blocked": 0,
           "since": min((r["date"] for r in rows if r.get("done")), default=None)}
    for r in wk:
        out["bots"][r["bot"]] += r["n"]
        out["sites"][r["site"]] += r["n"]
        out["kinds"][ai_bots.kind_of(r["bot"]) or "?"] += r["n"]
        if str(r.get("status", "")).startswith(("4", "5")) and r.get("status") != "404":
            out["blocked"] += r["n"]
    out["nosearch"] = no_search_visit(rows, pages or {}, end) if pages else {}
    return out


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def weekly_html(end=None, rows=None, pages=None, names=None):
    """週次レポート（scripts/weekly_report.py）の1頁。記録が無ければ空文字"""
    import sites as S
    rows = load() if rows is None else rows
    if not any(r.get("done") for r in rows):
        return ""
    end = end or (datetime.now(JST).date() - timedelta(days=1))
    conf = S.load_all()
    names = names or {sid: conf.get(sid, {}).get("name", sid) for sid in own_sites().values()}
    if pages is None:
        pages = {}
        for dom, sid in own_sites().items():
            ps = article_paths(dom, conf.get(sid, {}).get("fixed_pages") or ())
            if ps:
                pages[sid] = ps
    sm = summary(rows, end, pages)
    label = {"search": "AI検索の索引", "user": "人の指示で開く", "training": "学習", "engine": "検索エンジン"}
    bot_rows = "".join(f'<tr><td>{esc(b)}</td><td>{label.get(ai_bots.kind_of(b), "")}</td><td class="num">{n:,}</td></tr>'
                       for b, n in sm["bots"].most_common(12)) or '<tr><td colspan="3">この7日は記録がありません</td></tr>'
    site_rows = "".join(f'<tr><td>{esc(names.get(s, s))}</td><td class="num">{n:,}</td></tr>'
                        for s, n in sm["sites"].most_common())
    ns = "".join(f'<tr><td>{esc(names.get(s, s))}</td><td class="num">{a:,}</td><td class="num">{z:,}</td></tr>'
                 for s, (a, z) in sorted(sm["nosearch"].items()))
    since = sm["since"] or "—"
    short = sm["since"] and (end - date.fromisoformat(sm["since"])).days < 29
    note = (f'<p class="note">記録は {esc(since)} からです。30日に満たないため、「来ていない記事」は多めに出ます。</p>'
            if short else "")
    blocked = (f'<p class="note">AI のクローラーへの応答のうち、拒否・エラー（404を除く4xx・5xx）が {sm["blocked"]:,}件ありました。'
               "ai_crawler_check で塞がれていないか確かめてください。</p>" if sm["blocked"] else "")
    return f"""<h3>直近7日のボット別（{(end - timedelta(days=6)).isoformat()} 〜 {end.isoformat()}）</h3>
<table><tr><th>ボット</th><th style="width:22%">区分</th><th style="width:16%">回数</th></tr>{bot_rows}</table>
<h3>サイト別</h3>
<table><tr><th>サイト</th><th style="width:16%">回数</th></tr>{site_rows}</table>
<h3>30日間、検索用の AI のクローラーが1回も来ていない記事</h3>
<table><tr><th>サイト</th><th style="width:18%">記事</th><th style="width:22%">来ていない</th></tr>{ns}</table>
<p class="note">検索用は {esc("・".join(ai_bots.names(kind="search")))}。来ていない記事は AI 検索の索引に入っていない見込みが高く、
内部リンク・sitemap・IndexNow で見つけてもらう対象です。UA は名乗りなので、なりすましも数に入ります。</p>{note}{blocked}"""


# ---------------------------------------------------------------- binding（Pages の設定）

def projects():
    import sites as S
    return {sid: c["pages_project"] for sid, c in S.load_all().items()
            if c.get("ai_crawl_log") is True and not S.is_client(sid) and c.get("pages_project")}


def bind(apply=False):
    """Pages の project ごとに production の analytics_engine_datasets を読み、無ければ（--apply のとき）足す。
    wrangler の設定を持つ配信先（コーポレート）は設定が正本なので、site_files が wrangler.jsonc に足す（ここでは触らない）"""
    acc, token = env("CLOUDFLARE_ACCOUNT_ID"), env("CLOUDFLARE_API_TOKEN")
    if not (acc and token):
        print("  CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN がありません")
        return 1
    bad = 0
    for sid, pj in projects().items():
        url = API.format(acc=acc) + f"/pages/projects/{pj}"
        try:
            cur = (_call("GET", url, token).get("result") or {})
        except CfError as e:
            print(f"  × {pj}: 読めません（{e}）")
            bad += 1
            continue
        prod = (cur.get("deployment_configs") or {}).get("production") or {}
        have = (prod.get("analytics_engine_datasets") or {}).get(BINDING)
        print(f"  {'○' if have else '×'} {pj}: binding {BINDING} {'あり → ' + str(have.get('dataset')) if have else 'なし'}")
        if have or not apply:
            continue
        before = set((prod.get("env_vars") or {}).keys())
        body = {"deployment_configs": {"production": {"analytics_engine_datasets": {BINDING: {"dataset": DATASET}}}}}
        try:
            _call("PATCH", url, token, body)
            after = ((_call("GET", url, token).get("result") or {}).get("deployment_configs") or {}).get("production") or {}
        except CfError as e:
            print(f"    足せませんでした（{e}）")
            bad += 1
            continue
        lost = before - set((after.get("env_vars") or {}).keys())
        ok = BINDING in (after.get("analytics_engine_datasets") or {})
        print(f"    {'足しました' if ok else '足せていません'}。次の配信から有効です" + (f"。**消えた変数: {sorted(lost)}**" if lost else ""))
        bad += (not ok) or bool(lost)
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default="")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--bind", action="store_true")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    if a.bind:
        return bind(a.apply)
    if a.report:
        rows = load()
        end = datetime.now(JST).date() - timedelta(days=1)
        sm = summary(rows, end)
        print(f"■ AI のクローラーの訪問（直近7日・{end}まで）")
        for b, n in sm["bots"].most_common():
            print(f"  {b:<20} {n:>6,}回")
        for s, n in sm["sites"].most_common():
            print(f"  [{s}] {n:,}回")
        return 0

    acc = env("CLOUDFLARE_ACCOUNT_ID")
    token = env("CLOUDFLARE_ANALYTICS_TOKEN") or env("CLOUDFLARE_API_TOKEN")
    if not (acc and token):
        print("  CLOUDFLARE_ACCOUNT_ID と CLOUDFLARE_ANALYTICS_TOKEN（無ければ CLOUDFLARE_API_TOKEN）がありません")
        print("AI_CRAWL_OK=unset")
        return 0
    hosts = own_sites()
    today = datetime.now(JST).date()
    have = done_days(load())
    days = [date.fromisoformat(a.day)] if a.day else missing_days(have, today)
    if a.day and a.day in have:
        print(f"  {a.day} は積み済みです")
        print("AI_CRAWL_OK=yes")
        return 0
    if not days:
        print("  積む日がありません（前日まで積み済み）")
        print("AI_CRAWL_OK=yes")
        return 0
    try:
        n, got, other, no_table = collect(days, acc, token, hosts)
    except CfError as e:
        # 鍵の誤り・権限不足（Account Analytics: Read が要る）・通信の失敗。集計が動かなかったので1
        print(f"  Analytics Engine に問い合わせられません: {e}")
        print("  鍵に Account Analytics: Read があるか、CLOUDFLARE_ACCOUNT_ID が正しいかを確かめてください")
        return 1
    if no_table:
        print(f"要対応: AI のクローラーの記録がまだ1件もありません（Pages の binding {BINDING} → dataset {DATASET} が無い見込み。"
              "python scripts/ai_crawl_log.py --bind で確かめる）")
        print("AI_CRAWL_OK=no")
        return 0
    print(f"  {got}日分を積みました（{n}行。{OUT.relative_to(ROOT).as_posix()}）"
          + (f"／自社のドメイン以外への来訪 {other:,}件は数えていません" if other else ""))
    print("AI_CRAWL_OK=yes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
