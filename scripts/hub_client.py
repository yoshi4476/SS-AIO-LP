# -*- coding: utf-8 -*-
"""管制塔（GASスプレッドシート）との通信

記事工場（GitHub Actions）から、キーワードの取得・着手記録・公開記録を行う。
HUB_URL が未設定の場合はローカルのKWリスト（docs/*.md）にフォールバックするため、
管制塔が未設置でもパイプラインは止まらない。

使い方（単体確認）:
    python scripts/hub_client.py status
    python scripts/hub_client.py next corporate
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "Mozilla/5.0 (compatible; ss-aio-pipeline/1.0)"}
TIMEOUT = 30


def _env():
    env = dict(os.environ)
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, _, v = line.partition("=")
                env.setdefault(k.strip(), v.strip())
    return env


def _clean(v):
    """環境変数にBOM（﻿）が混入していても安全に読めるようにする"""
    return (v or "").replace("﻿", "").strip()


ENV = _env()
HUB_URL = _clean(ENV.get("HUB_URL", ""))
HUB_SECRET = _clean(ENV.get("HUB_SECRET", ""))


def _secret():
    """送る合言葉。全権の合言葉（HUB_SECRET）があればそれ、無ければ記事を書く AI の通行証（環境変数 HUB_AGENT_TOKEN。
    hub_token.py が作る。その回の社だけに効く）。呼ぶたびに読む（通行証は手順の途中で渡されるため）"""
    return HUB_SECRET or _clean(os.environ.get("HUB_AGENT_TOKEN", ""))


def _token_site():
    """通行証の回の社（社を名指さない記録の送り先）。SITE_ID が書ける社ならそれ、無ければ書ける社の先頭。
    管制塔は通行証で書ける社の無い記録を通さないため、社を名指さないエラーの記録が黙って消えていた"""
    if HUB_SECRET:
        return ""
    f = _secret().split("~")
    w = f[1].split(",") if len(f) == 5 and f[1] else []
    sid = _clean(os.environ.get("SITE_ID", ""))
    return sid if sid in w else (w[0] if w else "")


def enabled():
    return bool(HUB_URL)


RETRY_WAIT = (3, 8, 15)   # Apps Script は302の先で一時的に404/5xxを返すことがある。今日2回起きた


def _open(req):
    """管制塔へつなぐ。一時的な 404/5xx・通信断は待ってやり直す。
    取り下げの直後の追加でこれに当たり、未着手が0件のまま残るところだった"""
    import time
    for i in range(len(RETRY_WAIT) + 1):
        try:
            return urllib.request.urlopen(req, timeout=TIMEOUT)
        except urllib.error.HTTPError as e:
            if e.code not in (404, 429, 500, 502, 503, 504) or i >= len(RETRY_WAIT):
                raise
            print(f"  管制塔 {e.code}。{RETRY_WAIT[i]}秒待ってやり直します（{i + 2}/{len(RETRY_WAIT) + 1}）")
        except (urllib.error.URLError, TimeoutError) as e:
            if i >= len(RETRY_WAIT):
                raise
            print(f"  管制塔に接続できません（{type(e).__name__}）。{RETRY_WAIT[i]}秒待ってやり直します")
        time.sleep(RETRY_WAIT[i])


def _direct(action, p):
    """Sheets API で直接（hub_sheets）。使えない・失敗したら None を返して GAS に落とす"""
    HS = None
    try:
        import hub_sheets as HS
        # 実際に1行でも書けたかは hub_sheets が持つ。ここで立てると、書く前の失敗
        # （認証・403・404）まで「途中まで書けた」と扱い、記録が GAS に落ちずに消えていた
        HS.WROTE = False
        if not HS.available():
            return None
        if action == "next_kw":
            return HS.next_kw(p.get("site", ""))
        if action == "all_kw":
            return {"ok": True, "keywords": HS.all_kw()}
        if action == "kw_status":
            return HS.kw_status(p.get("site", ""))
        if action == "claim_kw":
            return HS.claim_kw(p.get("site", ""), p.get("keyword", ""), p.get("ctx"))
        if action == "unclaim_kw":
            return HS.unclaim_kw(p.get("site", ""), p.get("keywords") or [])
        if action == "retire_kw":
            return HS.retire_kw(p.get("site", ""), p.get("keywords") or [], p.get("reason", ""), bool(p.get("force")))
        if action == "add_kw":
            return HS.add_kw(p.get("site", ""), p.get("keywords") or [], p.get("ctx"))
        if action == "kw_overlaps":
            return HS.kw_overlaps()
        if action == "publish_log":
            return HS.publish_log(**{k: v for k, v in p.items() if k not in ("action", "secret")})
        if action == "error_log":
            return HS.error_log(p.get("site", ""), p.get("phase", ""), p.get("message", ""), p.get("fix", ""),
                                p.get("status", "未対応"))
        if action == "rewrite_log":
            return HS.rewrite_log(p.get("site", ""), p.get("article", ""), p.get("reason", ""), p.get("summary", ""),
                                  p.get("posBefore", ""), p.get("posAfter", ""), p.get("effect", ""))
        return None                                   # それ以外は GAS へ
    except Exception as e:
        # 行を足すだけの記録は、途中まで書けているかもしれない。GAS でやり直すと
        # 同じ公開・同じリライトが2行になり、本数を二重に数える。落とし直さず失敗で返す
        if HS is not None and getattr(HS, "WROTE", False) and action in ("publish_log", "rewrite_log"):
            print(f"  管制塔への直接記録が途中で失敗しました（{type(e).__name__}）。二重計上を避けるため GAS では記録し直しません")
            return {"ok": False, "error": f"direct: {type(e).__name__}: {str(e)[:120]}"}
        print(f"  管制塔へ直接つなげません（{type(e).__name__}）。GAS 経由に切り替えます")
        return None


def _get(params):
    d = _direct(params.get("action", ""), params)
    if d is not None:
        return d
    # 狙う語の台帳を読む操作は合言葉が要る（hub.gs の KW_READS。フォームの送り先としてページに載る URL のため）
    url = HUB_URL + ("&" if "?" in HUB_URL else "?") + urllib.parse.urlencode({**params, "secret": _secret()})
    req = urllib.request.Request(url, headers=UA)
    with _open(req) as r:
        return json.load(r)


def _post(body):
    d = _direct(body.get("action", ""), body)
    if d is not None:
        return d
    body = dict(body)
    body["secret"] = _secret()
    req = urllib.request.Request(
        HUB_URL, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={**UA, "Content-Type": "application/json"})
    with _open(req) as r:
        return json.load(r)


def _main_offer_pattern(site):
    """そのサイトの主力に当たる語の目印。sites/<site>.json の main_offer と対にする"""
    return {
        # 主力は AIO。chatgpt・生成ai を入れると ai-marketing の語まで拾い、
        # 主力カテゴリが増えない（実測で aio が21%まで落ちた）
        "ai-lab": r"aio|llmo|ai検索|ai overview|生成エンジン|ai引用",
        "subsidy": r"ai導入補助金|ai補助金",
        # 2026-12-07 運用者「新しい記事はシステム開発だけ」で、主力を経理BPO（bpo|経理代行|記帳代行）からシステム開発へ
        "corporate": r"システム ?開発|開発会社|受託開発|業務 ?システム|予約 ?システム|顧客管理 ?システム|在庫管理 ?システム"
                     r"|受発注 ?システム|アプリ ?開発|webアプリ|社内 ?ツール",
    }.get(site, "")


def next_kw(site):
    """次に書くKWを取得。管制塔が使えなければ None を返す（呼び出し側でローカルにフォールバック）

    台帳は優先度の順に返すが、いま台帳にある語はすべて優先度Bで、
    実質は行の並び順になっている。主力から離れた古い語が先に出てしまうため、
    ここで主力の語を先に拾う。配信済みの管制塔コードは優先度付きの追加に
    対応しておらず、台帳側では順序を変えられない。
    """
    if not enabled():
        return None
    try:
        got = _get({"action": "next_kw", "site": site})
    except (urllib.error.URLError, ValueError, TimeoutError) as e:
        print(f"管制塔に接続できません（ローカルのKWリストを使います）: {e}")
        return None
    pat = _main_offer_pattern(site)
    if not isinstance(got, dict) or not got.get("keyword"):
        return got
    import re
    # AIが答えを出していて自社が出典に無い語（ai_kw_research が週次で記録）を
    # 最優先で書く。AI Overview は質問形のクエリで64.7%出る。取りに行く価値が
    # いちばん高い語を、台帳の並び順に埋もれさせない
    aiq = _ai_targets(site)
    kw0 = str(got["keyword"])
    # 打ち出しから外したテーマ（sites/<id>.json の drop_kw）の語は書かない。
    # 2026-10-02 に AI集客ラボは MEO を打ち出さず SEO・AIO・LLMO に絞ると決めた
    drop = _drop_pattern(site)
    # 担当領域の外（kw_fit の判定2）の語も書かない。台帳に残った「記帳 やり方 ゆうちょ」
    # 「保険代理店 選び方」を、台帳を書き換えずに選ばないようにする（2026-10-08）
    unfit = _unfit(site)
    dropped = lambda k: bool(drop and re.search(drop, k.lower()))
    bad = lambda k: dropped(k) or unfit(k)
    buyer_first = _buyer_first(site)
    import kw_intent as KI
    import kw_reach
    later_p = kw_reach.later_pattern(site)
    later = lambda k: bool(later_p and later_p.search(k.lower()))
    if _norm(kw0) in aiq and (not pat or re.search(pat, kw0.lower())) and not bad(kw0) \
            and (not buyer_first or KI.is_buyer(kw0)) and not later(kw0):
        return got
    try:
        rows = all_kw()
    except Exception:
        return None if bad(kw0) else got
    todo = [r for r in rows or []
            if r.get("site") == site and str(r.get("status", "")).strip() == "未着手"
            and str(r.get("keyword", ""))
            and not bad(str(r.get("keyword", "")))]
    if bad(kw0):
        if not todo:
            return None
        r0 = todo[0]
        got = dict(got)
        got.update({"keyword": str(r0["keyword"]), "aim": r0.get("aim", ""), "category": r0.get("category", ""),
                    "picked_by": "打ち出し外の語を飛ばした" if dropped(kw0) else "担当領域の外の語を飛ばした"})
        kw0 = got["keyword"]

    # 買い手の語を先に書く社（sites/<id>.json の kw_buyer_first。2026-11-08 運用者の決定）は、候補を買い手の語に絞る。
    # 尽きたら絞らずに書く（書かない選択はしない）。材料・AI回答・実証済みの順はこの中で効く
    if buyer_first:
        buyers = [r for r in todo if KI.is_buyer(str(r["keyword"]))]
        if buyers:
            todo = buyers
            if not KI.is_buyer(kw0):
                got = dict(got)
                got.update({"keyword": str(buyers[0]["keyword"]), "aim": buyers[0].get("aim", ""),
                            "category": buyers[0].get("category", ""), "picked_by": "買い手の語を先に"})
                kw0 = got["keyword"]
        else:
            print(f"要対応: {site} の未着手に買い手の語がありません（kw_plan で積むまで、ほかの語を書きます）")

    # 後に回す型（kw_later）に当たる語は、ほかの語が尽きるまで書かない（書かない選択はしない）
    if later_p:
        rest = [r for r in todo if not later(str(r["keyword"]))]
        if rest:
            todo = rest
            if later(kw0):
                got = dict(got)
                got.update({"keyword": str(rest[0]["keyword"]), "aim": rest[0].get("aim", ""),
                            "category": rest[0].get("category", ""), "picked_by": "後に回す型を飛ばした"})
                kw0 = got["keyword"]

    got, kw0, todo = _rotate(site, got, kw0, todo, rows)

    # お客様の社は、材料（一次情報・体験・事例）のある題を先に書く。材料の無い題は一次性が40点前後で止まり、
    # 事実を作らない限り何度直しても公開できない（2026-10-20）。ある題が尽きたら無い題も書く（書かない選択はしない）
    hit = _with_material(site, got, kw0, todo)
    if hit:
        return hit

    # 同じ規則に当たる語の中では、15位以内に届きそうな細い語を先に書く（kw_reach の段。
    # 段が同じなら台帳の並びのまま）。公開1〜4週に15位以内へ入った記事だけが6週以降も残った（2026-10-05）
    try:
        import kw_reach
        held = kw_reach.held_queries(site)
        reach_band = lambda k: kw_reach.band(kw_reach.reach(k, held=held))
        todo.sort(key=lambda r: -reach_band(str(r["keyword"])))
    except Exception:
        reach_band = None

    def pick(rule, why):
        for r in todo:
            kw = str(r["keyword"])
            if rule(kw):
                out = dict(got)
                out.update({"keyword": kw, "aim": r.get("aim", ""),
                            "category": r.get("category", ""), "picked_by": why})
                return out
        return None

    if aiq:
        hit = (pick(lambda k: _norm(k) in aiq and (not pat or re.search(pat, k.lower())), "AI回答×主力")
               or pick(lambda k: _norm(k) in aiq, "AI回答あり"))
        if hit:
            return hit
    # 検索の実績で4〜30位・表示10回以上なのに狙う記事が無かった語（kw_plan が積んだ・data/kw_origin.json の proven）。
    # 需要と届く見込みが実測で分かっている語を、台帳の並びや語の形の規則より先に書く（2026-10-09 運用者の決定）
    proven = _proven_targets(site)
    if proven:
        hit = pick(lambda k: _norm(k) in proven, "実証済みの語（4〜30位）")
        if hit:
            return hit
    # 「開かないと済まない語」（kw_intent で強）を、弱い語より先に書く。
    # 同じ順位でもクリック率が5倍違う。台帳の並び（登録順）に任せない
    try:
        import kw_intent
        strong = lambda k: kw_intent.verdict(k)[0] == "強"
        if not strong(kw0):
            hit = (pick(lambda k: strong(k) and (not pat or re.search(pat, k.lower())), "強い語×主力")
                   or pick(strong, "強い語"))
            if hit:
                return hit
    except Exception:
        pass
    if reach_band and reach_band(kw0) < 0:
        # 台帳の先頭が広い語（「aio対策」のような1語）なら、同じ主力の中で届く語を先に書く。
        # 広い語は山の週でも20位より下にとどまり、6週で消えた
        hit = pick(lambda k: reach_band(k) > 0 and (not pat or re.search(pat, k.lower())), "15位に届く細い語")
        if hit:
            return hit
    if pat:
        if re.search(pat, kw0.lower()):
            return got                   # すでに主力の語ならそのまま
        hit = pick(lambda k: bool(re.search(pat, k.lower())), "主力優先")
        if hit:
            return hit
    return got                           # 主力の語が尽きていれば、あるものを書く


def _buyer_first(site):
    import sites as S
    try:
        # S.load は設定の無い社で SystemExit を投げ、except Exception をすり抜けて工程ごと止まる。load_all から引く
        return (S.load_all().get(site) or {}).get("kw_buyer_first") is True
    except Exception:  # noqa: BLE001  読めなければ今までの順
        return False


def _rotate(site, got, kw0, todo, rows):
    """分野を順に回す社（category_rotate。2026-11-17 運用者「順々に出して、すべて同じ数になるように」）は、
    記事の数（記事の category）がいちばん少ない分野の語だけを候補にする。同数なら categories の並び順。
    その分野の未着手が無ければ次に少ない分野へ。後の段（材料・AI回答・実証済み）はこの分野の中で効く。
    台帳の行に分野は入らない（kw_plan は語と狙いだけを積む）ので、語の分野は category_terms の言葉で決める。
    記事の分野は書く AI が決めるため、指示書（site_brief）が選んだ分野で書くよう指定する"""
    import sites as S
    try:
        cfg = S.load_all().get(S.resolve(site)) or {}
    except Exception:  # noqa: BLE001  読めなければ今までの順
        return got, kw0, todo
    cats = [c for c in cfg.get("categories") or {} if not str(c).startswith("_")]
    if not cfg.get("category_rotate") or not cats:
        return got, kw0, todo
    done = _article_counts(site, cats)
    of = lambda r: str(r.get("category", "")).strip() or category_of(str(r.get("keyword", "")), cfg)
    for c in sorted(cats, key=lambda c: (done[c], cats.index(c))):
        mine = [r for r in todo if of(r) == c]
        if not mine:
            continue
        if str(got.get("category", "")).strip() != c:
            got = dict(got)
            got.update({"keyword": str(mine[0]["keyword"]), "aim": mine[0].get("aim", ""), "category": c,
                        "picked_by": f"分野を順に回す（{c} が{done[c]}本でいちばん少ない）"})
        return got, str(got["keyword"]), mine
    return got, kw0, todo


def category_of(kw, cfg):
    """語の分野（category_terms の言葉を含む最初の分野）。どれにも当たらなければ空"""
    low = kw.lower()
    for c, terms in (cfg.get("category_terms") or {}).items():
        if not str(c).startswith("_") and any(str(t).lower() in low for t in terms or []):
            return c
    return ""


def _article_counts(site, cats):
    """その社の分野ごとの記事の数（公開側の articles/ と、お客様の記事の非公開の置き場）"""
    import re
    import private_store as P
    import sites as S
    n = {c: 0 for c in cats}
    for base in (Path(__file__).resolve().parent.parent / "articles", P.base() / "articles"):
        for p in base.glob("*.md"):
            m = re.search(r"^category:\s*\"?([^\"\n]+?)\"?\s*$", p.read_text(encoding="utf-8-sig")[:1500], re.M)
            if m and m.group(1) in n and S.find_category_owner(m.group(1)) == site:
                n[m.group(1)] += 1
    return n


def _with_material(site, got, kw0, todo):
    """台帳の先頭の題に材料が無く、材料のある題が未着手にあればそれを返す（無ければ None）。
    自社の3サイトにも当てる（2026-10-21 運用者「ほかの社もシートを題材にして自動的に」）。ただし自社は主力の語を先に書く
    決まりがあるので、材料のある題のうち主力の語に当たるものだけを前に出す（主力の外の題で主力を後ろへ押し出さない）"""
    try:
        import re
        import private_store as P
        import material
        main = "" if P.is_client(site) else _main_offer_pattern(site)
        mats = material.lines(site)
        pool = [str(r.get("keyword", "")) for r in todo]
        has = lambda k: material.hits(k, mats, pool) > 0
        if not mats or has(kw0):
            return None
        hit = _industry_backed(site, got, kw0, todo, has)
        if hit:
            return hit
        # 材料のある主力の語を先に、無ければ材料のある題なら何でも（2026-10-22 運用者「シートがなくても基準点に行くように」。
        # 材料の当たらない題は一次性が80点に届かず止まり続けた。主力の語でも材料が無ければ、材料のある題の後ろに回る）
        ok = [r for r in todo if has(str(r["keyword"]))]
        if main:
            ok.sort(key=lambda r: not re.search(main, str(r["keyword"]).lower()))
        for r in ok[:1]:
            out = dict(got)
            out.update({"keyword": str(r["keyword"]), "aim": r.get("aim", ""),
                        "category": r.get("category", ""), "picked_by": "材料のある題"})
            return out
    except Exception:  # noqa: BLE001  材料が読めなくても次に書く語は返す
        return None
    return None


def _industry_backed(site, got, kw0, todo, has):
    """材料の当たる題が1つも無いとき、業種に絞った題（クリニック・介護…）でその業種の材料も公的資料も無いものを後回しにする。
    業種に絞った題は自社の数字が業種を問わない集計しか無く、一次性が73点前後で止まってしまわれた（2026-11-09）。
    公的資料のある業種の題 → 業種に絞らない題 の順に前へ出す。どちらも無ければ None（台帳の並びのまま書く）"""
    import public_facts as PF
    if not PF.industry_of(kw0) or PF.for_text(kw0) or any(has(str(r["keyword"])) for r in todo):
        return None
    kws = [r for r in todo if str(r["keyword"]) != kw0]
    for rule, why in ((lambda k: bool(PF.industry_of(k) and PF.for_text(k)), "公的資料のある業種の題"),
                      (lambda k: not PF.industry_of(k), "材料の無い業種の題を後回し")):
        for r in kws:
            if rule(str(r["keyword"])):
                out = dict(got)
                out.update({"keyword": str(r["keyword"]), "aim": r.get("aim", ""),
                            "category": r.get("category", ""), "picked_by": why})
                return out
    return None


def _drop_pattern(site):
    """sites/<id>.json の drop_kw（打ち出しから外した語）を1つの正規表現にする。無ければ空"""
    import re
    try:
        import sites as _S           # お客様の社の設定は非公開の置き場の分を重ねて読む
        cfg = _S.load_all().get(site) or {}
    except Exception:
        return ""
    words = [w for w in cfg.get("drop_kw") or [] if w]
    return "|".join(re.escape(w.lower()) for w in words)


def _unfit(site):
    """担当領域の外（kw_fit の判定2）の語か、を返す関数。判定を読み込めなければ止めない"""
    try:
        import kw_fit
    except Exception:
        return lambda k: False
    return lambda k: kw_fit.judge_new(k, site)[0] >= 2


def _norm(s):
    import re
    return re.sub(r"[\s　・･／/（）()｜|【】\[\]「」、。,.\-‐－—_]", "", str(s).lower())


def _proven_targets(site):
    """kw_plan が積んだ語のうち、検索の実績で4〜30位にいた（実証済みの）語。お客様の社の分は置き場から合わせて読む"""
    try:
        import client_private as CP
        d = CP.load_dict("data/kw_origin.json").get(site) or {}
    except Exception:
        return set()
    return {_norm(v.get("kw", "")) for v in d.values() if isinstance(v, dict) and v.get("proven")} - {""}


def _ai_targets(site):
    """data/ai_kw/<site>.json のうち「AIが答えを出し、自社が出典に無い」語"""
    p = ROOT / "data" / "ai_kw" / f"{site}.json"
    if not p.is_file():
        return set()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return set()
    return {_norm(r["kw"]) for r in d.get("items", [])
            if (r.get("ai") or {}).get("answered") and not (r.get("ai") or {}).get("ours")}


def all_kw(strict=False):
    """台帳の全KWを返す。

    既定では失敗を空リストで返す（表示系がこれで落ちないように）。
    ただし「空」と「読めなかった」を区別できないため、重複判定など
    誤ると実害が出る用途では strict=True で例外を投げさせること。
    実際に、読めなかったのを「台帳は空」と解釈して重複を積み続けていた。
    """
    if not enabled():
        if strict:
            raise RuntimeError("HUB_URL が未設定です")
        return []
    try:
        d = _get({"action": "all_kw"})
        # GAS は失敗しても {ok:false} で返す。keywords が無いのを「台帳が空」と読まない
        if strict and (d.get("ok") is False or "keywords" not in d):
            raise RuntimeError(d.get("error") or "台帳を読めませんでした")
        return d.get("keywords", [])
    except Exception:
        if strict:
            raise
        return []


def status(site=""):
    if not enabled():
        return {"ok": False, "error": "HUB_URL 未設定"}
    return _get({"action": "kw_status", "site": site})


def kw_context():
    """重複を見る組と地域（sites.kw_context）。読めなければ None（管制塔は全社を1つの組として扱い、従来どおり弾く）"""
    try:
        import sites
        return sites.kw_context()
    except Exception:
        return None


def claim_kw(site, keyword):
    return _post({"action": "claim_kw", "site": site, "keyword": keyword, "ctx": kw_context()}) if enabled() else None


def retire_kw(site, keywords, reason, force=False):
    """食い合い等で書けないKWを台帳から退避する（状態を「対象外」にする）"""
    if not enabled():
        return None
    return _post({"action": "retire_kw", "site": site, "keywords": keywords,
                  "reason": reason, "force": force})


def add_kw(site, keywords):
    """同じ組（自社3サイト・同じお客様）の語は弾き、組の違う社と重なった語は登録して「KW重複の確認」に残す。
    担当領域の外の語（kw_fit の判定2）は台帳へ送らない。積む道具が8つあり、どれか1つの基準が甘いと
    そこから漏れる（「記帳 やり方 ゆうちょ」がコーポレートの表示の4割になった。2026-10-08）"""
    if not enabled():
        return None
    unfit, keep, skipped = _unfit(site), [], []
    for k in keywords or []:
        kw = str(k.get("keyword", "") if isinstance(k, dict) else k)
        if unfit(kw):
            import kw_fit
            skipped.append({"keyword": kw, "why": kw_fit.judge_new(kw, site)[1]})
        else:
            keep.append(k)
    if not keep:
        return {"ok": True, "added": 0, "keywords": [], "skipped_unfit": skipped}
    r = _post({"action": "add_kw", "site": site, "keywords": keep, "ctx": kw_context()})
    return dict(r, skipped_unfit=skipped) if skipped and isinstance(r, dict) else r


def kw_overlaps():
    """「KW重複の確認」の行。古い管制塔（rows を返さない）は None"""
    d = _get({"action": "kw_overlaps"})
    return d.get("rows") if isinstance(d, dict) and isinstance(d.get("rows"), list) else None


def overlaps_report():
    """週次の findings が呼ぶ。未確認の重複を要対応として出す（見つかっても終了コードは0。印で知らせる）"""
    if not enabled():
        print("KW_OVERLAP_OK=unset（HUB_URL が未設定）")
        return 0
    try:
        got = kw_overlaps()
    except Exception as e:
        print(f"  管制塔を読めません（{type(e).__name__}）")
        print("KW_OVERLAP_OK=unknown")
        return 0
    if got is None:
        print("  管制塔が「KW重複の確認」に対応していません（automation/gas/hub.gs を配布してください）")
        print("KW_OVERLAP_OK=unknown")
        return 0
    todo = [r for r in got if str(r.get("status") or "").strip() in ("", "未確認")]
    # 運用者が「ほかのサイトと狙う語が重なってもよい」と決めた社（kw_overlap_ok）を含む組は、確認が済んでいるので要対応にしない。
    # 決定（2026-11-16 c5fb0e662）は語の計画だけが見ていて、この知らせは毎週「未確認3件」を出していた（2026-11-23）
    import sites as _S
    ok = set()
    for sid, cfg in _S.load_all().items():
        if cfg.get("kw_overlap_ok"):
            ok |= {sid, str(cfg.get("public_id") or sid)}
    allowed = [r for r in todo if str(r.get("site_a")) in ok or str(r.get("site_b")) in ok]
    todo = [r for r in todo if r not in allowed]
    print(f"■ KW重複の確認（組の違う社が同じ語を持っている）: 未確認 {len(todo)}件 / 全{len(got)}件"
          + (f"（ほかに、重なってよいと決めた社を含む組 {len(allowed)}件）" if allowed else ""))
    # お客様の社を含む組は語を出さない（CI のログ・通知は public の実行記録に残る。語は管制塔の表で見る）
    mine = [r for r in todo if _S.is_client(r.get("site_a")) or _S.is_client(r.get("site_b"))]
    for r in [r for r in todo if r not in mine][:30]:
        print(f"  - 「{r.get('keyword')}」 {r.get('site_a')}（{r.get('region_a') or '地域不明'}・先に登録）"
              f" ↔ {r.get('site_b')}（{r.get('region_b') or '地域不明'}）")
    if mine:
        print(f"  - お客様の社を含む重複 {len(mine)}件（語は管制塔の「KW重複の確認」の表で見てください）")
    if todo:
        print(f"要対応: 組の違う社が同じ語を持っています（未確認{len(todo)}件）。管制塔の「KW重複の確認」で"
              "状態を「両方使う」か「片方を外す」にしてください")
    print("KW_OVERLAP_OK=" + ("no" if todo else "yes"))
    return 0


def publish_log(**kw):
    """公開結果を記録。失敗してもパイプラインは止めない"""
    if not enabled():
        return None
    try:
        return _post({"action": "publish_log", **kw})
    except Exception as e:
        print(f"管制塔への公開記録に失敗（記事の公開は完了しています）: {e}")
        return None


def error_log(site, phase, message, fix="", status="未対応"):
    """詰まりを台帳に残す。fix に「次に何をすればいいか」を書く。
    原因だけ残しても、時間が経つと本人にも次の一手が分からなくなる"""
    if not enabled():
        return None
    try:
        return _post({"action": "error_log", "site": site or _token_site(), "phase": phase,
                      "message": message, "fix": fix, "status": status})
    except Exception:
        return None


def rewrite_effect(rows):
    """リライトログの後順位・効果を埋める。rows: [{site, article, posAfter, effect}]"""
    return _post({"action": "rewrite_effect", "rows": rows}) if enabled() else None


def error_sync(phase, messages):
    """今回出なかった同じ工程の「未対応」を「解消」にする（増えるだけの表を止める）"""
    return _post({"action": "error_sync", "phase": phase, "messages": list(messages)}) if enabled() else None


def rewrite_log(site, article, reason, summary, pos_before="", pos_after="", effect=""):
    """リライトの記録。前後の順位を残さないと効いたか判定できない。
    受け取り側のキーは posBefore / posAfter。名前が違うと黙って空欄になる"""
    if not enabled():
        return None
    try:
        return _post({"action": "rewrite_log", "site": site, "article": article,
                      "reason": reason, "summary": summary,
                      "posBefore": pos_before, "posAfter": pos_after, "effect": effect})
    except Exception:
        return None


def main():
    if sys.argv[1:2] == ["overlaps"]:
        return overlaps_report()
    if not enabled():
        raise SystemExit("HUB_URL が未設定です（.env または環境変数に設定してください）")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    site = sys.argv[2] if len(sys.argv) > 2 else ""
    if cmd == "status":
        import sites as sites_mod
        for s in ([site] if site else list(sites_mod.load_all())):
            r = status(s)
            print(f"{s:10s} 全{r.get('total', 0):3d}件  未着手{r.get('todo', 0):3d}  "
                  f"執筆中{r.get('doing', 0):2d}  公開済み{r.get('done', 0):3d}")
    elif cmd in ("next", "next_kw"):         # 手順書は next_kw の名で案内している
        print(json.dumps(next_kw(site), ensure_ascii=False, indent=2))
    elif cmd == "all":
        for k in all_kw():
            print(f"{k['site']:10s} {k['status']:6s} {k['keyword']}")
    elif cmd == "retire":
        # 使い方: hub_client.py retire <site> <語> <理由...>（他社の名前を探す語など、記事が答えにならない語を飛ばす。
        # 飛ばす道具が無く、書けない語で枠が空になり、次の回も同じ語が出た。2026-11-05）
        if len(sys.argv) < 5:
            raise SystemExit("使い方: python scripts/hub_client.py retire <site> <語> <理由>")
        r = retire_kw(site, [sys.argv[3]], " ".join(sys.argv[4:]))
        print(f"KW_RETIRE={'ok' if r and r.get('ok') else 'no'} {(r or {}).get('retired', 0)}語")
    elif cmd == "error_sync":
        # 使い方: hub_client.py error_sync <phase> <TODOを1行ずつ書いたファイル>
        from pathlib import Path as _P
        f = _P(sys.argv[3]) if len(sys.argv) > 3 else None
        msgs = [x.strip() for x in f.read_text(encoding="utf-8").splitlines() if x.strip()] if f and f.exists() else []
        print(error_sync(site, msgs))
    elif cmd == "error_log":
        # 使い方: hub_client.py error_log <phase> <message...>
        # 管制塔は失敗しても {ok:false} を返す（error_log は例外なら None）。見ずに「記録しました」と出さない
        r = error_log("", site, " ".join(sys.argv[3:]))
        if r and r.get("ok"):
            print("エラーログへ記録しました" + ("（同じ内容が未対応で残っているため積みません）"
                                                if r.get("skipped") else ""))
        else:
            print(f"エラーログへ記録できませんでした: {(r or {}).get('error', '管制塔に接続できません')}")
    else:
        raise SystemExit(
            "使い方: python scripts/hub_client.py [status|next|all] [site]\n"
            "        python scripts/hub_client.py retire <site> <語> <理由>\n"
            "        python scripts/hub_client.py error_log <phase> <message>")


if __name__ == "__main__":
    main()
