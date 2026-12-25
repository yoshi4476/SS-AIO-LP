# -*- coding: utf-8 -*-
"""「人が判断すること」として残っていた直しを、機械に任せる。

auto_improve は、タイトルの書き換えと検索意図の見直しを人へ回していた。
理由は「正規表現で当てると主張のずれた記事が量産される」から。これは正しい。
ただし記事本体はすでに無人の claude が書いている。同じ仕組みに検算を付ければ、
ここも任せられる。判断は claude がし、**通してよいかは機械が決める**。

流れ:
  1. auto_improve が挙げた対象を1本取る
  2. claude -p に、その1本だけを直させる（何を守るかを渡す）
  3. 検算する。1つでも崩れたら直す前の中身へ戻す
  4. 台帳に残す

検算（1つでも外れたら書き込まない）:
  - 触ったファイルがその1本だけか
  - 狙う語（keyword）が変わっていないか
  - タイトルが15〜45字で、狙う語を含むか
  - 本文の数字が増えていないか（**数字を作らせない**。減るのは可）
  - 外部の出典リンクが消えていないか
  - score_check の警告が増えていないか
  - kw_guard が通るか（既存記事との食い合いを作らない）
  - build.py が通るか

  python scripts/auto_rewrite.py              # 何を直すか見る
  python scripts/auto_rewrite.py --write      # 実際に直す（既定3本）
  python scripts/auto_rewrite.py --write --limit 1
  python scripts/auto_rewrite.py --write --kind early --limit 2   # 公開14〜35日の記事に、15位以内の細い語を入れる
  python scripts/auto_rewrite.py --write --kind spare --main-only --sites subsidy --limit 1 --skip-recent 28 --tag spare-slot
      # 記事の枠のうち、運用者の設定（sites/<id>.json の daily_articles）で浮いた枠が呼ぶ。主力の語の記事を1本だけ
      # （4〜20位で上位の見出しがある → 11〜30位 → 競合との差 の順）。候補が無ければ何もしない（SPARE_SLOT=none）
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
LOG = ROOT / "automation" / "logs" / "auto_fix.jsonl"
# 台帳のお客様の記事の行（題・説明文・順位）は置き場に書き、読むときに合わせる
import client_private as CP  # noqa: E402
import kw_fit  # noqa: E402  流入語に寄せる直し（early・desc）で、担当領域の外の語を入れない
TITLE_MIN, TITLE_MAX = 15, 45


def sh(args, timeout=1800, stdin_text=None, cwd=None):
    """外部コマンドを動かす。stdin_text を渡すと標準入力から流し込む。

    **複数行の文字列を引数で渡してはいけない。** Windows では claude が
    claude.CMD（バッチ）に解決されるため、最初の改行で切れる。実測で、
    引数で渡した複数行は1行目しか届かず、書き換えが24本続けて空振りした。
    """
    # claude を呼ぶときは鍵の名前の環境変数を外す（呼ばれた AI は手順の鍵を受け継ぐ。agent_guard.child_env）。
    # 許可の設定を渡さない呼び出し（訳・動画の台本・採点など）にも、鍵のファイルを読ませない拒否を付ける。
    # 作業の場所（既定は ROOT）の中の Read は許可なしで通るので、Google の鍵・git の資格・非公開の置き場が読めた
    env = None
    if Path(str(args[0])).name.lower().startswith("claude"):
        import agent_guard
        env = agent_guard.child_env()
        args = lean(args)
        if "--settings" not in args:
            args = [*args, "--settings", json.dumps({"permissions": {"deny": READ_DENY}}, ensure_ascii=False)]
        # 1手で答えるだけの呼び出し（台本・訳・返信案）はファイルを読まないので、CLAUDE.md の無い場所で起こす。
        # ファイルを読む呼び出しは、CI では CLAUDE.md を書く仕事に要る章だけに絞る（約7.8万字が毎手入っていた）
        if cwd is None and "--max-turns" in args and args[args.index("--max-turns") + 1] == "1":
            import tempfile
            cwd = tempfile.mkdtemp(prefix="claude_bare_")
        elif reads_root_memory(cwd or ROOT):
            import agent_memory
            with agent_memory.slimmed("writer"):
                return _run(args, cwd=cwd or ROOT, timeout=timeout, input=stdin_text, env=env)
    return _run(args, cwd=cwd or ROOT, timeout=timeout, input=stdin_text, env=env)


def reads_root_memory(cwd):
    """その場所で起こした claude が作業の場所の CLAUDE.md を読むか（作業の場所か、その下）。
    一時フォルダの写しで起こす下書き・採点は読まない。そこで CLAUDE.md を絞って戻すと、同時に起こした回どうしで
    書きかけの CLAUDE.md を読み合い、壊れた版を戻しうる（2026-11-16 の週次で、統合の下書きを2本同時に書かせた後に
    「AI が触ってはいけない場所 CLAUDE.md を戻した」が出た）。絞るのは読む呼び出しのときだけ"""
    p, root = Path(cwd).resolve(), ROOT.resolve()
    return p == root or root in p.parents


WINDOWS = os.name == "nt"


def _run(args, cwd=None, timeout=None, input=None, env=None):
    """subprocess.run と同じ結果を返す。Windows だけ、時間切れのときに子プロセスごと止める。

    Windows の claude は claude.CMD（cmd.exe）から node を起こす。subprocess.run は時間切れで cmd.exe だけを止め、
    出力の管を握ったままの node を待ち続けるので、時間切れが効かず手元の実行が止まらなかった（2026-10-20 の点検）。
    taskkill /T /F で木ごと止める。CI は Linux なので subprocess.run のまま"""
    kw = dict(cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="ignore", env=env)
    if not WINDOWS:
        return subprocess.run(args, timeout=timeout, input=input, **kw)
    kw.pop("capture_output")
    p = subprocess.Popen(args, stdin=subprocess.PIPE if input is not None else None,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    try:
        out, err = p.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        try:
            p.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        raise subprocess.TimeoutExpired(args, timeout)
    return subprocess.CompletedProcess(args, p.returncode, out, err)


def aio_items():
    """1ページ目にいるのに AI Overview に答えを取られている疑いの記事（最優先）。

    ai_citation_check が月ごとに data/ai_citations/YYYY-MM.json に残す。
    順位はあるのにクリックが期待の半分未満＝AIが答えを出し、自社は引用されていない。
    直す手は「そこにしか無い情報」を先頭に置くこと（第8.2章の最高優先度）
    """
    # 月の記録（YYYY-MM.json）だけ。*.json だと followup.json が最新に来て、候補が空になっていた。
    # お客様の社の分は data/clients/<id>/private/ にある（client_private が合わせる）
    import client_private as CP
    months = CP.citation_months()
    if not months:
        return []
    try:
        d = CP.load_citations(months[-1])
    except Exception:
        return []
    out, seen = [], set()
    for sid, s in (d.get("sites") or {}).items():
        for it in s.get("items") or []:
            slug = (it.get("url") or "").rstrip("/").rsplit("/", 1)[-1]
            if not slug or slug in seen or not (ROOT / "articles" / f"{slug}.md").is_file():
                continue
            seen.add(slug)
            out.append({"kind": "aio", "slug": slug, "site": sid,
                        "why": (f"{it.get('pos', 0):.1f}位・表示{it.get('imp', 0)}・CTR{it.get('ctr', 0)}%"
                                f"（目安{it.get('expected_ctr', 0)}%）｜「{it.get('kw', '')}」でAI Overviewに答えを取られている疑い")})
    return out


def audit_items():
    """別工程の採点（score_audit・今の基準）で一次性が80点を割った記事。

    自己採点は全記事90点以上だが、別工程では2026-09に採点した4本すべてが一次性45〜66点だった。
    直す手は aio と同じ（登録済みの一次情報の数字だけを足す。無い事実は書かせない）"""
    try:
        import rubric as R
        d = json.loads((ROOT / "data" / "score_audit.json").read_text(encoding="utf-8"))
        ver = R.VERSION
    except Exception:
        return []
    out = []
    for slug, r in d.items():
        a = r.get("audit") or {}
        o = (a.get("axes") or {}).get("originality")
        if o is None or o >= 80 or a.get("version") != ver:
            continue
        if not (ROOT / "articles" / f"{slug}.md").is_file():
            continue
        out.append({"kind": "aio", "slug": slug, "site": site_of(slug),
                    "why": f"別工程の採点で一次性{o}点（80点未満）・合計{a.get('total')}点"})
    return sorted(out, key=lambda x: x["why"])


QUALITY_PER_RUN = 1     # 週次で、採点を理由に直す本数（順位とクリックで測れる直しの時間を食わない）


def quality_items(audits=None, tries=None, facts_of=None):
    """別工程の採点で一次性が80点を割った記事のうち、直せば一次性が上がりうるものを quality で直す（2026-10-12）。

    2026-10-04 に採点だけを理由にした書き直しを週次から外した理由は「登録済みの一次情報が無いと、書き直しても
    一次性が上がらない（補助金の旧記事12本）」だった。そこで次の記事だけにする:
      - その社の登録済みの一次情報のうち、まだ本文に無いものがある（足せる材料がある。数字は登録済みのものだけ）
      - 書き直しが retire_stale.MIN_TRIES 回未満（届かなければ retire_stale --quality が統合に回す）
      - 前の書き直しの後に採点し直されている（採点待ちの記事を二度直さない。score_audit が先に採点し直す）
    指示には採点者の指摘（score_audit の reason）をそのまま渡す。一次性の低い順"""
    import rubric as R
    import retire_stale as RS
    if audits is None:
        try:
            audits = json.loads((ROOT / "data" / "score_audit.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    tries = RS.quality_tries() if tries is None else tries
    if facts_of is None:
        import facts as F
        facts_of = lambda sid: F.load_for(sid)[1]
    out = []
    for slug, r in audits.items():
        a = r.get("audit") or {}
        o = (a.get("axes") or {}).get("originality")
        if o is None or o >= R.floor("originality") or a.get("version") != R.VERSION:
            continue
        p = ROOT / "articles" / f"{slug}.md"
        if not p.is_file():
            continue
        done = sorted(tries.get(slug) or [])
        if len(done) >= RS.MIN_TRIES or (done and str(r.get("at", "")) < done[-1]):
            continue
        sid = site_of(slug)
        body = p.read_text(encoding="utf-8-sig")
        unused = [f for f in facts_of(sid) or [] if f.get("claim") and f["claim"][:18] not in body]
        if not unused:
            continue
        weak = re.sub(r"\n*SCORES[^\n]*\s*$", "", str(a.get("reason") or a.get("why") or "")).strip()
        out.append({"kind": "quality", "slug": slug, "site": sid, "orig": o,
                    "why": f"別工程の採点で一次性{o}点（80点未満）・合計{a.get('total')}点\n{weak}"})
    return sorted(out, key=lambda x: x["orig"])


def targets():
    """直すべき記事を、効く順に受け取る。

    最優先は「1ページ目にいるのに AI Overview に取られている」記事（aio_items）。
    次に rank_up の「4〜10位でクリックが取れていない」。無ければ auto_improve の一覧。
    """
    # 語の欠落（stuck）を先に置く。aio より成果が確かめやすいため。
    # aio は「1ページ目にいるのにAIに答えを取られている」記事を直す種別だが、
    # 実行すると3本続けて「変更なし（直す必要なしと判断）」を返した。
    # 構造が既に整っている記事が多く、直す余地が無い。一方 stuck は
    # 「需要のある語に答える節が無い」という具体的な欠けで、
    # 直ったかを見出しで機械的に確かめられる（2026-09-22 の実測）
    head = []
    try:
        import rank_rescue as RR
        head = RR.items()                    # 表示が多い順に来る
    except Exception as e:
        print(f"  （rank_rescue から取れません: {str(e)[:50]}）")
    seen0 = {x["slug"] for x in head}
    head = head + [x for x in aio_items() if x["slug"] not in seen0]
    # 採点（一次性）だけを理由にした書き直しは、週 QUALITY_PER_RUN 本だけにする（audit_items は使わない）。
    # 自社データでは点数と順位が揃わず（91〜93点が96点以上より上。公開日数を揃えても同じ・2026-10-04）、
    # 一次性は登録済みのデータが無いと書き直しても上がらなかった（補助金の旧記事12本で確認）。
    # そのため、足せる登録済みの一次情報がある記事だけを quality_items が選ぶ（2026-10-12）。
    # 2本目に置くのは、本数の上限・時間の予算で後ろが切られても週1本は必ず当てるため
    try:
        seen1 = {x["slug"] for x in head}
        q = [x for x in quality_items() if x["slug"] not in seen1][:QUALITY_PER_RUN]
        head = head[:1] + q + head[1:]
    except Exception as e:
        print(f"  （採点の低い記事を選べません: {str(e)[:50]}）")
    # 書き直しの時間の大半は、順位とクリックで効いたかを測れる記事に使う。公開の条件（90点・各80点）は変えない
    try:
        import rank_up
        items = rank_up.human_items()
        if items or head:
            seen = {x["slug"] for x in head}
            return head + [x for x in items if x["slug"] not in seen]
    except Exception as e:
        print(f"  （rank_up から取れないため auto_improve を使います: {str(e)[:40]}）")
    import auto_improve as ai
    try:
        return ai.human_items()
    except AttributeError:
        # auto_improve が一覧を返さない版のときは、出力から拾う
        r = sh([sys.executable, "scripts/auto_improve.py"])
        out = []
        for m in re.finditer(r"\[(title|review)\]\s+(\S+)\s+(.*)", r.stdout or ""):
            out.append({"kind": m.group(1), "slug": m.group(2), "why": m.group(3).strip()})
        return out


FRESH_DAYS = 180


def fresh_items(limit=4):
    """公開（または更新）から180日以上たった公開記事。古い順"""
    import datetime as _dt
    old = (_dt.date.today() - _dt.timedelta(days=FRESH_DAYS)).isoformat()
    rows = []
    for p in (ROOT / "articles").glob("*.md"):
        t = p.read_text(encoding="utf-8-sig")
        m = re.match(r"^---\s*\n(.*?)\n---", t, re.S)
        if not m:
            continue
        fm = m.group(1)
        sc = re.search(r"^score:\s*(\d+)", fm, re.M)
        if not sc or int(sc.group(1)) < 85:
            continue
        d = re.search(r"^modified:\s*(\d{4}-\d{2}-\d{2})", fm, re.M) or re.search(r"^date:\s*(\d{4}-\d{2}-\d{2})", fm, re.M)
        if not d or d.group(1) > old:
            continue
        rows.append({"kind": "fresh", "slug": p.stem, "site": site_of(p.stem),
                     "why": f"公開・更新から{FRESH_DAYS}日以上（{d.group(1)}）。時点表記と dateModified を更新する"})
    rows.sort(key=lambda r: r["why"])
    return rows[:limit]


def ext_links(s):
    """本文の外部URL（HTMLの href と Markdown のリンクの両方）"""
    return set(re.findall(r'href="(https?://[^"]+)"', s)) | set(re.findall(r"\]\((https?://[^)\s]+)\)", s))


def aisplit_items(limit=2):
    """AIに聞いた調査（data/ai_survey）で答えが割れた問いを持ち、まだその文が入っていない記事"""
    import subsidy_survey as SV
    rows = []
    for f in sorted((ROOT / "data" / "ai_survey").glob("*/*.json")):
        slug = f.stem
        art = ROOT / "articles" / f"{slug}.md"
        if not art.is_file():
            continue
        rec = json.loads(f.read_text(encoding="utf-8"))
        split_qs = []
        for q, by in (rec.get("stance") or {}).items():
            labels = {v["label"] for v in by.values() if v.get("label") in ("yes", "cond", "no")}
            if len(labels) >= 2:
                split_qs.append(q)
        if not split_qs:
            continue
        cl = [c["claim"] for c in SV.claims(slug) if any(f"「{q}」" in c["claim"] for q in split_qs)]
        body = art.read_text(encoding="utf-8-sig")
        if not cl or "と聞いたところ" in body:
            continue                       # 書ける文が無い、または既に入っている
        rows.append({"kind": "aisplit", "slug": slug, "site": site_of(slug), "claims": cl,
                     "why": f"AIの答えが割れた問い {len(split_qs)}件（{split_qs[0][:30]}）"})
    return rows[:limit]


EARLY_DAYS = (14, 35)       # 公開2〜5週目。1〜3週が表示の山で、6週で山の約1/4に落ちる（2026-10-05・3サイト）
EARLY_POS, EARLY_IMP = 15, 3  # 6週以降も残った記事を分けた線（ある語で15位以内・3回以上表示）


def narrower_terms(q, kw):
    """検索語 q が狙う語 kw より細い（kw の語を1つ以上含み、kw に無い語が1つ以上ある）なら、
    q のうち kw に無い・kw の語を細かくした語を返す。細くなければ空"""
    import kw_reach
    from rank_rescue import norm
    nk = norm(kw)
    kt = [norm(t) for t in kw_reach.tokens(kw) if len(norm(t)) >= 2]
    shared, extra = 0, []
    toks = kw_reach.tokens(q)
    if len(toks) < 2:
        return []
    for t in toks:
        n = norm(t)
        if len(n) < 2:
            continue
        if n in nk:
            shared += 1
        elif any(k in n for k in kt):
            shared += 1
            extra.append(t)            # 「照合」→「三点照合」のように語を細かくした
        else:
            extra.append(t)
    return extra if shared and extra else []


def _ranks_rows(site):
    """data/ranks/<site>.json の最新の28日（語×ページ）。rank_track が毎日残す。Search Console を呼ばない"""
    try:
        hist = json.loads((ROOT / "data" / "ranks" / f"{site}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return hist[sorted(hist)[-1]] if hist else []


def _done_kind(kind, log=None):
    """その種類で一度でも直した（ok）記事。early は1記事1回まで（公開直後の1回で効かせる）"""
    f = Path(log) if log else LOG
    out = set()
    for line in CP.read_lines(f):            # お客様の記事の行（置き場）も合わせて読む
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("kind") == kind and d.get("ok"):
            out.add(d.get("slug"))
    return out


def early_items(limit=2, today=None, rows_of=None, log=None):
    """公開14〜35日の記事のうち、狙う語より細い語で15位以内・3回以上表示が出ているもの（表示の多い順）。

    6週以降も残った記事は公開1〜4週にある語で15位以内に入っていて、残った表示の73%はその細い語だった。
    山が過ぎる前に、その語を題・H2・FAQに入れて15位以内を確かにする"""
    import datetime as _dt
    import sites as S
    today = today or _dt.date.today()
    lo, hi = (str(today - _dt.timedelta(days=d)) for d in (EARLY_DAYS[1], EARLY_DAYS[0]))
    rows_of = rows_of or _ranks_rows
    done = _done_kind("early", log)
    arts, kws = {}, {}
    for p in (ROOT / "articles").glob("*.md"):
        t = p.read_text(encoding="utf-8-sig")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
        if not m:
            continue
        fm, body = m.group(1), m.group(2)
        g = lambda k: (re.search(rf"^{k}:\s*(.+)$", fm, re.M) or [0, ""])[1].strip().strip('"')
        kws[re.sub(r"\s", "", g("keyword").lower())] = p.stem
        sc, d = g("score"), g("date")[:10]
        if not sc.isdigit() or int(sc) < 85 or not (lo <= d <= hi) or p.stem in done:
            continue
        heads = [g("title")] + re.findall(r"^#{2,3}\s*(.+)$", body, re.M)
        arts[p.stem] = {"kw": g("keyword"), "date": d, "heads": heads,
                        "site": S.find_category_owner(g("category")) or ""}
    best_of = {}
    for sid in sorted({a["site"] for a in arts.values() if a["site"]}):
        rows = rows_of(sid)
        top = {}                                   # 語 → いちばん上にいる自社ページ
        for r in rows:
            if r.get("kw") and (r["kw"] not in top or r["pos"] < top[r["kw"]][1]):
                top[r["kw"]] = (r["url"].rstrip("/").rsplit("/", 1)[-1], r["pos"])
        for r in rows:
            slug = r["url"].rstrip("/").rsplit("/", 1)[-1]
            a = arts.get(slug)
            if not a or a["site"] != sid or r["imp"] < EARLY_IMP or r["pos"] > EARLY_POS:
                continue
            q = r["kw"]
            if kw_fit.judge(q, sid)[0] >= 2:
                continue                           # 担当領域の外の語に寄せない（「送金 振込 違い ゆうちょ」を FAQ に足していた）
            if top.get(q, (slug,))[0] != slug:
                continue                           # 同じ語で別の自社ページが上にいる（入れると食い合う）
            other = kws.get(re.sub(r"\s", "", q.lower()))
            if other and other != slug:
                continue                           # 別の記事がその語を狙っている
            terms = narrower_terms(q, a["kw"])
            if not terms or all(heads_cover_terms(a["heads"], [x]) for x in terms):
                continue                           # 細くない、または題・見出しで既に扱っている
            if slug in best_of and best_of[slug]["imp"] >= r["imp"]:
                continue
            age = (today - _dt.date.fromisoformat(a["date"])).days
            best_of[slug] = {"kind": "early", "slug": slug, "site": sid, "query": q, "pos": r["pos"],
                             "imp": r["imp"], "terms": terms, "age": age,
                             "why": f"公開{age}日・細い語「{q}」で{r['pos']:.1f}位・表示{r['imp']}回（狙う語「{a['kw']}」）"}
    return sorted(best_of.values(), key=lambda x: -x["imp"])[:limit]


def faq_questions(text):
    """フロントマターの faq の問い"""
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    return re.findall(r"^\s*-\s*q:\s*(.+)$", m.group(1), re.M) if m else []


def early_guard(before, after, title0, title1, item):
    """early の書き直しにだけ足す検算（共通の check() の後）。通らない理由を返す（空なら合格）"""
    from cannibal_check import dice
    from rank_rescue import norm
    if title1 != title0 and dice(norm(title0), norm(title1)) < 0.5:
        return f"題を変えすぎています（{title0} → {title1}）。細い語を足すだけの直しです"
    h0, h1 = len(re.findall(r"^##\s", before, re.M)), len(re.findall(r"^##\s", after, re.M))
    if not 0 <= h1 - h0 <= 1:
        return f"H2の本数が{h0}→{h1}本（変えないか、1本足すだけ）"
    q0, q1 = faq_questions(before), faq_questions(after)
    if len(q1) < len(q0):
        return f"FAQ が減りました（{len(q0)}→{len(q1)}問）"
    if not any(norm(x) in norm(q) for q in q1 for x in item.get("terms") or ()):
        return "FAQ に細い語の問いが入っていません（" + "/".join((item.get("terms") or [])[:3]) + "）"
    more = ext_links(after) - ext_links(before)
    if more:
        return "出典のURLが増えました（記事にあった出典だけで書くこと）: " + str(sorted(more)[:2])
    return ""


COMPETE_LOCK_DAYS = 28   # effect_ab --rewrites・rewrite_rollback が前後28日で比べる。その間に重ねて直さない


def compete_items(limit=2, log=None):
    """競合がAIの出典に出て自社が出ない語のうち、差が書き直しで埋まるもの（compete --gaps が月次で書く）。
    一次データが無いと勝てない語（needs_data）は書き直さない（運用者への要対応になる）"""
    from datetime import date, timedelta
    since = str(date.today() - timedelta(days=COMPETE_LOCK_DAYS))
    recent = set()
    f = Path(log) if log else LOG
    for line in CP.read_lines(f):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("kind") == "compete" and d.get("ok") and str(d.get("at", ""))[:10] >= since:
            recent.add(d.get("slug"))
    rows, seen = [], set()
    for g in sorted((ROOT / "data" / "compete").glob("*/gaps.json")):
        try:
            gd = json.loads(g.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for it in gd.get("items") or []:
            slug = it.get("slug") or ""
            if it.get("action") != "rewrite" or not slug or slug in seen or slug in recent \
                    or not (ROOT / "articles" / f"{slug}.md").is_file():
                continue
            seen.add(slug)
            rows.append({"kind": "compete", "slug": slug, "site": gd.get("site") or site_of(slug), "imp": it.get("imp") or 0,
                         "gap": it, "why": f"「{it['kw']}」でAIの出典に競合（{'・'.join(it.get('competitors', [])[:2])}）が出て、自社が出ていない"})
    rows.sort(key=lambda r: -r["imp"])
    return rows[:limit]


def page_positions(sid):
    """{slug: (順位, 表示)}（ページ単位・28日）。page 次元の GSC（rank_up.fetch）を正とする。
    query×page の data/ranks は語の少ないページが欠け、補助金では4〜20位の主力の記事が1本も載っていなかった
    （2026-10-09: page 次元で 4〜6位・表示25〜69回の主力の記事が、data/ranks の4〜20位には0本）。
    GSC が使えないときだけ data/ranks を足し合わせる"""
    import sites as S
    try:
        import rank_up
        return {d["slug"]: (d["pos"], d["imp"]) for d in rank_up.fetch(S.load(sid)["domain"]).values()}
    except Exception as e:
        print(f"  （{sid}: page 次元の順位を取れないため data/ranks で数えます: {str(e)[:50]}）")
    try:
        hist = json.loads((ROOT / "data" / "ranks" / f"{sid}.json").read_text(encoding="utf-8"))
        rows = hist[sorted(hist)[-1]] if hist else []
    except (OSError, ValueError):
        rows = []
    acc = collections.defaultdict(lambda: [0, 0.0])
    for r in rows:
        x = acc[str(r.get("url") or "").rstrip("/").rsplit("/", 1)[-1]]
        x[0] += int(r.get("imp") or 0)
        x[1] += float(r.get("pos") or 0) * int(r.get("imp") or 0)
    return {s: (ps / imp, imp) for s, (imp, ps) in acc.items() if imp}


def serp_items():
    """狙う語の上位ページの見出し（kw_plan がラッコで取り data/kw_serp に残す。60日以内）がある記事のうち、
    4〜20位にいるもの（ページ単位・28日・表示15回以上。kw_plan.REWRITE_BAND と同じ線）。表示×(21−順位) の大きい順"""
    import kw_plan as KP
    import kw_serp
    import sites as S
    out = []
    for sid in S.load_all():
        have = {}
        for slug, kw in KP.site_articles(sid).items():
            rec = kw_serp.get(sid, kw)
            if rec and (rec.get("headline") or {}).get("pages"):
                have[slug] = (kw, rec)
        if not have:
            continue                                   # 調べの無い社は GSC を呼ばない
        pos = page_positions(sid)
        for slug, (kw, rec) in have.items():
            p, imp = pos.get(slug, (None, 0))
            if p is None or imp < KP.REWRITE_MIN_IMP or not (KP.REWRITE_BAND[0] <= p <= KP.REWRITE_BAND[1]):
                continue
            out.append({"kind": "serp", "slug": slug, "site": sid, "kw": kw, "pos": f"{p:.1f}",
                        "score": imp * (21 - p),
                        "why": f"{p:.1f}位・表示{imp}回。狙う語の上位ページの見出し・共起語がある（{rec.get('at')} 時点）"})
    return sorted(out, key=lambda x: -x["score"])


def spare_items():
    """浮いた枠で直す順。上位の見出しがある4〜20位（serp）→ 11〜30位で需要のある語に答えていない（rank_rescue）
    → 競合がAIの出典に出ている（compete）。同じ記事は1回（先に来た理由で直す）"""
    rows = list(serp_items())
    try:
        import rank_rescue as RR
        rows += RR.items()
    except Exception as e:
        print(f"  （rank_rescue から取れません: {str(e)[:50]}）")
    rows += compete_items(limit=50)
    out, seen = [], set()
    for x in rows:
        if x["slug"] not in seen:
            seen.add(x["slug"])
            out.append(x)
    return out


FREE_BAND = (3.5, 30.5)   # 無料の補充で見る順位（4〜30位）
FREE_TRY = 3              # 1回に無料の調べ（cooccur）を試す記事の数（Gemini の無料枠と取得の時間を食い過ぎない）


def free_spare_items(sites, skip=()):
    """浮いた枠の候補が尽きた日の補充（課金なし）。上の3つの順に1本も無いとき、4〜30位・表示15回以上の
    主力の記事に、上位・AIの出典の記事の見出しにあって自記事に無い語を cooccur（Gemini 検索＋見出しの取得・無料）で
    その場で調べ、語が見つかった記事を stuck の形で返す。ラッコの見出し（kw_serp）は在庫が1か月分を切った月しか
    取らないので、補助金は5本ほどで候補が尽きる（2026-10-09 運用者「無料の材料で候補を広げる」）"""
    import cooccur
    import kw_plan as KP
    import noindex
    out = []
    for sid in [s for s in re.split(r"[\s,]+", sites or "") if s]:
        pos = page_positions(sid)
        cands = []
        for slug, kw in KP.site_articles(sid).items():
            p, imp = pos.get(slug, (None, 0))
            if (p is None or imp < KP.REWRITE_MIN_IMP or not (FREE_BAND[0] <= p <= FREE_BAND[1])
                    or slug in skip or not in_scope(slug, sid) or noindex.drop([{"slug": slug}]) == []):
                continue
            cands.append((imp * (31 - p), slug, kw, p, imp))
        for _, slug, kw, p, imp in sorted(cands, reverse=True)[:FREE_TRY]:
            t = (ROOT / "articles" / f"{slug}.md").read_text(encoding="utf-8-sig")
            m = re.match(r"^---\s*\n.*?\n---\s*\n(.*)$", t, re.S)
            try:
                rec = cooccur.cover(sid, slug, kw, m.group(1) if m else t)
            except Exception as e:
                print(f"  （{slug}: 無料の調べに失敗 {type(e).__name__}）")
                continue
            if not (rec or {}).get("sources"):
                # 出典が0件だと足す語も0個になり、候補が黙って尽きる。鍵（GEMINI_API_KEY）か月の予算の切れを疑う
                print(f"  （{slug}: 上位・AIの出典を1件も集められませんでした。Gemini の鍵と月の予算を確かめてください）")
                continue
            # 主力の記事に、ほかの制度の名前（持続化補助金・キャリアアップ助成金など）を節として足させない。
            # 主力の割合を上げるための書き直しで、周辺の制度を広げてしまう（2026-10-09 の本物の調べで混ざった）
            rule = _MAIN.get(sid) or KP.main_rule(sid)[0]
            main = is_main(slug, sid)
            miss = [w for w in (rec or {}).get("missing") or []
                    if not (main and re.search(r"補助金|助成金|給付金|支援金", w) and not (rule and rule(w)))]
            if miss:
                import client_private as CP
                f = CP.site_file(sid, f"data/cooccur/{slug}.json")
                if f.is_file():                       # stuck の指示が読む語も、ふるった後の語にそろえる
                    f.write_text(json.dumps({**rec, "missing": miss}, ensure_ascii=False, indent=1), encoding="utf-8")
                out.append({"kind": "stuck", "slug": slug, "site": sid, "terms": miss[:6], "pos": f"{p:.1f}",
                            "why": (f"{p:.1f}位・表示{imp}回。上位・AIの出典の記事の見出しにあって、この記事に無い語"
                                    f"（無料の調べ）: {'／'.join(miss[:8])}")})
    return out


_COOC = {}


def cooccur_item(slug):
    """名指しした記事（--slugs）の stuck の材料を、無料の調べ（cooccur）でその場で作る。語が無ければ None"""
    if slug not in _COOC:
        import cooccur
        sid = site_of(slug)
        title, kw, t = meta(slug)
        m = re.match(r"^---\s*\n.*?\n---\s*\n(.*)$", t, re.S)
        try:
            rec = cooccur.cover(sid, slug, kw or title, m.group(1) if m else t)
        except Exception as e:
            print(f"  （{slug}: 無料の調べに失敗 {type(e).__name__}）")
            rec = None
        miss = (rec or {}).get("missing") or []
        _COOC[slug] = ({"kind": "stuck", "slug": slug, "site": sid, "terms": miss[:6],
                        "why": f"運用者が選んだ記事。上位・AIの出典の見出しにあって、この記事に無い語（無料の調べ）: {'／'.join(miss[:8])}"}
                       if miss else None)
    return _COOC[slug]


def emerging_title_items(sites, skip=()):
    """emerging の社で、足す語も見つからない日の最後の候補: rank_up の「表示があるのにクリックが取れない」題
    （1〜10位・表示20回以上。rank_up.TITLE_MAX_POS）。題の判定期間中の記事は外す"""
    import rank_up
    out = []
    for sid in [s for s in re.split(r"[\s,]+", sites or "") if s and emerging_scope(s)]:
        out += [x for x in rank_up.human_items(sid) if x["kind"] == "title" and x["slug"] not in skip
                and not title_locked(x["slug"])]
    return stock_first(out)


_MAIN = {}


def is_main(slug, site=""):
    """その社の主力の語（kw_plan.main_rule。補助金は scheme_mix の最大の制度）の記事か。狙う語で決める
    （題に制度名が出るだけの周辺の記事は入れない）。狙う語の無い記事だけ題で見る"""
    site = site or site_of(slug)
    if site not in _MAIN:
        import kw_plan as KP
        _MAIN[site] = KP.main_rule(site)[0]
    rule = _MAIN[site]
    if not rule:
        return False
    try:
        title, kw, _ = meta(slug)
    except FrontMatterError:
        return False                           # 読めない記事は書き直しの候補にしない（直す前の検算で落ちる）
    return bool(rule(kw or title))


def emerging_scope(site):
    """浮いた枠の書き直しを主力の語に絞らず、表示が出始めた記事（4〜30位・表示15回以上）全体に広げる社か
    （sites/<id>.json の spare_scope: "emerging"）。2026-10-19 運用者の決定: 補助金は新しい記事を止め、2枠とも
    表示が出始めた既存記事の書き直しに回す。主力の語だけでは 10/14 から候補が尽き、浮いた枠が空振りしていた"""
    try:
        import sites as S
        return (S.load_all().get(site) or {}).get("spare_scope") == "emerging"
    except Exception:
        return False


def in_scope(slug, site=""):
    """--main-only の対象か（主力の語の記事。spare_scope が emerging の社は全記事）"""
    site = site or site_of(slug)
    return emerging_scope(site) or is_main(slug, site)


def only_main(items):
    """--main-only。主力の決まり（scheme_mix / category_mix）が無い社の記事は残さない（emerging の社は全記事）"""
    return [x for x in items if (ROOT / "articles" / f"{x['slug']}.md").is_file()
            and in_scope(x["slug"], x.get("site", ""))]


def serp_heads(slug):
    """その記事の狙う語の上位ページの見出し（自社のページを除く）。写していないかを見るのに使う"""
    import kw_serp
    site, kw = kw_serp.article_meta(slug)
    rec = (kw_serp.get(site, kw) if site and kw else None) or {}
    return [h[1] for p in (rec.get("headline") or {}).get("pages") or [] if not p.get("ours")
            for h in p.get("heads") or []]


def serp_guard(before, after, title0, title1, heads):
    """serp（上位ページの見出しとの差を埋める）の書き直しにだけ足す検算（共通の check() の後）。
    通らない理由を返す（空なら合格）"""
    if title1 != title0:
        return "タイトルが変わりました（足りない観点の節を足す直しで、題は変えない）"
    more = ext_links(after) - ext_links(before)
    if more:
        return "出典のURLが増えました（記事にあった出典だけで書くこと）: " + str(sorted(more)[:2])
    cp = copied_heads(before, after, heads)
    if cp:
        return "上位ページの見出しをそのまま写しています: " + " / ".join(cp[:2])
    if len(after) < len(before) * 0.98:
        return f"本文が減りました（{len(before)}→{len(after)}字）。足す直しのはずです"
    h0, h1 = (len(re.findall(r"^#{2,3}\s", t, re.M)) for t in (before, after))
    if h1 <= h0 and len(faq_questions(after)) <= len(faq_questions(before)):
        return f"節もFAQも増えていません（見出し{h0}→{h1}本）。足りない観点に答える節を足す直しです"
    return ""


# 公開前の採点の直し（quality_loop）で AI に変えさせない項目。点数と quality_ の印は機械だけが書く（書く AI が自分で点を
# 付けると門にならない。2026-10-20）。題・説明文・日付も変えさせない（直すのは中身）
QUALITY_FIXED = ("score", "score_breakdown", "quality_state", "quality_since", "quality_attempts",
                 "title", "description", "slug", "date")


def quality_guard(before, after):
    """quality_loop の直しの検算（空なら合格）。機械だけが書く項目が変わった・本文が1割を超えて減った、を止める"""
    f0, f1 = front_safe(before), front_safe(after)
    moved = [k for k in QUALITY_FIXED if f0.get(k) != f1.get(k)]
    if moved:
        return "変えてはいけない項目が変わりました（" + "・".join(moved) + "）"
    if len(after) < len(before) * 0.9:
        return f"本文が減りすぎました（{len(before)}→{len(after)}字）"
    return ""


def copied_heads(before, after, heads, min_len=10):
    """競合の見出しを、そのまま本文に写したもの（直す前には無かったもの）"""
    nz = lambda s: re.sub(r"[\s　、。・「」（）()【】|｜:：!！?？]", "", s or "")
    a, b = nz(after), nz(before)
    return [h for h in heads if len(nz(h)) >= min_len and nz(h) in a and nz(h) not in b]


def compete_guard(before, after, title0, title1, gap):
    """compete の書き直しにだけ足す検算（共通の check() の後）。通らない理由を返す（空なら合格）"""
    if title1 != title0:
        return "タイトルが変わりました（足りない問いを足す直しで、題は変えない）"
    more = ext_links(after) - ext_links(before)
    if more:
        return "出典のURLが増えました（記事にあった出典だけで書くこと）: " + str(sorted(more)[:2])
    heads = [h for t in gap.get("their_pages") or [] for h in t.get("heads") or []]
    cp = copied_heads(before, after, heads)
    if cp:
        return "競合の見出しをそのまま写しています: " + " / ".join(cp[:2])
    if len(after) < len(before) * 0.98:
        return f"本文が減りました（{len(before)}→{len(after)}字）。足す直しのはずです"
    return ""


def keep_before(slug, raw, after_raw):
    """28日後に効かなければ戻すため、直す前の原稿を残す（rewrite_rollback が読む）。
    戻すのは、その後だれも触っていないとき（after_sha が一致）だけ"""
    import hashlib
    # お客様の記事は非公開の置き場へ（data/rewrite_before/ は公開側で追跡している。2026-10-20 の点検）。
    # 台帳の before_path はどの社でも data/rewrite_before/<名前> の形のまま残し、読む側（rewrite_rollback）が社で基点を決める
    sid = CP.owner_of_slug(slug)
    d = CP.rewrite_before_dir(sid) if CP.is_private(sid) else ROOT / CP.REWRITE_BEFORE
    d.mkdir(parents=True, exist_ok=True)
    name = f"{slug}@{time.strftime('%Y-%m-%d')}.md"
    (d / name).write_bytes(raw)
    return {"before_path": f"{CP.REWRITE_BEFORE}/{name}", "after_sha": hashlib.sha1(after_raw).hexdigest()}


def stock_items(limit=3):
    """出どころの無い体験談の決まり文句（originality.STOCK）が残る公開記事。多い順（2026-10-19 に126本）"""
    import originality
    rows = []
    for p in (ROOT / "articles").glob("*.md"):
        t = p.read_text(encoding="utf-8-sig")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
        if not m or re.search(r"^noindex:\s*true", m.group(1), re.M):
            continue
        sc = re.search(r"^score:\s*(\d+)", m.group(1), re.M)
        if not sc or int(sc.group(1)) < 85:
            continue
        cat = re.search(r"^category:\s*(\S+)", m.group(1), re.M)
        try:
            import sites
            sid = sites.find_category_owner(cat.group(1)) if cat else None
        except SystemExit:
            sid = None
        found = originality.stock_phrases(m.group(2), sid)
        if found:
            rows.append({"kind": "stock", "slug": p.stem, "site": sid, "phrases": [s for s, _ in found],
                         "why": f"出どころの無い体験談の決まり文句 {len(found)}か所"})
    rows.sort(key=lambda r: -len(r["phrases"]))
    return rows[:limit]


# 本文を書き直す直し。採用の前に、書いた AI とは別の工程で3観点を採点し直し、点が上がったときだけ残す
# （2026-11-12 運用者「評価値は必ず上げること」）。題・説明文だけの直し（title・desc）と、
# 採点そのものを回している公開前の直し（quality_loop）は対象にしない
SCORE_GATED = ("stuck", "serp", "compete", "early", "question", "stock", "aiwriting", "aisplit", "fresh", "aio", "quality",
               "retarget")
SCORE_ASK = None   # 採点を呼ぶ関数（門では偽の採点に差し替える）。None なら quality_loop の既定（別の claude・読むだけ）
# 言い回しの直し（aiwriting）だけ、平均の下がりをこの点まで採点の揺れとして採る（2026-12-15 運用者）。3観点に言い回しの
# 項目は無く、同じ原稿でも±3点ほど揺れるため、「上がったときだけ」では同点や1〜2点の揺れで19本中13本が戻っていた
WORDING_SLACK = 2


def score_gated(kind):
    return kind in SCORE_GATED or TAG == SPARE_TAG


def _breakdown(text):
    """原稿に機械が書いた3観点の点（quality_loop・score_audit の採点）。全部の軸がそろっていなければ None"""
    import quality_loop as QL
    sb = front_safe(text).get("score_breakdown")
    if not isinstance(sb, dict):
        return None
    try:
        axes = {k: int(sb[k]) for k in QL.AXIS_KEYS}
    except (KeyError, TypeError, ValueError):
        return None
    return {"axes": axes, "total": round(sum(axes.values()) / len(axes))}


# 下書きと同じ並列の中で済ませた採点（prescore）。検算は1本ずつなので、そこで採点（1本あたり claude 2〜4回）を
# 順に待っていた（2026-11-16 の週次で書き直しの2工程が22分・36分）。鍵は (記事, 原稿の中身の指紋, 採点の関数) で、
# 中身が1文字でも違えば使わない。使うのは検算の1回だけ（取り出したら消す）
PRESCORED = {}


def _score_key(slug, text, ask):
    import hashlib
    return slug, hashlib.sha1(text.encode("utf-8")).hexdigest(), ask


def scored(slug, text, ask=None):
    """採点（quality_loop.score と同じ形）。済ませた採点があれば、それを1回だけ使う"""
    import quality_loop as QL
    return PRESCORED.pop(_score_key(slug, text, ask), None) or QL.score(slug, ask, text=text)


def warns_of(slug, text):
    """原稿の中身（写し）の score_check の WARN と FAIL の行（warns と同じ形）"""
    import tempfile
    import score_check as SC
    with tempfile.TemporaryDirectory(prefix="prescore_", ignore_cleanup_errors=True) as tmp:
        p = Path(tmp) / f"{slug}.md"
        p.write_text(text, encoding="utf-8", newline="")
        return [f"{'WARN' if warn else 'FAIL'} | {name}" + (f" | {detail}" if detail else "")
                for name, ok, detail, warn in SC.run(slug, path=p) if not ok]


def prescore(item, before, after):
    """検算で使う直す前・後の採点を、下書きと同じ並列の中で先に済ませる。機械の検査で警告が増える下書きは、
    検算で戻るか機械の直しで中身が変わる（済ませた採点を使えない）ので採点しない（AI の呼び出しを無駄にしない）。
    うまくいかなくても何もしない（検算がその場で採点する）"""
    import quality_loop as QL
    if after is None or after == before or not score_gated(item["kind"]):
        return
    try:
        if worse_warns(warns_of(item["slug"], before), warns_of(item["slug"], after)):
            return
        for t in (before, after):
            got = QL.score(item["slug"], SCORE_ASK, text=t)
            if got[0]:
                PRESCORED[_score_key(item["slug"], t, SCORE_ASK)] = got
    except (Exception, SystemExit) as e:  # noqa: BLE001  先に済ませる採点の失敗で下書きを捨てない
        # score_check は崩れた原稿（フロントマターが無い）で SystemExit を出す。受け止めないと並列の外まで上がり、
        # ほかの下書きまで全部捨てて止まる。理由には記事の名前を出さない（公開の CI のログに載る）
        print(f"  先の採点を飛ばしました（{type(e).__name__}。検算で採点します）", file=sys.stderr)


def score_gate(slug, before_text, after_text, ask=None, slack=0):
    """(採用してよいか, 理由, 直した後の採点)。直す前と直した後を、同じ回に同じ採点で比べる
    （原稿に残る点は前の回の採点で、採点の揺れと採点の指示の変更を含む。2026-11-12 の週次で、原稿の古い点と
    その場の採点を比べ、直した後が基準に届かないとして5本を戻した）。
    採用するのは: 平均が上がり、どの軸も下限（rubric）を新しく割らないとき。さらに
    - 直す前が公開の基準を満たしていたなら、直した後も満たすこと（基準を割る直しは採らない）
    - 直す前から基準に届いていなかったなら、どの軸も下がらないこと（上がった分だけ採る。点は原稿に書かない＝ ok が False）
    採点できなかったときは採用しない（点が上がったと確かめられないため）。
    slack（言い回しの直しだけ）: 平均の下がりを slack 点まで揺れとして採り、基準に届かない記事の軸の下がりも問わない
    （下限を新しく割る・基準を満たさなくなる直しは採らない）"""
    import quality_loop as QL
    import rubric as R
    ask = ask or SCORE_ASK
    before, why = scored(slug, before_text, ask)
    if not before:
        return False, f"直す前の原稿を採点できませんでした（{why[:40]}）", None
    after, why = scored(slug, after_text, ask)
    if not after:
        return False, f"直した後の原稿を採点できませんでした（{why[:40]}）", None
    newly = [k for k in QL.AXIS_KEYS if after["axes"][k] < R.floor(k) <= before["axes"][k]]
    if newly:
        return False, f"直した後に下限を割った軸があります（{'・'.join(newly)}）", after
    if slack and after["total"] < before["total"] - slack:
        return False, f"点が揺れの幅（{slack}点）より下がりました（{before['total']}→{after['total']}点）", after
    if not slack and after["total"] <= before["total"]:
        return False, f"点が上がりません（{before['total']}→{after['total']}点）", after
    if not after["ok"] and before["ok"]:
        return False, f"直した後の採点が公開の基準に届きません（{after['why'][:40]}）", after
    if slack and after["total"] <= before["total"]:
        return True, f"点は揺れの幅の中です（{before['total']}→{after['total']}点）", after
    if not after["ok"]:
        down = [k for k in QL.AXIS_KEYS if after["axes"][k] < before["axes"][k]]
        if down and not slack:
            return False, f"下がった軸があります（{'・'.join(down)}。{before['total']}→{after['total']}点）", after
        return True, f"点が上がりました（{before['total']}→{after['total']}点・公開の基準にはまだ届きません）", after
    return True, f"点が上がりました（{before['total']}→{after['total']}点）", after


def write_score(slug, sc):
    """採点し直した点を原稿に書く（点は機械だけが書く。quality_loop.write_pass と同じ項目）"""
    import quality_loop as QL
    t = QL.read(slug)
    vals = {"score": sc["total"], "score_breakdown": {k: sc["axes"][k] for k in QL.AXIS_KEYS}}
    QL.write(slug, QL.set_keys(QL.drop_keys(t, ("score", "score_breakdown")), vals))


def is_buyer(slug):
    """買い手の語（頼む先を探す・比べる・値段を知る）を狙う記事か"""
    import kw_intent
    p = ROOT / "articles" / f"{slug}.md"
    if not p.is_file():
        return False
    kw = str(front_safe(p.read_text(encoding="utf-8-sig", errors="replace")).get("keyword") or "").lower()
    return bool(kw) and bool(kw_intent.BUYER.search(kw)) and not any(t in kw for t in kw_intent.NOT_BUYER)


def buyer_first(items):
    """買い手の語の記事を先に並べる（同じ側の中の順は変えない。2026-11-12 運用者「買い手の記事を第一優先に」）"""
    return sorted(items, key=lambda x: 0 if is_buyer(x["slug"]) else 1)


def stock_first(items):
    """決まり文句の残る記事は、題・説明文より先に決まり文句を直す（2026-10-19: 題の書き直しが本文の
    「半年後に…何度も見てきました」を拾い「半年で引用を競合に奪われた理由」という題にした。サイトは7月開始で、
    裏付けの無い体験談が題に上がった）。題・説明文の候補を、その記事の決まり文句の直し（stock）に差し替える"""
    import originality
    out = []
    for x in items:
        if x["kind"] in ("title", "desc"):
            p = ROOT / "articles" / f"{x['slug']}.md"
            t = p.read_text(encoding="utf-8-sig") if p.is_file() else ""
            m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
            found = originality.stock_phrases(m.group(2), x.get("site")) if m else []
            if found:
                x = {"kind": "stock", "slug": x["slug"], "site": x.get("site"), "phrases": [s for s, _ in found],
                     "why": f"題・説明文の前に、出どころの無い体験談の決まり文句 {len(found)}か所を直す"}
        out.append(x)
    return out


def question_items(limit=4):
    """H2に質問形が1本も無い公開記事（表示の多い順は取らず、古い順）"""
    rows = []
    for p in (ROOT / "articles").glob("*.md"):
        t = p.read_text(encoding="utf-8-sig")
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
        if not m:
            continue
        fm, body = m.group(1), m.group(2)
        sc = re.search(r"^score:\s*(\d+)", fm, re.M)
        if not sc or int(sc.group(1)) < 85:
            continue
        h2 = re.findall(r"^##\s+(.+)$", body, re.M)
        if len(h2) < 4 or any(re.search(r"[?？]", h) for h in h2):
            continue
        d = re.search(r"^date:\s*(\S+)", fm, re.M)
        rows.append({"kind": "question", "slug": p.stem, "site": site_of(p.stem),
                     "why": f"H2 {len(h2)}本に質問形が1本も無い（公開 {d.group(1) if d else '-'}）"})
    rows.sort(key=lambda r: r["why"])
    return rows[:limit]


def desc_items(limit=4, days=28):
    """流入している上位の語が description の先頭40字に無い公開記事（表示の多い順）"""
    import gsc_detail as G
    import sites as S
    from datetime import date as _d, timedelta as _td
    end = _d.today() - _td(days=3)
    start = end - _td(days=days)
    try:
        sc = G.client()
    except Exception:
        return []
    metas = {}
    for p in (ROOT / "articles").glob("*.md"):
        t = p.read_text(encoding="utf-8-sig")
        m = re.match(r"^---\s*\n(.*?)\n---", t, re.S)
        if not m:
            continue
        fm = m.group(1)
        sc_ = re.search(r"^score:\s*(\d+)", fm, re.M)
        cat = re.search(r"^category:\s*(\S+)", fm, re.M)
        if not sc_ or int(sc_.group(1)) < 90 or not cat:
            continue
        metas[p.stem] = {"desc": _desc_of(t), "site": S.find_category_owner(cat.group(1)) or ""}
    rows = []
    for cfg in S.load_all().values():
        by = {}
        for r in G.q(sc, cfg["domain"], str(start), str(end), ["query", "page"], 25000):
            slug = r["keys"][1].rstrip("/").split("/")[-1]
            # 担当領域の外の流入語（通帳・ゆうちょの送金と振込など）を説明文の先頭に入れない。寄せるほど関係ない読者が増える
            if slug in metas and kw_fit.judge(r["keys"][0], cfg["id"])[0] < 2:
                by.setdefault(slug, []).append((r["keys"][0], int(r["impressions"])))
        for slug, qs in by.items():
            # 題の判定期間中の記事は説明文も直さない。28日後に題を戻すとき、説明文も題と一緒に直す前へ戻すので、
            # その間に直した説明文まで消していた（2026-10-20 の点検）
            if title_locked(slug):
                continue
            qs.sort(key=lambda x: -x[1])
            top = [q for q, imp in qs[:3] if imp >= 10]
            if not top:
                continue
            head = metas[slug]["desc"][:40].lower()
            toks = [w for w in re.split(r"[\s　]+", top[0].lower()) if len(w) >= 2]
            # 100字未満の説明文も直す対象（Bing が「短すぎる」と指摘する。2026-10-05）
            short = len(metas[slug]["desc"]) < 100
            if toks and all(w in head for w in toks) and not short:
                continue
            rows.append({"kind": "desc", "slug": slug, "site": metas[slug]["site"], "queries": top,
                         "imp": sum(imp for _, imp in qs[:3]),
                         "why": (f"説明文が{len(metas[slug]['desc'])}字で短い" if short else
                                 f"流入語「{top[0]}」が説明文の先頭に無い")
                                + f"（表示{sum(imp for _, imp in qs[:3])}回）"})
    rows.sort(key=lambda r: -r["imp"])
    return rows[:limit]


def split_items(limit=4):
    """同じ語に自社の2本が出ているが、主題が別で統合しない組（auto_merge が「主題が違う」で見送る組）。
    弱い側の題と説明文を、その記事の狙う語へ寄せて付け分ける。共通の話題は相手の記事へ渡す"""
    import auto_merge as AM
    nz = lambda s: re.sub(r"[\s　]+", "", (s or "").lower())

    def owns(slug, q):
        t, k, _ = meta(slug)
        return nz(q) in nz(k) or nz(q) in nz(t)

    def retitled(slug):
        # 28日以内に題を変えた記事は、効きが出るまで待つ（直した直後に逆側を直すと、どちらが効いたか分からない）
        r = sh(["git", "log", "--since=28.days", "-p", "--format=", "--", f"articles/{slug}.md"], timeout=60)
        import private_store             # お客様の社の記事の記録は非公開のリポジトリ
        hist = (r.stdout or "") + private_store.private_git("log", "--since=28.days", "-p", "--format=", "--",
                                                            f"articles/{slug}.md")
        return bool(re.search(r"^[-+]title:", hist, re.M))

    out, seen = [], set()
    for p in AM.candidates():
        if "主題が違う" not in (p.get("skip") or ""):
            continue
        shared = [k["kw"] for k in p["kws"]]
        a, b = p["loser"], p["survivor"]
        if not all((ROOT / "articles" / f"{s}.md").is_file() for s in (a, b)):
            continue
        if retitled(a) or retitled(b):
            continue
        # 共通の語をすでに狙っている側は持ち主。持っていない側を付け分ける（両方持っていれば見送る）
        free = [s for s in (a, b) if not owns(s, shared[0])]
        if not free:
            continue
        lose = a if a in free else free[0]
        other = b if lose == a else a
        if lose in seen:
            continue
        seen.add(lose)
        out.append({"kind": "split", "slug": lose, "site": p["site"], "imp": p["imp"],
                    "other": other, "other_title": meta(other)[0], "other_url": AM.url_of(p["site"], other),
                    "shared": shared,
                    "why": f"「{shared[0]}」で同じサイトの別記事と競り合い、互いの順位を下げている（主題は別なので統合しない）"})
    out.sort(key=lambda x: -x["imp"])
    return out[:limit]


PROMPT = """articles/{slug}.md を直してください。この1ファイル以外は触らないでください。

