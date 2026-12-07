# -*- coding: utf-8 -*-
"""記事1本を公開まで通す（画像生成 → 品質ゲート → 配信 → 管制塔へ記録）

使い方: python scripts/publish_flow.py <site_id> <slug> [--no-push]

サイトごとの違い（静的HTML / Next.js / 別リポジトリ）は publish.py が吸収するため、
パイプラインからは常にこのスクリプトを呼べばよい。
"""
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hub_client  # noqa: E402
import md2html  # noqa: E402
import sites as sites_mod  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


def run(args, check=True, env=None):
    print(f"$ {' '.join(str(a) for a in args)}")
    r = subprocess.run(args, cwd=ROOT, text=True, encoding="utf-8", errors="ignore", env=env)
    if check and r.returncode != 0:
        raise SystemExit(f"失敗: {' '.join(str(a) for a in args)}")
    return r.returncode


def run_out(args, env=None):
    """出力も受け取る版。HELD の行で監修待ちを見分けるため（表示はそのまま流す）"""
    print(f"$ {' '.join(str(a) for a in args)}")
    r = subprocess.run(args, cwd=ROOT, text=True, encoding="utf-8", errors="ignore",
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    print(r.stdout, end="")
    return r.returncode, r.stdout


# どの段まで進んだかの印（PUBLISH_STAGE=）と、配信は済んだが本番で確かめられなかった印（PUBLISH_FAIL=unverified）。
# お客様の社は呼び出し側（agent_guard・publish_gap）が出力を伏せるため、15:07 の回の失敗は「終了コード 1」としか
# 残らず、配信の push で落ちたのか、配った後の本番の確かめで落ちたのかが分からなかった（2026-11-13）
STAGES = {"gate": "配信の前の門", "deliver": "配信（書き出し・push）", "verify": "配信後の本番の確かめ",
          "record": "管制塔への記録", "after": "公開の後の手順（SNS・リンク）"}
UNVERIFIED = "PUBLISH_FAIL=unverified"


def stage(key):
    print(f"PUBLISH_STAGE={key}", flush=True)


# 失敗の種類（出力の印 → 決まった語）。理由の行は記事の題・slug・社名・ドメインを含まない語だけで作る
_KINDS = (("pushできません", "配信先へ push できない"), ("機械採点で不合格", "機械採点で不合格"),
          ("（85点以上が必要）", "点数が公開の基準に届かない"), ("公開基準未達", "点数が公開の基準に届かない"),
          ("categoryが不正", "カテゴリが不正"), ("担当領域を越えています", "担当領域の外"),
          ("既存記事と重複しています", "既存の記事と重複"), ("本/月に達しています", "月の上限"),
          ("git の衝突マーカー", "原稿に衝突の印"), ("記事が見つかりません", "原稿が無い"),
          ("フロントマターがありません", "原稿の頭書きが無い"),
          # 配信先で使われていないカテゴリの表示名（check_contract）。前は理由の一覧に無く「理由が出力にありません」と出た（2026-11-20）
          ("は配信先で使われていません", "カテゴリの表示名が配信先に無い"))
_GIT_CMDS = ("clone", "fetch", "reset", "rebase", "commit", "push", "add", "status", "config", "rev-parse")


def fail_reason(out):
    """publish_flow（と publish.py）の出力から、(種類, 1行の理由) を決まった語だけで返す。
    種類は unverified（配信は済み・本番で確かめられない）か failed。出力の文は写さない（題・slug・ドメインが混ざる）"""
    st = re.findall(r"^PUBLISH_STAGE=(\w+)", out, re.M)
    where = STAGES.get(st[-1], "不明") if st else "配信の前の門"
    if re.search(rf"^{UNVERIFIED}\b", out, re.M):
        return "unverified", f"段: {STAGES['verify']} / 配信は済みましたが、本番で記事を確かめられません"
    what = next((w for mark, w in _KINDS if mark in out), "")
    if not what:
        m = re.search(r"BLOCKED\(([^)\n]{1,16})\)", out)
        g = re.search(r"コマンド失敗: git (\w[\w-]*)", out)
        e = re.findall(r"^(?:\w+\.)*(\w*(?:Error|Exception|Interrupt))\b", out, re.M)
        what = (f"配信の門 BLOCKED({m.group(1)})" if m and re.fullmatch(r"[^\s/.:]+", m.group(1)) else
                f"配信先の git {g.group(1)} が失敗" if g and g.group(1) in _GIT_CMDS else
                f"例外 {e[-1]}" if e else "理由が出力にありません")
    return "failed", f"段: {where} / {what}"


def load_article(slug):
    src = ROOT / "articles" / f"{slug}.md"
    if not src.exists():
        raise SystemExit(f"記事が見つかりません: {src}")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", src.read_text(encoding="utf-8-sig"), re.S)
    if not m:
        raise SystemExit("フロントマターがありません")
    return yaml.safe_load(m.group(1)), m.group(2)


def finish_approved(site_id, slug, push, since=None):
    """--finish: 監修の記録の後に公開できた記事を、配信の後の手順へ通す"""
    import editorial_review
    import publish
    cfg = sites_mod.load(site_id)
    meta, body = load_article(slug)
    if not editorial_review.reviewed(slug):
        raise SystemExit(f"{_shown(slug)} は監修の記録が無いため、公開後の手順を行いません")
    if not publish.gate_ok(meta):
        raise SystemExit(f"{_shown(slug)} は公開の基準（score・観点の足切り）を通っていません")
    # main と同じく、build が出力しなかった記事を『公開済み』にしない（2026-09-25）
    if cfg["type"] == "self-static" and not (ROOT / "site" / meta["category"] / slug / "index.html").is_file():
        raise SystemExit(f"{_shown(slug)} は build が出力していません（公開済みにしません）")
    url = sites_mod.article_url(cfg, meta)
    # 二重に記録しない。記録は行を足すだけなので、2回呼ぶと公開本数を二重に数える。
    # 台帳を読めなかったのを「未記録」と読むと二重に足すため strict で読む（読めなければ止まる）
    if any(r.get("site") == site_id and str(r.get("url") or "").rstrip("/") == url.rstrip("/")
           and str(r.get("status") or "").strip() == "公開済み"
           for r in (hub_client.all_kw(strict=True) if hub_client.enabled() else [])):
        print(f"{_shown(slug)} は管制塔で既に公開済みです（何もしません）")
        return
    finish(site_id, slug, cfg, meta, body, push, since)


def _shown(slug):
    """CI のログに出す記事の名前。お客様の社の記事は slug を出さない（その回で書いた記事は伏せる語の一覧に無い。2026-10-12）"""
    try:
        import private_store as PS
        return PS.shown(slug)
    except Exception:
        return "（記事）"


def hard_fails(slug):
    """配信を止める機械の不合格。採点の観点の検査（前を指す文・決定支援など。auto_rewrite.SOFT_FAILS）は別の工程の採点が
    見ているので止めない。ここで止めたので、採点で90点の記事が配信できなかった（2026-10-21 bpo-jimu-wakekata）"""
    import score_check
    from auto_rewrite import SOFT_FAILS
    return [c[0] for c in score_check.run(slug) if not c[1] and not c[3] and not c[0].startswith(tuple(SOFT_FAILS))]


def main():
    if "--finish" in sys.argv:
        a = [x for x in sys.argv[1:] if not x.startswith("--")]
        since = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--since=")), None)
        if len(a) < 2:
            raise SystemExit("使い方: python scripts/publish_flow.py --finish <site_id> <slug>"
                             " [--no-push] [--since=<ISO8601>]")
        return finish_approved(a[0], a[1], "--no-push" not in sys.argv, since)
    # --check: 配信の前の門だけを通す（鍵を使わない）。記事を書く AI は鍵を持たないので、これが通るまで直して終える。
    # 配信・管制塔への記録・SNS は AI の後に鍵を持つ機械の手順が行う（agent_guard.py --publish。2026-10-11）
    check = "--check" in sys.argv
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if len(a) < 2:
        raise SystemExit("使い方: python scripts/publish_flow.py <site_id> <slug> [--no-push] [--check]")
    site_id, slug = a[0], a[1]
    push = "--no-push" not in sys.argv and not check
    cfg = sites_mod.load(site_id)
    stage("gate")

    src = ROOT / "articles" / f"{slug}.md"
    meta, body = load_article(slug)
    # 採点の前の門（2026-10-20 運用者の決定: 公開前に、書いた AI とは別の工程が3観点で採点する）。書く AI は点数を書かないので、
    # --check で点数の無い新しい記事を名指ししたときは、点数以外の門（画像・機械採点・食い合い・領域・法令の表現・ビルド）だけを通す。
    # 点数は scripts/quality_loop.py が採点して書く。配信（--check なし）は今までどおり点数が要る
    import rubric
    prescore = check and meta.get("score") is None and not meta.get("quality_state")
    if prescore:
        import os
        os.environ[rubric.PRESCORE_ENV] = str(meta.get("slug") or slug)

    # 0. カテゴリ検証（他サイトのカテゴリが混入するとbuild.pyが黙って除外し、
    #    記事が公開されないまま放置される。ここで即座に落として書き直させる）
    cat = (meta.get("category") or "").strip()
    valid = sites_mod.valid_categories(cfg)
    if cat not in valid:
        owner = sites_mod.find_category_owner(cat)
        hint = f"「{cat}」は {owner} のカテゴリです。" if owner else f"「{cat}」はどのサイトにもありません。"
        raise SystemExit(
            f"categoryが不正です。{hint}\n"
            f"{src} のフロントマター category: を次のどれかに直して再実行すること\n"
            + "\n".join(f"  - {s}  （{sites_mod.category_name(cfg, s)}）" for s in valid))

    # 0-2. 担当領域の検査（カテゴリが正しくても、他サイトの話題を書いていれば止める）
    import cannibal_check
    invader, scores = cannibal_check.article_territory(meta.get("title", ""), body, site_id)
    if invader:
        raise SystemExit(
            f"担当領域を越えています。この記事の主題は {invader}"
            f"（{sites_mod.load(invader)['domain']}）の領域です。\n"
            f"  領域スコア: {scores}\n"
            f"  {cfg['name']} では「{'／'.join(cfg.get('avoid', ['—'])[:2])}」を主題にできません。\n"
            "  対処: この記事を取り下げて別のKWで書き直すか、"
            f"python scripts/publish_flow.py {invader} {slug} で正しいサイトへ配信すること")

    # 0-2-2. カニバリ検査（配信の入口で止める）
    #        領域検査はあったがカニバリ検査が無く、業種名だけ差し替えた同型記事が
    #        繰り返し公開されていた。監査で見つけて後から直す運用では追いつかない。
    _pairs = [x for x in cannibal_check.find_pairs(cannibal_check.load_articles())
              if slug in (x["a"]["slug"], x["b"]["slug"])]
    if _pairs:
        w = _pairs[0]
        other = w["b"] if w["a"]["slug"] == slug else w["a"]
        raise SystemExit(
            f"既存記事と重複しています（類似度 {w['score']}）。\n"
            f"  相手: {other['slug']}「{other['title']}」\n"
            f"  タイトル類似 {w['title_sim']} / H2構成の重なり {w['h2_overlap']}\n"
            "  対処: タイトルとH2を、その業種・対象読者にしか当てはまらない切り口へ変える。\n"
            "        業種名だけを差し替えた構成は、量産の痕跡として評価を下げる")

    # 0-2-3. 同日救済が日付をまたいで走った回に、前日の不足分として書いた新しい記事。
    #        公開日（date:）は公開する今日にそろえ（前日の日付で出すと公開日を偽る）、前日の分として台帳に残す
    import daily_audit
    _mk = daily_audit.stamp_makeup(slug)
    if _mk:
        meta, body = load_article(slug)
        print(f"前日（{_mk}）の不足分として記録しました（公開日は今日 {meta.get('date')}・data/makeup.json）")

    # 0-3. 月の上限（監査だけでは止まらない。配信の入口で頭を打たせる）
    #      同一ドメインへ短期に大量投入すると、機械的な生成と見なされる risk がある。
    _ym = str(meta.get("date", ""))[:7] or datetime.now().strftime("%Y-%m")
    _n = sum(1 for a in daily_audit.articles_by_site().get(site_id, [])
             if a["date"][:7] == _ym and a["slug"] != slug
             and daily_audit._is_published(a, need_review=False))   # 未採点は数えない。監修待ちは書いた本数に入れる
    if _n >= daily_audit.site_cap(site_id):
        raise SystemExit(
            f"{site_id} は今月すでに {_n} 本公開しており、上限 "
            f"{daily_audit.site_cap(site_id)} 本/月に達しています。\n"
            "  来月まで待つか、scripts/daily_audit.py の MONTHLY_CAP を見直してください")

    # 1. 画像（アイキャッチ・図解）
    run([PY, "scripts/make_images.py", slug], check=False)
    # 図解のはみ出し・英語だけの段・欠けをその場で知らせる（止めない。週次の findings でも届く）
    run([PY, "scripts/image_check.py", slug], check=False)

    # 2. 機械採点18項目（全PASSが公開条件）
    if run([PY, "scripts/score_check.py", slug], check=False) != 0 and hard_fails(slug):
        raise SystemExit("機械採点で不合格。指摘を直してから再実行すること")

    score = meta.get("score") or 0
    if not prescore and score < 85:
        raise SystemExit(f"score={score} のため公開しません（85点以上が必要）")

    # 2-2. 食い合いゲート（執筆後）を配信の前に置く。
    #      ワークフローの kw_gate --after は、この工程（記事生成の中で呼ばれる）より後に走る。
    #      別リポジトリの社は、そこで隔離しても既に配信先へ push 済みで、止める意味が無かった
    import kw_gate
    kw = str(meta.get("keyword") or "").strip()
    if kw:
        level, out = kw_gate.judge(kw, site_id, exclude_slug=slug)
        if level == 3:
            # 判定不能（GSC の鍵・通信）を「食い合い」と書くと、記事の中身を疑って直しに行く（2026-11-17）
            print("\n".join("   " + ln for ln in out.strip().splitlines()[-4:]))
            raise SystemExit(
                f"BLOCKED(食い合いの検査が動かず): 「{kw}」の照合ができなかったため、この回は配信しません。\n"
                "  記事は残し、次の回にもう一度照合します（鍵・通信を確認）")
        if level >= 2:
            print("\n".join("   " + ln for ln in out.strip().splitlines()[-4:]))
            raise SystemExit(
                f"BLOCKED(食い合い): 「{kw}」は既存ページと食い合うため配信しません。\n"
                "  この後の kw_gate --after が articles/_conflicted/ へ隔離します")
        # 担当領域の外の新しい記事も配信しない。公開済み記事の再配信（書き直し）は止めない。
        # 新しい記事は書く前と同じ判定（judge_new: kw_require を含む）と、同じサイトの公開済みの記事と同じ検索か
        # （年号・言い換えだけ違う）を見る。以前は judge だけで、書く前の門で止まる語が配信の前では通っていた（2026-10-20）
        import kw_fit
        new_slugs = {s for s, _k in kw_gate.written_keyword(site_id)}
        if slug in new_slugs:
            fit, why = kw_fit.judge_new(kw, cfg["id"])
            if fit >= 2:
                raise SystemExit(
                    f"BLOCKED(担当領域の外): 「{kw}」は{why}のため配信しません。\n"
                    "  この後の kw_gate --after が articles/_conflicted/ へ隔離します")
            if kw_gate.same_site_published(kw, cfg["id"], exclude_slug=slug):
                raise SystemExit(
                    "BLOCKED(同じ検索): 同じサイトの公開済みの記事が同じ検索を狙っているため配信しません"
                    "（既存の記事を書き足す）。\n  この後の kw_gate --after が articles/_conflicted/ へ隔離します")
            # 新しい記事の分野を決めている社（コーポレートは 2026-12-07 から「新しい記事はシステム開発だけ」）。
            # category は書く AI が選ぶので、ずれたらここでそろえる（後の cta_fill がその分野の相談へ送る）
            nc = cfg.get("new_article_category")
            if nc in (cfg.get("categories") or {}) and str(meta.get("category") or "") != nc:
                src = ROOT / "articles" / f"{slug}.md"
                raw = src.read_text(encoding="utf-8")
                fixed = re.sub(r"^category:.*$", f"category: {nc}", raw, count=1, flags=re.M)
                if fixed != raw:
                    src.write_text(fixed, encoding="utf-8")
                    print(f"新しい記事の分野を {nc} にそろえました（{meta.get('category') or '未記載'} → {nc}）")
                    meta["category"] = nc

    import editorial_review

    def held(out):
        """HELD は「他の門を全部通って、監修の記録だけが無い」ときに限る。
        記録の有無だけで判定すると、足切り割れや量産の指紋で止まった記事まで
        0で抜けて書き直しに回らない。門を全部見た側（build.py / publish.py）が
        出した HELD の行で判定する"""
        return (not editorial_review.reviewed(slug)
                and re.search(r"^HELD\(監修待ち\): " + re.escape(slug) + r"\s", out, re.M))

    def exit_held():
        if check:
            print(f"PUBLISH_CHECK=held（{_shown(slug)}: 門は通り、監修の記録だけがありません。書き直さないこと）")
            raise SystemExit(0)
        # 監修待ちは品質の不合格ではない。失敗で返すと救済の工程が書き直しに回すため、0で抜ける
        print(f"HELD(監修待ち): {_shown(slug)} は監修の記録が無いため公開していません"
              f"（確認したら GitHub の Actions →「監修の記録」に {slug} を入れて実行）")
        # 台帳では未着手のまま残るため、次の枠が同じ語を選んで既存原稿と食い合って止まる。
        # 公開までは「執筆中」にしておく（公開の後の手順で「公開済み」になる）
        if kw:
            try:
                import hub_client
                r = hub_client.claim_kw(site_id, kw) or {}
                if not r.get("ok"):
                    print(f"  ※ 台帳を「執筆中」にできませんでした（{r.get('error') or '応答なし'}）")
            except Exception as e:
                print(f"  ※ 台帳を「執筆中」にできませんでした（{type(e).__name__}）")
        raise SystemExit(0)

    # 相談への案内（CTA）が2か所に満たない記事に足してから届ける。週次だけだと、その日に書いた記事が1か所のまま
    # 先方へ届き、門（CTAが2箇所未満の記事）で止まった（2026-10-10・10-11 の補助金の記事）。別のリポジトリへ届ける社は
    # この後の工程で直しても、次の週次の再配信まで届いた記事に反映されないので、配信の前で足す
    run([PY, "scripts/cta_fill.py", "--write"], check=False)

    # 3. 配信（サイト種別ごとの出口）
    stage("deliver")
    if cfg["type"] == "self-static":
        # リード導線は build の前に入れる（ワークフローの同じ工程は、この後に走るため）
        run([PY, "scripts/tool_links.py", "--write"], check=False)
        code, out = run_out([PY, "scripts/build.py"])
        if code != 0:
            raise SystemExit("失敗: scripts/build.py")
        # build.py は止めた記事を黙って除外する（終了コードは0）。HTMLの有無で確かめないと、
        # 公開されていない記事を台帳へ「公開済み」と記録してしまう
        if not (ROOT / "site" / cat / slug / "index.html").is_file():
            if held(out):
                exit_held()
            raise SystemExit(f"BLOCKED(公開不可): build.py が {_shown(slug)} を止めました。"
                             "上の BLOCKED の理由を直してから再実行すること")
        if check:
            print(f"PUBLISH_CHECK=ok（{_shown(slug)}: 門を通りました。" + ("点数は書かないこと。この後の機械の手順が別工程で3観点を採点し、"
                  "基準に届くまで直してから配信します）" if prescore else "配信・管制塔への記録は機械の手順が行います）"))
            return
        # IndexNow / Indexing API の通知は、デプロイの後にワークフローが送る
        # （ここで送ると、まだ配信されていないURLを知らせて404を踏ませる）
    else:
        args = [PY, "scripts/publish.py", "--site", site_id, "--slug", slug]
        if check:
            args.append("--check")
        elif push:
            args.append("--push")
        # 新しい記事はその場で送る（この後の公開の確かめは送ってからでないとできない）。呼び出し側がまとめている
        # 配り直しのコミットも、この push で一緒に届く
        import publish
        code, out = run_out(args, env=publish.unbatched_env())
        if code != 0:
            if held(out):
                exit_held()
            raise SystemExit(f"失敗: {' '.join(str(a) for a in args)}")
        if check:
            print(f"PUBLISH_CHECK=ok（{_shown(slug)}: 門を通りました。" + ("点数は書かないこと。この後の機械の手順が別工程で3観点を採点し、"
                  "基準に届くまで直してから配信します）" if prescore else "配信・管制塔への記録は機械の手順が行います）"))
            return

    finish(site_id, slug, cfg, meta, body, push)


def finish(site_id, slug, cfg, meta, body, push, since=None):
    """配信の後の手順（公開の確認 → 管制塔へ記録 → SNS → 既存記事からのリンク）。

    監修待ち（HELD）で抜けた記事は、承認の後にここだけを --finish で通す。
    通さないと、公開されても台帳が「公開済み」にならず、同じ語がまた書かれる
    """
    score = meta.get("score") or 0
    # 4. 本当に公開されたかを確認する。
    #    pushが通ってもビルドが落ちれば記事は出ない。実際、配信先のビルドが停止していたのに
    #    こちらは「push完了」を成功として扱い、記事が消えていることに気づけなかった。
    url = sites_mod.article_url(cfg, meta)
    if cfg["type"] == "wordpress" and push:
        # WordPress のURLはパーマリンク設定が決める。組み立てたURLを台帳に残すと、通知も照合も404を指す
        import wp_bridge
        url = wp_bridge.article_url(cfg, meta)
    # 自リポジトリのサイト（ai-lab）は、この後にワークフローがコミット＆デプロイする。
    # ここで公開を確認しにいくと、まだ出ていないため必ず失敗する。
    # 当日中の公開確認は daily_audit の check_live が担当する。
    if push and cfg["type"] != "self-static":
        stage("verify")
        import verify_publish
        since = since or datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        ok, msgs = verify_publish.verify(site_id, slug, since)
        for m in msgs:
            print(f"  {m}")
        if not ok:
            hub_client.error_log(site_id, "publish",
                                 f"{slug}: 配信したが公開を確認できず / " + " / ".join(msgs))
            print(UNVERIFIED, flush=True)
            raise SystemExit(
                "配信しましたが公開が確認できません。管制塔のエラーログに記録しました。\n"
                "  台帳は『公開済み』にしていません（未公開のまま公開済みと記録しないため）。\n"
                f"  確認: python scripts/verify_publish.py --site {site_id} --slug {slug}")

    # 5. 管制塔へ記録（公開を確認できたものだけを『公開済み』として残す）
    stage("record")
    html, _ = md2html.convert(body)
    hub_client.publish_log(
        site=site_id, title=meta["title"], keyword=meta.get("keyword", ""),
        category=meta["category"], score=score, chars=len(md2html.plain_text(html)),
        url=url)

    # 6. SNSへ投稿（認証が無ければ黙ってスキップする。公開そのものは止めない）
    stage("after")
    run([PY, "scripts/post_social.py", site_id, slug], check=False)

    # 7. 公開した記事へ、既存記事からリンクを送る。
    #    毎日2本公開しているため、ここでやらないと「どこからもリンクされていない
    #    記事」が増え続ける。手作業で整えても数日で元に戻っていた。
    import link_new
    # 生成された記事は本文とまとめの両方で同じ記事に触れがち。
    # 同じ先への2本目以降はリンクの重みを分散させるだけなので外す。
    if link_new.dedupe(site_id, [slug]):
        print("内部リンク: この記事の中の重複リンクを外しました")
    edited = link_new.send_links(site_id, [slug], quiet=True)
    if edited:
        print(f"内部リンク: {len(edited)}記事から この記事へリンクを追加")
        if cfg["type"] == "self-static":
            run([PY, "scripts/build.py"], check=False)   # 全記事を作り直すので1回で足りる
        else:
            # 外部サイトは記事ごとに書き出し直す。送るのは最後の1回（記事ごとに push すると配信先のビルドが本数だけ走る）。
            # 呼び出し側（agent_guard）がまとめているなら、送るのはその最後の1回
            import publish
            for s in edited:
                a = [PY, "scripts/publish.py", "--site", site_id, "--slug", s]
                if push:
                    a.append("--push")
                run(a, check=False, env=publish.batch_env())
            if push and not publish.batched() and not publish.flush(cfg):
                print("内部リンク: 足したリンクを配信先へ送れませんでした（次の未配信の確認で送り直します）")
    else:
        print("内部リンク: 話題の近い記事がなく、送り元を作れませんでした")

    print(f"\n公開完了: {url}（score {score}）")


if __name__ == "__main__":
    main()
