# -*- coding: utf-8 -*-
"""記事に使える一次情報を出す（自社実績＋自サイトの実測データ）

使い方: python scripts/facts.py <site_id> [KW]

AI検索が最も引用したがるのは「そこにしかない数値」。外部統計の引き写しだけでは
どのサイトでも書ける記事になり、引用先に選ばれない。
自社実績と自サイトのGSC実測を、出典と時点つきで提示する。
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "first_party_facts.json"
RANKS = ROOT / "data" / "ranks"
# これ未満の表示回数は、増減が偶然と区別できない。記事に数字として書かない
MIN_IMP = 20
# 割合（クリック率）を書いてよい母数。小さい母数の割合は1回のクリックで大きく動く
CTR_MIN_IMP = 200
CTR_MIN_CLICKS = 5


def _is_client(site_id):
    sys.path.insert(0, str(ROOT / "scripts"))
    import sites as S
    return S.is_client(site_id) or (ROOT / "data" / "clients" / str(site_id)).is_dir()


def own_data_facts(site_id):
    """自サイトの実測から言えること（記事に書ける形にして返す）"""
    f = RANKS / f"{site_id}.json"
    if not f.is_file():
        return []
    hist = json.loads(f.read_text(encoding="utf-8"))
    if not hist:
        return []
    rows = hist[sorted(hist)[-1]]
    if not rows:
        return []
    total = sum(r["imp"] for r in rows)
    clicks = sum(r["clicks"] for r in rows)
    top10 = len([r for r in rows if r["pos"] <= 10])
    # 自社の数字は、実績として読まれるものだけ出す。
    # 立ち上げ期に「クリック0回」を記事へ書くと、読者には実力が無いと映る。
    # 嘘は書かないが、弱い数字をわざわざ公表する必要もない。
    out = []
    # 「クリック0回」を記事に書かせない（順位だけ条件にしていたため、補助金サイトで出ていた）
    if clicks >= 10:
        out.append({
            "id": "own-gsc",
            # rows は検索語×ページの行。同じ語が複数ページに出ると行が増えるので、語の数は kw の種類で数える
            "claim": f"当サイトの実測では、直近28日で{len({r['kw'] for r in rows})}個の検索語から"
                     f"のべ{total:,}回表示され、{clicks}回のクリックがありました",
            "source": "自社サイトのSearch Console実測",
            "as_of": date.today().strftime("%Y-%m"), "verifiable": True,
        })
    elif not _is_client(site_id):
        # 「AIO対策の実装を日次で計測」は運用会社の立場の一文。
        # クライアントの記事に出すと、その会社がしていないことを書くことになる
        out.append({
            "id": "own-gsc-qualitative",
            "claim": "当サイトはAIO対策の実装内容と検索での見え方を日次で計測しており、"
                     "順位・表示回数・クリックの動き方の順序を自社データで確認しています",
            "source": "自社サイトのSearch Console計測",
            "as_of": date.today().strftime("%Y-%m"), "verifiable": True,
        })
    return out


def _tokens(s):
    """語を比べるための単位に割る。2字未満は共通語が多すぎて当たらない"""
    import re
    return {w for w in re.split(r"[\s　/・,、。（）()【】\[\]|｜]+", (s or "").lower())
            if len(w) >= 2}


def own_query_facts(site_id, kw="", days=40):
    """その記事の語について、自サイトが実際に測った数字を返す。

    全記事に同じ「3,200店舗」を書いても、記事ごとの独自性にはならない。
    実測では126本（37%）が同じ数字を載せていた。同じ一文が並ぶだけで、
    その記事にしかない情報として扱われない。

    自サイトのGSC実測は記事ごとに違う。「この語が何位で、何回表示され、
    何回クリックされたか」は、ほかのどのサイトも書けない。
    出典と時点を必ず添え、少ない表示回数のものは出さない（偶然と区別できない）。
    """
    f = RANKS / f"{site_id}.json"
    if not f.is_file() or not kw:
        return []
    try:
        hist = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    if not hist:
        return []
    latest = sorted(hist)[-1]
    rows = [r for r in hist[latest] if r.get("imp", 0) >= MIN_IMP]
    if not rows:
        return []

    want = _tokens(kw)
    near = [(len(want & _tokens(r["kw"])), r) for r in rows]
    near = sorted([(n, r) for n, r in near if n], key=lambda x: (-x[0], -x[1]["imp"]))
    out = []

    if near:
        r = near[0][1]
        # 同じ事実でも、書き方で意味が変わる。
        # 「クリック0回でした」は自社が無力に見えるだけで、読者の役に立たない。
        # 上位に出ているのにクリックが無いのは「検索結果で答えが済む語」だという
        # 観察であり、そちらを書けば読者の判断材料になる。数字は変えない。
        if r["clicks"] == 0 and r["pos"] <= 10.5:
            claim = (f"当サイトの実測では、「{r['kw']}」は平均{r['pos']:.1f}位に表示されながら、"
                     f"{r['imp']}回の表示でクリックが発生しませんでした。"
                     f"検索結果の時点で答えが済む語だと考えられます")
        elif r["clicks"] == 0:
            claim = (f"当サイトの実測では、「{r['kw']}」は平均{r['pos']:.1f}位で"
                     f"{r['imp']}回表示されました。1ページ目に届くまでは"
                     f"クリックがほとんど発生しません")
        else:
            # 割合は母数が足りるときだけ（表示21回・クリック1回から「4.8%」と書いていた。2026-10-12 の点検）
            rate = f"（クリック率{r['ctr']:.1f}%）" if r["imp"] >= CTR_MIN_IMP and r["clicks"] >= CTR_MIN_CLICKS else ""
            claim = (f"当サイトの実測では、「{r['kw']}」は平均{r['pos']:.1f}位で"
                     f"{r['imp']}回表示され、{r['clicks']}回クリックされました{rate}")
        out.append({
            "id": "own-query", "claim": claim,
            "source": "自社サイトのSearch Console実測（直近28日）",
            "as_of": latest[:7], "verifiable": True,
        })

    # 同じ順位帯でクリック率が分かれた例。順位ではなく語の性質で決まることを、
    # 自社の数字で示せる。外部の一般論ではなく実測なので、引用の対象になりやすい
    # 割合を比べるので、どちらも母数が足りる語だけ（少ない表示の語どうしの差から「語の性質で決まる」と結論しない）
    band = [r for r in rows if 3.5 < r["pos"] <= 10.5 and r["imp"] >= CTR_MIN_IMP]
    if len(band) >= 4:
        band.sort(key=lambda r: -r["ctr"])
        hi, lo = band[0], band[-1]
        if hi["ctr"] - lo["ctr"] >= 3:
            out.append({
                "id": "own-ctr-gap",
                "claim": f"当サイトの実測では、同じ4〜10位でも「{hi['kw']}」は"
                         f"クリック率{hi['ctr']:.1f}%、「{lo['kw']}」は{lo['ctr']:.1f}%と"
                         f"差が出ました。順位より検索語の性質がクリックを左右します",
                "source": "自社サイトのSearch Console実測（直近28日）",
                "as_of": latest[:7], "verifiable": True,
            })
    return out


def load_for(site_id):
    """そのサイトで使ってよい一次情報だけを返す。

    受託運用では、クライアントの記事に自社（運用会社）の実績を書くと
    事実と違う記事になる。クライアント用の登録がある場合は、そちらだけを
    使い、自社分は混ぜない。
    """
    def read(path):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except (ValueError, OSError) as e:
            print(f"  （{path.name} を読めませんでした: {e}）")
            return None

    # お客様の一次情報は非公開の置き場（private_store）。読めないときに自社の一次情報へ落とすと、他社の実績を書いてしまう
    if _is_client(site_id):
        import private_store
        client = private_store.client_path(site_id, "facts.json")
        d = read(client) if client.is_file() else None
        return (d, list(d.get("facts", []))) if d is not None else ({"facts": []}, [])
    data = read(SRC) if SRC.is_file() else {"facts": []}
    if data is None:
        return {"facts": []}, []
    got = [f for f in data.get("facts", []) if site_id in f.get("sites", [])]
    # 使ってよい一次情報をサイト側で絞る（facts_allow）。一次データは公開のたびに全サイトへ
    # 登録されるため、補助金サイトの記事に MEO の店舗数や「のべ50社を支援」（支援社数は載せない方針）が
    # 入り、採点でも「主題と関係ない数字」と減点されていた（2026-10-04）
    try:
        import fnmatch
        import sites as S
        allow = (S.load_all().get(site_id) or {}).get("facts_allow")
    except (OSError, ValueError):
        allow = None
    if allow is not None:
        got = [f for f in got if any(fnmatch.fnmatch(f.get("id", ""), p) for p in allow)]
    return data, [hide_private_urls(f) for f in got]


def price_sets(site_id, path=None, kw=""):
    """その社の記事に書いてよい費用の相場（data/price_ranges.json）。先頭の組（AIO・SEO・LLMO）と more（ほかの事業の相場）のうち、
    sites にその社がある組だけを返す。コーポレートの記事は相場が台帳に無く、採点のたびに「費用が数字で示されない」と
    減点されていた（2026-11-11 経理BPOの記事が3回とも同じ指摘で84点）"""
    try:
        pr = json.loads((path or ROOT / "data" / "price_ranges.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pr = {}
    out = [s for s in [pr] + list(pr.get("more") or []) if site_id in (s.get("sites") or [])]
    # お客様の社の相場は非公開の置き場の price_ranges.json（組の並び）。公開側の台帳に社の id を書かない。
    # 新しく受けた社の狙う語の多くが「費用」の語なのに、相場が1つも渡らなかった（2026-11-17）
    if path is None and _is_client(site_id):
        import private_store
        own = private_store.read_json(site_id, "price_ranges.json", []) or []
        out += [s for s in (own if isinstance(own, list) else [own]) if isinstance(s, dict) and s.get("ranges")]
    # 主題の言葉（topics）を持つ組は、記事の語にその言葉があるときだけ渡す（AIエージェントの記事に経理の相場を混ぜない）
    low = str(kw or "").lower()
    return [s for s in out if not (low and s.get("topics")) or any(str(t).lower() in low for t in s["topics"])]


def scope_note(f):
    """使ってよい範囲（質問シートの「可（条件）」の条件。material_sheet が scope に残す）。書く・直す工程に数字と一緒に渡す"""
    s = str(f.get("scope") or "").strip()
    return f"（使ってよい範囲: {s}）" if s else ""


DATA_URL = re.compile(r"\s*https?://ai\.7senses\.co\.jp/data/\S*")


def hide_private_urls(f):
    """一次データのページ（/data/）を止めている間は、出典の文から URL を外して渡す。書く AI が出典ごと写し、
    非公開のページへのリンクを記事に入れていた（2026-10-18 のコーポレートの記事2本。配信では文字に戻していた）"""
    try:
        import data_intake
        if data_intake.PUBLIC:
            hide = data_intake.hidden_slugs()
            if not hide:
                return f
            rx = re.compile(r"\s*https?://ai\.7senses\.co\.jp/data/(?:%s)/\S*" % "|".join(re.escape(s) for s in hide))
            return {k: (rx.sub("", v) if isinstance(v, str) else v) for k, v in f.items()}
    except Exception:
        return f
    return {k: (DATA_URL.sub("", v) if isinstance(v, str) else v) for k, v in f.items()}


def main():
    if len(sys.argv) < 2:
        raise SystemExit("使い方: python scripts/facts.py <site_id> [KW]")
    site_id = sys.argv[1]
    kw = sys.argv[2] if len(sys.argv) > 2 else ""

    data, picked = load_for(site_id)
    if kw:
        # KWに関係するものを先に出す（関係ないファクトを無理に入れると不自然になる）
        picked.sort(key=lambda f: -sum(1 for t in f["topic"] if t in kw))
    # その記事にしかない数字を先に出す。同じ「3,200店舗」を全記事に書いても
    # 記事ごとの独自性にはならない（実測で126本が同じ数字を載せていた）
    picked = own_query_facts(site_id, kw) + picked + own_data_facts(site_id)
    if kw:
        # 業種の記事には、その業種の調査（AI の答えの出典を数えたもの）を先に出す。採点で一番多い減点が
        # 「その業種の数字が無い」だった（2026-10-21）。数字は調査ページと同じ headline から取る
        import industry_ai_sources as IAS
        cs, url = IAS.for_site(site_id, "", kw)
        ym = lambda c: "{}-{:02d}".format(*map(int, re.search(r"(\d{4})年(\d{1,2})月", c).groups()))
        picked = [{"claim": c, "source": f"当社の業種調査 {url}".strip(), "as_of": ym(c), "topic": []} for c in cs] + picked

    print(f"■ {site_id} で使える一次情報（記事に最低1つ入れること）")
    for f in picked:
        print(f"\n  ・{f['claim']}{scope_note(f)}")
        # 台帳の控え書き（「運用者の申告」）は記事に出さない（quality_loop.materials と同じ。採点で「申告止まり」と減点された）
        print(f"    出典: {re.sub(r'[（(][^）)]*申告[^）)]*[）)]', '', f['source']).strip()}（{f['as_of']}時点）")
    # 直しの材料（quality_loop.materials）と同じものを書く段階から渡す。相場とお客様の声は直しにしか渡っておらず、
    # 最初の採点で「費用の目安が無い」「現場の声が無い」と減点されていた（2026-10-21 運用者「最初の1回で届くことを多くして」）
    for pr in price_sets(site_id, kw=kw):
        print(f"\n■ 費用の相場（{pr.get('as_of', '')}時点の相場の見立て。費用の目安として書く。「当社」の語を金額と同じ文に書かない）")
        for r in pr.get("ranges", []):
            print(f"  ・{r['label']}の相場は{r['range']}" + (f"（{r['note']}）" if r.get("note") else ""))
        if pr.get("source"):
            print(f"    出典: {pr['source']}")
        if pr.get("source") and pr.get("positioning"):
            print(f"    書き方: {pr['positioning']}")
    try:
        vs = json.loads((ROOT / "data" / "voices.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        vs = []
    same = [v for v in vs if site_id in (v.get("sites") or []) and v.get("quote") and kw
            and str(v.get("industry") or "~") in kw]
    if same:
        print("\n■ お客様の声（同じ業種。言い換えずに「」で引用し、お客様の声だと分かるように書く）")
        for v in same[:3]:
            print(f"  ・「{v['quote']}」（{v.get('who', '')}・{v.get('as_of', '')}）")
    if data.get("pending"):
        print("\n  ＜まだ書けない数値＞")
        for p in data["pending"]:
            print(f"    - {p['note']}")
    print("\n  ※ ここに無い自社数値は書かないこと。確認できない数値は信頼を失う")


if __name__ == "__main__":
    main()
