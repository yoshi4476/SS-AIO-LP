# -*- coding: utf-8 -*-
"""対象サイトの執筆ブリーフを1画面で出す（記事パイプラインの最初に実行する）

使い方: python scripts/site_brief.py corporate

サイトのテーマ・読者・担当領域・書いてはいけない領域・カテゴリ・次に書くKWをまとめて表示する。
記事を書くAIがサイト設定を探し回らずに済むようにし、担当領域の取り違えを防ぐのが目的。
"""
import re
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hub_client  # noqa: E402
import sites as sites_mod  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# 補助金サイトの制度（sites/subsidy.json の scheme_mix の名前）。どれにも当たらなければ「その他」（業種・自治体の補助金）
SCHEMES = [("AI導入補助金", r"ai(導入)?補助金|ai-hojokin"),
           ("IT導入補助金", r"it(導入)?補助金|it-hojokin"),
           ("ものづくり", r"ものづくり|monozukuri"),
           ("持続化", r"持続化|jizokuka"),
           ("事業再構築", r"事業再構築|saikouchiku")]


def scheme_of(text):
    """題・狙う語・slug から制度を1つ。空白を外して見る（台帳の語は「ai導入 補助金」のように語の間に空白が入って届き、
    そのままでは主力の語まで「その他」に数え、周辺が実際より多く見えていた）"""
    import unicodedata
    t = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")).lower())
    return next((name for name, pat in SCHEMES if re.search(pat, t)), "その他")


def local_next_kw(cfg, limit=5):
    """台帳から次の語が返らないときのフォールバック（その社の KW 計画ファイルから未執筆を拾う）。
    新しく書く語の判定（kw_fit.judge_new == 0）を通った語だけ。以前は判定を見ず、担当領域語の無い語・
    kw_require に当たらない語まで「次に書く語」として案内していた（2026-10-20 の点検）"""
    import re
    from cannibal_check import load_articles
    import kw_fit
    import kw_status
    plan = kw_status.plan_file(cfg.get("id"))
    if plan is None:
        return []
    corpus = [f"{a['slug']} {a['title']} {a['desc']}" for a in load_articles()]
    out = []
    for line in plan.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"^\*\*(.+?)\*\*\s*[:：]\s*(.+)$", line.strip())
        if not m:
            continue
        aim = re.sub(r"（.*?）", "", m.group(1)).strip()
        for kw in m.group(2).split("/"):
            kw = kw.strip()
            if not kw:
                continue
            tokens = [t for t in re.split(r"[\s　]+", kw) if t]
            if any(all(t in doc for t in tokens) for doc in corpus):
                continue
            if kw_fit.judge_new(kw, cfg["id"])[0] != 0:
                continue
            out.append({"keyword": kw, "aim": aim})
            if len(out) >= limit:
                return out
    return out



def show_brief(site_id):
    """ヒアリングシートで集めた執筆材料を出す。

    ここが埋まっているほど「その会社にしか書けない記事」になる。
    逆に空の項目を憶測で埋めると、事実と違う記事が公開される。
    書いていないことは書かない、という前提で読ませる。
    """
    import private_store
    f = private_store.client_path(site_id, "brief.json", root=ROOT)
    if not f.is_file():
        return
    try:
        b = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        # ここで落とすと記事が1本も書けなくなる。材料が読めないことだけ伝える
        print()
        print(f"■ 執筆材料を読めませんでした（{f.name}: {e}）")
        print("  材料なしで書くと一般論の記事になります。ファイルを直してください")
        return
    if not isinstance(b, dict):
        print()
        print(f"■ 執筆材料の形式が不正です（{f.name}）")
        return
    # 1つの欄の型違い（文字列のはずが配列など）で案内全体を止めない（2026-09-15: brief.json 1本で記事づくりが止まった）
    try:
        _show(b)
    except Exception as e:
        print(f"\n■ 執筆材料の一部を読めませんでした（{f.name}: {type(e).__name__}: {e}）")
        print("  ファイルの欄の形を直してください")


