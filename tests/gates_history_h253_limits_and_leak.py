# -*- coding: utf-8 -*-
"""2027-01-01 の月初に止まったものの再発防止。

- 自社の質問への Perplexity の答えに、お客様の社のサイトが出典として入り、控えと競合比較の記録が公開側に push された。
  守秘の門がそれを見つけて調査の公開を止め、有料の調査の結果が保存されずに消えた
- Claude の週の上限を「ふつうの失敗」として数え、自社の60語のうち41語で Claude の答えが欠けたまま月の記録が残った
- 業種調査の工程に日本語フォントが無く、図の門で止まった
本物の AI は呼ばない。社は架空（client-zz・zz-shoji.example）。
"""
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))
DOM = "zz-shoji.example"


@contextlib.contextmanager
def patched(*items):
    old = [(o, n, getattr(o, n)) for o, n, _ in items]
    try:
        for o, n, v in items:
            setattr(o, n, v)
        yield
    finally:
        for o, n, v in old:
            setattr(o, n, v)


@contextlib.contextmanager
def fake_client():
    """お客様の社が1つ（client-zz）ある一時の場所"""
    import ai_cite_check as AC
    import ci_mask
    import client_private as CP
    import sites as S
    cfgs = {"corporate": {"domain": "own.example", "name": "自社"}, "client-zz": {"domain": DOM, "name": "架空商事"}}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        with patched((S, "load_all", lambda: cfgs), (S, "is_client", lambda s: s == "client-zz"),
                     (ci_mask, "identity_terms", lambda: {"client-zz": (["架空商事", DOM], ["zz-secret-slug"], DOM)}),
                     (CP, "ROOT", base), (AC, "CACHE_DIR", base / "data" / "ai_cache"),
                     (AC, "LIMITS", base / "data" / "ai_cache" / "_limits.json")):
            yield base


def test_client_site_cited_in_own_answer_stays_private():
    print("\n■ 守秘義務: 自社の質問の答えにお客様の社のサイトが出典に出ても、公開側の控え・記録に書かない（2027-01-01）")
    import ai_cite_check as AC
    import client_private as CP
    urls = [f"https://www.{DOM}/blog/zz-secret-slug", "https://other.example/media/zz-secret-slug/", "https://own.example/a"]
    text = f"架空商事の記事（https://{DOM}/blog/zz-secret-slug）と https://other.example/media/zz-secret-slug/ が詳しいです。"

    def ask_zz(q):
        AC.TEXT[("ask_zz", q)] = text
        return list(urls)
    with fake_client() as base:
        got = AC._cached("Engine", ask_zz, site="corporate")("費用の質問")
        check("呼んだ側（競合比較・引用の実測）に渡す出典からも外れる", got, urls[1:])
        pub = [p.read_text(encoding="utf-8") for p in (base / "data" / "ai_cache" / "Engine").glob("*.json")]
        check("公開側の控えに社の名前・ドメインが無い", [len(pub), any(DOM in t or "架空商事" in t for t in pub)], [1, False])
        check("他社の URL の同じ綴りは変えない", "https://other.example/media/zz-secret-slug/" in pub[0], True)
        check("答えの本文も伏せた形で渡す", DOM in AC.answer_text(ask_zz, "費用の質問"), False)
        own = AC._cached("Engine", lambda q: 1 / 0, site="client-zz")("費用の質問")
        check("お客様の社の実測は、引用された元の答えを置き場から読む（聞き直さない）", own, urls)
        # 外す前に書かれた古い控え（CI のキャッシュから戻る）
        old = base / "data" / "ai_cache" / "Engine" / "old.json"
        old.write_text(json.dumps({"q": "x", "at": 0, "urls": urls, "text": text}, ensure_ascii=False), encoding="utf-8")
        rec = base / "data" / "compete" / "corporate" / "2027-01.json"
        rec.parent.mkdir(parents=True)
        rec.write_text(json.dumps({"items": [{"ai_domains": {DOM: 1, "other.example": 2}, "domains": [DOM, "other.example"]}],
                                   "competitors": [{"domain": DOM, "ai_n": 2}, {"domain": "other.example", "ai_n": 2}]},
                                  indent=1), encoding="utf-8")
        mine = base / "data" / "compete" / "client-zz" / "2027-01.json"
        mine.parent.mkdir(parents=True)
        mine.write_text(json.dumps({"site": DOM}), encoding="utf-8")
        good = base / "data" / "research" / "x-raw.json"
        good.parent.mkdir(parents=True)
        good.write_text(json.dumps({"urls": [urls[1]]}), encoding="utf-8")
        before = good.read_bytes()
        check("掃除: 直すのはお客様の社が出た2件だけ", CP.scrub_public(), 2)
        check("掃除の後に社の名前・ドメインが無い",
              [DOM in p.read_text(encoding="utf-8") for p in (old, rec)], [False, False])
        check("掃除: 他社の行は残る", json.loads(rec.read_text(encoding="utf-8")),
              {"items": [{"ai_domains": {"other.example": 2}, "domains": ["other.example"]}],
               "competitors": [{"domain": "other.example", "ai_n": 2}]})
        check("掃除: お客様の社の記録と、他社の URL だけの記録は触らない",
              [DOM in mine.read_text(encoding="utf-8"), good.read_bytes() == before], [True, True])


