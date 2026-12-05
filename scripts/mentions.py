# -*- coding: utf-8 -*-
"""外部サイトでの「言及」を数える。リンクの有無で分けずに数える。

**なぜ被リンクと別に数えるか**: AI検索での可視性は、被リンク（相関0.218）より
リンクの無いWeb言及（0.656）のほうが3倍強く相関する（Ahrefs・75,000ブランド・
Spearman・2025-12）。AIの回答がブランドに触れてもリンクを張るのは28%だけなので、
**リンクだけを数えると実態の3割ちょっとしか見ていないことになる。**

`data/backlinks.json` はリンクだけを記録している。こちらは「社名が出ている場所」を
すべて記録し、リンクの有無は属性として持つ。

**見つける工程（--discover・2026-12-05）**: 無料の源だけを使う（新しい検索 API は足さない）。
  1. Bing Webmaster の被リンク（GetLinkCounts → GetUrlLinks。鍵 BING_WEBMASTER_API_KEY）
  2. GA4 の参照元（sessionMedium=referral の pageReferrer。検索・AI・SNS・自社を除く新しいページ）
  3. AI の答えの出典（data/ai_cache の答えの URL。自社3サイトの質問の分だけ）
取りに行ったページで当社と言えるのは、**法人番号・住所（東成区神路）・サイト名「AI集客ラボ」・自社ドメイン
（7senses.co.jp）のどれかがあるときだけ**。社名だけでは数えない（同名の別法人「株式会社セブンセンシズ」東京都目黒区・
法人番号 9120001168304 がいる）。当社と言えて当社サイトへのリンクが無いページは、リンクの依頼の候補（outreach.py の
link_request）として非公開の置き場へ渡す（送るのは人の承認のあと）。宛先・窓口・下書きは公開側に置かない。

**消えていないかを毎週機械が確かめる**（--check）。実際、掲載されていたはずのページが黙って消えることがある。

    python scripts/mentions.py              # いまの本数と推移
    python scripts/mentions.py --check      # 登録済みが生きているか確かめる（週次）
    python scripts/mentions.py --discover   # 無料の源から新しい言及を探す（週次）
    python scripts/mentions.py --add <URL> --where "媒体名" [--linked]
    python scripts/mentions.py --how        # 探し方（人がやる分）

終了コードは常に0（CLAUDE.md 8.7）。判定は MENTION_OK= の印で行う。--discover は MENTION_NEW=・LINK_PENDING= も出す。
"""
import argparse
import html as htmllib
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
STORE = ROOT / "data" / "mentions.json"
COMPANY = ROOT / "data" / "company_profile.json"
AI_CACHE = ROOT / "data" / "ai_cache"
TIMEOUT = 25
UA = "Mozilla/5.0 (compatible; SevenSensesMentionCheck/1.0)"
# 名乗る UA を弾くページがある（中小機構の支援事業者検索は 9/23 から毎週 403 で「確かめられない」のままだった）。
# 403・429 のときだけ、普通のブラウザの UA でもう1回だけ読む
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
UNKNOWN_WEEKS = 8                # 「確かめられない」がこの週数続いたら人に知らせる
OWN_DOMAIN = "7senses.co.jp"
OWN_HOSTS = ("ai.7senses.co.jp", "corp.7senses.co.jp", "lp.7senses.co.jp")
OTHER_CORP_NUMBER = "9120001168304"   # 同名の別法人（株式会社セブンセンシズ・東京都目黒区）
SITE_NAME = "AI集客ラボ"
ADDRESS_KEY = "東成区神路"
RESCAN_DAYS, RETRY_DAYS = 90, 7
MAX_FETCH = 80                   # 1回に取りに行くページの数
# 言及の源にしない参照元（検索・SNS・メール・計測・自社）。AI は daily_kpi.ai_label で外す
SKIP_HOSTS = re.compile(
    r"(^|\.)(google\.[a-z.]+|bing\.com|yahoo\.co\.jp|yahoo\.com|duckduckgo\.com|baidu\.com|yandex\.[a-z]+|ecosia\.org|"
    r"naver\.com|t\.co|x\.com|twitter\.com|facebook\.com|instagram\.com|linkedin\.com|youtube\.com|youtu\.be|"
    r"line\.me|tiktok\.com|pinterest\.[a-z.]+|threads\.net|note\.com/api|mail\.[a-z.]+|outlook\.[a-z.]+|"
    r"live\.com|gmail\.com|googleusercontent\.com|googleapis\.com|gstatic\.com|cloudflare\.com|pages\.dev|"
    r"translate\.goog|ampproject\.org|vertexaisearch\.cloud\.google\.com|localhost|7senses\.co\.jp)$", re.I)