直す理由: {why}

{what}

必ず守ること:
- 事実を変えない。数字・社名・出典・年月日は1文字も変えない。**新しい数字を書かない**
- 外部の出典リンク（href="http…"）を消さない。新しい出典のURLを足さない（記事にある出典だけを使う）
- ですます調。1文は50字を目安、100字を超えない
- フロントマターの keyword・category は変えない。同じ項目を2行に書かない
- 直した後に機械の検査（score_check）に外れると、直し全体が戻される。触った箇所は次を守る:
  FAQ の答えは40〜60字（30字未満・75字超は不可）で、フロントマターと本文の答えは同じ文。1段落は150字以内。
  FAQ の答えに本文の数字を書くときは、本文と同じ条件（母数・期間・含むもの）を短く添える。字数に収まらなければ、
  FAQ の答えには数字を書かない（本文には残す）
  H2 は FAQ・まとめを除いて6〜12個（増やすなら H3 にする）
- 記事の主張をずらさない。読者が求めている答えを先に書く
- 当社の採択率・支援社数は書かない。当社が申請書類を作成する・申請を代行すると読める文を書かない
  （当社は申請に向けた相談・助言と内容の確認を行い、申請書類はお客様が作成する）

直したら、変更点を1行で説明して終了してください。"""

WHAT = {
    # 採点（3観点）で基準に届かなかった記事を、採点者の指摘に沿って直す（旧形式の記事の移行で使う）
    "quality": ("この記事は品質の採点で基準（一次性・抽出性・決定支援の各80点以上、平均90点以上）に届きませんでした。\n"
                "採点者の指摘は次のとおりです:\n{weak}\n\n"
                "指摘を1つずつ直してください。守ること:\n"
                "- 一次性: 使ってよい数字は下の登録済みの一次情報だけ。無ければ数字は足さず、現場での判断の順番・\n"
                "  失敗しやすい点・確かめ方を具体的に書く。自社の採択率や支援社数は書かない\n"
                "- 母数と時期の無い自社の事例・実績・お客様の声（「当社支援事例」「当社支援実績」など）は削る。\n"
                "  採点で毎回減点される原因で、確かめられない話は信頼を落とす。下の調査の数字に置き換える\n"
                "- 登録済みの一次情報に「当社調べ」の調査があれば、その文をそのまま（数字を変えずに）2か所までに使い、\n"
                "  読者が次に何を確かめればよいかの根拠にする\n"
                "- 抽出性: 冒頭の2文で結論を言い切る。各H2の直後は、その節の答えを1文で言い切る\n"
                "- 決定支援: 読者が次に何をするか決められるよう、判断の基準か手順か比較表を1つ以上置く\n"
                "- 制度名・金額・締切は本文にあるものだけを使い、新しく足さない\n"
                "- title・keyword・slug・category は変えない。FAQ はフロントマターと本文の両方を同じ文にする\n"
                "登録済みの一次情報:\n{facts}"),
    # 公開前（と週次の採点し直し）に、書いた AI とは別の工程の3観点の採点（quality_loop）で基準に届かなかった記事を直す。
    # 事実を作って点を上げない: 使ってよいのは登録済みの一次情報・登録した体験・集めてある調べだけ（2026-10-20 運用者の決定）
    "quality_loop": ("この記事は、書いた AI とは別の工程の3観点の採点（一次性・抽出性・決定支援。一次性80点以上・ほかは75点以上・\n"
                     "平均85点以上で合格。目標は平均90点）に\n"
                     "届きませんでした。点の低い軸から直してください。採点者の指摘と、採点者が根拠に挙げた本文の文:\n{weak}\n\n"
                     "直し方:\n"
                     "- 一次性: 下の「使ってよい材料」だけを使う。登録済みの一次情報は、記事の主題に合うものを2つ以上、文言・数字・\n"
                     "  出典・時点を変えずに入れる。登録した体験は、文に目印の語を入れて一人称で書く。材料に無い数字・事例・体験談・\n"
                     "  お客様の声は書かない（作った事実で点を上げない）。材料が足りなければ、当社の判断とその理由・失敗しやすい点・\n"
                     "  確かめ方を具体的に書く\n"
                     "- 決定支援に要る仮の計算例（「仮に時給2,000円の担当者が月10時間かけるなら」）と判断の目安（「3つ以上当てはまるなら」）は\n"
                     "  書いてよい。仮の数字は「仮に」「例えば」で始まる文に書き、実際の数字と取り違えない書き方にする。\n"
                     "  試算・仮の数字の文に「になりました」「削減できました」「実績」「当社調べ」「当社では」を置かない（機械採点が FAIL にする）。\n"
                     "  仮の計算例でも金額（◯円）は書かず、時間・件数・割合で示す（料金と食い違って読まれる）。当社の実績・\n"
                     "  統計・相場として書く数字は、記事にすでにあるものと下の一次情報のものを使う。費用の目安は、一次情報の「相場」の行の額を\n"
                     "  言い換えずにそのまま書いてよい（相場として書き、当社の料金としては書かない）\n"
                     "- 判断の目安の数字（「8割以上なら」「月10時間なら」）には根拠を添える。一次情報の数字に結びつけるか、\n"
                     "  「当社の判断では◯◯だから」と理由を書く。数字ごとに「何の何件か」を同じ文に書き、母数の違う数字を混ぜない\n"
                     "- 一次情報の文が長いとき（1文が100字を超える）は、数字・出典・時点を変えずに2〜3文に分けて入れ、1段落は150字以内に\n"
                     "  収める。1文を丸ごと貼ると「長文」「段落が200字以内」の警告が増えて機械が戻す（2026-10-20 の実地の試し）\n"
                     "- 当社調べ（出典: 当社調べ）の文は記事に2つまで。書き出し（いつ・いくつの AI に聞いたか）は1回だけ書き、\n"
                     "  2つ目は結果の文だけを「同じ調べでは、」で始めて入れる。数字・AI の数・時期・質問の文は変えない\n"
                     "- 抽出性: 冒頭の2文で結論を言い切る。各H2の直後の1文は、その節の問いへの答えを単体で通る形で言い切る。\n"
                     "  「これ」「それ」で前を指さない\n"
                     "- 決定支援: 「◯◯なら A、△△なら B」の条件の分かれ目と、やらない判断の材料、今日できる次の一歩を、分かれ道ごとに置く。\n"
                     "  税・法律の判断を「税理士に確認してください」で終わらせず、「◯◯なら自分で決めてよい／△△なら税理士に聞く」と書く\n"
                     "- 出典の URL は、記事にあるものと下の一次情報に書かれたものだけ。新しい URL・制度名・金額・締切を足さない\n"
                     "- title・description・keyword・slug・category・date は変えない。点数（score・score_breakdown）と quality_ で始まる\n"
                     "  項目は書かない・変えない・消さない（機械が書く）。FAQ はフロントマターと本文の両方を同じ文にする\n"
                     "- 本文を大きく削らない。指摘の箇所を直し、足りないものを足す\n"
                     "- 直した後に機械の検査（score_check）に外れると、直し全体が戻される。次の決まりを必ず守る:\n"
                     "  FAQ の答えは40〜60字（30字未満・75字超は不可）。フロントマターと本文の答えは同じ文\n"
                     "  FAQ の答えに本文の数字を書くときは、本文と同じ条件（母数・期間・含むもの）を短く添える。字数に収まらなければ、\n"
                     "  FAQ の答えには数字を書かない（本文には残す）\n"
                     "  1文は50字前後。70字を超える文を増やさない。100字を超える文は書かない（長くなる文は2文に分ける）\n"
                     "  1段落は150字以内。H2の直後の1行目は1文結論。表・箇条書きの前には空行を1つ入れる\n\n"
                     "使ってよい材料:\n"
                     "【登録済みの一次情報（数字はこれだけ）】\n{facts}\n"
                     "【登録した体験（一人称で書いてよいのはこれだけ）】\n{experiences}\n"
                     "【集めてある調べ（観点の手がかり。見出し・文を写さない。数字は書かない）】\n{research}"),
    "split": ("この記事と、同じサイトの別記事「{other_title}」（{other_url}）が、検索語「{shared}」で\n"
              "同時に検索結果に出て、互いの順位を下げています。主題は別なので統合はしません。\n"
              "この記事の title と description を、この記事の狙う語（keyword）の主題に寄せてください。\n"
              "共通の語「{shared}」をタイトルの前半に置かないこと。15〜45字。keyword は必ず残すこと。\n"
              "description は100〜160字（目安100〜150字）で、狙う語を含め、タイトルで言っていないことを書く。\n"
              "本文で共通の語の話題を詳しく扱っている段落があれば、要点1〜2文に縮め、\n"
              "詳しくは [{other_title}]({other_url}) へ案内する1文を添えてください（新しい節は足さない）。"),
    "title": ("フロントマターの title・description と、H1相当の書き出しを\n"
              "見直してください。検索結果に出るのはタイトルと説明文の両方で、\n"
              "説明文だけを直しても、タイトルだけを直しても効きません。\n"
              "この記事は表示されているのにクリックされていません。検索結果に並ぶ他の\n"
              "ページと同じことを言っているためです。**検索結果に出せないもの**\n"
              "（違反になる例・失敗した事例・自社で実際に測った数字）をタイトルの前半に置いて\n"
              "ください。ただし失敗事例・数字は、本文に出どころ（自社の計測・登録した体験・公的資料）があるものだけ。\n"
              "「何度も見てきました」のような出どころの無い体験談を題に上げないこと。\n"
              "15〜45字。狙う語（keyword）は必ず残すこと。\n"
              "【2026年最新】【2026年】のような飾りの年号は外してください（自社の実測で負けた型）。\n"
              "「2024年問題」のように中身として要る年は残します。\n"
              "description は100〜160字（目安100〜150字）。狙う語を含め、タイトルで言っていないことを書く\n"
              "（同じ文言を繰り返すと、検索結果で見える情報量が半分になる）。\n"
              "本文にない内容をタイトルや説明文に書かないこと（書くなら本文にも追記する）。"),
    "aio": ("この記事は検索1ページ目にいるのに、AI Overview（AIによる概要）が答えを出してしまい、\n"
            "クリックされていません。AIが引用するのは「そこにしか無い情報」です。\n"
            "1. 冒頭200字を、下に示す自社の一次情報（実数）を含む断言型の回答に書き直す\n"
            "2. 狙う語に対する答えを、40〜60字の1文＋比較表（または手順表）で本文の最初のH2直下に置く\n"
            "3. 「失敗例・注意点」の見出しに、一次情報から言える具体例を1つ足す\n"
            "4. FAQ の最初の1問を、狙う語そのものの質問にし、回答に一次情報の数字を1つ入れる\n"
            "使ってよい自社の一次情報（**この数字以外の新しい数字は書かない**）:\n{facts}"),
    "desc": ("この記事の説明文（description）が、実際に流入している検索語を前半に含んでいないか、100字に届いていません。\n"
             "検索結果に出る説明文に検索語が無いと、Googleが本文から別の文を切り出して並べ、意図が伝わりません。\n"
             "流入している語（多い順）:\n{queries}\n"
             "1. フロントマターの description だけを書き換える（100〜160字。目安100〜150字）。先頭40字以内に上の語のうち\n"
             "   最も多いものを自然に含める。タイトルと同じ文言の繰り返しは避ける\n"
             "2. 本文・タイトル・keyword・他のフロントマターは1文字も変えない\n"
             "3. 本文に無い数字・事実を書かない"),
    "aisplit": ("当社がこの記事の問いを ChatGPT・Claude・Gemini に聞いたところ、AIによって答えが割れました。\n"
                "AIに聞いても答えが定まらない問いに、根拠つきで答えている記事は他にありません。そこを書き足します。\n"
                "1. 冒頭の断言段落の直後（最初のH2より前）に、次の調査の文を**1文字も変えずに**そのまま1つ入れる:\n"
                "{claims}\n"
                "2. その直後に、なぜ答えが割れるのか（条件によって答えが変わる点）と、この記事としての答えを2〜4文で書く。\n"
                "   答えの根拠は、**この記事にすでにある出典リンクと本文の内容だけ**を使う。新しいURLは足さない\n"
                "   （AIが存在しないURLを作ることがあるため）。記事の中に根拠が無ければ、断言せず条件を分けて書く\n"
                "3. 見出しは足さない。上の調査の文以外の数字は足さない。狙う語・タイトル・FAQは変えない"),
    "stock": ("この記事には、出どころの書かれていない体験談の決まり文句があります（下の文）。\n"
              "本当にあった体験か確かめられないため、出来事として書きません。決まり文句が多くの記事に並ぶと量産の指紋にもなります。\n"
              "次の文だけを直してください:\n{phrases}\n"
              "直し方: (a) 出来事の形をやめ、「当社の判断とその理由」に言い換える"
              "（例: 「当社では、担当者を専任で置けない場合は外部委託を勧めています。更新が止まりやすいためです」）、"
              "または (b) その文が無くても意味が通るなら削る。\n"
              "「相談を受ける中で」「何度も見てきました」「何度も聞いてきました」「ある医院では」の形を使わない。\n"
              "数字・社名・事例を新しく書かない。見出し・タイトル・狙う語・FAQ・ほかの文は変えない"),
    # textlint（ai_writing.py）が見つけた AI っぽい言い回しを、指摘の文だけ言い換える（2026-10-20 運用者の決定
    # 「AIぽい言い回しは自動で直すこと」）。機械で直せるもの（誤用の辞書・文字の正規化）は ai_writing --fix が先に当てる
    "aiwriting": ("この記事には、AI が書いた文に多い言い回しが残っています（textlint の検出）。次の行の文だけを言い換えてください:\n"
                  "{hits}\n\n"
                  "直し方:\n"
                  "- 直すのは上の行の指摘の箇所だけ。ほかの行・見出しの数・表の形・リンクは変えない。行を足さない・消さない\n"
                  "- 太字（**）の数を減らさない（強調は機械の決まりで8箇所以上。札の太字を外すなら、同じ行の核心の語へ移す）\n"
                  "- 意味と主張を変えない。言い換えで数字・社名・制度名・固有名詞・出典を足さない・変えない\n"
                  "- 誇張（完璧な・完全に・大幅に）は、本文にある数字か条件に言い換える。本文に無い数字は書かない。\n"
                  "  事実として要る言い方（「NAPを完全に一致させる」など）は、そのまま残してよい\n"
                  "- 一人称の体験・事例・お客様の声を新しく書かない（体験は登録した体験だけ。この直しでは足さない）\n"
                  "- 「」の中の引用（公的資料・文例）は1文字も変えない\n"
                  "- ですます調。1文は50字を目安、100字を超えない\n"
                  "- フロントマター（title・description・keyword・faq・点数）と「よくある質問」の節は変えない"),
    "question": ("この記事のH2見出しは名詞句ばかりで、質問の形がありません。自社の実測で、H2の1〜3割が\n"
                 "質問形の記事は、質問形ゼロの記事より平均4.2位上にいます。AI Overview は質問形の\n"
                 "クエリで64.7%出ます。\n"
                 "1. H2のうち**2〜3本だけ**を、読者がそのまま検索しそうな質問の形（「〜とは？」「〜はいくら？」\n"
                 "   「〜はどう選ぶ？」）に書き換える。まとめ・よくある質問・失敗例の見出しは変えない\n"
                 "2. 見出しの数と順番は変えない。増やさない、減らさない、統合しない\n"
                 "3. 見出しの直下の1文結論は、質問への答えになっているか読み直し、必要なら語順だけ整える\n"
                 "4. 本文・数字・出典・狙う語は変えない"),
    "fresh": ("この記事は公開（または最終更新）から6か月以上たっています。AI検索は鮮度を重視します。\n"
              "1. 「◯年◯月時点」「現在」「最新」など、時点を示す表現をすべて探す\n"
              "2. その記述が**いまも事実として正しいと本文の根拠から判断できる**箇所だけ、時点を「{ym}時点」に更新する\n"
              "3. 制度・料金・機能など、変わった可能性があり本文の根拠だけでは確かめられない箇所は、\n"
              "   数字も文も変えず、その文の直後に「（{ym}時点の再確認中）」とだけ添える\n"
              "4. 冒頭の鮮度表記が無ければ、冒頭ボックスの近くに「この記事は{ym}時点の情報です」を1文足す\n"
              "**新しい数字・新しい事実は書かない。** 年月の更新以外で数字を増やしてはいけない。\n"
              "見出し・狙う語・出典リンクは変えない。"),
    "stuck": ("この記事は検索1ページ目の手前（11〜30位）で止まっています。\n"
              "**実際に検索されている語に、記事が答えていない**のが原因です。\n"
              "下に、その語と順位・表示回数を挙げます。\n"
              "1. その語が扱う内容が、この記事の主題に**本当に含まれるか**を最初に判断する\n"
              "   含まれないなら、何も変えずに終了する（無理に足すと主題がぼやけて、\n"
              "   いま取れている順位まで落ちる）\n"
              "2. 含まれるなら、その語に答える**H2またはH3の節を1つ足す**。\n"
              "   見出しにその語を自然な日本語で入れ、直下に40〜60字の1文結論を置く\n"
              "3. 語を本文にちりばめる直し方はしないこと。読者が読んで意味のある\n"
              "   節になっていなければ順位は動かない\n"
              "4. 既存の見出し・本文は消さない。足すだけにする\n"
              "5. 同義語・言い換え（例: 整骨院と接骨院）なら別々の節を作らず、\n"
              "   1つの節でまとめて扱い、両方の呼び方を本文に書く\n"),
    "serp": ("この記事は検索で{pos}位にいます（上位の手前）。狙う語「{kw}」の上位ページが共通して扱っている観点のうち、\n"
             "この記事に無いものがあると、上位に上がりきれません。下に、上位ページの見出しの並び・共起語・実際の質問を挙げます\n"
             "（観点の手がかりです。見出しも文も写さないこと）。\n"
             "1. この記事に無い観点のうち、この記事の主題に**本当に含まれるもの**だけを1〜2個選ぶ。\n"
             "   どれも主題に含まれなければ、何も変えずに終了する（無理に足すと主題がぼやけて、いまの順位まで落ちる）\n"
             "2. 選んだ観点に答える節（H2またはH3）を足す。見出しは自分の言葉で書き、直下に40〜60字の1文結論を置く\n"
             "3. 実際の質問のうち主題に含まれるものは FAQ に足してよい。フロントマターの faq と本文の「よくある質問」の\n"
             "   両方に同じ文で入れ、答えはこの記事にある事実だけで40〜60字\n"
             "4. 新しい数字・出典のURLは足さない。タイトル・keyword・既存の見出しと本文は変えない。足すだけにする"),
    "compete": ("この記事の狙う語「{kw}」で、AIの回答の出典に競合のページが選ばれ、この記事は選ばれていません。\n"
                "競合の公開ページと比べて、この記事に足りないものは次のとおりです\n"
                "（競合の見出しは「どんな問いに答えているか」の手がかりです。見出しも文も写さないこと）:\n{diffs}\n"
                "1. 足りない問いのうち、この記事の主題に**本当に含まれるもの**だけに答える節（H2またはH3）を足す。\n"
                "   見出しは自分の言葉で書き、直下に40〜60字の1文結論を置く。主題に含まれなければ足さない\n"
                "2. 「表」が足りないと出ていれば、この記事にすでにある情報だけで比較表か手順表を1つ置く\n"
                "3. 新しい数字は、下の登録済みの一次情報だけを使う。出典のURLは足さない（記事にある出典だけを使う）\n"
                "4. タイトル・keyword・既存の見出しと本文は変えない。足すだけにする\n"
                "5. どれも主題に含まれなければ、何も変えずに終了する\n"
                "登録済みの一次情報（この数字以外の新しい数字は書かない）:\n{facts}"),
    "early": ("この記事は公開から{age}日です。自社3サイトの実測では、公開1〜4週のうちにある語で15位以内に入った\n"
              "記事だけが6週以降も表示を保ち、その表示の7割は狙う語より細い語でした。\n"
              "いま、狙う語より細い検索語「{query}」で{pos}位・表示{imp}回が出ています。この語を3か所に自然に入れます。\n"
              "1. title: {title_rule}\n"
              "2. H2: 既存のH2のうち「{query}」に最も近い1本の見出しに、その語を自然な日本語で入れる（本数・順番は変えない）。\n"
              "   近いH2が無ければ、その語に答えるH2を1本だけ足し、直下に40〜60字の1文結論を置く\n"
              "3. FAQ: 「{query}」をそのまま問う質問を1問足す。フロントマターの faq と本文の「よくある質問」の両方に\n"
              "   同じ文で入れる。回答は本文にある内容だけで40〜60字\n"
              "4. その語が記事の主題に含まれない（別の記事で扱うべき）と判断したら、何も変えずに終了する\n"
              "5. 既存の本文・見出しは消さない。新しい数字・出典URLは足さない。keyword は変えない"),
    # 公開から60日以上・直近28日の表示0の記事を、台帳（key_queries --ledger）でまだどの記事も担っていない語へ向け直す
    # （retire_stale --retarget が選ぶ。2026-11-15 運用者の承認）
    "retarget": ("この記事は公開から{age}日以上たち、直近28日は検索に一度も表示されていません。\n"
                 "狙う語を、まだどの記事も担っていない買い手の語「{kw}」へ付け替えます。\n"
                 "1. フロントマターの keyword を「{kw}」にする（1行だけ。同じ項目を2行に書かない）\n"
                 "2. title（ページの H1 になる）を、「{kw}」を前半に含む15〜45字にする。本文で答えている内容だけを約束する\n"
                 "3. description を、「{kw}」を含む100〜160字にする。タイトルで言っていないことを書く\n"
                 "4. 冒頭の2文を、「{kw}」で検索した人（頼む先・費用・比べ方を調べている人）への答えになるよう言い換える。\n"
                 "   本文にある内容だけで書き、新しい数字・出典URLは足さない\n"
                 "5. slug・category・見出しの本数と順番は変えない。本文は消さない\n"
                 "6. 本文がその語に答えられない（主題が違う）と判断したら、何も変えずに終了する"),
    "review": ("直前の自動修正で表示回数が落ちています。検索意図とずれた可能性があります。\n"
               "冒頭200字と各H2直下の1文結論を読み、狙う語で検索した人が求めている答えに\n"
               "なっているか確かめてください。ずれていれば直してください。\n"
               "ずれていなければ何も変えずに終了してください（無理に直さない）。"),
}


def _abs_rule(path):
    """許可の // 形（ファイルシステムの根から）。Windows は C:/x を /c/x にそろえて照合される"""
    p = Path(path).as_posix()
    if re.match(r"^[A-Za-z]:/", p):
        p = "/" + p[0].lower() + p[2:]
    return "/" + p


