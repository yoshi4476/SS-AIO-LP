# -*- coding: utf-8 -*-
"""2026-12-07 Webサイト健康診断の詳しい版の下書きを、申込みから自動で作るようにした（scripts/site_health_report.py）。

- 申込みの文（functions/api/health-apply.js が組み立てる）を読み違えると、聞き取りの答えが判定に入らない。
  試しの文で「Webの広告」と書き違えたとき、広告の項目が確認中のまま残った。質問の文は health-core.js の ASK から作って試す
- 聞き取りの答えで、外から測れた悪い結果を良くしない（名義・フリーメールは悪くするときだけ上書き）
- 似たドメインは登録の単位で作る（ai.example.co.jp を「ai」と「example.co.jp」に分けると、別の会社の短い名前を数える）
- お客様の URL・社名・答えは非公開の置き場にだけ書く。ログ（print）は件数だけ。定時のジョブは非公開のデータの取得を通す
"""
import json
import re
import shutil
import subprocess
import sys
import datetime as dt

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def _meta():
    node = shutil.which("node")
    if not node:
        return None
    r = subprocess.run([node, str(ROOT / "scripts" / "site_health_run.mjs"), str(ROOT), "--meta"],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_site_health_report():
    import site_health_report as S
    m = _meta()
    if m is None:
        print("  WARN  node が無いため確かめられません")
        return
    ask = {q["id"]: q for q in m["ask"]}
    pick = {"q_owner": "担当がいない", "q_backup": "取っていない", "q_login": "パスワードだけ", "q_ec": "運営していない",
            "q_ads": "出していない", "q_mail": "フリーメールも使う", "q_contract": "個人・退職した人の名義", "q_cms": "HTMLだけ"}
    for k, v in pick.items():
        assert v in ask[k]["a"], f"選択肢が変わった: {k} {v}"
    msg = "\n".join(["【Webサイト健康診断（詳しい版）の申込み】", "対象: https://www.zz.example/", "簡易版: 総合 50点",
                     "", "■ 聞き取り", *[f"・{ask[k]['q']}: {v}" for k, v in pick.items()],
                     "", "■ 比べる競合", "・https://a.zz.example/", "・https://b.zz.example/", "・https://c.zz.example/", "・https://d.zz.example/",
                     "", "■ オプション", "・" + m["options"][0]["name"], "", "申込みのあったサイト: ai-lab"])
    p = S.parse_message(msg)
    check("申込みの文: 対象・答え・競合（3つまで）・オプション・申込み元を読む",
          [p["url"], len(p["answers"]), len(p["comps"]), p["options"], p["src"]],
          ["https://www.zz.example/", len(pick), 3, [m["options"][0]["name"]], "ai-lab"])
    check("申込みの文: 「（回答なし）」「（指定なし）」の行を答えにしない",
          S.parse_message("対象: https://x.zz.example/\n■ 聞き取り\n（回答なし）\n■ 比べる競合\n（指定なし。こちらで選ぶ）")["answers"], {})

    res = {"sender": {"j": "danger", "v": "測定", "d": ""}, "domain": {"j": "good", "v": "測定", "d": ""}, "php": {"j": "warn", "v": "8.2", "d": ""}}
    today = dt.date(2026, 12, 7)
    # 判定は公開の診断と同じ health-core.js（node）。Python に規則の写しを持たない
    res = S.judge(res, S.answer_ids(p["answers"], m["ask"]), {"total": 70, "lcp": 2.0, "updated": "2026-12-01"},
                  [{"label": "競合A", "total": 80, "lcp": 1.5, "updated": None}, {"label": "競合B", "total": 50, "lcp": 4.0, "updated": None}], today)
    j = {k: res[k]["j"] for k in ("owner", "backup", "login", "tds", "member", "pr", "sender", "domain", "php")}
    check("聞き取り → 判定: 担当なし・バックアップなし・パスワードだけは危険、EC と広告なしは対象外",
          [j["owner"], j["backup"], j["login"], j["tds"], j["member"], j["pr"]], ["danger", "danger", "danger", "na", "na", "na"])
    check("聞き取りで測った結果を良くしない（送信元は危険のまま）・名義は悪くする・測れた PHP は HTMLだけ でも消さない",
          [j["sender"], j["domain"], j["php"]], ["danger", "danger", "warn"])
    check("競合の比較: 3社中2位で平均以上は注意・速さは平均以内で注意・更新は30日以内で良好（node の compResults）",
          [res["cscore"]["j"], res["cscore"]["v"], res["cspeed"]["j"], res["cupdate"]["j"]], ["warn", "70点・3社中2位", "warn", "good"])
    check("規則の写しを Python に持たない", [hasattr(S, n) for n in ("ANSWER_RULES", "apply_answers", "comp_results")], [False, False, False])
    ai = S.parse_message("対象: https://x.zz.example/\n■ AIの回答（簡易版で1問）\n・判定: 注意（挙がりませんでした（大阪市 歯医者 おすすめ））")["ai"]
    check("申込みの文の AI の1問を、判定と結果の文で読む", [ai["j"], ai["v"]], ["warn", "挙がりませんでした（大阪市 歯医者 おすすめ）"])
    check("似たドメインは登録の単位で作る", [S.registrable("ai.zz.co.jp"), S.registrable("www.zz.example"), S.registrable("zz.com")],
          [("zz", "co.jp"), ("zz", "example"), ("zz", "com")])

    src = (ROOT / "scripts" / "site_health_report.py").read_text(encoding="utf-8")
    leaks = [ln.strip() for ln in src.splitlines() if re.search(r"\bprint\(", ln) and re.search(r"url|company|email|answers|\['src'\]|app\[", ln)]
    check("ログ（print）にお客様の URL・社名・答えを出さない", leaks, [])
    check("下書きの置き場は非公開の reports（private_store.reports_dir）", "private_store.reports_dir()" in src, True)
    wf = (ROOT / ".github" / "workflows" / "daily-kpi.yml").read_text(encoding="utf-8")
    job = wf[wf.find("\n  site-health:"):] if "\n  site-health:" in wf else ""
    at = job.find("site_health_report.py --pending")
    check("定時のジョブで下書きを作り、非公開のデータを取ってから動かし（取れない回は作らない）、最後に非公開へ残す",
          [at > 0, "private-data" in job[:at], "steps.priv.outputs.ok == 'yes'" in job[:at], "mode: save" in job[at:]],
          [True, True, True, True])