# 社名・サービス名の表記ゆれ。brand_search.py と同じ考え方で、一般語は入れない。
# **これに当たるだけでは当社の言及と数えない**（identify が法人番号・住所・サイト名・自社ドメインを確かめる）
BRAND = re.compile(
    r"セブンセンシズ|せぶんせんしず|7\s*senses|seven\s*senses|"
    r"7senses\.co\.jp|"
    r"原口\s*優|原口優|"
    r"g-?ran|ジーラン|"
    r"ラクシフト|rakushift|"
    r"ai集客ラボ", re.I)

HOW = """  探し方（ここだけ人がやる。検索APIの契約が無いため）

    0. 週次の --discover が Bing の被リンク・GA4 の参照元・AI の答えの出典から自動で探す。
       そこに出ない場所（紙面・登壇・取引先の新しいページ）だけを人が探す
    1. Google で次を検索し、自社サイト以外の結果を拾う
         "セブンセンシズ株式会社" -site:7senses.co.jp
         "G-ran" MEO -site:7senses.co.jp
         "ラクシフト" -site:7senses.co.jp
    2. 取引先・業界団体・登録先のサイトで社名が出ているページ
    3. 登壇・寄稿・取材の掲載先
    4. 見つけたら登録する
         python scripts/mentions.py --add <URL> --where "媒体名" [--linked]

  **リンクが無くても登録する。** リンクの有無はAI検索の可視性にほとんど効かない。
  **社名だけのページは登録しない。** 同名の別法人（株式会社セブンセンシズ・東京都目黒区）がいる。
  法人番号・住所・「AI集客ラボ」・自社ドメインのどれかで当社と確かめてから登録する。
  買ったリンク・相互リンク目的の掲載は登録しない（ペナルティの対象）。
  自社が運営する別ドメイン（www.7senses.co.jp・3サイト相互）は third=false で入れる。
  検索エンジンにとって推薦にはならないため、本数に数えない。"""


def load():
    if STORE.is_file():
        return json.loads(STORE.read_text(encoding="utf-8"))
    return {"_readme": ("外部サイトでの社名の言及。リンクの有無は linked で持つ。"
                        "AI検索の可視性は被リンクより言及のほうが3倍強く相関するため、"
                        "リンクが無いものも数える。買ったリンク・相互リンク目的の掲載は入れない。"),
            "items": [], "history": []}


