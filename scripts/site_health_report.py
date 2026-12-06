# -*- coding: utf-8 -*-
"""Webサイト健康診断の詳しい版（全11分野・67項目）の下書きを作る。

4サイトの診断ページから届いた「詳しい版」の申込みは、管制塔の問い合わせ台帳に本文ごと残る
（functions/api/health-apply.js が「【Webサイト健康診断（詳しい版）の申込み】」で始まる文を送る）。
ここではその申込みを拾い、公開の診断と同じ判定（functions/api/health.js）を走らせ、聞き取りの答えと
外から無料で確かめられる検査（TLS の版・スマホのメニュー・キーボード操作・競合の診断・似たドメインなど）を足して、
見本と同じ形のレポートの下書き（HTML・PDF）と、担当が送る前に埋める確認表を作る。

  python scripts/site_health_report.py --pending            # 台帳の新しい申込みすべて（CI の定時）
  python scripts/site_health_report.py --url <URL> [--message-file 申込みの文.txt] [--provider 名前]
  オプション: --no-pdf（PDF を作らない）・--out <フォルダ>（置き場を変える。試すとき）

置き場は非公開の reports/site-health/<日付>-<印>/（private_store.reports_dir）。お客様の URL・社名・答えを含むため、
公開のリポジトリにもログにも出さない（ログは件数だけ）。お客様へ送るのは、担当が確認表の項目を埋めてから。
最後の行: SITE_HEALTH_DRAFTS=<作った件数>（検査が動かなかったときだけ終了コード1）
有料の API は使わない（運用者の決定「無料で測れるものだけ自動」）。AI の回答での言及と検索順位は担当が確かめる。
"""
import argparse
import datetime as dt
import functools
import hashlib
import http.server
import json
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.request
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=DeprecationWarning, module=__name__)  # TLS 1.0/1.1 を試すのは意図どおり

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
HEAD = "【Webサイト健康診断（詳しい版）の申込み】"
UA = "Mozilla/5.0 (compatible; SS-SiteHealth/1.0; +https://ai.7senses.co.jp/tools/site-health/)"
OWN_PROVIDER = {"ai-lab": "セブンセンシズ株式会社", "corporate": "セブンセンシズ株式会社"}


# ---------- 申込みの文を読む ----------

def parse_message(text):
    """health-apply.js が組み立てた文から、対象・聞き取り・競合・オプション・申込み元を取り出す"""
    out = {"url": "", "answers": {}, "comps": [], "options": [], "src": ""}
    part = ""
    for line in str(text or "").splitlines():
        line = line.strip()
        if line.startswith("対象: "):
            out["url"] = line[4:].strip()
        elif line.startswith("■ "):
            part = line[2:]
        elif line.startswith("申込みのあったサイト: "):
            out["src"] = line.split(": ", 1)[1].strip()
        elif line.startswith("・"):
            body = line[1:]
            if part == "聞き取り" and ": " in body:
                q, a = body.split(": ", 1)
                out["answers"][q.strip()] = a.strip()
            elif part == "比べる競合" and re.match(r"https?://", body):
                out["comps"].append(body.strip())
            elif part == "オプション":
                out["options"].append(body.strip())
    out["comps"] = out["comps"][:3]
    return out


# ---------- 聞き取りの答え → 判定 ----------

R = lambda j, v, d: {"j": j, "v": v, "d": d}  # noqa: E731
ANSWER_RULES = {
    "q_login": ("login", {
        "2段階認証がある": R("good", "2段階認証あり", "ログインに2段階認証があります"),
        "パスワードだけ": R("danger", "パスワードだけ", "パスワードが漏れると管理画面に入られます。2段階認証と試行回数の制限を入れます"),
        "わからない": R("warn", "不明", "設定を担当が確かめます")}),
    "q_backup": ("backup", {
        "自動で定期的に取っている": R("good", "自動・定期", "定期的なバックアップがあります（戻せるかの試しも年1回は行います）"),
        "不定期・手動": R("warn", "不定期・手動", "取り忘れると、改ざんや故障のときに戻せません。自動の定期バックアップにします"),
        "取っていない": R("danger", "なし", "改ざん・故障・誤操作のときに元に戻せません"),
        "わからない": R("warn", "不明", "バックアップの有無と戻し方を担当が確かめます")}),
    "q_store": ("stored", {
        "メールに届くだけ": R("good", "メールのみ", "サーバーに問い合わせの内容を残していません"),
        "サーバーにも残る": R("warn", "サーバーにも保存", "保存の期間・見られる人・消し方を決め、古いものは消します"),
        "わからない": R("warn", "不明", "保存先を担当が確かめます")}),
    "q_gbp": ("gbp", {
        "登録して更新している": R("good", "登録・更新あり", "地図とAIの答えに使われる情報が新しく保たれています"),
        "登録したが更新していない": R("warn", "更新なし", "営業時間・写真・投稿が古いと、地図とAIの答えで古い情報が出ます"),
        "登録していない": R("danger", "未登録", "地図の検索とAIの答えに出る機会を逃しています"),
        "わからない": R("warn", "不明", "登録の有無を担当が確かめます")}),
}
EC_ITEMS = ("tds", "card", "tamper", "ecver", "member")
SECOND_LEVEL = {"co", "or", "ne", "ac", "go", "ed", "gr", "lg", "com", "net", "org"}