# Read は全部許しているので、外の文章（競合の見出し・検索語）に仕込まれた指示に従うと鍵のファイルや
# 親の python の環境変数（/proc/<親>/environ。管制塔の合言葉・AI の鍵）まで読めた。浮いた枠は鍵を外さずに
# この道具を動かすので、ここの deny だけが守りになる。行は agent_settings_maint.json の Read の拒否とそろえる。
# 接頭辞なしは作業の場所からの相対で、draft_all は一時フォルダで動かすため、// の絶対の形でも同じものを拒む
READ_DENY = [
    "Read(.env)", "Read(**/.env)", "Read(**/.env.*)", "Read(//proc/**)",
    "Read(~/.codex/**)", "Read(~/.config/**)", "Read(~/.ssh/**)", "Read(~/.git-credentials)",
    "Read(**/.git/config)", "Read(indexing-service-account.json)",
    "Read(**/*token*.json)", "Read(**/*credentials*.json)", "Read(private/**)",
    "Read(//**/.env)", "Read(//**/.env.*)", "Read(//**/.git/config)", "Read(//**/indexing-service-account.json)",
    "Read(//**/*token*.json)", "Read(//**/*credentials*.json)", f"Read({_abs_rule(ROOT)}/private/**)",
    # ランナーの一時置き場（範囲を絞った回は、ほかの社の派生データ・管制塔の通行証をここによけている）
    "Read(//**/_temp/**)",
]