def save(d):
    STORE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch(url, ua=UA):
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read(400_000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


def fetch_page(url):
    """403・429 なら普通のブラウザの UA でもう1回だけ読む（名乗る UA だけを弾くページがある）"""
    code, body = fetch(url)
    if code in (403, 429):
        code, body = fetch(url, BROWSER_UA)
    return code, body


# ---------------------------------------------------------------- 当社の言及か（社名だけでは数えない）

def _company():
    try:
        return json.loads(COMPANY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def page_text(body):
    t = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", body or "", flags=re.S | re.I)
    t = htmllib.unescape(re.sub(r"<[^>]+>", " ", t))
    return unicodedata.normalize("NFKC", re.sub(r"\s+", " ", t)).strip()


def hrefs(body):
    return [htmllib.unescape(h) for h in re.findall(r"""<a\b[^>]*\bhref\s*=\s*["']([^"']+)["']""", body or "", re.I)]


def _host(u):
    h = urllib.parse.urlsplit(u if "//" in u else "https://" + u).netloc.lower().split("@")[-1].split(":")[0]
    return h[4:] if h.startswith("www.") and h != "www." + OWN_DOMAIN else h


def identify(body, company=None):
    """取ったページの判定。{"ours", "name_only", "linked", "evidence", "other"}。

    ours は法人番号・住所・サイト名・自社ドメインのどれかがあるときだけ真。社名（BRAND）だけなら name_only。
    同名の別法人の法人番号があり、当社の印が無ければ other（数えない）。linked は当社の今のサイト（3サイト）への
    リンク（旧サイト www.7senses.co.jp だけを指すリンクは、今のサイトには届かないので数えない）"""
    c = company if company is not None else _company()
    text = page_text(body)
    flat = re.sub(r"\s+", "", text)
    links = hrefs(body)
    low = (body or "").lower()
    ev = []
    if OWN_DOMAIN in low:
        ev.append("domain")
    num = c.get("corporate_number") or ""
    if num and num in re.sub(r"[\s-]", "", text):
        ev.append("corporate_number")
    if ADDRESS_KEY in flat:
        ev.append("address")
    if SITE_NAME.lower() in text.lower():
        ev.append("site_name")
    linked = any(_host(h) in OWN_HOSTS for h in links if h.startswith(("http://", "https://", "//")))
    other = OTHER_CORP_NUMBER in re.sub(r"[\s-]", "", text) and not ev
    named = bool(BRAND.search(text))
    return {"ours": bool(ev), "name_only": named and not ev, "linked": linked, "evidence": ev, "other": other}


def title_of(body):
    m = re.search(r"<title[^>]*>(.*?)</title>", body or "", re.S | re.I)
    return unicodedata.normalize("NFKC", htmllib.unescape(re.sub(r"\s+", " ", m.group(1)))).strip()[:120] if m else ""


CONTACT_WORDS = re.compile(r"お問い?合わ?せ|問い合わせ|ご相談|contact|inquiry|toiawase|otoiawase", re.I)


def find_contact(body, base):
    """ページから窓口を推定する → (channel, contact)。mailto があればメール、無ければ問い合わせのページ、
    どちらも無ければ ("manual", "")。推定なので、送る前に人が窓口のページを開いて確かめる（verify_first）"""
    for h in hrefs(body):
        if h.lower().startswith("mailto:"):
            addr = urllib.parse.unquote(h[7:].split("?")[0]).strip()
            if re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", addr) and OWN_DOMAIN not in addr.lower():
                return "email", addr
    host = _host(base)
    for m in re.finditer(r"""<a\b[^>]*\bhref\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""", body or "", re.S | re.I):
        href, label = htmllib.unescape(m.group(1)), re.sub(r"<[^>]+>", "", m.group(2))
        if not (CONTACT_WORDS.search(label) or CONTACT_WORDS.search(href)):
            continue
        u = urllib.parse.urljoin(base, href)
        if u.startswith(("http://", "https://")) and _host(u) == host:
            return "form", u
    return "manual", ""


# ---------------------------------------------------------------- 見つける源（無料のものだけ）

def client_hosts():
    """お客様の社のドメイン。公開の台帳（mentions.json）にお客様の社の名前・ドメインを書かないために外す。
    非公開のデータが無くドメインの分からない社があれば None（外せないので探さない）"""
    import sites as S
    out = set()
    for sid, c in S.load_all().items():
        if not S.is_client(sid):
            continue
        if not c.get("domain"):
            return None
        out.add(_host(c["domain"]))
    return out


def own_cfgs():
    import sites as S
    return {sid: c for sid, c in S.load_all().items() if not S.is_client(sid) and c.get("domain")}


def bing_sources(cfgs, key=None, req=None):
    """Bing の被リンクの元のページ。[(URL, "bing")]。鍵が無ければ空"""
    import bing_webmaster as BW
    key = key or BW.api_key()
    if not key:
        return []
    req = req or BW._request
    out = []
    for sid, c in cfgs.items():
        site = f"https://{c['domain']}/"
        targets = []
        try:
            for page in range(3):
                d = (req("GET", "GetLinkCounts", key, {"siteUrl": site, "page": page}).get("d") or {})
                targets += [x.get("Url") for x in (d.get("Links") or []) if x.get("Url") and (x.get("Count") or 0) > 0]
                if page + 1 >= int(d.get("TotalPages") or 1):
                    break
        except BW.BingError as e:
            print(f"  Bing の被リンク（{sid}）を取れません: {BW.classify(e)}")
            continue
        for link in targets[:40]:
            # 公式の JSON の例は link を引用符つきの文字列で渡している。素の URL で断られたらその形でもう1回
            d = None
            for v in (link, json.dumps(link)):
                try:
                    d = req("GET", "GetUrlLinks", key, {"siteUrl": site, "link": v, "page": 0}).get("d") or {}
                    break
                except BW.BingError:
                    continue
            if d is None:
                continue
            out += [(x["Url"], "bing") for x in (d.get("Details") or []) if x.get("Url")]
    return out


def ga4_sources(cfgs, days=28, run=None):
    """GA4 の参照元（referral）のページ。[(URL, "ga4")]。サービスアカウントが無ければ空"""
    if run is None:
        if not (ROOT / "indexing-service-account.json").is_file():
            return []
        import data_sanity
        run = data_sanity.ga
    import daily_kpi as K
    out = []
    for sid, c in cfgs.items():
        prop = c.get("ga4_property_id")
        if not prop:
            continue
        try:
            rows = run(prop, ["sessionSource", "sessionMedium", "pageReferrer"], ["sessions"], days)
        except Exception as e:
            print(f"  GA4 の参照元（{sid}）を取れません: {str(e)[:60]}")
            continue
        for x in rows:
            src, med, ref = (v.value for v in x.dimension_values)
            if med != "referral" or K.ai_label(src):
                continue
            url = ref if ref.startswith(("http://", "https://")) else f"https://{src}/"
            out.append((url, "ga4"))
    return out


def ai_cite_sources(days=60, cache=AI_CACHE, now=None):
    """AI の答えの出典になったページ。[(URL, "ai_cite")]。公開側の控え（自社3サイトの質問）だけを読む"""
    now = now or time.time()
    out = []
    for p in sorted(Path(cache).glob("*/*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if now - float(d.get("at") or 0) > days * 86400:
            continue
        out += [(u, "ai_cite") for u in (d.get("urls") or []) if isinstance(u, str) and u.startswith("http")]
    return out


def side_dir():
    """リンクの依頼の候補と、取りに行った記録の置き場。非公開のリポジトリ（private/outreach）が取れていればそこ、
    無ければ手元の data/outreach（.gitignore）。どちらも公開側には置かない"""
    import outreach
    import private_store
    return private_store.base() / "outreach" if private_store.available() else outreach.STORE_DIR


def _read(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(p, obj):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def candidates_of(sources, skip_hosts):
    """源の URL を、取りに行く候補（URL の重複・自社・検索・SNS・お客様の社を外す）にする。並びは源の順"""
    seen, out = set(), []
    for url, via in sources:
        # 参照元の URL の計測の引数（utm_*・gclid・fbclid）は外す（公開の台帳に残さない・同じページを2回取らない）
        sp = urllib.parse.urlsplit(url.split("#")[0].strip())
        q = [(k, v) for k, v in urllib.parse.parse_qsl(sp.query, keep_blank_values=True)
             if not re.match(r"(?i)utm_|gclid$|fbclid$|yclid$|msclkid$", k)]
        u = urllib.parse.urlunsplit((sp.scheme, sp.netloc, sp.path, urllib.parse.urlencode(q), ""))
        h = _host(u)
        if not h or SKIP_HOSTS.search(h) or h in skip_hosts or u in seen:
            continue
        seen.add(u)
        out.append((u, via))
    return out


def discover(sources, d=None, side=None, get=None, today=None, skip_hosts=frozenset(), limit=MAX_FETCH):
    """源の URL を取りに行き、当社の言及を台帳（data/mentions.json）へ、リンクの無いものを依頼の候補へ渡す。
    返り値 {"new": 新しい言及, "requests": 新しい依頼の候補, "name_only": 社名だけ, "fetched": 取りに行った数}"""
    get = get or fetch_page
    today = today or date.today()
    d = d if d is not None else load()
    side = Path(side or side_dir())
    scan = _read(side / "mention_scan.json", {})
    cands = _read(side / "link_candidates.json", {"_readme": "リンクの依頼の候補（mentions.py --discover が作る。"
                                                             "公開リポジトリに置かない）", "items": []})
    known = {x["url"] for x in d["items"]}
    have_req = {x["page_url"] for x in cands["items"]}
    res = {"new": 0, "requests": 0, "name_only": 0, "fetched": 0}
    company = _company()
    for url, via in candidates_of(sources, skip_hosts):
        if url in known:
            continue
        last = scan.get(url) or {}
        age = (today - date.fromisoformat(last["at"])).days if last.get("at") else None
        if age is not None and age < (RETRY_DAYS if last.get("result") == "error" else RESCAN_DAYS):
            continue
        if res["fetched"] >= limit:
            break
        res["fetched"] += 1
        code, body = get(url)
        if code != 200 or not body:
            scan[url] = {"at": today.isoformat(), "result": "error", "via": via}
            continue
        idt = identify(body, company)
        scan[url] = {"at": today.isoformat(), "via": via,
                     "result": "ours" if idt["ours"] else ("name_only" if idt["name_only"] else "none")}
        if not idt["ours"]:
            res["name_only"] += idt["name_only"]
            continue
        host = _host(url)
        d["items"].append({"url": url, "where": host, "linked": idt["linked"], "third": True,
                           "added": today.isoformat(), "found_via": via, "evidence": idt["evidence"]})
        known.add(url)
        res["new"] += 1
        if not idt["linked"] and url not in have_req:
            ch, contact = find_contact(body, url)
            cands["items"].append({"page_url": url, "host": host, "page_title": title_of(body), "found_via": via,
                                   "evidence": idt["evidence"], "channel": ch, "contact": contact,
                                   "found": today.isoformat(), "state": "new"})
            have_req.add(url)
            res["requests"] += 1
    _write(side / "mention_scan.json", scan)
    _write(side / "link_candidates.json", cands)
    save(d)
    res["pending"] = sum(1 for x in cands["items"] if x.get("state") == "new")
    return res


def run_discover():
    hosts = client_hosts()
    if hosts is None:
        print("  お客様の社のドメインが分からない社があるため、言及を探しません（非公開のデータが要ります。"
              "公開の台帳にお客様の社を書かないため）")
        print("MENTION_NEW=0")
        print("LINK_PENDING=0")
        return
    cfgs = own_cfgs()
    srcs = bing_sources(cfgs) + ga4_sources(cfgs) + ai_cite_sources()
    by = {}
    for _, v in srcs:
        by[v] = by.get(v, 0) + 1
    print("■ 言及を探す（無料の源だけ）")
    print("  源: " + " ／ ".join(f"{k} {n}件" for k, n in sorted(by.items())) if by else "  源: 0件（鍵が無い・記録が無い）")
    r = discover(srcs, skip_hosts=hosts)
    print(f"  取りに行った {r['fetched']}件 → 当社の言及 {r['new']}件（うちリンクなしで依頼の候補 {r['requests']}件）"
          f"／社名だけで当社と確かめられない {r['name_only']}件（数えない）")
    if r["pending"]:
        print(f"要対応: 言及のリンクの依頼が承認待ち {r['pending']}件・新しい言及 {r['new']}件"
              "（手元で python scripts/outreach.py --review。送るのは承認のあと）")
    print(f"MENTION_NEW={r['new']}")
    print(f"LINK_PENDING={r['pending']}")


# ---------------------------------------------------------------- 生きているか

def check(d, get=None, today=None):
    """生きている / 消えた / 確かめられない の3つに分ける。

    **「確かめられない」を「消えた」と数えない。** 403・429・接続失敗は
    こちらが弾かれただけで、掲載が消えた証拠ではない（CLAUDE.md 0.1）。
    実際、中小機構のページは通常のブラウザでは見えるのに403を返す。
    """
    get = get or fetch_page
    today = today or date.today()
    alive, gone, unknown = [], [], []
    for it in d["items"]:
        code, body = get(it["url"])
        found = bool(BRAND.search(page_text(body))) if body else False
        it["last_checked"] = today.isoformat()
        if code == 200 and found:
            state, mark, why = "alive", "○", ""
        elif code in (404, 410):
            state, mark, why = "gone", "×", f"HTTP {code}（ページが無い）"
        elif code == 200:
            state, mark, why = "gone", "×", "ページはあるが社名が見当たりません"
        else:
            state, mark, why = "unknown", "?", (f"HTTP {code}（こちらが弾かれた）"
                                                if code else "つながりません")
        it["state"] = state
        if state == "unknown":
            it.setdefault("unknown_since", today.isoformat())
        else:
            it.pop("unknown_since", None)
        {"alive": alive, "gone": gone, "unknown": unknown}[state].append(it)
        print(f"  {mark} {it.get('where', '')[:22]:<22} {it['url'][:58]}  {why}")
    return alive, gone, unknown


def long_unknown(items, today=None):
    """「確かめられない」が UNKNOWN_WEEKS 週以上続いている言及"""
    today = today or date.today()
    return [it for it in items if it.get("state") == "unknown" and it.get("unknown_since")
            and (today - date.fromisoformat(it["unknown_since"])).days >= UNKNOWN_WEEKS * 7]


def add_history(d, row):
    """同じ日の確認は1行にまとめる（9/23 に2行入り、推移が二重に数えられていた）"""
    d["history"] = [h for h in d.get("history", []) if h.get("at") != row["at"]] + [row]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="登録済みが生きているか確かめる")
    ap.add_argument("--discover", action="store_true", help="無料の源から新しい言及を探す")
    ap.add_argument("--add", metavar="URL", help="言及を登録する")
    ap.add_argument("--where", default="", help="媒体名")
    ap.add_argument("--linked", action="store_true", help="リンクが張られている")
    ap.add_argument("--own", action="store_true", help="自社が運営するドメイン（本数に数えない）")
    ap.add_argument("--how", action="store_true", help="探し方を出す")
    a = ap.parse_args()

    d = load()
    if a.how:
        print(HOW)
        return 0
    if a.discover:
        run_discover()
        return 0

    if a.add:
        if any(x["url"] == a.add for x in d["items"]):
            print("  すでに登録されています")
            return 0
        d["items"].append({"url": a.add, "where": a.where, "linked": a.linked,
                           "third": not a.own, "added": date.today().isoformat(), "found_via": "manual"})
        save(d)
        kind = "リンクあり" if a.linked else "リンクなし"
        who = "自社ドメイン（数えない）" if a.own else "第三者"
        print(f"  登録しました（{kind} / {who}）: {a.where or a.add}")
        # 依頼して載った掲載なら、依頼の台帳（outreach.py・公開しない置き場）にも記録する
        import outreach
        if (outreach.STORE_DIR / "targets.json").is_file():
            n = outreach.track(mentions=d["items"])
            if n:
                print(f"  依頼の台帳: {n}件を「掲載された」にしました")
        return 0

    items = d["items"]
    third = [x for x in items if x.get("third", True)]
    linked = [x for x in third if x.get("linked")]

    print("■ 外部での言及")
    if not items:
        print("  まだ1件も登録されていません")
        print(f"  被リンク（{len(linked)}件）より言及のほうが3倍強く相関します。"
              "リンクが無くても登録してください")
        print()
        print(HOW)
        print("MENTION_OK=no")
        return 0

    if a.check:
        alive, gone, unknown = check(d)
        add_history(d, {"at": date.today().isoformat(), "third": len(third),
                        "alive": len(alive), "gone": len(gone),
                        "unknown": len(unknown), "linked": len(linked)})
        save(d)
        print()
        print(f"  第三者の言及 {len(third)}件（うちリンクあり {len(linked)}件）／"
              f"生きている {len(alive)}件 / 消えた {len(gone)}件 / 確かめられない {len(unknown)}件")
        if unknown:
            print("  「確かめられない」は、掲載先がこちらのアクセスを弾いただけです。"
                  "消えた証拠ではないので、目視で確認してください")
        stale = long_unknown(items)
        if stale:
            print(f"要対応: 言及 {len(stale)}件が{UNKNOWN_WEEKS}週以上「確かめられない」のままです（ブラウザで開いて確かめる: "
                  + "・".join(x["url"][:60] for x in stale[:3]) + "）")
        if gone:
            print(f"  **消えた言及 {len(gone)}件。** 掲載先の改修や記事の取り下げで落ちます")
            print("MENTION_OK=no")
        else:
            print("MENTION_OK=yes")
        return 0

    print(f"  第三者の言及 {len(third)}件（うちリンクあり {len(linked)}件・"
          f"リンクなし {len(third) - len(linked)}件）")
    for x in third[:12]:
        mark = "🔗" if x.get("linked") else "・"
        print(f"     {mark} {x.get('where', '')[:26]:<26} {x['url'][:56]}")
    if len(third) > 12:
        print(f"     …ほか {len(third) - 12}件")
    own = [x for x in items if not x.get("third", True)]
    if own:
        print(f"  自社ドメインからの言及 {len(own)}件（推薦にはならないため数えていません）")
    if d.get("history"):
        h = d["history"][-1]
        print(f"  前回の確認 {h['at']}: 第三者{h['third']}件 / 生きている{h['alive']}件")
    print("MENTION_OK=yes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