def test_claude_weekly_limit_is_remembered():
    print("\n■ Claude の週の上限: 1回で気づき、明ける時刻まで呼ばない（2027-01-01 は残りの全問を失敗させた）")
    import ai_cite_check as AC
    jst = lambda *a: datetime(*a)  # noqa: E731
    now = jst(2027, 1, 1, 9, 30)
    with patched((AC, "_env", lambda k: "")):
        t = AC._claude_reset("You've hit your weekly limit · resets 8am (Asia/Tokyo)", now)
        check("「resets 8am (Asia/Tokyo)」を読む", t is not None and timedelta(0) < t - now <= timedelta(days=1), True)
        t = AC._claude_reset("You've hit your limit · resets Jan 5, 8:30am (UTC)", now)
        check("日付つきの知らせを読む", t is not None and timedelta(days=3) < t - now < timedelta(days=5), True)
        check("時刻の無い文は読まない", AC._claude_reset("usage limit reached", now), None)
    calls = []

    def run(cmd, **k):
        calls.append(1)
        return subprocess.CompletedProcess(cmd, 1, "You've hit your weekly limit · resets 8am (Asia/Tokyo)\n", "")
    import shutil
    env = dict(CLAUDE_CODE_OAUTH_TOKEN="x")
    import os
    had = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
    os.environ.update(env)
    try:
        with fake_client(), patched((subprocess, "run", run), (shutil, "which", lambda *_a, **_k: "claude")):
            kinds = []
            for q in ("a", "b", "c"):
                try:
                    AC.ask_claude_cli(q)
                except AC.UsageLimit:
                    kinds.append("上限")
                except RuntimeError:
                    kinds.append("失敗")
            check("3問とも上限として返し、claude を呼ぶのは最初の1回だけ", (kinds, len(calls)), (["上限"] * 3, 1))
            check("明ける時刻は時間帯つきで残す（UTC の工程が読んでもずれない）",
                  bool(re.search(r"[+-]\d\d:\d\d$", json.loads(AC.LIMITS.read_text(encoding="utf-8"))["Claude"])), True)
            check("記録した時刻を読み戻せる", AC.limit_until("Claude") > datetime.now(), True)
    finally:
        if had is None:
            os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        else:
            os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = had