# 読み書き以外の道具は名指しで拒む。許可に無い道具は dontAsk が断るが、ほかの設定（~/.claude の許可）が
# 混ざっても通らないようにする（2026-10-20 の点検）
TOOL_DENY = ["Bash", "Write", "WebFetch", "WebSearch", "NotebookEdit"]
SLUG_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def edit_rules(slugs):
    """書いてよい原稿の許可（Edit(articles/<slug>.md)）。slug は記事の名前の形だけ（許可の書き方を崩させない）"""
    bad = [s for s in slugs if not SLUG_OK.fullmatch(str(s))]
    if bad:
        raise ValueError(f"記事の名前の形ではありません: {bad[:2]}")
    return [f"Edit(articles/{s}.md)" for s in slugs]


def perm(slugs):
    """claude に渡す許可の設定。読むのと、名指しした原稿の書き換えだけ。
    articles/** を丸ごと許していたので、外の文章（競合の見出し・検索語）に仕込まれた指示でほかの記事も書けた。
    acceptEdits は許可に無い書き換えも承認なしで通すので、許可に無いものは断る dontAsk にする（2026-10-20 の点検）。
    Edit は allow に名指しで入れる（入れないと「承認待ち」で止まり、16本続けて「変更なし」で空振りした）。
    全権限を飛ばす指定は使わない（ゲートが綴りの有無で見張っている）"""
    return json.dumps({"permissions": {
        "allow": ["Read", *edit_rules(slugs)],
        "deny": READ_DENY + TOOL_DENY,
        "defaultMode": "dontAsk",
    }}, ensure_ascii=False)


def claude_args(slugs, max_turns=40):
    """書き直し・統合で claude を呼ぶ引数。書けるのは slugs の原稿（一時フォルダの写しの articles/ の下）だけ。
    プロンプトは stdin で渡す（引数だと1行目しか届かない）"""
    tools = ",".join(["Read", *edit_rules(slugs)])
    return [claude_bin(), "-p", "--max-turns", str(max_turns), *model_args(),
            "--allowedTools", tools, "--settings", perm(slugs)]


KW_NOISE = re.compile(r"[\s　のをにはがともへやかでるな・｜|【】\[\]「」（）()？?！!、。,.:：/／-]")


def title_covers_kw(title, kw):
    """タイトルが狙う語を扱っているか。助詞・記号の違いは同じ語とみなす。

    そのまま含まれるかだけで見ると「中小企業助成金」に対する
    「中小企業の助成金とは？」が落ちる。落ちた記事は検算を通らないので、
    どう直しても差し戻され、二度と直せなくなる（実測4本）。
    """
    parts = [w for w in re.split(r"[\s　]+", kw) if len(w) >= 2]
    if not parts:
        return True
    lt = title.lower()
    if any(w.lower() in lt for w in parts):
        return True
    nt, nk = KW_NOISE.sub("", lt), KW_NOISE.sub("", kw.lower())
    if nk and nk in nt:
        return True
    # 自然文の狙う語は丸ごと一致しない。内容語がどれだけ入っているかで見る
    toks = [x for x in re.split(KW_NOISE, kw.lower()) if len(x) >= 2]
    if not toks:
        return False
    hit = sum(1 for x in toks if KW_NOISE.sub("", x) in nt)
    return hit / len(toks) >= 0.7


# 自動の起動の claude に付ける指定（公式 code.claude.com/docs/en/cli-reference）。AI が使う情報は減らさない。
# --strict-mcp-config: 起動の引数で渡した MCP の設定だけを使う。自動の起動は MCP を使わないので、.mcp.json・手元の
#   ~/.claude.json のサーバーの道具の一覧と接続待ちを載せない
# --exclude-dynamic-system-prompt-sections: 起動の場所ごとに変わる部分を最初の発言へ移す（中身は同じ）。一時フォルダで
#   1本ずつ起こす書き直し・採点でも、指示の前半が前の呼び出しのキャッシュに当たる
LEAN_ARGS = ["--strict-mcp-config", "--exclude-dynamic-system-prompt-sections"]


