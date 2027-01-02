# -*- coding: utf-8 -*-
"""月次: AIが出典にするサイトのランキング（/research/ranking/）。

業種ごとに「地域で探す」質問（各20問）を ChatGPT と Claude（どちらも契約の枠・追加の費用なし）に聞き、出典になったサイトを
「いくつの回答で出典になったか」で並べる。毎月の順位の動きが分かるので、業界紙やSNSで取り上げられやすく、
社名が書かれる機会になる。2026年12月までは Gemini だけに聞いていた。混雑で答えが返らず、運用者の決定で替えた（2027-01-02）。

    python scripts/ai_ranking.py            # 今月分を調べて data/research/ranking/<年-月>.json に残す
    python scripts/ai_ranking.py --missing  # 今月分が残っていないときだけ調べる（上限で止まった日の翌日から）
    python scripts/ai_ranking.py --show     # いま残っている月の一覧

ページは build.py が JSON から作る。調べきれなかった業種がある月は残さない（途中の数字を公開しない）。
聞けた答えは30日の控え（data/ai_cache）に残り、次の回は欠けた分だけを聞く。
"""
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
OUT = ROOT / "data" / "research" / "ranking"
GROUP = "地域で探す"
ENGINES = ("ChatGPT", "Claude")
ENGINE_TEXT = "ChatGPT・Claude（どちらもWeb検索つき）"
MIN_ANSWERED = 15          # 20問のうち、出典つきの答えがこれ未満のAIがある月は残さない
LAST_RETRY_DAY = 10        # research.yml のやり直しの回（毎月1〜10日）の最後の日
JST = timezone(timedelta(hours=9))


def months():
    return sorted(p.stem for p in OUT.glob("*.json"))


def load(ym):
    p = OUT / f"{ym}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def unit(cur):
    """数え方の単位。2つのAIに聞く月は「回答」（20問×2つ）、Gemini だけに聞いた月は「問」"""
    return "回答" if cur.get("engines") else "問"


def comparable(cur, prev):
    """前月と順位を比べてよいか。聞いたAIが違う月は、出典の選び方の違いを順位の動きと取り違える"""
    return bool(prev) and prev.get("engine") == cur.get("engine")