def _show(b):
    def block(title, rows):
        rows = [(k, v) for k, v in rows if v]
        if not rows:
            return
        print(f"\n■ {title}")
        for k, v in rows:
            if isinstance(v, list):
                print(f"  {k}:")
                for x in v:
                    print(f"    ・{x}")
            else:
                print(f"  {k}: {v}")

    tg = b.get("target") or {}
    block("ターゲット（この人に向けて書く）", [
        ("いちばん来てほしい人", tg.get("persona")),
        ("次に来てほしい層", tg.get("second")),
        ("商圏", tg.get("area")), ("検討の段階", tg.get("stage")),
        ("決め手", tg.get("decide"))])

    kw = b.get("keyword") or {}
    block("狙う語", [
        ("メインキーワード", kw.get("main")),
        ("サブキーワード", kw.get("sub")),
        ("狙いたい地域", kw.get("regions")),
        ("地域を付けて狙う語", kw.get("area_word")),
        ("狙わない語（主題にしない）", kw.get("exclude"))])

    subs = b.get("subjects") or []
    if subs:
        print()
        print("■ 主題の候補（メイン×サブ×意図から生成）")
        for x in subs[:18]:
            print(f"    ・{x['keyword']}  〔{x['from']}〕")
        if len(subs) > 18:
            print(f"    …ほか{len(subs) - 18}件")
        print("    ※ ここから選ぶ前に kw_guard（食い合い）と "
              "kw_intent（開く理由）を必ず通すこと")

    s = b.get("service") or {}
    block("売っているもの（記事の結論はここへ着地させる）", [
        ("提供するもの", s.get("list")),
        ("利益の大きい順（結論はこの順で案内する）", s.get("priority")),
        ("価格帯", s.get("price")), ("価格の載せ方（これを超えて書かない）", s.get("price_policy")),
        ("提供エリア", s.get("area")), ("他社と違う点", s.get("strength")),
        ("選ばれる理由", s.get("why_chosen")),
        ("問い合わせから成約・開始まで", s.get("flow"))])

    c = b.get("customer") or {}
    block("読者が困っていること（記事の入口に使う）", [
        ("困りごと", c.get("problem")),
        ("よく聞かれる質問（FAQにそのまま使える）", c.get("faq")),
        ("相談のきっかけ", c.get("trigger")), ("よくある誤解", c.get("ng")),
        ("よく失注する理由（記事で先回りして答える）", c.get("lost"))])

    # 掲載が「可」で本人の確認が済んだものだけが入っている（client_intake.usable_cases / usable_voices）
    cases = [f"{x.get('summary')} → {x.get('result')}" + ("" if x.get("show_name") else "（社名は出さない）")
             for x in (b.get("cases") or []) if isinstance(x, dict)]
    voices = [f"「{x.get('text')}」（{x.get('name') or '表示名なし'}）" for x in (b.get("voices") or []) if isinstance(x, dict)]
    block("使ってよい事例とお客様の声（書いてあるとおりだけ。数字を足さない・言い換えない）", [
        ("事例", cases), ("お客様の声", voices)])

    ast = b.get("asset") or {}
    block("すでにあるもの", [
        ("よく読まれている既存のページ（内部リンクの送り先）", ast.get("top_pages")),
        ("過去にうまくいかなかった施策（記事で勧めない）", ast.get("failed")),
        ("写真素材", ast.get("photos"))])

    a = b.get("author") or {}
    block("記事の書き手（著者情報に入れる）", [
        ("著者", a.get("name")), ("肩書き", a.get("title")),
        ("資格・経歴", a.get("credential")), ("監修", a.get("supervisor"))])

    t = b.get("tone") or {}
    block("書き方のきまり", [
        ("自社の呼び方", t.get("person")), ("文体", t.get("style")),
        ("専門用語", t.get("level")), ("使わない表現", t.get("avoid")),
        ("業種の表現の決まり（ふれる書き方をしない）", t.get("regulation"))])

    for name, sec in (b.get("industry_detail") or {}).items():
        block(f"業種の詳細（{name}）", list(sec.items()))

    bl = b.get("backlink") or {}
    block("外部との接点（記事で触れると自然にリンクが生まれる相手）", [
        ("加盟団体", bl.get("orgs")), ("掲載中の媒体", bl.get("portals")),
        ("取引先・提携", bl.get("partners")), ("受賞・認定", bl.get("awards")),
        ("取材実績", bl.get("press")), ("公的機関との関わり", bl.get("gov")),
        ("代表者の発信", bl.get("person"))])

    cp = b.get("compete") or {}
    block("競合", [("競合サイト", cp.get("sites")), ("競合にない強み", cp.get("diff"))])

    print("\n  ※ ここに書かれていないことは書かないこと。"
          "憶測で補うと、事実と違う記事が公開されます。")