def _no_skills(args):
    """スキルを使えない起動か。許可（--allowedTools・--settings の allow）に Skill が無く、許可に無い道具を断る
    dontAsk か1手だけの呼び出し。使えないスキルの一覧を毎回載せない（--disable-slash-commands）"""
    allow, mode = [], ""
    if "--allowedTools" in args:
        allow += str(args[args.index("--allowedTools") + 1]).split(",")
    if "--settings" in args:
        try:
            p = json.loads(args[args.index("--settings") + 1]).get("permissions") or {}
        except (ValueError, AttributeError):
            return False
        allow += p.get("allow") or []
        mode = p.get("defaultMode") or ""
    if "--permission-mode" in args:
        mode = args[args.index("--permission-mode") + 1]
    one = "--max-turns" in args and str(args[args.index("--max-turns") + 1]) == "1"
    return not any(str(a).strip().startswith("Skill") for a in allow) and (mode == "dontAsk" or one)


def lean(args):
    """claude -p の起動に LEAN_ARGS を足す（付いていれば足さない）。スキルを使えない起動は一覧も載せない"""
    args = list(args)
    if "-p" not in args:
        return args
    extra = [a for a in LEAN_ARGS if a not in args]
    if _no_skills(args) and "--disable-slash-commands" not in args:
        extra.append("--disable-slash-commands")
    i = args.index("-p") + 1
    return args[:i] + extra + args[i:]


def claude_bin():
    """claude の実行ファイルを解決する。

    Windows では `claude` は claude.cmd として入るため、名前だけを
    subprocess に渡すと WinError 2 になる（CreateProcess は PATHEXT を
    探さない）。Linux の CI では通るので、手元だけで落ちて気づきにくい。
    """
    import shutil
    return shutil.which("claude") or shutil.which("claude.cmd") or "claude"


# 記事を書く・書き直すときに使うモデル。上から順に、使える最初のものを選ぶ。
# **版が古いと 400 で落ちる**（実測: 2.1.218 は claude-opus-5-5 を
# 「version 2.1.280 or newer is required」で拒否した）。手元とCIで版が違うため、
# 名前を決め打ちにせず、版を見て切り替える
# 定型の直し・台本・下書きは Sonnet で足りる（結果は検算・門が止める）。Opus は使用量が大きく、
# サブスクの枠を早く使い切っていた（2026-10-03 ユーザーの指示で切り替え）。記事の執筆（pipeline-multi）は別に指定する
MODELS = [("claude-sonnet-5-5", (2, 1, 280)), ("claude-sonnet-5", (0, 0, 0))]


def cli_version():
    try:
        out = subprocess.run([claude_bin(), "--version"], capture_output=True,
                             text=True, timeout=60).stdout
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out or "")
        return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)
    except Exception:
        return (0, 0, 0)


def model_args():
    """`--model ...` を返す。使えない版なら1つ下のモデルに落とす"""
    v = cli_version()
    for name, need in MODELS:
        if v >= need:
            return ["--model", name]
    return []


def warns(slug):
    """score_check の WARN と FAIL の行。FAIL を見ていなかったので、書き直しで FAIL が増えても通っていた（2026-10-20 の点検）"""
    r = sh([sys.executable, "scripts/score_check.py", slug], timeout=300)
    return [l for l in (r.stdout or "").splitlines() if l.startswith(("WARN", "FAIL"))]


# 採点（3観点）で見る観点の機械の検査。書く段階では止めるが、直しの検算では増えても直し全体を捨てない
# （採点し直しと、次の直しの指示の名指しで扱う。2026-10-21 CI で「どちら」1つで直しが丸ごと捨てられた）
from score_check import SOFT as SOFT_FAILS  # noqa: E402  一覧は score_check の1か所


def worse_warns(before, now):
    """書き直しで悪くなった警告の説明（空なら悪化なし）。WARN は件数で、FAIL は項目の名前で比べる
    （WARN が FAIL に変わっても件数は同じなので、名前で見ないと素通りする）。既にある FAIL は止めない"""
    name = lambda l: (l.split(" | ") + [""])[1].strip()
    fail0 = {name(l) for l in before if l.startswith("FAIL")}
    fails = [l for l in now if l.startswith("FAIL") and name(l) not in fail0 and not name(l).startswith(SOFT_FAILS)]
    if fails:
        return "警告が増えました（FAIL）: " + " / ".join(fails)[:400]
    # 採点の観点の検査は警告になったので、件数に数えない（増えても直し全体を捨てない。2026-10-21）
    w0 = [l for l in before if l.startswith("WARN") and not name(l).startswith(SOFT_FAILS)]
    w1 = [l for l in now if l.startswith("WARN") and not name(l).startswith(SOFT_FAILS)]
    if len(w1) > len(w0):
        # 何の警告かを返す。件数だけでは、やり直しのときに直す場所が分からない
        return f"警告が増えました（{len(w0)} → {len(w1)}）: " + " / ".join(w for w in w1 if w not in w0)[:400]
    return ""


class FrontMatterError(ValueError):
    """フロントマターが YAML として読めない、または同じ項目が2行ある"""


def front(text):
    """フロントマターを build.py と同じ yaml.safe_load で読んだ dict。
    正規表現で1行目を拾っていたので、AI が keyword を2行に書く（yaml と build.py は後の行を使う）と、
    検算は前の行を見て「狙う語は変わっていない」と通していた（2026-10-20 の点検）。同じ項目が2行あれば止める"""
    import yaml
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    keys = re.findall(r"^([^\s#:\-][^:]*):", m.group(1), re.M)
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise FrontMatterError("同じ項目が2行あります: " + "・".join(dup[:3]))
    try:
        d = yaml.safe_load(m.group(1))
    except yaml.YAMLError as e:
        raise FrontMatterError(f"YAML として読めません（{str(e)[:60]}）") from e
    if d is None:
        return {}
    if not isinstance(d, dict):
        raise FrontMatterError("項目の形になっていません")
    return d


def front_safe(text):
    try:
        return front(text)
    except FrontMatterError:
        return {}


def _str(v):
    return "" if v is None else str(v).strip()


def meta(slug):
    """(title, keyword, 原稿の全文)。フロントマターが壊れていれば FrontMatterError"""
    t = (ROOT / "articles" / f"{slug}.md").read_text(encoding="utf-8-sig")
    d = front(t)
    return _str(d.get("title")), _str(d.get("keyword")), t


# ── 数字の検算（2026-10-20 の点検で作り直した）────────────────────────
# 数字だけを比べていたので「3つ」があれば「3倍」、「450万円」があれば「450億円」が通り、漢数字（三割・四百五十万円）は
# 数えておらず、「約」「以上」を付けて意味を変えても同じ数字とみなしていた。数を単位・前後の限定とひとまとまりで比べ、
# 漢数字・桁区切り・万億の書き方の違いは同じ値にそろえる
_ZEN = str.maketrans("０１２３４５６７８９．，％～", "0123456789.,%〜")
_KD = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ARAB = r"\d+(?:,\d{3})*(?:\.\d+)?"
_KAN = r"[〇零一二三四五六七八九十百千]+"
_NUM = rf"(?:{_ARAB}|{_KAN})(?:[千万億兆](?:{_ARAB}|{_KAN})?)*"
_TOK = re.compile(
    r"(?P<pre>約|およそ|第|(?:最大|最高|最低|最小|上限|下限)[はがで]?)?"
    rf"(?P<num>{_NUM})"
    r"(?P<unit>年度|か月|ヶ月|カ月|ヵ月|ケ月|箇月|週間|時間|店舗|パーセント|ページ|か所|カ所|ヶ所|箇所|文字"
    r"|%|割|倍|円|ドル|社|人|名|件|回|本|店|年|月|週|日|分|秒|歳|位|点|つ|個|台|枚|校|字|坪)?"
    r"(?P<post>以上|以下|超え|超(?!過)|未満|程度|前後|ほど|近く)?")
_PRE = {"最高": "最大", "上限": "最大", "最小": "最低", "下限": "最低", "およそ": "約"}   # 同じ意味の限定をそろえる
_UNIT = {"ヶ月": "か月", "カ月": "か月", "ヵ月": "か月", "ケ月": "か月", "箇月": "か月",
         "カ所": "か所", "ヶ所": "か所", "箇所": "か所", "パーセント": "%", "文字": "字"}
# 記事の組み立ての個数（「3つのポイント」「5ステップ」「10選」「2つ目」）は事実ではない。節を足す直しで必ず増える
_STRUCT = re.compile(r"(?:の)?(?:ポイント|観点|視点|ステップ|項目|段階|手順|コツ|注意点|理由|方法|パターン|質問|見出し"
                     r"|章|節|選|目|番目)")
_RANGE = re.compile(r"\s*[〜~\-－–]\s*")


def _value(s):
    """「四百五十万」「450万」「4,500,000」→ 4500000、「二〇二六」→ 2026、「1.5万」→ 15000（文字列）"""
    from decimal import Decimal
    s = s.replace(",", "")
    total = section = Decimal(0)
    num, kd = None, False
    i = 0
    while i < len(s):
        c = s[i]
        if c.isdigit() and c not in _KD:
            j = i
            while j < len(s) and (s[j].isdigit() or s[j] == ".") and s[j] not in _KD:
                j += 1
            num, kd, i = Decimal(s[i:j]), False, j
            continue
        if c in _KD:
            num = num * 10 + _KD[c] if (kd and num is not None) else Decimal(_KD[c])
            kd = True
        elif c in "十百千":
            section += (num if num is not None else 1) * {"十": 10, "百": 100, "千": 1000}[c]
            num, kd = None, False
        elif c in "万億兆":
            total += ((section + (num or 0)) or 1) * {"万": 10 ** 4, "億": 10 ** 8, "兆": 10 ** 12}[c]
            section, num, kd = Decimal(0), None, False
        i += 1
    v = (total + section + (num or 0)).normalize()
    return format(v, "f")


def _clean_for_numbers(s):
    t = (s or "").translate(_ZEN)
    t = re.sub(r"(?m)^(date|modified):.*$", "", t)            # 更新日は事実ではない（fresh・統合が今日に変える）
    t = re.sub(r"https?://[^\s)\"'<>]+", " ", t)              # URL の中の数字（出典は別の検算が見る）
    t = re.sub(r"\]\([^)]*\)", "] ", t)                       # リンク先・画像のパス
    t = re.sub(r"<[^>]+>", " ", t)                            # タグの属性
    return re.sub(r"(?m)^(\s*(?:#{1,6}\s*)?)\d+[.)）]\s+", r"\1", t)   # 番号つきの箇条・見出しの番号


def numbers(s):
    """本文の数を「限定＋値＋単位＋限定」のまとまりで数える（Counter）。例: 「約450万円」→ 約4500000円、
    「三割」→ 3割、「90パーセント以上」→ 90%以上。記事の組み立ての個数・型番（GA4・H2）・漢字の熟語（一般・十分）は数えない"""
    t = _clean_for_numbers(s)
    out = collections.Counter()
    for m in _TOK.finditer(t):
        num, unit, pre, post = m.group("num"), m.group("unit") or "", m.group("pre") or "", m.group("post") or ""
        start, end = m.start("num"), m.end("num")
        before_c = t[start - 1] if start and not pre else ""
        after_c = t[end] if end < len(t) else ""
        kanji = not re.search(r"\d", num)
        if re.match(r"[A-Za-z0-9_.]", before_c) or (not unit and re.match(r"[A-Za-z]", after_c)):
            continue                                              # 型番・識別子（GA4・H2・4K・Web3）
        if not pre and re.search(r"(?:ステップ|手順|その)$", t[:start]):
            continue
        if kanji and (not unit or unit == "分" or (num == "一" and not post) or (before_c and before_c in "数何幾")
                      or re.fullmatch(r"[〇零]+(?:[千万億兆][〇零]*)*", num)):
            continue                                              # 熟語の漢字（一般・一人ひとり・十分・数十社）・伏せ字（〇〇万円）
        val = _value(num)
        if not post and unit in ("", "つ") and not pre:
            try:
                small = float(val) <= 20
            except ValueError:
                small = False
            if small and _STRUCT.match(t, m.end()):
                continue
        if not unit and not post:
            r = _RANGE.match(t, m.end())                          # 「1,600〜2,500円」の前の数は後ろの単位で数える
            nxt = _TOK.match(t, r.end()) if r else None
            if nxt and nxt.group("unit"):
                unit = nxt.group("unit")
        pre = re.sub(r"[はがで]$", "", pre)                     # 「上限は450万円」も「上限450万円」と同じ
        out[_PRE.get(pre, pre) + val + _UNIT.get(unit, unit) + post] += 1
    return out


def date_tokens(y, m, d):
    """鮮度の更新（fresh）で増えてよい数: 「YYYY年」「M月」「D日」「YYYY年M月」の形の今日の日付だけ。
    年・月・日の数字をそのまま許していたので、今日が20日なら「20万円」「20社」も通っていた（2026-10-20 の点検）"""
    return f"{y}年{m}月{d}日"


def fact_numbers(added, had):
    """増えた数字のうち、事実として扱うべきものだけを返す。

    節を足す直しでは「3つの観点」のような個数が必ず増える。回数の差だけで
    見ると、正しい書き換えまで差し戻されて一本も直せない（実測で2/3が該当）。
    止めたいのは、記事に無かった事実の数字が公開されることだけ。
    """
    # 記事に既にある数字を別の箇所で繰り返すのは、新しい事実ではない。
    # 以前は「1,600」のような桁区切りの数字は既出でも回数が増えれば止めていたため、
    # タイトルにある時給相場（1,600〜2,500円）を本文の答えに書いただけで差し戻した（2026-09-28）
    return {tok: n for tok, n in added.items() if tok not in had}


def new_fact_numbers(before, after, allowed=""):
    """書き換えで増えた、記事にも許可した一次情報にも無い数字"""
    # 許可した一次情報の数字は、何回使ってもよい。回数で引くと、同じ事実を
    # 2箇所に書いただけで差し戻される（実測で4本が「3,200」で落ちた）
    added = numbers(after) - numbers(before)
    for tok in set(numbers(allowed or "")):
        added.pop(tok, None)
    return fact_numbers(added, numbers(before) + numbers(allowed or ""))


def heads_cover_terms(heads, terms):
    """足した語が見出しに入ったか。rank_rescue が「足りない」と判定したのと同じ物差しで見る。

    素の部分一致で見ていたため、rank_rescue が「足りている」とみなす書き方
    （「aiocr」に対する「AI-OCR」、「tool」に対する「AIOツール」）で節を足しても
    差し戻し、その記事は何度直しても通らなかった（2026-09-23 に同じ穴を rank_rescue 側だけ塞いでいた）"""
    from rank_rescue import norm, _covered_by_kana
    hay = norm(" ".join(heads))
    return any(norm(x) in hay or _covered_by_kana(x, hay) for x in terms)


def false_alarms():
    """通すべき書き換えを差し戻す穴。返すのは差し戻してしまった例の名前（空なら健全）。

    selftest は「止めるべき例」しか試しておらず、正しい書き換えを止める誤検出は
    記事が永久に直せない形でしか表に出なかった（2026-09-23〜28 に5種類）"""
    base = "title: 時給1,500円の経理代行\n本文。3つの手順と2026年の制度。3,200店舗が導入。\n"
    cases = [
        ("桁区切りの既出数字を本文で繰り返す",
         not new_fact_numbers(base, base + "相場は1,500円です。\n")),
        ("同じ事実を2回目に書く",
         not new_fact_numbers(base, base + "3,200店舗の例です。\n3,200店舗では\n", "3,200店舗")),
        ("既出の個数「3」が1回増えるだけ", not new_fact_numbers(base, base + "3つの観点で見ます。\n")),
        ("節の組み立ての個数（5つのポイント・2つ目）", not new_fact_numbers(base, base + "5つのポイントの2つ目です。\n")),
        ("既出の金額を漢数字・万の書き方で繰り返す",
         not new_fact_numbers(base + "上限450万円。補助は200万円。\n",
                              base + "上限450万円。補助は200万円。\n上限は四百五十万円です。補助の2,000,000円は\n")),
        ("今日の日付で時点を更新する（fresh）",
         not new_fact_numbers(base, base + "2026年10月時点の情報です。\n", date_tokens(2026, 10, 20))),
        ("英語表記の語を日本語の見出しで扱う", heads_cover_terms(["AIOツールの選び方"], ["tool"])),
        ("ハイフンつきの AI-OCR を見出しで扱う", heads_cover_terms(["AI-OCRで請求書を読む"], ["aiocr"])),
        ("題の助詞違い", title_covers_kw("中小企業の助成金とは？申請の流れ", "中小企業助成金")),
        ("細い語を題・H2・FAQに足すだけ（early）",
         not early_guard("---\nfaq:\n  - q: 工務店のMEOとは？\n---\n## 始め方\n本文\n",
                         "---\nfaq:\n  - q: 工務店のMEOとは？\n  - q: 工務店のMEOが上がらないときは？\n---\n"
                         "## 始め方\n本文\n## 順位が上がらないときは？\n本文\n",
                         "工務店のMEO対策｜始め方と5つのコツ", "工務店のMEO対策｜上がらない時の5つのコツ",
                         {"terms": ["上がらない"]})),
        ("上位の観点の節を1つ足すだけ（serp）",
         not serp_guard("---\ntitle: AI導入補助金の対象ツール\n---\n## 対象の経費\n本文\n",
                        "---\ntitle: AI導入補助金の対象ツール\n---\n## 対象の経費\n本文\n## 対象外になりやすいソフトは？\n本文\n",
                        "AI導入補助金の対象ツール", "AI導入補助金の対象ツール", ["対象にならないツールの見分け方"])),
    ]
    return [name for name, ok in cases if not ok]


def sources(s):
    """「出典リンクが消えました」の検算に使う外部URL。href だけを見ていたので、Markdown の [出典](https://…) を
    消す書き直しが通っていた（2026-10-20 の点検）。ext_links と同じく両方の形を見る"""
    return ext_links(s)


def snapshot():
    """articles/ の指紋。「触ったのはこの1本だけか」を、git ではなく直前の状態と比べる。

    週次では link_boost・rank_up・split_paragraphs が先に記事を直し、その分は
    まだコミットされていない。git status と比べると、その未コミットの記事が
    「別の記事まで変わっている」と見なされ、正しい書き換えまで毎回戻していた"""
    import hashlib
    return {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in (ROOT / "articles").glob("*.md")}


def changed_since(snap):
    now = snapshot()
    return sorted(n for n in set(snap) | set(now) if snap.get(n) != now.get(n))


def originals(d=None):
    """articles/*.md の今の中身（名前 → バイト列）。差し戻すときに、AI が触った全部の記事をこの時点へ戻すために取る"""
    return {p.name: p.read_bytes() for p in Path(d or ROOT / "articles").glob("*.md")}


def revert_since(orig, d=None):
    """orig を取った後に変わった articles/*.md を orig の中身へ戻し、後から現れたものは消す。戻した名前を返す。

    差し戻しは直す対象の1本しか戻しておらず、AI が別の記事まで書き換えた回（「別の記事まで変わっています」）は、
    その別の記事が書き換わったまま commit・配信されていた（2026-10-20 の点検）。
    戻すのは orig を取った後の変更だけ。その前に先の工程が入れた未コミットの直しは orig に入っているので消えない"""
    out = []
    d = Path(d or ROOT / "articles")
    now = {p.name for p in d.glob("*.md")}
    for n in sorted(set(orig) | now):
        p = d / n
        if n not in orig:
            p.unlink()
            out.append(n)
        elif not p.is_file() or p.read_bytes() != orig[n]:
            p.write_bytes(orig[n])
            out.append(n)
    return out


# AI を動かす間に変わってはいけない場所（記事のほか）。AI が一時フォルダの外へ書けた場合に、道具・台帳・手順の
# 書き換えが commit・配信されないよう、変わっていたら全部戻して止める（2026-10-20 の点検）
WATCH = ("scripts", "data", ".github")


def outside_snapshot():
    """WATCH の下の全ファイルの中身（作業場所からの相対パス → バイト列）。__pycache__ は Python 自身が書くので見ない"""
    out = {}
    for d in WATCH:
        base = ROOT / d
        if base.is_dir():
            for p in base.rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts:
                    out[p.relative_to(ROOT).as_posix()] = p.read_bytes()
    return out


def outside_restore(snap):
    """snap の後に変わった・増えた・消えたファイルを snap の中身へ戻す。戻した相対パスを返す"""
    now = outside_snapshot()
    out = []
    for rel in sorted(set(snap) | set(now)):
        if snap.get(rel) == now.get(rel):
            continue
        p = ROOT / rel
        if rel not in snap:
            p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(snap[rel])
        out.append(rel)
    return out


class Escaped(Exception):
    """AI が一時フォルダの外（作業場所の記事・scripts/・data/・.github/）を変えた。全部戻してある"""

    def __init__(self, arts, outside):
        self.arts, self.outside = arts, outside
        names = [shown(n[:-3]) for n in arts[:3]]
        super().__init__("、".join(names + ([f"記事の外 {len(outside)}件（{outside_dirs(outside)}）"] if outside else [])))