def worsen(results, iid, new):
    """測った結果より悪いときだけ聞き取りで上書きする（外から測れた事実を、答えで良くはしない）"""
    rank = {"danger": 3, "warn": 2, "good": 1, "na": 0, "pending": -1}
    cur = results.get(iid)
    if cur is None or rank.get(new["j"], 0) > rank.get(cur.get("j"), 0):
        results[iid] = new


def apply_answers(results, answers, ask):
    """答え（質問の文 → 選んだ答え）を判定へ。答えの無い・決めきれない項目は確認中のまま"""
    by_q = {q["q"]: q["id"] for q in ask}
    a = {by_q[q]: v for q, v in answers.items() if q in by_q}
    for qid, (iid, rule) in ANSWER_RULES.items():
        if a.get(qid) in rule:
            results[iid] = dict(rule[a[qid]])
    owner, upd = a.get("q_owner"), a.get("q_update")
    if owner == "担当がいない" or upd == "1年以上前":
        results["owner"] = R("danger", "担当なし" if owner == "担当がいない" else "更新が1年以上前",
                             "更新が止まると、脆弱性の修正が入らないまま公開が続きます。担当と更新の頻度を決めます")
    elif owner in ("社内に担当がいる", "制作会社に任せている") and upd == "3か月以内":
        results["owner"] = R("good", f"{owner}・3か月以内に更新", "担当と更新の流れがあります")
    elif owner or upd:
        results["owner"] = R("warn", "・".join(x for x in (owner, upd) if x), "担当と更新の頻度（月1回が目安）を決めます")
    if a.get("q_ec") == "運営していない":
        for iid in EC_ITEMS:
            results[iid] = R("na", "ネットショップなし", "カード決済の項目は対象外です")
    if a.get("q_cms") == "HTMLだけ" and results.get("php", {}).get("j") in (None, "pending"):
        results["php"] = R("na", "CMSなし", "CMS（PHPで動く仕組み）を使っていないため対象外です")
    if a.get("q_ads") == "出していない":
        results["pr"] = R("na", "広告なし", "広告の表記の項目は対象外です")
    if a.get("q_mail") == "フリーメールも使う":
        worsen(results, "sender", R("warn", "フリーメールも使う", "会社のドメインのアドレスにそろえると、なりすましと見分けやすくなります"))
    if a.get("q_contract") == "個人・退職した人の名義":
        worsen(results, "domain", R("danger", "名義が個人・退職者", "更新の連絡が届かずに失効すると、サイトとメールが止まります。会社の名義へ移します"))
    return a


# ---------- 外から無料で確かめる検査 ----------

def tls_old(host, port=443):
    """TLS 1.0/1.1 で つながるか。手元の OpenSSL が古い版を出せないときは判定しない（None）"""
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.TLSv1
        ctx.maximum_version = ssl.TLSVersion.TLSv1_1
        ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    except (ValueError, ssl.SSLError):
        return None
    try:
        with socket.create_connection((host, port), timeout=8) as sock, ctx.wrap_socket(sock, server_hostname=host) as s:
            return s.version()
    except ssl.SSLError as e:
        # NO_PROTOCOLS_AVAILABLE は手元の側の都合（古い版を出せない）。それ以外は相手が古い版を断った
        return None if "NO_PROTOCOLS_AVAILABLE" in str(e).upper() else ""
    except OSError:
        return None


def tls_result(host):
    v = tls_old(host)
    if v is None:
        return None
    return R("warn", f"{v} 有効", "古い暗号方式が残っています。TLS 1.2以上に限定します") if v else R("good", "TLS 1.2以上", "古い暗号方式（TLS 1.0/1.1）では接続できません")