def require_materials(site_id):
    """記事を書く工程では、お客様の社は記事の材料（brief.json）と一次情報（facts.json）の両方が要る。
    require は4つの材料のどれか1つがあれば通すため、設定（site_private.json）だけ読める回に材料なしで書かせていた
    （2026-10-20 の点検）。配信の require は変えない（書いた記事の配信は止めない）。知らせる文には公開の id だけを出す"""
    import private_store
    if not sites_mod.is_client(site_id):
        return
    miss = [n for n in ("brief.json", "facts.json") if not private_store.client_path(site_id, n).is_file()]
    if miss:
        print(f"要対応: お客様の社 {sites_mod.public_id(site_id)} の記事を止めました。非公開の置き場に"
              f"{'・'.join(miss)} がありません（記事の材料と一次情報の両方が要ります）", flush=True)
        print("PRIVATE_OK=no", flush=True)
        raise SystemExit(3)


def link_brief(cfg, category=""):
    """内部リンクの送り先を、この記事の分野を先にして出す。送り先が3本に満たない社は要対応（機械採点で必ず落ちる）"""
    import score_check
    got = score_check.link_targets(cfg["id"], category)
    print("\n■ 内部リンクの送り先（この中から主題に関係する3本以上を、本文の自然な文脈に Markdown のリンクで入れる。"
          "会社のページ（サービス・事例・問い合わせ）へのリンクは内部リンクの本数に数えない）")
    for title, url in got:
        print(f"  - {title} → {url}")
    if len(got) < 3:
        print(f"要対応: {_shown_name(cfg)} の内部リンクの送り先が {len(got)}本しかありません（3本未満の記事は機械採点で落ちる。"
              "仕組みの外で書いた公開済みのコラムを設定の link_pages に入れる）")


def _shown_name(cfg):
    return sites_mod.public_id(cfg["id"]) if sites_mod.is_client(cfg["id"]) else cfg.get("name", cfg["id"])