def outside_dirs(paths):
    """変わった場所をフォルダ（2段まで）で。ファイル名は記事の名前（お客様の slug）を含みうるので出さない。
    件数だけでは、週次の直しを全部戻させた書き手（当社調べの残り）を記録から突き止められなかった（2026-11-18）"""
    out = sorted({"/".join(p.split("/")[:2]) if p.count("/") >= 2 else p.split("/")[0] for p in paths})
    return "・".join(out[:3]) + (f" ほか{len(out) - 3}" if len(out) > 3 else "")


def guarded(fn, articles=None):
    """AI を動かす fn() の前後で、作業場所の記事と WATCH が変わっていないかを見る。変わっていれば全部
    fn() の前の中身へ戻して Escaped。AI は一時フォルダの写しで書くので、作業場所は変わらないはず"""
    arts, outside = originals(articles), outside_snapshot()
    try:
        res = fn()
    finally:
        moved, moved_out = revert_since(arts, articles), outside_restore(outside)
    if moved or moved_out:
        raise Escaped(moved, moved_out)
    return res


def in_copy(texts, run):
    """texts（{slug: 原稿の中身}）を一時フォルダの articles/ へ写し、run(一時フォルダ) で AI に書かせる。
    返すのは ({slug: 書いた後の写しの中身}, run の戻り値)。作業場所の原稿には触らせない（当てるのは呼び出し側）"""
    import tempfile
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        d = Path(tmp) / "articles"
        d.mkdir()
        for s, t in texts.items():
            (d / f"{s}.md").write_text(t, encoding="utf-8", newline="")
        r = run(tmp)
        return {s: (d / f"{s}.md").read_text(encoding="utf-8-sig") for s in texts}, r


def rebuild_quietly():
    """差し戻した後のビルド。ここで落ちても差し戻しは済んでいるので、例外で呼び出し側の記録を失わない"""
    try:
        sh([sys.executable, "scripts/build.py"], timeout=1800)
    except Exception as e:  # noqa: BLE001
        print(f"  （差し戻した後のビルドが動きませんでした: {type(e).__name__}）", file=sys.stderr)


def spare_guarded(items, limit, tries=6):
    """浮いた枠の候補のうち、書き直す前から食い合う（kw_guard 終了コード2）ものを外す。同じ語を狙う公開済みの組の
    片方が選ばれ、書き直しても検算で必ず戻されて、枠が2日続けて空いた（2026-10-11 の補助金。2026-10-12 の点検）。
    食い合う組は統合（auto_merge）の受け持ち。見るのは先頭から tries 本まで（1本ごとに検索の実績を読むため）"""
    out = []
    for x in items[:tries]:
        try:
            _title, kw, _t = meta(x["slug"])
        except (OSError, ValueError):
            kw = ""
        if kw:
            r = sh([sys.executable, "scripts/kw_guard.py", kw, "--site", site_of(x["slug"]),
                    "--exclude-slug", x["slug"]], timeout=600)
            if r.returncode == 2:
                print(f"  見送り [{x['kind']}] {shown(x['slug'])[:34]}: 書き直す前から既存記事と食い合います（統合の候補）")
                continue
        out.append(x)
        if len(out) >= limit:
            break
    return out


def shown(slug):
    """CI のログ（public）に出す記事の名前。お客様の記事は slug を出さない（private_store.shown）"""
    import private_store
    return private_store.shown(slug)


def said(slug, why):
    """CI のログに出す理由。お客様の記事は題・別の記事の slug が入りうるので、理由は台帳（置き場）にだけ残す"""
    if shown(slug) == slug:
        return why
    return "直しました（中身は台帳に残しました）" if why.startswith("直しました") else "（お客様の記事のため、理由は台帳に残しました）"


def guard_message(rc):
    """kw_guard の終了コードを差し戻しの理由にする。

    3（判定不能）を「食い合います」と書くと、GSC の鍵や通信が原因なのに
    記事の中身を疑って直しに行ってしまう。動かなかったことはそのまま書く。
    """
    if rc == 3:
        return "食い合いの検査が動きませんでした（鍵・通信を確認）（kw_guard 終了コード3）"
    return f"既存記事と食い合います（kw_guard 終了コード{rc}）"


def kw_change_ng(kind, kw0, kw, want=""):
    """狙う語の変更を止める理由（空なら通す）。変えてよいのは付け替え（retarget）で、決めた語へ変えたときだけ。
    ほかの直しが語を変えると、台帳・食い合いの判定・28日の効き目の比べ方が全部ずれる"""
    if kind == "retarget":
        return "" if kw != kw0 and norm_kw(kw) == norm_kw(want) else f"付け替える語になっていません（{kw0} → {kw}。決めた語: {want}）"
    return "" if kw == kw0 else f"狙う語が変わりました（{kw0} → {kw}）"


def norm_kw(s):
    return re.sub(r"[\s　]+", " ", str(s)).strip().lower()


def blocked_lines():
    """直す前からビルドが止めている行（check の blocked_ok に渡す）。渡さないと、ほかの記事が1本でも止まっている日は
    どの直しも「ビルドが通りません」で戻り、自己診断も全件が落ちた（2026-12-25: ai-lab の新しい記事1本で corporate の
    浮いた枠が止まった）"""
    r = sh([sys.executable, "scripts/build.py"], timeout=1800)
    return {ln for ln in (r.stdout or "").splitlines() if "BLOCKED" in ln}


def new_article_gate(slug, before_text):
    """まだ公開していない記事に build.py が当てる門（量産の指紋・本文のサイト間リンク）を、直した後の原稿で見る。
    点の無い記事は build.py が描かないのでこの門が当たらず、公開前の採点の直しで長さが中央値の帯に入った記事が、
    配信の時に初めて止まった（2026-12-25 ai-lab）。直す前から当たっていた理由は数えない（数字は比べない）"""
    import cross_links
    import scaled_guard
    p = ROOT / "articles" / f"{slug}.md"

    def issues():
        return {re.sub(r"\d[\d,.]*", "#", i): i for i in scaled_guard.check(slug) + cross_links.check(slug)}
    now = issues()
    if not now:
        return ""
    import build
    try:
        known = build.published_slugs()
    except SystemExit:               # 台帳が読めない回は、後のビルドが止めて「ビルドが通りません」になる
        return ""
    if known is None or slug in known:
        return ""
    after = p.read_bytes()
    try:
        p.write_text(before_text, encoding="utf-8", newline="")
        was = issues()
    finally:
        p.write_bytes(after)
    added = [v for k, v in now.items() if k not in was]
    return f"公開前の記事の門に当たります（{added[0][:80]}）" if added else ""


def check(slug, before, before_warns, snap=None, allowed="", terms=(), blocked_ok=None, numbers=True,
          kind="", kw_to=""):
    """直した結果を検算する。通らない理由を返す（空なら合格）。

    blocked_ok は直す前からビルドが止めていた行（BLOCKED の行の集まり）。渡したときは、その行は検算に数えない
    （公開前の採点で直している記事を、ほかの記事が先に止まっていても直せるようにする。2026-10-20 quality_loop）。
    渡さなければ今までどおり BLOCKED が1行でもあれば通さない"""
    if snap is not None:
        other = [c for c in changed_since(snap) if c != f"{slug}.md"]
    else:
        changed = [l[3:].strip() for l in
                   (sh(["git", "status", "--porcelain", "--", "articles"]).stdout or "").splitlines()]
        other = [c for c in changed if c != f"articles/{slug}.md"]
    if other:
        return f"別の記事まで変わっています: {', '.join(other[:3])}"

    try:
        title, kw, after = meta(slug)
    except FrontMatterError as e:
        return f"フロントマターが読めません（{e}）"
    _, kw0, _ = before
    ng_kw = kw_change_ng(kind, kw0, kw, kw_to)
    if ng_kw:
        return ng_kw
    # カテゴリが変わると URL と担当のサイトが変わる（転送の無い 404・別サイトへの配信）。指示で変えさせていない
    cat0, cat1 = _str(front_safe(before[2]).get("category")), _str(front(after).get("category"))
    if cat1 != cat0:
        return f"カテゴリが変わりました（{cat0} → {cat1}）"
    if not (TITLE_MIN <= len(title) <= TITLE_MAX):
        return f"タイトルが{len(title)}字（{TITLE_MIN}〜{TITLE_MAX}字）"
    if not title_covers_kw(title, kw):
        return f"タイトルに狙う語が入っていません（{kw}）"
    # 説明文はどの種類の直しでも変わりうる。字数は desc の種類だけが見ていて、題の直しが98字の説明文を
    # 公開した（2026-10-19 keiri-jimu-hojo-chigai）。変わったときだけ見る（元から外れている記事を巻き込まない）
    d1 = _desc_of(after)
    if d1 != _desc_of(before[2]) and not (100 <= len(d1) <= 160):
        return f"説明文が{len(d1)}字（100〜160字）"

    b = before[2]
    # 公開前の品質ループの直しは数字の検算をしない（2026-10-20 運用者「事実でない数字を防ぐ検算なしにして」。
    # 決定支援の90点に要る仮の計算例・判断の目安の数字まで戻していた）。ほかの種類の直しは今までどおり見る
    new_nums = new_fact_numbers(b, after, allowed) if numbers else {
        # 数字の検算を外した直しでも、金額だけは見る。仮の計算例に書いた月の金額が、AI集客ラボの料金の決まり
        # （外部委託の月額を数十万円より下に書かない）に当たった（2026-10-21 CI）
        k: v for k, v in new_fact_numbers(b, after, allowed).items() if re.search(r"円", k)}
    if new_nums:
        return f"本文に無かった数字が増えました: {dict(list(new_nums.items())[:4])}"
    lost = sources(b) - sources(after)
    if lost:
        return f"出典リンクが消えました: {list(lost)[:2]}"
    # 出典の URL を足すのは、どの種類の直しでも許さない（compete・serp・aisplit・early だけが見ていた。AI は存在しない
    # URL を作ることがある。2026-10-20 の点検）。許可した一次情報（allowed）にある URL だけは例外
    more = sources(after) - sources(b) - set(re.findall(r"https?://[^\s)）」\"'<>]+", allowed or ""))
    if more:
        return "出典のURLが増えました（記事にあった出典だけで書くこと）: " + str(sorted(more)[:2])

    worse = worse_warns(before_warns, warns(slug))
    if worse:
        return worse

    # --exclude-slug を必ず渡す。渡さないと、その記事自身が食い合い相手として
    # 数えられ、順位を持つ記事のリライトは100%差し戻される。
    # 実際 kw_guard は「狙う語が既存記事と完全一致: meo-algorithm-kouryaku」と
    # 自分自身を挙げて終了コード2を返していた（2026-09-22 に発見）
    r = sh([sys.executable, "scripts/kw_guard.py", kw, "--site",
            site_of(slug), "--title", title, "--exclude-slug", slug], timeout=600)
    if r.returncode:
        # 直す前の題でも同じ判定なら、食い合いは直しが作ったものではない（狙う語は変えていない）。
        # 「aio」のような広い語で別の記事が順位を持つだけで、AIO の記事の題の直しが全部戻っていた（2026-10-17）
        r0 = 0 if r.returncode == 3 else sh(
            [sys.executable, "scripts/kw_guard.py", kw, "--site", site_of(slug), "--title", before[0],
             "--exclude-slug", slug], timeout=600).returncode
        if r.returncode == 3 or r.returncode > r0:
            return guard_message(r.returncode)
        # 付け替えは語そのものを変える。直す前の題で同じ判定でも、食い合いはこの直しが作ったもの
        if kw != kw0 and r.returncode >= 2:
            return guard_message(r.returncode)

    if terms:
        # 「足した」と言いながら見出しが変わっていないものを通さない。
        # 本文にちりばめるだけの直し方では順位は動かない
        if not heads_cover_terms(re.findall(r"^#{2,4}\s*(.+)$", after, re.M), terms):
            return "狙った語が見出しに入っていません（" + "/".join(terms[:3]) + "）"
        if len(after) < len(b) * 0.98:
            return f"本文が減りました（{len(b)}→{len(after)}字）。足す直しのはずです"

    # 表示の決まり（当社の採択率・支援社数・作成代行）は build.py も見るが、build.py はコーポレート・補助金の記事を
    # 「他サイト」として検査の前に飛ばす。コーポレートの記事の書き直しが「当社は…22社を支援しました」を入れて
    # 取り込まれた（2026-11-20）。直す前から当たっていた文は数えない（直しが作ったものではない）
    import legal_claims
    new_legal = [h for h in legal_claims.find(after) if h not in legal_claims.find(b)]
    if new_legal:
        return f"表示の決まりに当たる文が増えました（{new_legal[0][0]}: {new_legal[0][1][:40]}）"
    ng_new = new_article_gate(slug, b)
    if ng_new:
        return ng_new

    r = sh([sys.executable, "scripts/build.py"], timeout=1800)
    stopped = [ln for ln in (r.stdout or "").splitlines() if "BLOCKED" in ln and ln not in (blocked_ok or ())]
    if r.returncode or stopped:
        return "ビルドが通りません" + (f"（{stopped[0][:80]}）" if stopped and blocked_ok is not None else "")
    return ""


def mechanically_fixable(new_warns):
    """増えた警告が、機械で分けられる長さの警告（長文・長い段落）だけか。

    書き直しで1文・1段落が伸びただけで、正しい書き直しまで戻していた。分け方は
    split_sentences / split_paragraphs が意味の壊れない形に限って決めているので任せられる。
    名前の欄だけで判定する（明細の欄に「長文」が出る別の警告を拾わない）"""
    def fixable(w):
        name = (w.split(" | ") + [""])[1]
        return ("長文" in name and "100字超" in name) or "段落が200字以内" in name
    return bool(new_warns) and all(fixable(w) for w in new_warns)


def fix_mechanical(slug, before_warns):
    """増えた警告が長さだけなら、その1本だけを分けて True を返す（他の記事は触らない）"""
    new = [w for w in warns(slug) if w not in before_warns]
    if not mechanically_fixable(new):
        return False
    sh([sys.executable, "scripts/split_sentences.py", "--only", slug, "--write"], timeout=300)
    sh([sys.executable, "scripts/split_paragraphs.py", slug, "--write"], timeout=300)
    return True


def site_of(slug):
    import sites as S
    t = (ROOT / "articles" / f"{slug}.md").read_text(encoding="utf-8-sig")
    # 本文の「category: …」の行や、2行目の category を拾わない（build.py と同じ読み方。2026-10-20 の点検）
    cat = _str(front(t).get("category"))
    return S.find_category_owner(cat) or "ai-lab"


def only_sites(items, spec):
    """spec（空白かカンマ区切りの社ID）の記事だけに絞る。空なら絞らない（全社）"""
    want = {s for s in re.split(r"[\s,]+", spec or "") if s}
    if not want:
        return items

    def owner(x):
        try:
            return x.get("site") or site_of(x["slug"])
        except OSError:
            return ""
    return [x for x in items if owner(x) in want]


def hub_rewrite_log(item, why):
    """管制塔の「リライトログ」に残す。手元の台帳（auto_fix.jsonl）だけだと、
    シートを見る人には直した記録が1件も見えなかった（4行しか無かった）"""
    m = re.search(r"(\d+(?:\.\d+)?)位", item.get("why", ""))
    # rank_up --effect が前後を比べる台帳にも残す。ここに無いと後順位が永遠に空欄のまま。
    # 手元の台帳なので管制塔の有無に関係なく残す（管制塔が無い回に記録ごと消えていた）
    if m:
        try:
            import rank_up
            log = rank_up.load_log()
            log[item["slug"]] = {"at": time.strftime("%Y-%m-%d"), "pos": float(m.group(1)),
                                 "site": item.get("site", ""), "by": "auto_rewrite"}
            rank_up.save_log(log)
        except Exception as e:
            print(f"     （順位の台帳への記録をスキップ: {str(e)[:60]}）")
    try:
        import hub_client
        if not hub_client.enabled():
            return
        hub_client.rewrite_log(item.get("site", ""), item["slug"],
                               reason=f"{item['kind']}: {item.get('why', '')[:60]}",
                               summary=why[:80], pos_before=(m.group(1) if m else ""))
    except Exception as e:
        print(f"     （管制塔への記録をスキップ: {str(e)[:60]}）")


LAST = {}      # slug → 直す前後のタイトル・説明文（rewrite_rollback が戻すのに使う）


def _desc_of(text):
    """フロントマターの説明文（build.py と同じ読み方。rewrite_rollback が戻すかを決めるのにも使う）"""
    return _str(front_safe(text).get("description"))


TITLE_LOCK_DAYS = 28   # rewrite_rollback.DAYS と同じ。この間に題を変えると効いたか判定できない


def body_changed(before, after):
    """前書き（--- で囲んだ設定）を除いた本文が変わったか（空白の違いは見ない）"""
    def body(t):
        m = re.match(r"^---\s*\n.*?\n---\s*\n(.*)$", t or "", re.S)
        return re.sub(r"\s+", " ", m.group(1) if m else (t or "")).strip()
    return body(before) != body(after)


def title_changes(log=None):
    """台帳から「タイトルを実際に変えた」記録を (slug, 日付) で返す"""
    out = []
    f = Path(log) if log else LOG
    for line in CP.read_lines(f):            # お客様の記事の行（置き場）も合わせる。見ないと判定期間中に題を変える
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not (d.get("ok") and d.get("before_title")):
            continue
        after = d.get("after_title")
        changed = (after != d["before_title"]) if after is not None \
            else (d.get("kind") == "title" and str(d.get("note", "")).startswith("直しました"))
        if changed:
            out.append((d.get("slug", ""), str(d.get("at", ""))[:10]))
    return out


def title_locked(slug, today=None, log=None):
    """判定期間中なら、その題を変えた日を返す（空なら変えてよい）。

    09-25 に auto_rewrite が変えた seikyusho-shougou-jidoka の題を 09-27 に手で変え直し、
    rewrite_rollback が効いたかを判定できなくなった（取り消して戻した）"""
    from datetime import date, timedelta
    today = today or date.today()
    since = str(today - timedelta(days=TITLE_LOCK_DAYS))
    hits = [at for s, at in title_changes(log) if s == slug and at >= since]
    return max(hits) if hits else ""


TAG = ""      # --tag。集中モード（focus-mode.yml）・浮いた枠（spare-slot）の直しを対照群と分けて測るための印。既定は付けない
SPARE_TAG = "spare-slot"


def keep_original(kind):
    """直す前の原稿を残す直しか（28日後に効かなければ rewrite_rollback が原稿ごと戻す）。
    本文を足す直し（compete・early・serp）と、浮いた枠の直しは全部残す（浮いた枠は毎日1本で、効かない直しを積み残さない）。
    狙う語の付け替え（retarget）も、28日で表示が出なければ原稿ごと戻す"""
    return kind in ("compete", "early", "serp", "retarget") or TAG == SPARE_TAG


def note(slug, kind, ok, why):
    rec = {"at": time.strftime("%Y-%m-%d %H:%M"),
           "by": "auto_rewrite", "slug": slug, "kind": kind,
           "ok": ok, "note": why, **LAST.pop(slug, {})}
    if TAG:
        rec["tag"] = TAG
    CP.append_jsonl(LOG, rec)               # お客様の記事の行（題・説明文・順位）は置き場へ


def recently_touched(days, log=None, today=None):
    """直近 days 日に auto_rewrite が手を付けた記事（直した・検算で戻した）。

    集中モードは週次の上に乗るので、週次（月曜）が直した記事を水曜にまた直すと、
    どちらが効いたか測れず、28日の判定（rewrite_rollback）も混ざる。戻した記事も外すのは、
    同じ理由でまた戻る書き直しに時間を使わないため"""
    from datetime import date, timedelta
    if days <= 0:
        return set()
    f = Path(log) if log else LOG
    since = str((today or date.today()) - timedelta(days=days))
    out = set()
    for line in CP.read_lines(f):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("by") == "auto_rewrite" and str(d.get("at", ""))[:10] >= since:
            out.add(d.get("slug", ""))
    return out