def test_unanswered_pairs_are_asked_again():
    print("\n■ 上限や混雑で答えが取れなかった組だけを、後の回で聞き直す")
    import ai_cite_check as AC
    import compete as C
    rec = {"queries": 1, "asked": 2, "cited": 0, "items": [
        {"kw": "a", "answered": True, "cited": False, "engines": {"Gemini": {"cited": False, "ours": [], "sources": []},
                                                                 "Claude": {"error": "claude -p が失敗しました"}}},
        {"kw": "b", "answered": False, "cited": False, "engines": {"Claude": {"error": "上限"}, "Grok": {"error": "答えなし"}}}]}
    asked = []

    def claude(q):
        asked.append(q)
        return ["https://own.example/x"]
    got = AC.fill_missing(rec, {"Claude": claude, "Gemini": lambda q: 1 / 0, "Grok": lambda q: 1 / 0}, "own.example")
    check("聞くのは失敗した組だけ（答えのある組・鍵の無い組は聞かない）", (got, asked), ((2, 2), ["a", "b"]))
    check("件数も直る", (rec["queries"], rec["asked"], rec["cited"]), (2, 2, 2))
    again = {"items": [{"kw": "a", "engines": {"Claude": {"error": "上限"}}}]}
    check("時間の上限を過ぎたら聞かない", AC.fill_missing(again, {"Claude": claude}, "own.example", until=1), (0, 0))
    rec = {"items": [{"kw": "a", "pos": 3, "imp": 1, "ai_answered": False, "ai_ours": False, "ai_domains": {},
                      "ai": {"Claude": {"error": "上限"}, "Gemini": {"answered": True, "ours": False, "domains": ["r.example"], "urls": []}}}]}
    got = C.fill_missing(rec, {"Claude": lambda q: ["https://own.example/x", "https://r.example/y"], "Gemini": lambda q: 1 / 0},
                         ["own.example"], [])
    check("競合比較も失敗した組だけを聞き、集計し直す",
          (got, rec["items"][0]["ai_ours"], rec["items"][0]["ai_domains"], rec["summary"]["ai"]["ours_n"]),
          ((1, 1), True, {"r.example": 2}, 1))
    wf = (ROOT / ".github" / "workflows" / "weekly-optimize.yml").read_text(encoding="utf-8")
    check("週次が聞き直す（引用の実測・競合比較）",
          ("ai_cite_check.py --missing" in wf, "compete.py --missing" in wf, "-weekly" in wf), (True, True, True))


RESEARCH = ("ChatGPT", "Claude")


def fake_raw(ok, n=20, err="ChatGPT は利用上限です"):
    """各AIが ok[AI] 問まで a.example を出典に答えた生の回答"""
    return {"industry": "dental", "date": "2027-04-02", "engines": list(RESEARCH), "answers": {
        f"q{i}": {"group": "地域で探す", **{e: {"urls": ["https://www.a.example/x", "https://a.example/y"] if i < ok[e] else [],
                                                "error": "" if i < ok[e] else err} for e in RESEARCH}} for i in range(n)}}


def test_research_uses_only_subscriptions():
    print("\n■ 調査はお金を使わない: 聞くのは契約の枠の ChatGPT と Claude だけ（2027-01-02 運用者の決定）")
    import ai_cite_check as AC
    import industry_ai_sources as IAS
    import subsidy_survey as SV
    asked = []

    def eng(name):
        return lambda q: asked.append(name) or ["https://a.example/"]
    free = {e: eng(e) for e in RESEARCH}
    with patched((AC, "subscription_engines", lambda site=None: free), (AC, "engines_available", lambda site=None: {"Gemini": eng("Gemini"), "Perplexity": eng("Perplexity")}),
                 (AC, "gemini_budget_ok", lambda: True), (AC, "_env", lambda k: "x"), (AC, "NEED_TEXT", False),     # survey が True にする
                 (IAS, "questions", lambda ind: [("地域で探す", "a"), ("費用", "b")])), contextlib.redirect_stdout(io.StringIO()):
        raw = IAS.ask_all("dental", sub=True)
        check("業種別の調査が聞くAI", (raw["engines"], sorted(set(asked))), (list(RESEARCH), list(RESEARCH)))
        asked.clear()
        check("種類を渡すと、その質問だけを聞く（ランキング）", (list(IAS.ask_all("dental", sub=True, group="地域で探す")["answers"]), len(asked)), (["a"], 2))
        asked.clear()
        with tempfile.TemporaryDirectory() as tmp, patched((SV, "questions", lambda *a: ["a"]), (SV, "classify", lambda r: {}), (SV, "out_dir", lambda s: Path(tmp))):
            check("記事の問いの調査が聞くAI", (SV.survey("x", "ai-lab")["engines"], sorted(set(asked))), (list(RESEARCH), list(RESEARCH)))
    raw = {"engines": list(RESEARCH), "answers": {"q": {"group": "g"}}}
    with tempfile.TemporaryDirectory() as tmp, patched((AC, "CACHE_DIR", Path(tmp))):
        import hashlib
        f = Path(tmp) / "Gemini" / (hashlib.md5("Gemini\nq".encode()).hexdigest() + ".json")
        f.parent.mkdir()
        f.write_text('{"urls": ["https://old.example/"]}', encoding="utf-8")
        IAS.fill_from_cache(raw)
    check("古い Gemini の控えを、新しい調査に混ぜない", "Gemini" in raw["answers"]["q"], False)
    paid = ("GEMINI_API_KEY", "OPENAI_API_KEY", "PERPLEXITY_API_KEY")
    bad = [f"{n}: {k}" for n in ("research.yml", "industry-research.yml", "research-refill.yml") for k in paid
           if k in (ROOT / ".github" / "workflows" / n).read_text(encoding="utf-8")]
    check("調査の3つの工程に、従量課金の鍵を渡していない", bad, [])