def fetch(url, limit=600_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=12) as r:
        return r.read(limit).decode(r.headers.get_content_charset() or "utf-8", "replace")


def sitemap_updated(url):
    """サイトマップ（入れ子なら最初の子も）の lastmod のうち一番新しい日"""
    base = re.match(r"https?://[^/]+", url).group(0)
    try:
        xml = fetch(base + "/sitemap.xml", 2_000_000)
    except Exception:
        return None
    days = re.findall(r"<lastmod>\s*(\d{4}-\d{2}-\d{2})", xml)
    if not days and "<sitemapindex" in xml:
        child = re.search(r"<loc>\s*([^<\s]+)", xml)
        if child:
            try:
                days = re.findall(r"<lastmod>\s*(\d{4}-\d{2}-\d{2})", fetch(child.group(1), 2_000_000))
            except Exception:
                days = []
    return max(days) if days else None


def registrable(host):
    """登録の単位（sub.example.co.jp → ("example", "co.jp")）。サブドメインで似た名前を作らない"""
    labels = host.lower().split(".")
    n = 3 if len(labels) >= 3 and labels[-2] in SECOND_LEVEL and len(labels[-1]) == 2 else 2
    return (labels[-n], ".".join(labels[-n + 1:])) if len(labels) >= n else (None, None)


def lookalikes(host):
    """社名のドメインに似た登録済みのドメイン（1字抜け・隣の入れ替え・ハイフン・別の末尾）。中身は担当が見る"""
    name, tld = registrable(host)
    if not name:
        return []
    cands = set()
    for i in range(len(name)):
        cands.add(name[:i] + name[i + 1:])
        if i < len(name) - 1:
            cands.add(name[:i] + name[i + 1] + name[i] + name[i + 2:])
        if 0 < i < len(name):
            cands.add(name[:i] + "-" + name[i:])
    tries = [f"{c}.{tld}" for c in sorted(c for c in cands if len(c) >= 3 and c != name)[:30]]
    tries += [f"{name}.{t}" for t in ("com", "jp", "co.jp", "net") if t != tld]
    return sorted({d for d in tries if _resolves(d)})


def _resolves(d):
    try:
        socket.getaddrinfo(d, 443, proto=socket.IPPROTO_TCP)
        return [d]
    except OSError:
        return []