def run():
    import industry_ai_sources as IAS
    import question_pages as QP
    now = datetime.now(JST)
    ym = now.strftime("%Y-%m")
    out = {"ym": ym, "date": now.strftime("%Y-%m-%d"), "engine": ENGINE_TEXT, "engines": list(ENGINES), "group": GROUP, "industries": {}}
    for ind in QP.INDS:
        raw = IAS.ask_all(ind, sub=True, group=GROUP)
        cnt, got = Counter(), dict.fromkeys(ENGINES, 0)
        for by in raw["answers"].values():
            for e in ENGINES:
                hosts = {IAS.domain(u) for u in (by.get(e) or {}).get("urls") or []} - {""}
                got[e] += bool(hosts)
                cnt.update(hosts)
        n = len(raw["answers"])
        if min(got.values()) < MIN_ANSWERED:
            why = next((r["error"] for by in raw["answers"].values() for e, r in by.items()
                        if e != "group" and r.get("error")), "聞けないか、出典が付かない")
            print(f"  {ind}: 出典つきの答えが足りません（{'・'.join(f'{e} {got[e]}/{n}問' for e in ENGINES)}。{why[:60]}）。今月分は残しません")
            print("RANKING_OK=no")
            return None
        cls = IAS.classify(raw)        # 種類の決まっていないサイトは Claude が分けて source_class.json に残す
        out["industries"][ind] = {"questions": n, "answered": sum(got.values()), "by_engine": got,
                                  "top": [[d, cls(d), c] for d, c in cnt.most_common(25)]}
        print(f"  {ind}: {sum(got.values())}/{n * len(ENGINES)}回答 上位 {', '.join(d for d, _, _ in out['industries'][ind]['top'][:3])}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{ym}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    print("RANKING_OK=yes")
    return out


def _study(ind):
    """業種調査の「何つのAI・何問」。固定の文にすると、AIが上限で答えなかった回に実際と食い違う"""
    import industry_ai_sources as IAS
    p = ROOT / "data" / "research" / f"{ind}-summary.json"
    s = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    return f"{IAS.n_engines(s)}つのAI・{s.get('questions', 0)}問" if s else "業種別の調査"


def body():
    """ランキングのページ（最新の月・前月との比較）。月が無ければ None"""
    import html
    import question_pages as QP
    ms = months()
    if not ms:
        return None
    cur = load(ms[-1])
    prev = load(ms[-2]) if len(ms) > 1 else None
    changed = bool(prev) and not comparable(cur, prev)
    prev = None if changed else prev
    U = unit(cur)
    E = html.escape
    y, m = cur["ym"].split("-")
    secs = []
    for ind in QP.INDS:
        d = cur["industries"].get(ind)
        if not d:
            continue
        lab, T = QP.labels(ind)
        import industry_ai_sources as IAS
        name = IAS.headline(ind)["name"]
        before = {}
        if prev and prev["industries"].get(ind):
            before = {dom: i for i, (dom, _, _) in enumerate(prev["industries"][ind]["top"], 1)}
        rows = []
        for i, (dom, c, n) in enumerate(d["top"][:10], 1):
            b = before.get(dom)
            move = "—" if not prev else ("初登場" if b is None else ("→" if b == i else (f"↑{b - i}" if b > i else f"↓{i - b}")))
            rows.append(f'<tr><td class="rk-n">{i}</td><td class="rk-d">{E(dom)}</td><td>{E(lab.get(c, c))}</td>'
                        f'<td class="rk-c">{n}/{d["answered"]}{U}</td><td class="rk-m">{move}</td></tr>')
        secs.append(f'<section class="rk-sec"><h2>{E(name)}</h2>'
                    + (f'<p class="qa-lead">「地域名＋{E(T["owner"])}を探す」{d["questions"]}問を{len(cur["engines"])}つのAIに聞き、'
                       f'出典つきの{d["answered"]}回答のうち、いくつの回答で出典になったかの順です。</p>' if cur.get("engines") else
                       f'<p class="qa-lead">「地域名＋{E(T["owner"])}を探す」{d["questions"]}問のうち、出典つきで答えた{d["answered"]}問で、'
                       '何問の出典になったかの順です。</p>') +
                    f'<div class="rk-wrap"><table class="rk"><thead><tr><th>順位</th><th>サイト</th><th>種類</th><th>出典になった{"回答" if U == "回答" else "質問"}</th><th>前月</th></tr></thead>'
                    f'<tbody>{"".join(rows)}</tbody></table></div>'
                    f'<p class="qa-how"><a href="/research/{ind}-ai-sources/">{E(name)}の調査（{_study(ind)}）</a> ／ '
                    f'<a href="{QP.url(ind)}">質問ごとの出典</a></p></section>')
    hist = "・".join(f'{x[:4]}年{int(x[5:])}月' for x in ms)
    intro = ('<section class="qa-intro"><p class="qa-how">毎月1日に、業種ごとの「地域で探す」質問を ' + E(cur["engine"]) + ' に聞き、'
             '答えの出典になったサイトを数えています。AIの答えは日によって変わるため、1か月の順位だけで判断せず、どの種類のサイトが'
             f'上位に並ぶかを見てください。これまでの調べ: {E(hist)}</p>'
             + (f'<p class="qa-how">{int(m)}月から、聞くAIを {E(cur["engine"].split("（")[0])} に替えました。'
                '出典の選び方がAIによって違うため、前月の順位とは比べていません。</p>' if changed else '') + '</section>')
    cta = ('<section class="qa-cta"><h2>御社のサイトは、AIの答えの出典に入っていますか</h2>'
           '<p class="qa-btns"><a class="btn btn-primary" href="/tools/ai-check/" data-cta="ranking_ai">AI診断で確かめる</a>'
           '<a class="btn btn-ghost" href="/tools/" data-cta="ranking_tools">無料ツールの一覧</a></p></section>')
    title = f"AIが出典にするサイトのランキング（{y}年{int(m)}月）"
    desc = (f"歯科・クリニック・不動産・工務店・士業で、地域の事業者を探す質問にAI（{cur['engine'].split('（')[0]}）が出典にしたサイトを、"
            f"出典になった{'回答' if U == '回答' else '質問'}の数で並べました（{cur['date']}調べ・毎月更新）。")
    import research_cite as RC
    spec = chart_spec(cur)
    w, h = RC.size(spec)
    cite_box = ('<section class="rk-sec"><h2>引用する場合</h2>'
                + RC.box_html(RC.cite_line(RC.org_label(RC.LAB), title, cur["date"], PAGE_URL), "",
                              (IMG_PATH, RC.embed_html(RC.LAB_URL + IMG_PATH, PAGE_URL, f"{title}の各業種の1位",
                                                       f"{RC.org_label(RC.LAB)}「{title}」", w, h),
                               f"{title}の各業種の1位の図", w, h))
                + '</section>')
    return title, desc, intro + "".join(secs) + cite_box + cta


PAGE_URL = "https://ai.7senses.co.jp/research/ranking/"
IMG_PATH = "/research/ranking/chart.png"


def chart_spec(cur=None):
    """貼れる図の中身（最新の月）。数字は集計の n と answered のまま"""
    import industry_ai_sources as IAS
    cur = cur or load(months()[-1])
    names = {ind: (IAS.headline(ind) or {}).get("name") or IAS.QUESTIONS[ind]["name"] for ind in cur["industries"]}
    import research_cite as RC
    return RC.ranking_spec(cur, names, PAGE_URL)


def main():
    if "--show" in sys.argv:
        print("\n".join(months()) or "まだありません")
        return 0
    if "--missing" in sys.argv and datetime.now(JST).strftime("%Y-%m") in months():
        print("RANKING_OK=already（今月分は残っています）")
        return 0
    if run() is None and datetime.now(JST).day >= LAST_RETRY_DAY:
        print("要対応: 今月の出典ランキングが、やり直しの最後の日まで取れていません（前の月のページのまま）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