def test_quarterly_research_goes_one_industry_a_day():
    print("\n■ 四半期の調査: 1回に1業種。答えが足りない回は前回の数字のまま、次の回が続きから（2027-01-01 は結果ごと消えた）")
    from datetime import date
    import ai_cite_check as AC
    import industry_ai_sources as IAS
    import question_pages as QP
    import research_refresh as RR
    check("四半期の数え方", [RR.quarter(date(2027, m, 1)) for m in (1, 3, 4, 12)], ["2027-Q1", "2027-Q1", "2027-Q2", "2027-Q4"])
    with tempfile.TemporaryDirectory() as tmp:
        st, out = Path(tmp) / "state.json", Path(tmp)

        def go(state, ok, argv=("--scheduled",), day=(2027, 4, 2), rc=0):
            st.write_text(json.dumps(state), encoding="utf-8")
            for i in ("dental", "clinic"):
                (out / f"{i}-raw.json").write_text("前回", encoding="utf-8")
            asked = []

            class Day(date):
                @classmethod
                def today(cls):
                    return cls(*day)

            def ask(ind, sub=False, **k):
                asked.append((ind, sub))
                return fake_raw(ok, 100)
            buf = io.StringIO()
            fake_mod = type(sys)("checklist_make")
            fake_mod.main = lambda: None
            had = sys.modules.get("checklist_make")
            sys.modules["checklist_make"] = fake_mod
            try:
                with patched((RR, "STATE", st), (RR, "date", Day), (IAS, "OUT", out), (IAS, "ask_all", ask), (QP, "INDS", ["dental", "clinic"]),
                             (QP, "build_data", lambda ind: None), (AC, "subscription_engines", lambda site=None: dict.fromkeys(RESEARCH)),
                             (RR.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, "", "集計の失敗")),
                             (sys, "argv", ["x", *argv])), contextlib.redirect_stdout(buf):
                    RR.main()
            finally:
                if had is None:
                    sys.modules.pop("checklist_make")
                else:
                    sys.modules["checklist_make"] = had
            kept = [(out / f"{i}-raw.json").read_text(encoding="utf-8") == "前回" for i in ("dental", "clinic")]
            return asked, json.loads(st.read_text(encoding="utf-8")).get("done"), kept, "要対応" in buf.getvalue()
        full, q2 = {"ChatGPT": 95, "Claude": 90}, {"quarter": "2027-Q2", "done": ["dental"]}
        check("前の四半期の記録しか無ければ最初の業種を、契約の枠で聞く",
              go({"quarter": "2027-Q1", "done": ["dental", "clinic"]}, full), ([("dental", True)], ["dental"], [False, True], False))
        check("次の回は残りの業種。全部済んだら提案書の作り直しを知らせる", go(q2, full), ([("clinic", True)], ["dental", "clinic"], [True, False], True))
        check("片方のAIの答えが8割に満たなければ、前回の数字のまま・済みにしない",
              go(q2, {"ChatGPT": 79, "Claude": 100}), ([("clinic", True)], ["dental"], [True, True], False))
        check("集計に失敗したら生の回答も元に戻す", go(q2, full, rc=1), ([("clinic", True)], ["dental"], [True, True], True))
        check("全部済んでいる・調べる月でないときは聞かない",
              (go({"quarter": "2027-Q2", "done": ["dental", "clinic"]}, full)[0], go({}, full, day=(2027, 5, 2))[0]), ([], []))
        check("同じ日の2回目は次の業種へ進まない（Claude の週の上限を1日で使わない）", go(dict(q2, date="2027-04-02"), full)[0], [])
        check("最後の日まで終わらなければ知らせる", go({}, full, day=(2027, 4, RR.LAST_RETRY))[3], True)
    wf = (ROOT / ".github" / "workflows" / "research.yml").read_text(encoding="utf-8")
    check("門の前に結果を控え、止まったら次の回へ残す",
          wf.index("pending/research.patch\n          if [") < wf.index("python tests/test_gates.py") and "if: failure() && hashFiles('pending/research.patch')" in wf, True)
    check("取り直しの回が、ランキングと業種別の調査の両方を見る",
          [x in wf for x in (f'"0 2 1-{RR.LAST_RETRY} * *"', "ai_ranking.py --missing", "research_refresh.py --scheduled")], [True] * 3)
    check("聞けた答えを次の回へ持ち越し、push の後に公開を起動する",
          ("key: ai-cache-" in wf and "actions/cache/save" in wf, wf.index("python scripts/rebase_push.py") < wf.index("gh workflow run deploy.yml")), (True, True))


