# -*- coding: utf-8 -*-
"""四半期: 業種別の調査（5業種×100問×4つのAI）を調べ直し、数字・質問集・チェックリストを作り直す。

    python scripts/research_refresh.py --estimate   # 見積もりだけ（課金なし）
    python scripts/research_refresh.py              # 見積もりが上限内なら調べ直す

費用（2026-10-03 原口さん了承）: ChatGPT の検索つき回答と Perplexity が従量課金で、1回 約17ドル（約2,500円）。
Gemini は無料枠、Claude はサブスク。見積もりが RESEARCH_USD_CAP（既定25ドル）を超えたら調べない。
出典のドメインの種類は data/research/source_class.json（手で確かめた直しを含む）を使い、
新しく出たドメインだけ claude が分ける。新しいドメインは人が確かめるよう「要対応」で知らせる。
提案書（デスクトップの PDF）は手元でしか作れないため、作り直しを「要対応」で知らせる。

定時の回（--scheduled）は、その四半期に払った記録（data/research/refresh_state.json）があれば調べない。2027-01-01 は
Claude が週の上限で全問を落としたまま有料の2つに払い、結果は公開前の門で止まって保存されずに消えた。Claude が上限の日は
始めずに翌日の回へ回し、門で止まった結果は工程が控えて翌日の回が公開する（research.yml）。
"""
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
STATE = ROOT / "data" / "research" / "refresh_state.json"
MONTHS = (1, 4, 7, 10)     # 調べ直す月
LAST_RETRY = 6             # 定時のやり直しは6日まで（research.yml の予定）


def quarter(d):
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def paid():
    """最後に払って調べた四半期"""
    try:
        return json.loads(STATE.read_text(encoding="utf-8")).get("paid", "")
    except (OSError, ValueError):
        return ""


def claude_limited(ask=None):
    """Claude（契約の枠）が利用上限ならその知らせ。1問だけ聞いて確かめる。聞けない・別の失敗なら空"""
    import ai_cite_check as AC
    if ask is None and not AC._claude_cli_ready():
        return ""
    try:
        (ask or AC.ask_claude_cli)("歯科医院の予約の取り方を1文で")
    except AC.UsageLimit as e:
        return str(e)
    except Exception:
        return ""
    return ""


def estimate():
    import industry_ai_sources as IAS
    import question_pages as QP
    n = sum(len(IAS.questions(i)) for i in QP.INDS)
    return n, IAS.estimate(n)


def main():
    import industry_ai_sources as IAS
    import question_pages as QP
    n, usd = estimate()
    cap = float(os.environ.get("RESEARCH_USD_CAP") or 25)
    print(f"RESEARCH_EST_USD={usd:.2f}（{n}問・上限 {cap:.0f}ドル）")
    if "--estimate" in sys.argv:
        return 0
    if usd > cap:
        print(f"要対応: 調査の見積もり {usd:.1f}ドルが上限 {cap:.0f}ドルを超えたため、調べ直しを止めました")
        return 0
    today = date.today()
    if "--scheduled" in sys.argv and (today.month not in MONTHS or paid() == quarter(today)):
        print("RESEARCH_OK=already（この四半期は調べ済みか、調べる月ではありません）")
        return 0
    lim = claude_limited()
    if lim:
        # 4つのうち1つが全滅した数字に払わない
        last = today.day >= LAST_RETRY or "--scheduled" not in sys.argv
        print(f"{'要対応: ' if last else ''}調査を始めませんでした（{lim}）。"
              + ("上限が明けたら research.yml を full で動かしてください" if last else "明日の回でもう一度試します"))
        return 0
    before = set(json.loads(IAS.CLASS_FILE.read_text(encoding="utf-8"))) if IAS.CLASS_FILE.is_file() else set()
    failed = []
    for ind in QP.INDS:
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "industry_ai_sources.py"), "--industry", ind],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=7200)
        print(r.stdout[-600:])
        if r.returncode != 0:
            failed.append(ind)
            print(f"  {ind}: 失敗 {r.stderr[-300:]}")
    if failed:
        print(f"要対応: 調査の調べ直しに失敗した業種があります: {', '.join(failed)}（前回の数字のまま）")
    if len(failed) < len(QP.INDS):
        STATE.write_text(json.dumps({"paid": quarter(today), "date": today.isoformat()}), encoding="utf-8", newline="\n")
    for ind in QP.INDS:
        if ind not in failed:
            QP.build_data(ind)
    try:
        import checklist_make
        checklist_make.main()
    except Exception as e:
        print(f"要対応: チェックリスト（PDF）を作り直せませんでした（{str(e)[:80]}）")
    after = set(json.loads(IAS.CLASS_FILE.read_text(encoding="utf-8"))) if IAS.CLASS_FILE.is_file() else set()
    new = sorted(after - before)
    if new:
        print(f"要対応: 調査に新しく出典として出たドメインが {len(new)} 件あります。種類（claude が分けたもの）を確かめる: "
              + "・".join(new[:10]) + "（data/research/source_class.json）")
    print("要対応: 調査の数字が新しくなりました。提案書（デスクトップの AIO系 の PDF）は手元で "
          "python scripts/proposal_make.py --industry <業種> を走らせて作り直してください")
    print(f"RESEARCH_OK={'no' if failed else 'yes'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