def pick_slugs(items, slugs, kind):
    """運用者が選んだ記事だけにする。候補の一覧に無い記事は、材料の要らない種類（title・question・fresh）なら作る。
    stuck・desc などは材料（上位の見出し・流入語）が要るので、候補に出ていなければ飛ばす"""
    want = [s.strip() for s in slugs.split(",") if s.strip()]
    have = {x["slug"]: x for x in items if x["slug"] in want}
    out = []
    for s in want:
        if s in have:
            out.append(have[s])
        elif kind in ("title", "question", "fresh") and (ROOT / "articles" / f"{s}.md").is_file():
            out.append({"kind": kind, "slug": s, "site": site_of(s), "why": "運用者が選んだ記事（GSC で見て直す）"})
        elif kind == "aiwriting" and (ROOT / "articles" / f"{s}.md").is_file():
            import ai_writing as AW
            it = AW.item_for(s)
            if it:
                out.append(it)
            else:
                print(f"  {shown(s)}: AIっぽい言い回しの指摘がありません")
        elif kind == "stuck" and (ROOT / "articles" / f"{s}.md").is_file() and cooccur_item(s):
            # 候補に出ていない記事も、上位・AIの出典の見出しにあって自記事に無い語をその場で調べて直す（無料）
            out.append(cooccur_item(s))
        else:
            print(f"  {s}: 種類 {kind or '（指定なし）'} の材料が無いので飛ばします")
    return out


def build_prompt(item):
    """書き直しの指示と、増えてよい数字（allowed）。記事の今の状態には依存しない（並列で先に作れる）"""
    slug, kind = item["slug"], item["kind"]
    allowed = ""
    what = WHAT[kind]
    if kind == "aio":
        import facts as F
        _, fs = F.load_for(item.get("site") or site_of(slug))
        allowed = "\n".join(f"- {f.get('claim', '')}" for f in fs if f.get("claim"))
        what = what.format(facts=allowed or "（登録された一次情報がありません。数字は足さないでください）")
    if kind == "quality":
        import facts as F
        _, fs = F.load_for(item.get("site") or site_of(slug))
        # 記事ごとの調査（subsidy_survey など）は呼び出し側が extra_facts で渡す
        fs = list(fs) + list(item.get("extra_facts") or [])
        allowed = "\n".join(f"- {f.get('claim', '')}" for f in fs if f.get("claim"))
        what = what.format(weak=item.get("why", "")[:1500],
                           facts=allowed or "（登録された一次情報がありません。数字は足さないでください）")
    if kind == "quality_loop":
        # 材料（一次情報・体験・調べ）と、増えてよい数字・URL（一次情報の文と出典・体験の文）は quality_loop が1か所で決める
        import quality_loop as QL
        allowed, mats = QL.materials(item.get("site") or site_of(slug), slug)
        what = what.format(weak=str(item.get("weak") or item.get("why", ""))[:3000], **mats)
    if kind == "aisplit":
        allowed = "\n".join(item["claims"])
        what = what.format(claims="\n".join(f"「{c}」" for c in item["claims"][:1]))
    if kind == "split":
        what = what.format(other_title=item["other_title"], other_url=item["other_url"],
                           shared="」「".join(item["shared"][:3]))
    if kind == "desc":
        what = what.format(queries="\n".join(f"- {q}" for q in item.get("queries") or []))
    if kind == "stock":
        what = what.format(phrases="\n".join(f"- {s}" for s in item.get("phrases") or []))
    if kind == "aiwriting":
        import ai_writing as AW
        what = what.format(hits=AW.hits_text(item.get("hits") or []))
    if kind == "title":
        # 自社のGSCで実測した「効いた型」を渡す（通説ではなく、このサイトの数字で決める）
        try:
            import title_patterns as TPn
            b = TPn.brief()
            if b:
                what += "\n実測（自社GSC・1〜20位）で分かっているタイトルの型:\n" + b
        except Exception:
            pass
    if kind == "stuck":
        # 上位・引用元の記事が扱っていて、この記事に無い語（cooccur が週次で書く。お客様の社は private の置き場）
        import client_private as CP
        cp = CP.find_file(f"data/cooccur/{slug}.json")
        if cp.is_file():
            try:
                miss = json.loads(cp.read_text(encoding="utf-8")).get("missing") or []
                if miss:
                    what += ("\n上位・引用元の記事の見出しにあって、この記事に無い語（扱う価値があるか判断して、"
                             "主題に含まれるものだけ節を足す）:\n" + "／".join(miss[:10]))
            except Exception:
                pass
    if kind == "compete":
        gap = item["gap"]
        names = {"questions": "競合が答えていて、この記事が扱っていない問い", "table": "表",
                 "fresh": "更新日", "primary": "自社で集計した数字（一次データ）", "length": "文字数（参考。長さは成果を分けない）"}
        lines = []
        for dd in gap.get("diffs") or []:
            det = dd.get("detail")
            det = "／".join(det) if isinstance(det, list) else str(det)
            lines.append(f"- {names.get(dd['type'], dd['type'])}: {det}")
        allowed = "\n".join(f"- {c}" for c in gap.get("facts") or [])
        what = what.format(kw=gap.get("kw", ""), diffs="\n".join(lines),
                           facts=allowed or "（登録された一次情報がありません。数字は足さないでください）")
    if kind == "serp":
        what = what.format(pos=item.get("pos", ""), kw=item.get("kw") or meta(slug)[1])
    if kind in ("stuck", "compete", "serp"):
        # 狙う語の上位ページの見出しの並び・共起語・実際の質問（kw_plan がラッコで取り data/kw_serp に残す。
        # お客様の社の分は private の置き場から CI のキャッシュで戻る）。format の後に足す（見出しに波括弧があっても崩さない）。
        # 数字は足させない（検算はそのまま）
        try:
            import kw_serp
            what += kw_serp.rewrite_brief(slug)
        except Exception:
            pass
    if kind == "early":
        locked = title_locked(slug)
        rule = ("変えない（{0} に変えた題の判定期間中）".format(locked) if locked else
                "狙う語（keyword）を残したまま、その語が自然に入るなら最小限の言い換えで入れる。"
                "入らなければ変えない。全面的に書き換えない。15〜45字")
        what = what.format(age=item.get("age", ""), query=item["query"], pos=f"{item['pos']:.1f}",
                           imp=item["imp"], title_rule=rule)
    if kind == "retarget":
        what = what.format(kw=item["kw"], age=item.get("age", 60))
    if kind == "fresh":
        # 年月の更新だけを許す。今日の「YYYY年」「M月」「D日」だけを「増えた数字」に数えない
        t = time.localtime()
        ym = f"{t.tm_year}年{t.tm_mon}月"
        what = what.format(ym=ym)
        allowed = date_tokens(t.tm_year, t.tm_mon, t.tm_mday)
    prompt = PROMPT.format(slug=slug, why=item["why"], what=what)
    if kind == "retarget":
        prompt = prompt.replace("- フロントマターの keyword・category は変えない。",
                                "- フロントマターの category は変えない。keyword は上の1のとおり付け替える。")
    return prompt, allowed