def test_workflows_with_carried_answers_can_push():
    print("\n■ 答えの控えを持ち越す工程: 控えが書き換わったままでも送り出せる（2027-01-02 は24本ぶんの答えが公開されずに止まった）")
    pull = re.compile(r"git pull\b[^\n|&]*--rebase[^\n|&]*")

    def bad(text):
        if "python scripts/rebase_push.py" in text and "git config rebase.autoStash true" not in text:
            return ["rebase_push.py（控えをよけていない）"]
        return [x for x in pull.findall(text) if "--autostash" not in x]
    wfs = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / ".github" / "workflows").glob("*.yml")}
    carry = {n: t for n, t in wfs.items() if "restore-keys: ai-cache-" in t}
    check("対象の工程を見つけている", sorted(carry), ["industry-research.yml", "research-refill.yml", "research.yml"])
    check("取り込みで、書き換わった控えをよけている", {n: bad(t) for n, t in carry.items() if bad(t) or not (pull.findall(t) or "rebase_push.py" in t)}, {})
    check("よけない書き方は拾う", [len(bad(x)) for x in ('if git pull --rebase -q origin "x" && git push -q; then', "python scripts/rebase_push.py")], [1, 1])
    check("公開用のページも送る2つの工程は、ぶつかりを解く道具で送る",
          [n for n, t in carry.items() if re.search(r"git add .*\bsite\b|docs/research-diff-\*\.md site", t) and "python scripts/rebase_push.py" not in t], [])
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        def g(cwd, *a):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=cwd, capture_output=True, text=True, encoding="utf-8")

        def put(d, **kw):
            for k, v in kw.items():
                (d / k).write_text(v, encoding="utf-8")
        g(base, "init", "-q", "--bare", "-b", "master", "hub.git")
        g(base, "clone", "-q", "hub.git", "a")
        a = base / "a"
        put(a, page="前\n", cache="前\n")
        g(a, "add", "-A"), g(a, "commit", "-qm", "1"), g(a, "push", "-q", "origin", "HEAD:master")
        g(base, "clone", "-q", "hub.git", "b")
        put(a, page="先の工程\n")
        g(a, "commit", "-qam", "2"), g(a, "push", "-q", "origin", "HEAD:master")
        b = base / "b"
        for k, v in (("user.name", "t"), ("user.email", "t@example.com"), ("rebase.autoStash", "true")):
            g(b, "config", k, v)
        put(b, page="調査\n", data="調査の数字\n")
        g(b, "add", "-A"), g(b, "commit", "-qm", "3")
        put(b, cache="書き換わった控え\n")
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "rebase_push.py"), "--branch", "master", "--tries", "1"],
                           cwd=b, capture_output=True, text=True, encoding="utf-8")
        got = [g(base / "hub.git", "show", f"master:{f}").stdout for f in ("page", "data", "cache")]
    check("ページがぶつかり、控えが書き換わっていても、調査の数字は届く", (r.returncode, got), (0, ["先の工程\n", "調査の数字\n", "前\n"]))

