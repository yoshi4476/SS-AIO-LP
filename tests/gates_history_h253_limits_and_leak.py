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


def test_paid_research_is_not_lost_or_paid_twice():
    print("\n■ 有料の調査: 門で止まっても結果を残し、同じ四半期に二度払わず、Claude が上限の日は始めない（2027-01-01）")
    from datetime import date
    import ai_cite_check as AC
    import industry_ai_sources as IAS
    import research_refresh as RR
    check("四半期の数え方", [RR.quarter(date(2027, m, 1)) for m in (1, 3, 4, 12)], ["2027-Q1", "2027-Q1", "2027-Q2", "2027-Q4"])

    def limited(q):
        raise AC.UsageLimit("Claude", datetime(2027, 1, 2, 8, 5))

    def broken(q):
        raise RuntimeError("別の失敗")
    check("上限だけを上限と読む", [bool(RR.claude_limited(f)) for f in (limited, broken, lambda q: [])], [True, False, False])
    ran = []

    def ask(*a, **k):
        ran.append(1)
        raise RuntimeError("聞き始めた所で止める（この先は本物の配布物を作り直す）")

    class Day(date):
        @classmethod
        def today(cls):
            return cls(2027, 4, 2)
    with tempfile.TemporaryDirectory() as tmp:
        st = Path(tmp) / "refresh_state.json"

        def go(state, lim, argv):
            st.write_text(json.dumps({"paid": state}), encoding="utf-8")
            buf = io.StringIO()
            with patched((RR, "STATE", st), (RR, "date", Day), (RR, "claude_limited", lambda: lim), (RR, "estimate", lambda: (1, 1.0)),
                         (RR.subprocess, "run", ask),
                         (IAS, "CLASS_FILE", Path(tmp) / "none.json"), (sys, "argv", ["x"] + argv)), \
                    contextlib.redirect_stdout(buf):
                ran.clear()
                with contextlib.suppress(Exception):
                    RR.main()
            return bool(ran)
        check("定時: 払い終えた四半期は聞かない", go("2027-Q2", "", ["--scheduled"]), False)
        check("定時: まだ払っていない四半期は聞く", go("2027-Q1", "", ["--scheduled"]), True)
        check("Claude が上限なら聞かない", go("2027-Q1", "上限", ["--scheduled"]), False)
    wf = (ROOT / ".github" / "workflows" / "research.yml").read_text(encoding="utf-8")
    check("門の前に結果を控え、止まったら次の回へ残す",
          wf.index("pending/research.patch\n          if [") < wf.index("python tests/test_gates.py") and "if: failure() && hashFiles('pending/research.patch')" in wf, True)
    check("やり直しの回がある", '"0 2 2-6 * *"' in wf and "ai_ranking.py --missing" in wf and "research_refresh.py --scheduled" in wf, True)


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


def test_ranking_survives_one_busy_answer():
    print("\n■ 月次ランキング: 1問の混雑や空の答えで約100問を捨てない。枠切れと続けての停止ではやめる（2027-01-02）")
    import urllib.error
    import ai_cite_check as AC
    import ai_ranking as K
    import ai_recheck as AR
    import industry_ai_sources as IAS
    import question_pages as QP
    waits, calls = [], []

    def go(answer, budget=True):
        waits.clear()
        calls.clear()

        def ask(q):
            calls.append(q)
            r = answer(q, calls.count(q))
            if isinstance(r, Exception):
                raise r
            return "本文", r
        with tempfile.TemporaryDirectory() as tmp:
            with patched((K, "OUT", Path(tmp)), (K.time, "sleep", waits.append), (AR, "ask", ask),
                         (AC, "gemini_budget_ok", lambda: budget), (QP, "INDS", ["dental"]),
                         (IAS, "questions", lambda ind: [(K.GROUP, f"q{i}") for i in range(20)])), \
                    contextlib.redirect_stdout(io.StringIO()):
                got = K.run()
            return got and got["industries"]["dental"]["answered"], len(list(Path(tmp).glob("*.json")))
    ok = ["r.example"]

    def http(code):
        return urllib.error.HTTPError("u", code, "x", {}, None)
    check("応答待ち切れの1問は聞き直して取る",
          (go(lambda q, n: TimeoutError("timed out") if q == "q3" and n == 1 else ok), waits), ((20, 1), [K.WAITS[0]]))
    check("聞き直しても通らない1問と、空の答えの1問は、答えなかった数に入れて続ける",
          go(lambda q, n: http(503) if q == "q3" else AR.NoAnswer(q) if q == "q9" else ok), (18, 1))
    check("枠切れ（429）は聞き直さずにやめ、途中の数字を残さない",
          (go(lambda q, n: http(429) if q == "q3" else ok), len(calls), waits), ((None, 0), 4, []))
    check("月の検索回数を使い切ったらやめる", (go(lambda q, n: AR.NoAnswer(q), budget=False), len(calls)), ((None, 0), 1))
    check("続けて止まる日は、上限の問数でやめる",
          (go(lambda q, n: http(503)), len(set(calls))), ((None, 0), K.MAX_BUSY))
    check("答えが足りない業種があれば残さない", go(lambda q, n: [] if int(q[1:]) < 6 else ok), (None, 0))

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
    check("最後の日は工程の予定と同じ", f'"0 2 2-{K.LAST_RETRY_DAY} * *"' in wf, True)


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
