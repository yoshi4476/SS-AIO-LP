# -*- coding: utf-8 -*-
"""四半期: 業種別の調査（5業種×100問）を調べ直し、数字・質問集・チェックリストを作り直す。

    python scripts/research_refresh.py              # この四半期にまだの業種を1つ調べ直す
    python scripts/research_refresh.py --scheduled  # 同じ。1・4・7・10月だけ動く（research.yml の定時の回）

ChatGPT と Claude に契約の枠で聞く。追加の費用はかからない（2027-01-02 運用者の決定「お金を使わず GPT と Claude でいい」。
それまでは従量課金の ChatGPT・Perplexity に1回 約17ドルを払い、2027-01-01 の回は公開前の門で止まって結果ごと消えた）。
1回に1業種（100問×2）だけにする。5業種を1日で聞くと、記事を書く Claude の週の上限を使い切る。
答えは30日の控え（data/ai_cache）に残るので、上限で止まっても次の回は欠けた分だけを聞く。
どちらかの答えが8割に満たない回は、前回の数字のまま公開を変えない。
"""
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
STATE = ROOT / "data" / "research" / "refresh_state.json"
MONTHS = (1, 4, 7, 10)     # 調べ直す月
LAST_RETRY = 10            # 定時の回は10日まで（research.yml の予定）
ENGINES = ("ChatGPT", "Claude")
MIN_RATE = 0.8


def quarter(d):
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def done(q):
    """その四半期に調べ直した業種"""
    d = state()
    return list(d.get("done") or []) if d.get("quarter") == q else []


def answered(raw):
    """AIごとの、出典つきで答えた質問の数"""
    return {e: sum(1 for by in raw["answers"].values() if (by.get(e) or {}).get("urls")) for e in ENGINES}


def main():
    import ai_cite_check as AC
    import industry_ai_sources as IAS
    import question_pages as QP
    today = date.today()
    q = quarter(today)
    fin = done(q)
    left = [i for i in QP.INDS if i not in fin]
    if not left or ("--scheduled" in sys.argv and today.month not in MONTHS):
        print("RESEARCH_OK=already（この四半期は調べ済みか、調べる月ではありません）")
        return 0
    if fin and "--scheduled" in sys.argv and state().get("date") == today.isoformat():
        print("RESEARCH_OK=already（今日の1業種は済んでいます。次は明日の回）")
        return 0
    last = "--scheduled" in sys.argv and today.day >= LAST_RETRY
    ind = left[0]
    miss = [e for e in ENGINES if e not in AC.subscription_engines()]
    if miss:
        print(f"要対応: 業種別の調査を始められません。{'・'.join(miss)} に契約の枠でログインできていません")
        print("RESEARCH_OK=no")
        return 0
    raw = IAS.ask_all(ind, sub=True)
    got, n = answered(raw), len(raw["answers"])
    txt = "・".join(f"{e} {got[e]}/{n}問" for e in ENGINES)
    if min(got.values()) < n * MIN_RATE:
        why = next((r["error"] for by in raw["answers"].values() for e, r in by.items() if e != "group" and r.get("error")), "")
        print(f"  {ind}: 答えが足りません（{txt}。{why[:60]}）。聞けた分は控えに残し、次の回が続きから聞きます")
        if last:
            print(f"要対応: 業種別の調査が{LAST_RETRY}日までに終わりませんでした（残り {len(left)}業種は前回の数字のまま）")
        print("RESEARCH_OK=no")
        return 0
    path = IAS.OUT / f"{ind}-raw.json"
    before = path.read_bytes() if path.is_file() else None
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "industry_ai_sources.py"), "--industry", ind, "--classify"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    print(r.stdout[-600:])
    if r.returncode != 0:
        # 集計できない生の回答を残すと、次の定時の作り直しがそれを読む
        if before is None:
            path.unlink()
        else:
            path.write_bytes(before)
        print(f"要対応: 業種別の調査（{ind}）の集計に失敗しました: {r.stderr[-200:]}（前回の数字のまま）")
        print("RESEARCH_OK=no")
        return 0
    QP.build_data(ind)
    STATE.write_text(json.dumps({"quarter": q, "done": fin + [ind], "date": today.isoformat()}), encoding="utf-8", newline="\n")
    try:
        import checklist_make
        checklist_make.main()
    except Exception as e:
        print(f"要対応: チェックリスト（PDF）を作り直せませんでした（{str(e)[:80]}）")
    print(f"  {ind}: 調べ直しました（{txt}）。残り {len(left) - 1}業種")
    if len(left) == 1:
        print("要対応: 業種別の調査の数字が全部新しくなりました。提案書（デスクトップの AIO系 の PDF）は手元で "
              "python scripts/proposal_make.py --industry <業種> を走らせて作り直してください")
    elif last:
        print(f"要対応: 業種別の調査が{LAST_RETRY}日までに終わりませんでした（残り {len(left) - 1}業種は前回の数字のまま）")
    print("RESEARCH_OK=yes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