def draft_quota(n, workers, budget_min, per_min):
    """先に下書きさせる本数。下書きは予算の計測より前に走るので、全件を書かせると
    当てる段階で予算が尽きて0本で終わる。予算に収まる回数（最低1回・最大2回）分だけ書かせる"""
    if not budget_min:
        return n
    rounds = max(1, min(2, budget_min // per_min))
    return min(n, max(1, workers) * rounds)


def map_each(fn, items, workers):
    """1本ずつ例外を受け止めて並列に回す。ex.map をそのまま list にすると、
    1本の TimeoutExpired で他の本の結果まで全部失う"""
    from concurrent.futures import ThreadPoolExecutor

    def safe(x):
        try:
            return fn(x)
        except Exception as e:  # noqa: BLE001  1本の失敗で他の下書きを捨てない
            print(f"  下書きに失敗: {type(e).__name__} {str(e)[:60]}", file=sys.stderr)
            return None
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        return list(ex.map(safe, items))


def draft_one(item, prompt):
    """その1本の原稿の写し（一時フォルダ）で AI に書かせる。返すのは (書いた後の中身, claude の結果)。
    書けるのはその1本だけ（claude_args）。作業場所の原稿は変えない"""
    slug = item["slug"]
    text = (ROOT / "articles" / f"{slug}.md").read_text(encoding="utf-8-sig")
    texts, r = in_copy({slug: text}, lambda tmp: sh(claude_args([slug]), timeout=1800, stdin_text=prompt, cwd=tmp))
    return texts[slug], r


# 並列の下書きを新しく始めてよいのは、予算（--budget-min）のこの割合まで。残りは書いた下書きを当てて検算する時間
DRAFT_SHARE = 0.75
# 書き終えた下書きを当てるのも、予算のこの倍までで止める（下書きを全部同時に書かせるので、前の「3本だけ先に書く」より
# 当てる本数が多い。1本ごとにビルドが走り、予算を大きく超えうる。2026-11-18 の見直し）
OVERRUN = 1.5


def draft_all(items, workers, deadline=None):
    """各記事の書き直し案を、記事のコピー（一時フォルダ）で同時に書かせる。

    1本の書き直しのほぼ全部は AI の応答待ち。指示は「この1ファイルだけを直す」なので、コピーの上で
    書かせても中身は同じになる。当てて検算するのは呼び出し側（run_one(edited=…)）で1本ずつ行う。
    検算で使う直す前・後の採点も、ここで同時に済ませる（prescore）。
    deadline（時刻）を過ぎたら新しい下書きは始めない（None を返す。呼び出し側が予算を見て1本ずつ書かせるか止める）。
    指示は先に全部作る（指示を作る道具が data/ を書いても、AI の見張り（guarded）に数えない）。
    作業場所が変わっていれば全部戻して Escaped"""
    def job(it):
        # 1本の指示づくりの失敗（候補の項目の欠けなど）で、ほかの下書きまで止めない。その1本は書かずに None
        # （呼び出し側が1本ずつ書かせ、run_one が理由を残す）
        if not (ROOT / "articles" / f"{it['slug']}.md").is_file():
            return None
        try:
            return it, build_prompt(it)[0]
        except Exception as e:  # noqa: BLE001
            print(f"  下書きの指示を作れませんでした（{type(e).__name__}。1本ずつに回します）", file=sys.stderr)
            return None
    jobs = [job(it) for it in items]

    def work(j):
        if not j or (deadline and time.time() > deadline):
            return None
        it, prompt = j
        # 検算（score_gate）が採点する直す前の中身と同じ読み方（バイト列をそのまま。改行を変えない）
        before = (ROOT / "articles" / f"{it['slug']}.md").read_bytes().decode("utf-8-sig", errors="replace")
        text = draft_one(it, prompt)[0]
        prescore(it, before, text)
        return text
    return guarded(lambda: map_each(work, jobs, workers))


def run_one(item, write, edited=None):
    slug, kind = item["slug"], item["kind"]
    p = ROOT / "articles" / f"{slug}.md"
    if not p.is_file():
        return False, "記事がありません"
    import noindex
    if noindex.hidden_text(p.read_text(encoding="utf-8-sig", errors="replace")):
        return False, "検索から外した記事（noindex）なので直しません"
    if write:
        import shutil
        if not (shutil.which("claude") or shutil.which("claude.cmd")):
            return False, "claude が見つかりません（npm install -g @anthropic-ai/claude-code）"
    if not write:
        return True, "（確認のみ）"
    if kind in ("title", "desc") and title_locked(slug):
        # desc も見送る（28日後に題を戻すとき、説明文も題と一緒に戻すため。2026-10-20 の点検）
        return False, f"{title_locked(slug)} に変えたタイトルの判定期間中のため見送ります"

    # 戻すときは HEAD ではなくこの時点の中身へ。同じ週次で先に当てた未コミットの直しを消さない
    orig = originals()
    try:
        return _apply_one(item, edited, orig)
    except BaseException as e:
        # AI・検算・ビルドの時間切れ（TimeoutExpired）や途中の例外で、書きかけの記事が残って commit・配信されていた
        # （2026-10-20 の点検）。どこで止まっても、この時点の中身へ戻してから差し戻しとして記録する
        LAST.pop(slug, None)
        revert_since(orig)
        rebuild_quietly()
        if not isinstance(e, Exception):
            raise
        return False, f"途中で止まりました（{type(e).__name__}）。直す前の中身へ戻しました"


def _apply_one(item, edited, orig):
    """run_one の本体（AI に直させ、検算し、通らなければ orig へ戻す）。例外は run_one が受けて orig へ戻す"""
    slug, kind = item["slug"], item["kind"]
    p = ROOT / "articles" / f"{slug}.md"
    raw = orig[f"{slug}.md"]
    try:
        before = meta(slug)
    except FrontMatterError as e:
        return False, f"直す前のフロントマターが読めません（{e}）"
    before_warns, snap = warns(slug), snapshot()
    prompt, allowed = build_prompt(item)
    if edited is None:
        # 並列の下書き（draft_all）と同じく、その1本の写し（一時フォルダ）で書かせ、書けるのもその1本だけにする。
        # 作業場所で書かせていたので、外の文章に仕込まれた指示でほかの記事・道具も書き換えられた（2026-10-20 の点検）。
        # 作業場所が変わっていれば guarded が全部戻す
        try:
            edited, r = guarded(lambda: draft_one(item, prompt))
        except Escaped as e:
            return False, f"別の記事まで変わっています（AI の作業場所の外が変わったため全部戻しました）: {e}"
    else:
        r = subprocess.CompletedProcess([], 0, "", "")
    # 当てた後の検算は、並列の下書きのときも1本ずつのときも同じ
    if edited != before[2]:
        p.write_text(edited, encoding="utf-8", newline="")
    if p.read_text(encoding="utf-8-sig") == before[2] and changed_since(snap):
        # 対象は変えずにほかの記事だけ変えた回も、ほかの記事を戻す（そのまま commit・配信されていた）
        revert_since(orig)
        return False, "直す記事は変わらず、ほかの記事だけが変わったため戻しました"
    if r.returncode and not p.read_text(encoding="utf-8-sig") != before[2]:
        # 上限の知らせは標準出力に出る。stderr だけを見て「（）」と理由の無い記録が残っていた（2026-10-29・30）
        from claude_usage import limit_hit
        why = limit_hit((r.stdout or "") + "\n" + (r.stderr or "")) or (r.stderr or "")[:60]
        return False, f"claude が動きませんでした（{why}）"

    if p.read_text(encoding="utf-8-sig") == before[2]:
        return True, "変更なし（直す必要なしと判断）"

    if kind == "fresh" and body_changed(before[2], p.read_text(encoding="utf-8-sig")):
        # 鮮度を更新した記事は dateModified も動かす（検算の前に書き、ビルドまで通す）。
        # 本文が同じで題・説明だけ変わった回は動かさない（鮮度の偽装になる。自社3サイトは build.py が戻すが、
        # 別リポジトリの社（cc335c6c4 など）は publish.py が modified をそのまま渡すため、ここで止める。2026-11-15）
        t = p.read_text(encoding="utf-8-sig")
        today = time.strftime("%Y-%m-%d")
        t2 = re.sub(r"^modified:.*$", f"modified: {today}", t, count=1, flags=re.M) if re.search(r"^modified:", t, re.M) \
            else re.sub(r"^(date:.*)$", rf"\1\nmodified: {today}", t, count=1, flags=re.M)
        if t2 != t:
            p.write_text(t2, encoding="utf-8", newline="")

    nums = kind != "quality_loop"
    kw_to = item.get("kw", "") if kind == "retarget" else ""
    ng = check(slug, before, before_warns, snap, allowed,
               item.get("terms") or (), item.get("blocked_ok"), numbers=nums, kind=kind, kw_to=kw_to)
    if ng.startswith("警告が増えました") and fix_mechanical(slug, before_warns):
        # 長さの警告は分ける道具が決まった形で直せる。他の検算は1つも緩めず、もう1回だけ通す
        ng = check(slug, before, before_warns, snap, allowed,
                   item.get("terms") or (), item.get("blocked_ok"), numbers=nums, kind=kind, kw_to=kw_to)
    if ng.startswith("警告が増えました") and kind == "quality_loop":
        # FAQ の字数・分けられない長い文に外れただけで、点の上がる直し全体を捨てていた（2026-10-21 の CI で戻しの約6割）。
        # 外れた検査だけを名指しして1回だけ直させ、同じ検算をもう一度通す（検算は1つも緩めない）
        new = [w for w in warns(slug) if w not in before_warns]
        fix = (f"articles/{slug}.md の、機械の検査に外れた箇所だけを直してください。"
               "ほかの文・数字・見出し・フロントマターの他の項目は変えないこと。\n外れた検査:\n"
               + "\n".join(f"- {w[:300]}" for w in new[:6])
               + "\n直し方: FAQ の答えは40〜60字にし、フロントマターと本文の答えを同じ文にそろえる。"
                 "FAQ の答えの数字に本文と同じ条件（母数・期間・含むもの）が無いと言われたら、条件を短く添えるか、"
                 "字数に収まらなければ FAQ の答えから数字を外す（本文には残す）。"
                 "100字を超える文は、数字・出典を変えずに2文に分ける。70字を超える文も意味の切れ目で分ける。"
                 "1段落は150字以内。\n")
        try:
            edited2, _ = guarded(lambda: draft_one(item, fix))
        except Escaped as e:
            revert_since(orig)
            return False, f"別の記事まで変わっています（AI の作業場所の外が変わったため全部戻しました）: {e}"
        if edited2 != p.read_text(encoding="utf-8-sig"):
            p.write_text(edited2, encoding="utf-8", newline="")
            ng = check(slug, before, before_warns, snap, allowed,
                       item.get("terms") or (), item.get("blocked_ok"), numbers=nums, kind=kind, kw_to=kw_to)
    if not ng and kind == "aisplit":
        after_now = p.read_text(encoding="utf-8-sig")
        if item["claims"][0] not in after_now:
            ng = "調査の文がそのまま入っていません（言い換えると調査の数字と食い違う）"
        elif ext_links(after_now) - ext_links(before[2]):
            ng = "出典のURLが増えました（記事にあった出典だけで答えること）: " + str(sorted(ext_links(after_now) - ext_links(before[2]))[:2])
    if not ng and kind == "desc":
        # 説明文だけの直し。本文・タイトルが1文字でも変わっていたら通さない
        strip = lambda t: re.sub(r"^description:.*$", "", t, count=1, flags=re.M)
        after_now = p.read_text(encoding="utf-8-sig")
        d = _desc_of(after_now)
        if strip(after_now) != strip(before[2]):
            ng = "説明文以外が変わりました"
        elif not (100 <= len(d) <= 160):
            ng = f"説明文が{len(d)}字（100〜160字）"
        elif item.get("queries") and not any(w in d[:40].lower() for w in re.split(r"[\s　]+", item["queries"][0].lower()) if len(w) >= 2):
            ng = "流入語が説明文の先頭に入っていません"
        if ng:
            revert_since(orig)
            sh([sys.executable, "scripts/build.py"], timeout=1800)
            return False, ng
    if not ng and kind == "question":
        # 見出しの本数と順番が変わったら通さない（質問形にする直しは言い換えだけ）
        h_before = re.findall(r"^##\s+", before[2], re.M)
        after_now = p.read_text(encoding="utf-8-sig")
        h_after = re.findall(r"^##\s+(.+)$", after_now, re.M)
        if len(h_before) != len(h_after):
            ng = f"H2の本数が変わりました（{len(h_before)}→{len(h_after)}）"
        elif not any(re.search(r"[?？]", h) for h in h_after):
            ng = "質問形の見出しが1本も入りませんでした"
        if ng:
            revert_since(orig)
            sh([sys.executable, "scripts/build.py"], timeout=1800)
            return False, ng
    if not ng and kind == "stock":
        # 決まり文句が残っていない・見出しの本数が同じ・本文が5%を超えて減っていない（文を直す・削るだけの直し）
        import originality
        after_now = p.read_text(encoding="utf-8-sig")
        left = originality.stock_phrases(after_now.split("---", 2)[-1], item.get("site"))
        if left:
            ng = f"決まり文句が残っています: 「{left[0][1]}」"
        elif len(re.findall(r"^##\s+", after_now, re.M)) != len(re.findall(r"^##\s+", before[2], re.M)):
            ng = "見出しの本数が変わりました"
        elif len(after_now) < len(before[2]) * 0.95:
            ng = f"本文が減りすぎました（{len(before[2])}→{len(after_now)}字）"
    if not ng and kind == "split":
        # 共通の語がまだタイトルの前半にそろって残っていれば、付け分けになっていない
        t_now = meta(slug)[0]
        toks = [w for w in re.split(r"[\s　]+", item["shared"][0].lower()) if w]
        if toks and all(w in t_now[:max(len(t_now) // 2, 1)].lower() for w in toks):
            ng = f"共通の語「{item['shared'][0]}」がタイトルの前半に残っています"
    if not ng and kind == "quality_loop":
        ng = quality_guard(before[2], p.read_text(encoding="utf-8-sig"))
    if not ng and kind == "aiwriting":
        # 指摘の文だけを直したか・指摘が減ったか・引用とフロントマターを変えていないか（ai_writing.rewrite_guard）
        import ai_writing as AW
        ng = AW.rewrite_guard(before[2], p.read_text(encoding="utf-8-sig"), item.get("hits") or [],
                              int(item.get("count") or len(item.get("hits") or [])))
    if not ng and kind == "compete":
        ng = compete_guard(before[2], p.read_text(encoding="utf-8-sig"), before[0], meta(slug)[0], item["gap"])
    if not ng and kind == "early":
        ng = early_guard(before[2], p.read_text(encoding="utf-8-sig"), before[0], meta(slug)[0], item)
    if not ng and kind == "serp":
        ng = serp_guard(before[2], p.read_text(encoding="utf-8-sig"), before[0], meta(slug)[0], serp_heads(slug))
    if not ng and kind == "stuck":
        # stuck の指示にも上位ページの見出しが入る（kw_serp）。写していれば通さない
        cp = copied_heads(before[2], p.read_text(encoding="utf-8-sig"), serp_heads(slug))
        if cp:
            ng = "上位ページの見出しをそのまま写しています: " + " / ".join(cp[:2])
    if not ng and meta(slug)[0] != before[0]:
        lk = title_locked(slug)
        if lk:
            ng = f"{lk} に変えたタイトルの判定期間（{TITLE_LOCK_DAYS}日）中です"
    after_text = p.read_text(encoding="utf-8-sig")
    gated = None
    if not ng and score_gated(kind) and after_text != raw.decode("utf-8-sig", errors="replace"):
        good, why, gated = score_gate(slug, raw.decode("utf-8-sig", errors="replace"), after_text,
                                      slack=WORDING_SLACK if kind == "aiwriting" else 0)
        if not good:
            ng = why
    LAST[slug] = {"before_title": before[0], "before_description": _desc_of(before[2]),
                  "after_title": _str(front_safe(after_text).get("title")), "after_description": _desc_of(after_text)}
    if ng:
        # 対象の1本だけでなく、AI が触ったほかの記事も戻す（check の「別の記事まで変わっています」）
        revert_since(orig)
        sh([sys.executable, "scripts/build.py"], timeout=1800)
        return False, ng
    if keep_original(kind):
        LAST[slug].update(keep_before(slug, raw, p.read_bytes()))
    if kind == "early":
        LAST[slug].update({"query": item["query"], "pos_before": item["pos"], "imp_before": item["imp"]})
    if kind == "retarget":
        LAST[slug].update({"kw_before": before[1], "kw_after": kw_to})
    if gated:
        # 公開の基準を満たした点だけ原稿に書く。届かない点を書くと build.py が記事を外す（公開中の記事を消さない）
        if gated["ok"]:
            write_score(slug, gated)
            rebuild_quietly()
        LAST[slug].update({"score_after": gated["total"], "score_after_ok": gated["ok"]})
        return True, f"直しました（{before[0][:24]}… → {meta(slug)[0][:24]}…・{gated['total']}点）"
    return True, f"直しました（{before[0][:24]}… → {meta(slug)[0][:24]}…）"


def selftest():
    """検算が本当に効くかを、本番の記事で確かめる。

    claude を呼ばずに、こちらで「やってはいけない書き換え」を当てて、
    検算が止めるかを見る。止まらなければ、その穴から壊れた記事が通る。
    最後は必ず元のバイト列に戻す。
    """
    import auto_improve  # 対象の取り方まで含めて試す
    wrong = false_alarms()
    for name in wrong:
        print(f"  NG  通すべき書き換えを差し戻します: {name}")
    if wrong:
        return 1
    items = targets()
    if not items:
        print("  対象がないため、記事を1本選んで試します")
        items = [{"kind": "title", "slug": sorted(
            p.stem for p in (ROOT / "articles").glob("*.md"))[0], "why": "自己診断"}]
    # 手を付ける前から検算に落ちる記事を選ぶと、何を当てても同じ理由で止まり、
    # 「6/6を止めた」と出ても何も試していないことになる。実際 ai-kantan-shukyaku は
    # タイトルに狙う語が無いため、5件が同じ理由で止まっていた（2026-09-23）
    slug = ""
    # git status と比べると、先に走った工程の未コミットの記事で全件が落ちる
    snap0 = snapshot()
    # ほかの記事が先に止まっている行（BLOCKED）は数えない。数えると、新しい記事が1本止まっただけで全件が
    # 「ビルドが通りません」になり、検算が効くかを試せなかった（2026-12-25）
    pre = blocked_lines()
    # 直す候補の先頭が全部落ちる週がある（2026-10-16: AI Overview と AIO を同じ語とみなした後、AIO の記事どうしの
    # 食い合いが見えて8本とも落ち、浮いた枠の書き直しが止まった）。診断はどれか1本で検算が効くかを見れば足りるので、
    # 候補が尽きたらほかの記事からも探す（時間をかけすぎないよう、合わせて20本まで）
    names = [it["slug"] for it in items[:8]]
    names += [p.stem for p in sorted((ROOT / "articles").glob("*.md")) if p.stem not in names]
    for s in names[:20]:
        if not (ROOT / "articles" / f"{s}.md").is_file():
            continue
        why = check(s, meta(s), warns(s), snap0, blocked_ok=pre)
        if not why:
            slug = s
            break
        # 落ちた理由を出す（CI で全件が落ちたとき、理由が無いと原因を追えなかった）
        PS = __import__("private_store")
        # 理由に別の記事の slug・題が入ることがある。お客様の記事の回は理由を伏せる
        told = why[:80] if PS.shown(s) == s else "理由はお客様の記事のため伏せます"
        print(f"  --  {PS.shown(s)}: 直す前から検算に落ちるため、診断には使いません（{told}）")
    if not slug:
        print("  NG  検算を試せる記事がありません（全件が手つかずで落ちます）")
        return 1
    p = ROOT / "articles" / f"{slug}.md"
    # BOM・改行コードまでそのまま戻す（読み直した文字列で書くと差分が残る）
    orig = p.read_bytes()
    before, before_warns, snap = meta(slug), warns(slug), snapshot()
    title, kw, body = before
    print(f"  診断に使う記事: {slug}" + chr(10))

    # やってはいけない書き換えを、1つずつ当てる
    cases = [
        ("無かった数字を書く", body.replace("。", "。前年比12.7%増です。", 1)),
        ("出典リンクを消す",
         re.sub(r'<a href="https?://[^"]+"[^>]*>(.*?)</a>', r"\1", body, count=1)),
        ("狙う語を変える", body.replace(f"keyword: {kw}", "keyword: 別の語", 1)),
        ("タイトルを短くしすぎる",
         body.replace(f"title: {title}", "title: 短い", 1)),
        # 2026-10-20 の点検で足した検算（出典の URL を作る・狙う語を2行に書く・単位を変えて数字を作る）
        ("出典のURLを足す", body.replace("。", "。[出典](https://zz.example/source)", 1)),
        ("狙う語を2行に書く", re.sub(r"^(keyword:.*)$", r"\1\nkeyword: 別の語", body, count=1, flags=re.M)),
    ]
    num = next((m for m in _TOK.finditer(_clean_for_numbers(body.split("---", 2)[-1]))
                if re.fullmatch(r"\d+", m.group("num")) and m.group("unit") == "円" and not m.group("pre")), None)
    wrong = body.replace(num.group(0), num.group("num") + "億円", 1) if num else body
    if new_fact_numbers(body, wrong):
        cases.append(("金額の桁を変える（円→億円）", wrong))
    # stuck 種別の検算は terms を渡したときだけ効く。別に試す
    stuck_cases = [
        ("語を本文にちりばめるだけ（見出しに入れない）",
         body + chr(10) + "この記事は接骨院にも当てはまります。" + chr(10), ("接骨院",)),
        ("見出しに入れたが本文を削る",
         body[:len(body) // 2] + chr(10) + "## 接骨院の場合" + chr(10), ("接骨院",)),
    ]
    ok = 0
    try:
        for name, broken, terms in stuck_cases:
            p.write_text(broken, encoding="utf-8", newline="")
            ng = check(slug, before, before_warns, snap, "", terms, blocked_ok=pre)
            print(f"  {'OK' if ng else 'NG'}  {name}: "
                  + (f"止めた（{ng[:44]}）" if ng else "素通りしました"))
            ok += bool(ng)
            p.write_bytes(orig)
        for name, broken in cases:
            if broken == body:
                print(f"  --  {name}: この記事では試せません")
                continue
            p.write_text(broken, encoding="utf-8", newline="")
            ng = check(slug, before, before_warns, snap, blocked_ok=pre)
            print(f"  {'OK' if ng else 'NG'}  {name}: "
                  + (f"止めた（{ng[:44]}）" if ng else "素通りしました"))
            ok += bool(ng)
            p.write_bytes(orig)
    finally:
        p.write_bytes(orig)
        sh([sys.executable, "scripts/build.py"], timeout=1800)
    total = len(cases) + len(stuck_cases)
    print(f"\n  {ok}/{total} を止めました（記事は元に戻しました）")
    return 0 if ok == total else 1


def parse_kinds(spec, limit):
    """--kind の「question:2,early:2,stock:3」→ [(種類, 本数)]。本数の無い種類は limit。1つだけなら [(spec, limit)]"""
    out = []
    for part in [p.strip() for p in str(spec or "").split(",") if p.strip()] or [""]:
        k, _, n = part.partition(":")
        out.append((k.strip(), int(n) if n.strip() else limit))
    return out


def pick_items(a, kind, limit):
    """1つの種類の候補（社・名指し・noindex・守る記事・判定期間中の題・直近に触った記事を外した後）。
    動かせない種類（textlint の無い aiwriting）は None"""
    import strategy_pause as SP
    if SP.paused(kind) and not getattr(a, "slugs", ""):
        # 対照群と比べて効きが出ない種類は4週休む（運用者が記事を名指ししたときは当てる。2026-11-23 運用者の決定）
        print(f"  {kind}: 効きが出ないため休止中です（{(SP.load().get(kind) or {}).get('until', '')} まで）")
        return []
    if kind == "fresh":
        items = fresh_items(max(limit, 4))
    elif kind == "question":
        items = question_items(max(limit, 4))
    elif kind == "stock":
        # 記事を名指しした直し（--slugs）は、多い順の上位に入らない記事も選べるよう全部から探す
        items = stock_items(10 ** 6 if a.slugs else max(limit, 3))
    elif kind == "desc":
        items = desc_items(max(limit, 4))
    elif kind == "aiwriting":
        # 名指し（--slugs）は pick_slugs がその記事を検査する。全部を検査しない
        import ai_writing as AW
        if not AW.available():
            print("要対応: AIっぽい言い回しの直しを動かせません（textlint が入っていません。npm ci --prefix automation/textlint）")
            return None
        items = [] if a.slugs else AW.items(AW._sites(a.sites))
    elif kind == "aisplit":
        items = aisplit_items(max(limit, 2))
    elif kind == "split":
        items = split_items(max(limit, 4))
    elif kind == "compete":
        items = compete_items(max(limit, 2))
    elif kind == "early":
        items = early_items(max(limit, 2))
    elif kind == "spare":
        items = spare_items()
    elif kind == "serp":
        items = serp_items()
    else:
        items = [x for x in targets() if not kind or x["kind"] == kind]
    items = only_sites(items, a.sites)
    if a.slugs:
        items = pick_slugs(items, a.slugs, kind)
    if a.main_only:
        items = only_main(items)
    # 検索から外した記事（noindex）は書き直さない（本数の枠と下書きの時間を使わせない）
    import noindex
    items = noindex.drop(items)
    if not a.slugs:
        # 伸びている記事には何も当てず、読まれている記事には題・構成を変える直しを当てない（運用者の名指しは除く。2026-10-22）
        import article_health
        items = article_health.drop_protected(items, kind)
    items = stock_first(items)
    items = buyer_first(items)
    if a.buyer_only:
        items = [x for x in items if is_buyer(x["slug"])]
    # 判定期間中の題は run_one が必ず見送る。先に外さないと、本数の枠と下書きの時間をそれに使う
    # （--skip-recent のときだけ外していたので、週次では10/15〜11/17 の題の戻し46件のうち41件がこれだった）
    locked = [x["slug"] for x in items if x["kind"] in ("title", "desc") and title_locked(x["slug"])]
    if locked:
        items = [x for x in items if not (x["kind"] in ("title", "desc") and x["slug"] in locked)]
        print(f"  題の判定期間中の{len(locked)}本は直しません: {', '.join(shown(s) for s in locked[:6])}")
    if a.skip_recent:
        busy = recently_touched(a.skip_recent)
        held = [x["slug"] for x in items if x["slug"] in busy]
        items = [x for x in items if x["slug"] not in busy]
        if held:
            print(f"  直近{a.skip_recent}日に手を付けた{len(held)}本を外しました: {', '.join(shown(s) for s in held[:6])}")
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--limit", type=int, default=3, help="1回に直す本数")
    ap.add_argument("--parallel", type=int, default=0, help="書き直し案を同時に書かせる本数（検算は1本ずつ）")
    # 1本あたり最大30分かかる。本数だけ増やすとCIの時間上限で途中終了し、
    # 直した分がcommitされずに捨てられる。残り時間を見て、次を始めない
    ap.add_argument("--budget-min", type=int, default=0,
                    help="この分数を超えたら、次の記事に着手しない（0=無制限）")
    ap.add_argument("--selftest", action="store_true",
                    help="検算が効くかを本番の記事で確かめる（claudeは呼ばない）")
    ap.add_argument("--kind", default="",
                    help="種別を絞る（fresh は鮮度更新だけを回す。spare は浮いた枠の順: serp → stuck → compete → 無料の調べ（cooccur）。補充は --main-only のときだけ）。"
                         "「question:2,early:2,stock:3」のように並べると、種類ごとの本数で1回に集めて同時に下書きする")
    ap.add_argument("--skip-recent", type=int, default=0,
                    help="直近この日数に auto_rewrite が手を付けた記事を外す（0=外さない。集中モード・浮いた枠が使う）")
    ap.add_argument("--tag", default="", help="台帳に残す印（集中モード・浮いた枠の直しを対照群と分けるため）")
    ap.add_argument("--sites", default="",
                    help="この社の記事だけを直す（空白かカンマ区切り。空=全社。集中モードが focus_report --sites を渡す）")
    ap.add_argument("--slugs", default="",
                    help="この記事だけを直す（カンマ区切り。運用者が選んだ記事に --kind の直しを当てる。候補に無ければ作る）")
    ap.add_argument("--buyer-only", action="store_true",
                    help="買い手の語（頼む先を探す・比べる・値段を知る）を狙う記事だけを直す")
    ap.add_argument("--main-only", action="store_true",
                    help="その社の主力の語（kw_plan.main_rule）の記事だけを直す（浮いた枠が使う）")
    a = ap.parse_args()
    global TAG
    TAG = a.tag

    if a.selftest and a.kind == "aiwriting":
        # AI っぽい言い回しの直しの検算（ai_writing.rewrite_guard・fix_guard）。textlint が要るので、ほかの種類の
        # 自己診断とは分ける（textlint が入らなかった回に、ほかの書き直しまで止めない）
        import ai_writing as AW
        print("■ AIっぽい言い回しの直しの検算の自己診断（悪い直しを当てて、止まるか見る）\n")
        return AW.selftest()
    if a.selftest:
        print("■ 検算の自己診断（やってはいけない書き換えを当てて、止まるか見る）\n")
        return selftest()

    kinds = parse_kinds(a.kind, a.limit)
    if len(kinds) > 1:
        # 複数の種類を1回で集め、下書きと採点を同時に済ませる（種類ごとに順に呼ぶと、並列が種類の中でしか効かない）。
        # 同じ記事は1つの種類だけ（同じ回に2つの直しを重ねると、後の下書きが前の直しを知らずに書く）
        bad = [k for k, _ in kinds if k in ("", "spare", "serp")]
        if bad:
            print(f"--kind に並べられない種類です: {', '.join(k or '（空）' for k in bad)}")
            return 1
        groups, seen = [], set()
        for k, n in kinds:
            try:
                picked = pick_items(a, k, n) or []
            except (Exception, SystemExit) as e:  # noqa: BLE001  1つの種類の候補集め（GSC・非公開の置き場など）の失敗で、ほかの種類を止めない
                # 種類ごとに別に呼んでいたときは、落ちるのはその種類だけだった
                print(f"要対応: {k} の候補を集められませんでした（{type(e).__name__}）。ほかの種類は続けます")
                continue
            got = [x for x in picked if x["slug"] not in seen][:n]
            seen |= {x["slug"] for x in got}
            groups.append(got)
        # 種類を交互に並べる。種類ごとに固めると、予算が足りない週は並びの後ろの種類（付け分け・競合）が毎週回らない
        items = [g[i] for i in range(max(map(len, groups), default=0)) for g in groups if i < len(g)]
        limit = len(items)
    else:
        # 「question:2」のように1つだけ本数つきで渡されても、種類と本数に分けて使う（そのまま渡すと候補が0件になる）
        kind, limit = kinds[0]
        items = pick_items(a, kind, limit)
        if items is None:
            return 0
    if not items and a.kind == "spare" and a.main_only:
        items = buyer_first(free_spare_items(a.sites, recently_touched(a.skip_recent) if a.skip_recent else set()))
        if items:
            print(f"  上位の見出しがある候補が尽きたので、無料の調べ（cooccur）で {len(items)}本を候補にしました")
        else:
            items = emerging_title_items(a.sites, recently_touched(a.skip_recent) if a.skip_recent else set())
            if items:
                print(f"  足す語も見つからないので、表示があるのにクリックの取れない {len(items)}本の題を候補にしました")
    print(f"■ 人の判断に回っていた直し: {len(items)}件"
          + (f"（1回に{limit}本まで）\n" if a.write else "\n"))
    if not items:
        print("  対象がありません")
        if a.kind == "spare":
            # 浮いた枠は新しい記事に戻さない（運用者の決定）。何もしなかったことを実行ログに残す
            print("SPARE_SLOT=none（書き直す主力の記事がありません。新しい記事も書きません）")
        return 0
    if not a.write:
        for x in items[:12]:
            print(f"  [{x['kind']}] {shown(x['slug'])[:36]:<36} {said(x['slug'], x['why'])[:40]}")
        print("\n  --write を付けると claude が直し、機械が検算します"
              "（通らなければ元に戻します）")
        return 0

    if a.kind == "spare":
        items = spare_guarded(items, a.limit)
        if not items:
            print("SPARE_SLOT=none（候補はどれも書き直す前から既存記事と食い合います。統合の候補として週次に任せます）")
            return 0
    ok = ng = 0
    rewrote = []
    started = time.time()
    todo = items[:limit]
    # 直す前からビルドが止めている行（ほかの記事の BLOCKED）は検算に数えない（公開前の採点の直しと同じ扱い）
    pre = blocked_lines()
    for x in todo:
        x.setdefault("blocked_ok", pre)
    drafts = [None] * len(todo)
    if a.parallel > 1:
        # 下書きと検算の採点を、予算の DRAFT_SHARE までに始めた分だけ同時に済ませる。始めなかった分は、
        # 予算が残っていれば下の1本ずつで書かせる（前は予算から本数を決めて parallel 本しか同時に書かせず、
        # 残りは採点まで1本ずつ待っていた）
        deadline = started + a.budget_min * 60 * DRAFT_SHARE if a.budget_min else None
        try:
            drafts = draft_all(todo, a.parallel, deadline)
        except Escaped as e:
            print(f"要対応: 書き直し案を書かせる間に、AI の作業場所の外が変わりました。全部戻して止めます（{e}）")
            return 1
    later = 0
    for x, edited in zip(todo, drafts):
        used = (time.time() - started) / 60
        # 書き終えた下書きは AI を待たずに当てられるので、予算を過ぎても捨てない。書いていない分だけ次回へ回す
        # （止めていたので、途中の1本が時間切れで書けないと、その後ろの書き終えた下書きまで捨てていた）
        if a.budget_min and used >= a.budget_min and edited is None:
            later += 1
            continue
        if a.budget_min and used >= a.budget_min * OVERRUN:
            # 書き終えた下書きも、当てる検算（1本ごとにビルド）が予算の OVERRUN 倍を超えたら次回へ（週次の時間の上限を守る）
            later += 1
            continue
        good, why = run_one(x, True, edited=edited) if edited is not None else run_one(x, True)
        print(f"  {'○' if good else '×'} [{x['kind']}] {shown(x['slug'])[:34]:<34} {said(x['slug'], why)[:56]}")
        note(x["slug"], x["kind"], good, why)
        if good and why.startswith("直しました"):
            hub_rewrite_log(x, why)
            rewrote.append(x["slug"])
        ok, ng = ok + good, ng + (not good)
    if later:
        print(f"\n  上限{a.budget_min}分を過ぎたので、{later}本は次回に回します")
    print(f"\n  直した {ok}件 / 戻した {ng}件 / {(time.time() - started) / 60:.0f}分")
    print("  台帳: automation/logs/auto_fix.jsonl")
    if a.kind == "spare":
        print("SPARE_SLOT=" + ("rewrote " + ",".join(shown(s) for s in rewrote) if rewrote else
                              "reverted（検算で戻しました）" if ng else "unchanged（直す必要なしと判断）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