def test_gate_workflows_have_japanese_font():
    print("\n■ 公開の前に門を回す工程は、図の門に要る日本語フォントと claude を入れる（業種調査が止まった。2027-01-02）")
    bad = []
    for p in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        t = p.read_text(encoding="utf-8")
        if "tests/test_gates.py" in t and not ("fonts-noto-cjk" in t and "claude-code@" in t):
            bad.append(p.name)
    check("フォントか claude の無い工程が無い", bad, [])
    t = (ROOT / ".github" / "workflows" / "industry-research.yml").read_text(encoding="utf-8")
    check("業種調査: 聞いた答えは門で止まっても残す", "actions/cache/save" in t and "uses: actions/cache@" not in t, True)
    miss = [n for n in ("industry-research.yml", "research-refill.yml", "research.yml")
            if "client_private.py --scrub" not in (ROOT / ".github" / "workflows" / n).read_text(encoding="utf-8")]
    check("控えを持ち越す工程・調査を残す工程は、お客様の社を外してから使う", miss, [])


def test_ci_logs_are_readable_with_new_gh():
    print("\n■ 失敗の自動やり直し: 新しい版の gh でも実行のログを読む（2027-01-01 から「ログを読めない」で止まっていた）")
    import ci_rerun as C
    import sched_guard as G
    calls = []

    def new_gh(cmd, **k):
        calls.append(C.ESCAPE_FLAG in cmd)
        if C.ESCAPE_FLAG in cmd:
            return subprocess.CompletedProcess(cmd, 0, "\x1b[36;1mError: 503\x1b[0m\n", "")
        return subprocess.CompletedProcess(cmd, 1, "", f"the response contains terminal escape sequences; pass {C.ESCAPE_FLAG} to output it anyway")

    def old_gh(cmd, **k):
        calls.append(C.ESCAPE_FLAG in cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "HTTP 404")
    with patched((subprocess, "run", new_gh)):
        check("許可をつけて取り直し、色の記号を除いて返す", (C.gh("x/logs"), calls), ("Error: 503\n", [False, True]))
        check("起動役の見張りも同じ取り方", G.gh_text("x/logs"), "Error: 503\n")
    calls.clear()
    with patched((subprocess, "run", old_gh)):
        try:
            C.gh("x/logs")
            got = ""
        except RuntimeError as e:
            got = str(e)
    check("ほかの失敗では取り直さず、理由をそのまま出す", ("HTTP 404" in got, calls), (True, [False]))