def option_lines(name, html, host):
    if name == "偽サイト・なりすまし":
        ds = lookalikes(host)
        return [f"似たドメインで登録があるもの: {len(ds)}件" + ("（" + "、".join(ds[:8]) + "）" if ds else ""),
                "登録があるドメインは、担当が中身（偽サイトか・別の会社か）を確かめます。会社を名乗るSNSアカウントも担当が探します。"]
    if name == "多言語・インバウンド":
        alt = re.findall(r'hreflang=["\']([a-zA-Z-]+)', html)
        en = re.search(r'href=["\'][^"\']*/(en|english)/?["\']', html, re.I)
        langs = sorted(set(alt))
        return [f"言語の切り替え（hreflang）: {'、'.join(langs) if langs else 'なし'}",
                f"英語のページへのリンク: {'あり' if en else '見つかりません'}"]
    if name == "採用サイト":
        rec = re.search(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>[^<]*(採用|求人|リクルート|recruit)', html, re.I)
        return [f"トップページからの採用ページへのリンク: {'あり' if rec else '見つかりません'}",
                "応募フォームの入力のしやすさ・求人媒体との内容のずれは、担当が確かめます。"]
    return ["担当が確かめて、このレポートに書き足します。"]


def browser_checks(page, url):
    """スマホのメニューとキーボード操作を、実際の画面で確かめる（自動の確認。担当も画面で見る）"""
    out = {}
    try:
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
        info = page.evaluate("""() => {
          const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
            return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && r.top < innerHeight; };
          const toggles = [...document.querySelectorAll('button,[role=button],a')].filter((e) => vis(e) &&
            (e.hasAttribute('aria-expanded') || e.hasAttribute('aria-controls') || /menu|nav|hamburger|toggle|drawer|メニュー/i.test((e.className || '') + ' ' + (e.id || '') + ' ' + (e.getAttribute('aria-label') || '') + ' ' + e.textContent)));
          const navLinks = [...document.querySelectorAll('header a, nav a')].filter(vis).length;
          return { toggles: toggles.length, navLinks, wide: document.documentElement.scrollWidth > innerWidth + 2 };
        }""")
        if info["wide"]:
            out["menu"] = R("warn", "横にはみ出し", "スマホで画面が横にはみ出します。メニューと本文の幅を直します")
        elif info["toggles"] or info["navLinks"] >= 3:
            out["menu"] = R("good", "メニューあり", "スマホでメニューを開けます（自動の確認）")
        else:
            out["menu"] = R("warn", "見つかりません", "スマホでメニューの入口が見つかりませんでした。担当が画面で確かめます")
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(800)
        seen, outlined = 0, 0
        for _ in range(12):
            page.keyboard.press("Tab")
            st = page.evaluate("""() => { const e = document.activeElement; if (!e || e === document.body) return null;
              const s = getComputedStyle(e); return { o: s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0, b: s.boxShadow !== 'none' }; }""")
            if st:
                seen += 1
                outlined += 1 if (st["o"] or st["b"]) else 0
        if seen == 0:
            out["keyboard"] = R("danger", "移動できません", "キーボード（Tab）でリンクやボタンへ移れません")
        elif outlined >= max(1, seen // 2):
            out["keyboard"] = R("good", "移動と目印あり", "Tab で移ると、今いる場所に目印が出ます（自動の確認）")
        else:
            out["keyboard"] = R("warn", "目印が見えにくい", "Tab で移れますが、今いる場所の目印（枠）が出ない所があります")
    except Exception:
        pass
    return out


# ---------- 診断を走らせる ----------

def engine(url):
    r = subprocess.run(["node", str(ROOT / "scripts" / "site_health_run.mjs"), str(ROOT), url],
                       capture_output=True, text=True, encoding="utf-8", timeout=240)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError("診断を走らせられません: " + r.stderr.strip()[-300:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def meta():
    r = subprocess.run(["node", str(ROOT / "scripts" / "site_health_run.mjs"), str(ROOT), "--meta"],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    return json.loads(r.stdout.strip().splitlines()[-1])


def lcp_of(res):
    v = ((res.get("speed") or {}).get("results") or {}).get("lcp", {}).get("v", "")
    return v if res.get("speed", {}).get("results") else None


def comp_results(self_res, comps, today):
    """競合の比較（総合・LCP・更新の新しさ）。AIでの言及と順位は担当が確かめる"""
    out = {"cai": R("pending", "", "担当が、地域と業種の質問でAIの回答を確かめます"),
           "crank": R("pending", "", "担当が、主要な語の検索順位を確かめます")}
    if not comps:
        for iid in ("cscore", "cspeed", "cupdate"):
            out[iid] = R("pending", "", "比べる競合を担当が選んで確かめます")
        return out
    me = self_res["total"]
    totals = [c["total"] for c in comps if c["total"] is not None]
    if me is not None and totals:
        place = 1 + sum(t > me for t in totals)
        n = len(totals) + 1
        j = "good" if place == 1 else "warn" if me >= sum(totals) / len(totals) else "danger"
        out["cscore"] = R(j, f"{me}点・{n}社中{place}位", "・".join(f"{c['label']} {c['total']}点" for c in comps if c["total"] is not None))
    sec = lambda v: float(re.search(r"[\d.]+", v).group(0)) if v and re.search(r"[\d.]+", v) else None  # noqa: E731
    mine = sec(self_res.get("lcp"))
    others = [sec(c.get("lcp")) for c in comps]
    others = [x for x in others if x is not None]
    if mine is not None and others:
        j = "good" if mine <= min(others) else "warn" if mine <= sum(others) / len(others) else "danger"
        out["cspeed"] = R(j, f"{mine}秒", "競合: " + "・".join(f"{x}秒" for x in others))
    upd = self_res.get("updated")
    if upd:
        days = (today - dt.date.fromisoformat(upd)).days
        j = "good" if days <= 30 else "warn" if days <= 180 else "danger"
        out["cupdate"] = R(j, f"最終更新 {upd}", "競合: " + "・".join(f"{c['label']} {c.get('updated') or '不明'}" for c in comps))
    for iid in ("cscore", "cspeed", "cupdate"):
        out.setdefault(iid, R("pending", "", "担当が確かめます"))
    return out


# ---------- 描く（公開の部品と同じ描き方） ----------

def render(draft, outdir, pdf=True, page=None):
    tmp = Path(tempfile.mkdtemp(prefix="sh-draft-"))
    try:
        for n in ("site-health.js", "health-core.js", "health-sample.js"):
            shutil.copy(ROOT / "site" / "js" / n, tmp / n)
        shutil.copy(ROOT / "scripts" / "site_health_draft.mjs", tmp / "draft.mjs")
        css = (ROOT / "site" / "css" / "site-health.css").read_text(encoding="utf-8")
        data = json.dumps(draft, ensure_ascii=False).replace("<", "\\u003c")
        frame = ('<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                 '<meta name="robots" content="noindex"><title>Webサイト総合健康診断レポート</title>'
                 '<style>body{margin:0;padding:32px 16px;font-family:"Noto Sans JP","Hiragino Sans","Yu Gothic",sans-serif;background:#fff}'
                 '#report{max-width:1080px;margin:0 auto}@page{size:A4;margin:12mm}'
                 '</style><style>' + css + '</style>'
                 # 分野ごとの塊は長く、まるごと改ページを避けると白い余白が続く。行と札の中でだけ切らない
                 '<style>@media print{body{padding:0}.sh-field{break-inside:auto!important}.sh-field header{break-after:avoid}'
                 '.sh-table tr,.sh-card,.sh-sum>div,.sh-plain{break-inside:avoid}}</style>'
                 '</head><body><div class="sh" id="report"></div>')
        (tmp / "index.html").write_text(frame + f"<script>window.__DRAFT={data}</script>"
                                        '<script type="module" src="draft.mjs"></script></body></html>', encoding="utf-8")
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(tmp)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            page.set_viewport_size({"width": 1240, "height": 900})
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/index.html", wait_until="networkidle")
            page.wait_for_selector("body[data-ready='1']", timeout=30000)
            body = page.inner_html("#report")
            (outdir / "report.html").write_text(frame.replace('<div class="sh" id="report"></div>', f'<div class="sh" id="report">{body}</div>')
                                                + "</body></html>", encoding="utf-8")
            if pdf:
                page.emulate_media(media="print")
                page.pdf(path=str(outdir / "report.pdf"), format="A4", print_background=True, scale=0.68,  # 画面と同じ2列の配置で刷る
                         margin={"top": "12mm", "bottom": "12mm", "left": "10mm", "right": "10mm"})
                page.emulate_media(media="screen")
        finally:
            srv.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript"}

    def log_message(self, *a):
        pass


# ---------- 1件の下書き ----------

def checklist(app, results, items, answers, comps, options, outdir):
    pend = [i for i in items if results.get(i["id"], {}).get("j") == "pending"]
    lines = [f"# 詳しい版の下書き（{app['day']}）", "",
             f"- 対象: {app['url']}", f"- 会社: {app.get('company') or '（台帳を参照）'}", f"- 申込み元: {app.get('src') or '不明'}",
             f"- 下書き: report.html / report.pdf（担当の確認前。お客様へはまだ送らない）", "",
             f"## 送る前に担当が確かめる項目（{len(pend)}件）", ""]
    lines += [f"- [ ] {i['name']}（{i['id']}）" for i in pend] or ["- なし"]
    lines += ["", "確かめたら data.json の results の該当の項目（j: good/warn/danger/na、v: 結果、d: 解説）を直し、",
              "`python scripts/site_health_report.py --rerender <このフォルダ>` で HTML と PDF を作り直す。", "",
              "## 聞き取りの答え", ""] + ([f"- {q}: {a}" for q, a in answers.items()] or ["- （回答なし）"])
    lines += ["", "## 比べた競合", ""] + ([f"- {c['label']}: {c['url']}（{c['total'] if c['total'] is not None else '取得できず'}点）" for c in comps] or ["- 指定なし（担当が同じ地域・業種から選ぶ）"])
    lines += ["", "## オプション", ""] + ([f"- {o}" for o in options] or ["- なし"])
    (outdir / "checklist.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(pend)


def build_one(app, out_root, page, pdf=True, today=None):
    today = today or dt.date.today()
    m = meta()
    url = app["url"]
    res = engine(url)
    if res["quick"].get("error"):
        raise RuntimeError("対象のページを取得できません")
    results = {**res["quick"]["results"], **((res.get("speed") or {}).get("results") or {})}
    host = re.match(r"https?://([^/:]+)", url).group(1)
    t = tls_result(host)
    if t:
        results["tls"] = t
    results.update(browser_checks(page, url))
    answers = app.get("answers", {})
    apply_answers(results, answers, m["ask"])
    self_res = {"total": res["total"], "lcp": lcp_of(res), "updated": sitemap_updated(url)}
    comps = []
    for k, cu in enumerate(app.get("comps", [])[:3]):
        try:
            cr = engine(cu)
            comps.append({"label": f"競合{'ABC'[k]}", "url": cu, "total": cr["total"], "rank": cr["rank"], "lcp": lcp_of(cr), "updated": sitemap_updated(cu)})
        except Exception:
            comps.append({"label": f"競合{'ABC'[k]}", "url": cu, "total": None, "rank": None, "lcp": None, "updated": None})
    results.update(comp_results(self_res, comps, today))
    for i in m["items"]:
        results.setdefault(i["id"], R("pending", "", ""))
    try:
        html = fetch(url)
    except Exception:
        html = ""
    opts = [{"name": o, "lines": option_lines(o, html, host)} for o in app.get("options", [])]
    draft = {"url": url, "date": f"{today.year}年{today.month}月{today.day}日",
             "provider": app.get("provider") or "セブンセンシズ株式会社", "results": results,
             "comps": [{k: c[k] for k in ("label", "total", "rank", "lcp", "updated")} for c in comps],
             "selfLcp": self_res["lcp"], "selfUpdated": self_res["updated"], "options": opts}
    outdir = out_root / app["id"]
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "data.json").write_text(json.dumps({"app": app, "draft": draft}, ensure_ascii=False, indent=1), encoding="utf-8")
    render(draft, outdir, pdf=pdf, page=page)
    return checklist(app, results, m["items"], answers, comps, app.get("options", []), outdir)


def app_id(day, url, email=""):
    return f"{day}-" + hashlib.sha1(f"{url}|{email}".encode()).hexdigest()[:8]


def provider_of(src):
    if src in OWN_PROVIDER:
        return OWN_PROVIDER[src]
    try:
        import private_store
        cfg = private_store.site_private(src) or {}
        return cfg.get("name") or cfg.get("site_name") or OWN_PROVIDER["ai-lab"]
    except Exception:
        return OWN_PROVIDER["ai-lab"]


def ledger_apps(since):
    """問い合わせ台帳から、詳しい版の申込みの行（A 日時・D 会社・G メール・I 本文）"""
    import hub_sheets as H
    from lead_reconcile import _day
    out = []
    for r in H.rows("問い合わせ", 14):
        body = str(r[8] or "")
        d = _day(r[0])
        if not d or d < since or not body.startswith(HEAD):
            continue
        p = parse_message(body)
        if not p["url"]:
            continue
        out.append({**p, "day": d.isoformat(), "company": str(r[3] or "").strip(), "email": str(r[6] or "").strip(),
                    "id": app_id(d.isoformat(), p["url"], str(r[6] or "").strip()), "provider": provider_of(p["src"])})
    return out


def out_root(arg):
    if arg:
        return Path(arg)
    import private_store
    return private_store.reports_dir() / "site-health"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pending", action="store_true")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--url")
    ap.add_argument("--message-file")
    ap.add_argument("--provider")
    ap.add_argument("--rerender")
    ap.add_argument("--out")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    made = 0
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        if a.rerender:
            d = Path(a.rerender)
            data = json.loads((d / "data.json").read_text(encoding="utf-8"))
            render(data["draft"], d, pdf=not a.no_pdf, page=page)
            print("作り直しました")
            print("SITE_HEALTH_DRAFTS=1")
            return 0
        root = out_root(a.out)
        apps = []
        if a.pending:
            apps = [x for x in ledger_apps(dt.date.today() - dt.timedelta(days=a.days)) if not (root / x["id"] / "report.html").exists()]
        elif a.url:
            text = Path(a.message_file).read_text(encoding="utf-8") if a.message_file else ""
            pm = parse_message(text)
            day = dt.date.today().isoformat()
            apps = [{**pm, "url": a.url, "day": day, "id": app_id(day, a.url), "provider": a.provider or provider_of(pm["src"])}]
        print(f"詳しい版の申込み: 新しく作るもの {len(apps)}件")
        fails = 0
        for app in apps:
            try:
                n = build_one(app, root, page, pdf=not a.no_pdf)
                made += 1
                print(f"  下書きを作りました（担当の確認が要る項目 {n}件）")
            except Exception as e:
                fails += 1
                print(f"  作れませんでした: {type(e).__name__}")
        b.close()
    if fails:
        print(f"要対応: 詳しい版の下書きを {fails}件 作れませんでした（対象のページを取得できない など）")
    print(f"SITE_HEALTH_DRAFTS={made}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