def main():
    if len(sys.argv) < 2:
        raise SystemExit("使い方: python scripts/site_brief.py <site_id>\n" + sites_mod.summary())
    cfg = sites_mod.load(sys.argv[1])
    # お客様の社は、非公開のデータ（会社情報・記事の材料・サイト設定の戦略の部分）が読めなければ書かせない。
    # 材料なしで書くと、書かれていないことを憶測で補った記事が公開される（2026-10-10 運用者の指示）
    import private_store
    private_store.require_or_exit(cfg["id"], "記事")
    require_materials(cfg["id"])

    print("=" * 68)
    print(f"■ 対象サイト: {cfg['name']}（{cfg['id']}）")
    print(f"  ドメイン : {cfg['domain']}")
    print(f"  テーマ   : {cfg.get('theme', '（未設定）')}")
    print(f"  読者     : {cfg.get('audience', '（未設定）')}")
    print("=" * 68)

    # 月の上限は publish_flow が配信の入口で止める。書き終えてから止まると
    # 1本分の執筆が無駄になるため、書く前のここでも同じ数え方で知らせる
    try:
        import daily_audit
        from datetime import datetime
        _ym = datetime.now().strftime("%Y-%m")
        _n = sum(1 for a in daily_audit.articles_by_site().get(cfg["id"], [])
                 if a["date"][:7] == _ym
                 and daily_audit._is_published(a, need_review=False))
        # 上限は社ごと（ヒアリングシートで減らした rules.monthly_cap）。publish_flow と同じ数で知らせる
        _cap = daily_audit.site_cap(cfg["id"])
        if _n >= _cap:
            print(f"\n!! 今月の公開 {_n}/{_cap}本で上限に達しています。"
                  "新規記事は書かず、リライトに回すこと")
            print("MONTHLY_CAP_REACHED=yes")
    except Exception as e:   # 上限の表示で案内全体を止めない
        print(f"\n（今月の公開本数を数えられませんでした: {e}）")

    # 何を売る記事なのかを先に置く。ここが定まらないと、読まれても
    # 「調べて終わり」で帰る読者ばかりになり、記事が売上につながらない
    offer = cfg.get("main_offer")
    if offer:
        print("\n■ このサイトで売るもの（記事はここへ送るために書く）")
        print(f"  → {offer}")
        print("  ※ 主題が主力から離れる記事は、読まれても売上につながりません。")

    print("\n■ 書いてはいけない領域（他サイトの担当。主題にしない）")
    for a in cfg.get("avoid", []):
        print(f"  × {a}")

    print("\n■ 使えるカテゴリ（この中から必ず選ぶ）")
    for slug, name in cfg.get("categories", {}).items():
        print(f"  - {slug:14s} {name}")

    # 狙う配分と現在地。指定が無いと、書きやすい領域に寄って偏る。
    # 実際MEOとAIOがほぼ同数になり、主戦場に置いたはずのAIOが埋もれていた
    mix = {k: v for k, v in (cfg.get("category_mix") or {}).items()
           if not k.startswith("_")}
    if mix:
        import collections
        now = collections.Counter()
        for f in (ROOT / "articles").glob("*.md"):
            m = re.search(r"^category:\s*(.+)$",
                          f.read_text(encoding="utf-8", errors="replace")[:1200], re.M)
            if m and m.group(1).strip() in cfg.get("categories", {}):
                now[m.group(1).strip()] += 1
        total = sum(now.values()) or 1
        print("\n■ カテゴリの配分（狙い / いま）")
        short = []
        for slug in mix:
            pct = now[slug] / total * 100
            diff = mix[slug] - pct
            mark = "  ← 不足" if diff >= 5 else ("  （多い）" if diff <= -5 else "")
            print(f"  {slug:14s} 狙い{mix[slug]:3d}%  いま{pct:5.1f}%（{now[slug]}本）{mark}")
            if diff >= 5:
                short.append((diff, slug))
        if short:
            short.sort(reverse=True)
            print(f"\n  次に書くなら: {short[0][1]}"
                  f"（狙いに対して{short[0][0]:.0f}ポイント不足しています）")

    # カテゴリが1つのサイトは、記事の主題（制度）で配分を見る。
    # 補助金サイトは hojokin 1つしか無く、カテゴリ別では偏りが見えない
    smix = {k: v for k, v in (cfg.get("scheme_mix") or {}).items()
            if not k.startswith("_")}
    if smix:
        import collections
        import noindex
        now = collections.Counter()
        for f in (ROOT / "articles").glob("*.md"):
            raw = f.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^category:\s*(.+)$", raw[:1200], re.M)
            if not m or m.group(1).strip() not in cfg.get("categories", {}):
                continue
            if noindex.hidden_text(raw):    # 検索から外した記事（noindex）は配分に数えない
                continue
            now[scheme_of(raw[:800] + f.stem)] += 1
        total = sum(now.values()) or 1
        print("\n■ 制度の配分（狙い / いま）")
        short = []
        for name in smix:
            pct = now[name] / total * 100
            diff = smix[name] - pct
            mark = "  ← 不足" if diff >= 5 else ("  （多い）" if diff <= -5 else "")
            print(f"  {name:14s} 狙い{smix[name]:3d}%  いま{pct:5.1f}%（{now[name]}本）{mark}")
            if diff >= 5:
                short.append((diff, name))
        if short:
            short.sort(reverse=True)
            print(f"\n  次に書くなら: {short[0][1]}"
                  f"（狙いに対して{short[0][0]:.0f}ポイント不足しています）")

    # 内部リンクの方針も設定で1か所に持つ。旧テーマの記事へリンクすると導線が逸れる
    pol = cfg.get("link_policy")
    if pol:
        print("\n■ 内部リンクの方針")
        print(f"  {pol}")

    cta = cfg.get("cta")
    if cta:
        print("\n■ 記事のCTA（この行き先で統一する）")
        print(f"  → {cta.get('label', '')}")
        if cta.get("note"):
            print(f"     {cta['note']}")
    # 分野ごとに相談の行き先が違う社（コーポレートのシステム開発・2026-12-07）。経理の相談へ送ると問い合わせが分野違いになる
    for cat, own in (cfg.get("cta_by_category") or {}).items():
        if cat.startswith("_") or not isinstance(own, dict):
            continue
        c = sites_mod.cta_for(cfg, cat)
        print(f"  ※ category: {cat} の記事は → {c.get('label', '')}（{c.get('url', '')}）")
        if c.get("note"):
            print(f"     {c['note']}")
    if cfg.get("new_article_category") in (cfg.get("categories") or {}):
        nc = cfg["new_article_category"]
        print(f"\n■ 新しい記事の分野: {nc}（{cfg['categories'][nc]}）"
              "— 新しく書く記事の category は必ずこれにする（ほかの分野は既存の記事の書き直しだけ）")

    print("\n■ 次に書くKW")
    nxt = hub_client.next_kw(cfg["id"])
    if nxt and nxt.get("keyword"):
        print(f"  → 「{nxt['keyword']}」")
        if nxt.get("aim"):
            print(f"     狙い: {nxt['aim']}")
        # 分野を順に回す社は、選んだ分野で書かせる（記事の category は書く AI が決めるので、指定しないと本数がそろわない）
        if cfg.get("category_rotate") and nxt.get("category") in (cfg.get("categories") or {}):
            print(f"     分野: {nxt['category']}（{cfg['categories'][nxt['category']]}）"
                  "— この記事の category は必ずこの分野にする（分野を順に回して本数をそろえる社）")
        print(f"     台帳の残り: {nxt.get('remaining', '?')}件 / "
              f"補充要否: {'必要' if nxt.get('need_replenish') else '不要'}")
        print("  ※ 管制塔の台帳から取得（執筆開始時に「執筆中」へ変わります）")
    else:
        cands = local_next_kw(cfg)
        if not cands:
            print(f"  候補なし。python scripts/kw_discover.py --site {cfg['id']} --append でKWを補充すること")
        else:
            print(f"  → 「{cands[0]['keyword']}」（ローカルのKW計画から）")
            print(f"     狙い: {cands[0]['aim']}")
            for c in cands[1:]:
                print(f"     次点: {c['keyword']}")
        # 「未接続」とは限らない（台帳に書ける語が無い日も同じ形で返る）。見た事実だけを書く（2026-10-20）
        print("  ※ 管制塔の台帳から次の語が返らなかったため、このサイトのKW計画（新しく書ける語だけ）を使用")

    link_brief(cfg, (nxt or {}).get("category", "") if isinstance(nxt, dict) else "")

    # 一次情報を毎回目に入れる。ブリーフに出ないと外部統計の引き写しだけになり、
    # どのサイトでも書ける記事＝引用先に選ばれない記事になる
    # 公開前の別工程の採点で、一次性がいちばん割れていた（採点し直した25本の一次性は50〜60点。2026-10-20）。
    # 主題に合うものを2つ以上、文言どおり出典と時点つきで入れると、一次性の80点の目安（自社の経験や数字が2箇所以上）に届く
    # 長い一次情報の文（100字超）を1文のまま貼ると、長文・段落の警告で落ちる（2026-10-20 の実地の試し）
    print("\n■ この記事に入れる一次情報（主題に合うものを2つ以上。文言・数字を変えず、出典と時点を添えて入れる。"
          "100字を超える文は数字を変えずに2〜3文に分ける）")
    kwtxt = (nxt or {}).get("keyword", "") if isinstance(nxt, dict) else ""
    try:
        import subprocess
        r = subprocess.run([sys.executable, "scripts/facts.py", cfg["id"], kwtxt],
                           cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="ignore")
        for line in r.stdout.splitlines()[1:]:
            print(line)
    except Exception as e:
        print(f"  （一次情報を取得できませんでした: {e}）")
    # 一人称で書いてよい本当の体験（登録したものだけ）。登録の無い体験談を作らせない（originality.py）
    try:
        import originality
        for line in originality.brief_lines(cfg["id"]):
            print(line)
    except Exception as e:
        print(f"  （登録した体験を読めませんでした: {e}）")

    # 書いた後、公開の前に別工程がこの基準で採点する（scripts/quality_loop.py）。書く側と採点する側で同じ文を見せ、
    # 1回目で届く記事にする（2026-10-20 運用者「1度や2度で完璧にするように」）
    try:
        import rubric
        print("\n■ 公開前の採点の基準（書いた後、別工程がこの3軸で採点する。届かなければ公開されず、指摘に沿って直される）")
        print("\n".join("  " + ln for ln in rubric.criteria_text().strip("\n").splitlines()))
        print(f"  合格: 各軸{rubric.PASS_EACH}点以上・平均{rubric.PASS_TOTAL}点以上。"
              "score・score_breakdown・quality_ の項目は書かない（機械が採点して書く）")
    except Exception as e:
        print(f"  （採点の基準を出せませんでした: {e}）")
    # AI っぽい言い回し（textlint で検出し、公開前に機械と別工程の AI が直す。2026-10-20 運用者「AIぽい言い回しは自動で直すこと」）。
    # 止めていないルールの要点だけ（12行まで）。最初から書かなければ直しの時間が要らない
    try:
        import ai_writing
        lines = ai_writing.brief()
        if lines:
            print("\n" + "\n".join(lines))
    except Exception as e:
        print(f"  （言い回しの案内を出せませんでした: {e}）")
    # 検索上位が扱っていて、この記事にまだ無い観点（ラッコで取った見出し・共起語・実際の質問）
    try:
        import kw_serp
        got = kw_serp.brief(cfg["id"], kwtxt) if kwtxt else []
        if got:
            print("")
            print("\n".join(got))
            print("  ※ 上位にあって構成に無い観点のうち、主題に含まれるものを節にする（決定支援・抽出性の採点で見られる）")
    except Exception as e:
        print(f"  （上位ページの調べを出せませんでした: {e}）")

    show_brief(cfg["id"])

    # 図解の型の選び方と、このサイトの直近の組み合わせ。出さないと毎回 flow・list・vs の3枚に揃った
    # （2026-10-08 の点検。score 90以上の409本のうち291本が同じ組み合わせ）
    try:
        import make_diagram
        print()
        print("\n".join(make_diagram.brief(cfg["id"])))
    except Exception as e:   # 図解の案内で案内全体を止めない
        print(f"\n（図解の案内を出せませんでした: {e}）")

    print("\n■ 公開の流れ")
    if cfg["type"] == "self-static":
        print("  articles/<slug>.md に保存 → python scripts/publish_flow.py "
              f"{cfg['id']} <slug>")
    else:
        print(f"  articles/<slug>.md に保存 → python scripts/publish_flow.py {cfg['id']} <slug>")
        print(f"  （{cfg['repo']} の {cfg['branch']} へ配信されます）")
    print()


if __name__ == "__main__":
    main()