def test_ranking_counts_answers_of_two_engines():
    print("\n■ 月次ランキング: ChatGPT と Claude の回答を数え、足りない月は残さず、聞くAIが替わった月は前月と比べない（2027-01-02）")
    import ai_ranking as K
    import industry_ai_sources as IAS
    import question_pages as QP
    import research_announce as RA
    import research_cite as RC

    def go(ok):
        with tempfile.TemporaryDirectory() as tmp, \
                patched((K, "OUT", Path(tmp)), (QP, "INDS", ["dental"]), (IAS, "ask_all", lambda ind, sub=False, group=None: fake_raw(ok) if sub and group == K.GROUP else 1 / 0),
                        (IAS, "classify", lambda raw: lambda d, u="": "portal")), contextlib.redirect_stdout(io.StringIO()):
            return K.run(), len(list(Path(tmp).glob("*.json")))
    cur, n = go({"ChatGPT": 20, "Claude": 18})
    d = cur["industries"]["dental"]
    check("1つの回答で同じサイトは1回だけ数え、2つのAIの回答を足す", (n, d["questions"], d["answered"], d["top"]), (1, 20, 38, [["a.example", "portal", 38]]))
    check("片方のAIの答えが足りない月は残さない", go({"ChatGPT": 20, "Claude": K.MIN_ANSWERED - 1}), (None, 0))
    old = {"ym": "2026-12", "date": "2026-12-03", "engine": "Gemini（Google検索つき）", "group": K.GROUP,
           "industries": {"dental": {"questions": 20, "answered": 19, "top": [["b.example", "portal", 18]]}}}
    check("数え方の単位と、前月と比べてよいか", (K.unit(cur), K.unit(old), K.comparable(cur, old), K.comparable(cur, cur)), ("回答", "問", False, True))

    def page(*ms):
        with patched((K, "months", lambda: [m["ym"] for m in ms]), (K, "load", lambda ym: next(m for m in ms if m["ym"] == ym))):
            return " ".join(K.body())
    first = page(old, cur)
    check("AIが替わった月のページ: 回答で数え、替えたことを書き、順位の動きを出さない",
          ("38/38回答" in first, "前月の順位とは比べていません" in first, "初登場" in first, "Gemini" in first), (True, True, False, False))
    nxt = page(dict(cur, ym="2026-11"), cur)
    check("同じAIの月どうしは比べる", ("前月の順位とは比べていません" in nxt, '<td class="rk-m">→</td>' in nxt), (False, True))
    was = page(old)
    check("前のAIの月の表示は変えない", ("18/19問" in was, "Gemini（Google検索つき）" in was), (True, True))
    check("図の単位も合わせる", [RC.ranking_spec(c, {}, "u")["groups"][0][1][0][3] for c in (cur, old)], ["38/38回答", "18/19問"])
    title, md, posts, wh = RA.compose(cur, old)
    check("お知らせ: 前月と比べず、集計に無い数字を書かない",
          ("前月とは比べていません" in md, "出典つきの38回答のうち38回答" in md, RA.problems(md + "\n".join(posts.values()), cur, old, wh)), (True, True, []))

    class Late(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, K.LAST_RETRY_DAY, 11, tzinfo=tz)
    buf = io.StringIO()
    with patched((K, "run", lambda: None), (K, "months", lambda: []), (K, "datetime", Late), (sys, "argv", ["x", "--missing"])), \
            contextlib.redirect_stdout(buf):
        K.main()
    check("やり直しの最後の日まで取れなければ知らせる", buf.getvalue().startswith("要対応"), True)
    wf = (ROOT / ".github" / "workflows" / "research.yml").read_text(encoding="utf-8")
    check("最後の日は工程の予定と同じ", f'"0 2 1-{K.LAST_RETRY_DAY} * *"' in wf, True)


def test_article_survey_picks_with_the_key_and_asks_without_it():
    print("\n■ 記事の問いをAIに聞く調査: 鍵のある手順で記事を選び、AI の手順には鍵を置かない（鍵が無くて一度も更新できなかった。2027-01-02）")
    import subsidy_survey as SV
    import yaml
    buf = io.StringIO()
    with patched((SV, "pick", lambda site, n=12: [f"{site}-a", f"{site}-b"]), (sys, "argv", ["x", "--pick"]),
                 (SV, "survey", lambda *a: 1 / 0)), contextlib.redirect_stdout(buf):
        SV.main()
    check("選ぶだけの実行: 自社2サイトの slug だけを1行ずつ出す（旧記事は入れない）",
          buf.getvalue().split(), ["ai-lab-a", "ai-lab-b", "corporate-a", "corporate-b"])
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "industry-research.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["research"]["steps"]
    at = {k: i for i, st in enumerate(steps) for k in ("--pick", "/tmp/survey_slugs > /tmp/survey.log") if k in (st.get("run") or "")}
    pick, ask = steps[at["--pick"]], steps[at["/tmp/survey_slugs > /tmp/survey.log"]]
    check("選ぶ手順は鍵を受け取り、終わったら必ず消す",
          ("GCP_SERVICE_ACCOUNT_JSON" in pick["env"], "trap 'rm -f indexing-service-account.json' EXIT" in pick["run"]), (True, True))
    check("聞く手順は選んだ後に別で動き、鍵を持たない",
          (at["--pick"] < at["/tmp/survey_slugs > /tmp/survey.log"], "GCP_SERVICE_ACCOUNT_JSON" in ask["env"]), (True, False))
    check("止まったら表に出す", ("::warning::" in pick["run"], "::warning::記事の問い" in ask["run"]), (True, True))
