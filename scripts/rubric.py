# -*- coding: utf-8 -*-
"""採点の基準。1か所にまとめ、版を付けて管理する。

**なぜ作り直したか**（すべて実測にもとづく・2026-09-23）

| 分かったこと | 数字 |
|:--|:--|
| 自己申告の点数は成果を予測しない | 96点以上の順位21.7位 < 91〜93点の17.6位 |
| 自己申告は門にならない | 372本すべて90点以上・90点未満0本・95点に177本 |
| 60項目×2点は差がつかない | 別工程の採点でも6観点が13〜18に収束（旧基準での実測） |
| 機械検査と重複している | score_check が21項目をすでに機械で判定 |
| 別工程の採点は機械が見落とす欠陥を見つける | 画像376個の破損を発見 |

**新しい考え方**

  機械で測れること … 門にする（出せる／出せない）。点数にしない
  判断が要ること   … 3軸だけを採点する。各軸に「証拠を挙げろ」と求める

3軸は、2026年の検索とAI検索で「選ばれる理由」から選んだ。

  一次性   そこにしか無い情報があるか（AIが引用する理由そのもの）
  抽出性   AIが答えとして切り出せる単位になっているか
  決定支援 読者が次の行動を決められるか

各100点。**一次性は80点未満、抽出性と決定支援は75点未満なら不合格**（総合で壊滅軸を隠さない。2026-10-21 に一次性以外を75点へ）。
総合は3軸の**平均**で、85点以上が公開の条件（2026-10-21 運用者「100点満点中85までで通すようにしよう」）。
90点が改善の目標で、85〜89点で公開した記事は公開後も採点と直しを続ける（運用者「改善できるようにPDCAを常に回すこと」）。
推奨は95点。

採点者には必ず「なぜその点か」の証拠（引用・箇所）を書かせる。
証拠の無い点数は採点ではなく感想になる。
"""

VERSION = "2026-09-v3"

AXES = [
    {
        "key": "originality",
        "name": "一次性",
        "what": "そこにしか無い情報があるか",
        "why": ("AIが回答の根拠に選ぶのは、他所に無い数字と経験。"
                "まとめ直しは、どれだけ整っていても引用されない。"
                "ただし当社の採択率・支援社数・成功率が無いことは減点しない"
                "（根拠の記録が無い数字は載せない決まり。景品表示法。2026-10-07）"),
        "anchors": [
            (100, "自社で測った数字・取材・現場の判断が3箇所以上あり、"
                 "いずれも母数と時期つきで、他所では確認できない"),
            (80, "自社の経験や数字が2箇所以上ある。うち1つは母数つき"),
            (60, "自社の話が1箇所ある。ただし数字は公開情報の引き写し"),
            (40, "公開情報を正しくまとめているが、自社の要素が無い"),
            (20, "どこにでも書いてある内容の言い換えにとどまる"),
        ],
    },
    {
        "key": "extractability",
        "name": "抽出性",
        "what": "AIが答えとして切り出せる単位になっているか",
        "why": ("AI検索は本文を段落単位で切り出す。"
                "その1つを取り出して意味が通らなければ、引用されない"),
        "anchors": [
            (100, "冒頭200字・各H2直下の1文結論・定義・比較表・FAQのどれを"
                 "切り出しても、単体で質問への答えになっている"),
            (80, "ほとんどの単位が単体で通る。1〜2箇所だけ前後を読まないと分からない"),
            (60, "見出しの構造は整っているが、結論が前後に依存する箇所が目立つ"),
            (40, "通読すれば分かるが、切り出すと意味が変わる"),
            (20, "文章が続きもので、切り出せる単位が無い"),
        ],
    },
    {
        "key": "decision",
        "name": "決定支援",
        "what": "読者が次の行動を決められるか",
        "why": ("読んで終わる記事は、順位が取れても問い合わせにならない。"
                "条件で分かれる判断と、やらない判断の材料が要る"),
        "anchors": [
            (100, "条件ごとに何を選ぶかが示され、やらない判断の材料もあり、"
                 "今日できる次の一歩が具体的に書いてある"),
            (80, "条件による分岐があり、次の一歩も書いてある"),
            (60, "次にやることは書いてあるが、条件による分岐が無い"),
            (40, "一般論の手順にとどまり、自分の場合に当てはめられない"),
            (20, "読後に何をすればよいか分からない"),
        ],
    },
]

MAX = 100              # 各軸の満点（資料 v2 と同じ）
PASS_EACH = 75         # 1軸でもこれ未満なら不合格（2026-10-21 に80から下げた。運用者「かなりではなく少し厳しいに」）
# 一次性だけは80点のまま。AI が回答の根拠に選ぶのは「そこにしか無い情報」で、下げると AI に選ばれる力が直接落ちる
# （運用者「緩和したとしても AI から選ばれる SEO から選ばれるように」2026-10-21）
PASS_AXIS = {"originality": 80}


def floor(key):
    """観点ごとの足切りの点"""
    return PASS_AXIS.get(key, PASS_EACH)


def floor_text():
    return "一次性80点以上・抽出性と決定支援は75点以上" if PASS_AXIS else f"各{PASS_EACH}点以上"
PASS_TOTAL = 85        # 総合（3軸の平均）の公開の下限（2026-10-21 に90から下げた）
TARGET = 90            # 改善の目標。これ未満で公開した記事は公開後も直し続ける（PDCA）
RECOMMEND = 95         # 推奨水準


def criteria_text():
    """3軸の基準の文（各軸の目安の点）。公開後の採点（prompt_for）・公開前の採点（quality_loop）・
    書く AI への案内（site_brief）が同じ文を使う（2026-10-20。書く側と採点側で基準がずれないように）"""
    nl = chr(10)
    parts = []
    for i, a in enumerate(AXES, 1):
        parts.append(f"{nl}{i}. {a['name']}（{MAX}点）— {a['what']}")
        parts.append(f"   なぜ見るか: {a['why']}")
        for pt, desc in a["anchors"]:
            parts.append(f"   {pt:>3}点: {desc}")
    return nl.join(parts)


# 公開前の採点（quality_loop）で基準に届かず、直している途中の記事の印。この印がある間は公開しない（2026-10-20 運用者の決定:
# 「基準未満なら公開を止める」「書かない選択肢はない」= 捨てずに、通るまで直し続ける）
IMPROVING = "improving"
# publish_flow --check が、まだ採点していない新しい記事の「採点の前の門」を見るときだけ立てる（書く AI は環境変数を付けられない）
PRESCORE_ENV = "SS_PRESCORE_SLUG"


def improving(meta):
    """直している途中（quality_state が付いていて passed でない）か"""
    qs = meta.get("quality_state")
    return bool(qs) and str(qs) != "passed"


def prescore(meta):
    """採点の前の門だけを見る回か。点数も quality_state も無い、名指しされた1本だけ（配信はしない --check の中だけ）"""
    import os
    want = os.environ.get(PRESCORE_ENV, "")
    return bool(want) and str(meta.get("slug") or "") == want and meta.get("score") is None \
        and not meta.get("quality_state")


def prompt_for(path):
    """採点の指示。証拠を必ず書かせる"""
    nl = chr(10)
    parts = [
        f"次のHTMLは公開済みの記事です。初めて読む読者として読み、採点してください。{nl}",
        f"  {path}{nl}",
        "採点は3つの軸だけです。機械で数えられること（文字数・見出しの数・"
        "リンクの本数・FAQの個数）は別の工程がすでに判定済みなので、"
        "**ここでは数えないでください**。見るのは中身の質だけです。" + nl,
    ]
    parts.append(criteria_text())
    parts.append(nl + "守ること:")
    parts.append("- 各軸について、**本文から根拠を1つ引用**してから点を付ける。"
                 "引用の無い点数は認めません")
    parts.append("- 甘く付けない。80点は「よくできている」ではなく"
                 "「上位の記事と並べても選ばれる」水準です")
    parts.append("- 良い点より先に、弱い点を各軸1つずつ書く")
    parts.append(nl + "最後の行に、次の形式だけを出力してください（他の文字を入れない）。")
    parts.append("SCORES originality=<0-100> extractability=<0-100> "
                 "decision=<0-100>")
    return nl.join(parts)


def judge(scores):
    """合否と理由。**総合は合計ではなく平均**（資料 v2 の判定例と同じ計算）。

    1軸でも下限を割れば、総合が足りていても不合格。
    壊滅した観点を、総合点で覆い隠さないための決まり。
    """
    vals = [scores.get(a["key"], 0) for a in AXES]
    total = round(sum(vals) / len(AXES))
    weak = {a["name"]: scores.get(a["key"], 0) for a in AXES
            if scores.get(a["key"], 0) < floor(a["key"])}
    ok = not weak and total >= PASS_TOTAL
    why = []
    if weak:
        why.append("足切り: " + "・".join(f"{k}{v}点" for k, v in weak.items())
                   + f"（{floor_text()}が必要）")
    if total < PASS_TOTAL:
        why.append(f"総合{total}点（{PASS_TOTAL}点以上が必要）")
    return {"total": total, "max": MAX, "ok": ok, "weak": weak,
            "why": "／".join(why) or "合格", "version": VERSION}


def cutoff(breakdown):
    """score_breakdown の足切り点と満点。rubric の3観点は100点満点で PASS_EACH、旧6観点は20点満点で16。

    満点を見分けないと、100点満点の70点が16以上として素通りする
    """
    nums = [v for v in breakdown.values() if isinstance(v, (int, float))]
    if set(breakdown) & {a["key"] for a in AXES} or max(nums or [0]) > 20:
        return PASS_EACH, MAX
    return 16, 20


def weak_axes(meta):
    """足切りを割った観点 {観点: 点}。score_breakdown が無ければ空"""
    bd = meta.get("score_breakdown") or {}
    if not isinstance(bd, dict):
        return {}
    th, mx = cutoff(bd)
    # 3観点（100点満点）は観点ごとの足切り（一次性80・ほか75）、旧6観点（20点満点）は16
    lim = (lambda k: floor(k)) if mx == MAX else (lambda k: th)
    return {k: v for k, v in bd.items() if isinstance(v, (int, float)) and v < lim(k)}


# 旧基準（v2・6観点×20点）の観点。2026-09 より前の記事361本がこの内訳で公開されている
OLD_AXES = ("aio", "design", "editorial", "expert", "persona", "seo")


# 前の基準の点（旧6観点・内訳なし＝書いた AI の自己採点）を公開の判定に使ってよい記事は、この日までに公開したものだけ
# （2026-11-29 運用者の決定）。別工程の採点し直しで、前の基準で92〜97点の記事が今の基準では60点前後だった。
# 一度に390本を外さないよう、既に公開している記事は採点し直すまで公開を続け、quality_loop --rescore が先に採点し直す
LEGACY_UNTIL = "2026-11-29"


def legacy_score(meta):
    """点が今の基準（3観点の内訳）で付いていないか"""
    bd = meta.get("score_breakdown")
    return not (isinstance(bd, dict) and set(bd) & {a["key"] for a in AXES})


def _num(v):
    import math
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def gate_why(meta):
    """公開してはいけない理由（空なら公開してよい）。build.py・publish.py・配り直しが同じ判定を使う。

    score だけを見ていたので、内訳の平均が90未満でも score: 90 と書けば通り、score: .nan（YAML の nan）は
    「90未満」の比較が偽になって通っていた（2026-10-20 の点検）。3観点の内訳があるときは平均を計算し直し、
    書かれた score と低い方で判定する。旧6観点（満点20）は観点がそろっていて数字であることだけを見る
    （旧基準の総合は合計の換算で、平均と比べられない）

    公開前の採点で基準に届かず直している途中（quality_state: improving）の記事は、score があっても止める（2026-10-20）"""
    if improving(meta):
        return (f"品質の改善中（quality_state: {meta.get('quality_state')}。別工程の3観点の採点が基準に届くまで公開しません。"
                "直すのは scripts/quality_loop.py）")
    if prescore(meta):
        return ""
    sc = meta.get("score")
    if not _num(sc):
        return f"score が数字ではありません（{sc!r}）"
    if sc < PASS_TOTAL:
        return f"score {sc} < {PASS_TOTAL}"
    if legacy_score(meta) and str(meta.get("date") or "")[:10] > LEGACY_UNTIL:
        return (f"点が今の基準（一次性・抽出性・決定支援の内訳）で付いていません。前の基準の点・内訳の無い点で公開してよいのは"
                f" {LEGACY_UNTIL} までに公開した記事だけです（採点は scripts/quality_loop.py）")
    bd = meta.get("score_breakdown")
    if bd is None or bd == {}:
        return ""
    if not isinstance(bd, dict):
        return f"score_breakdown が観点ごとの表になっていません（{type(bd).__name__}）"
    keys = [a["key"] for a in AXES]
    if set(bd) & set(keys):
        need = keys
    elif set(bd) & set(OLD_AXES):
        need = OLD_AXES
    else:
        return f"score_breakdown の観点が分かりません（{', '.join(map(str, bd))[:60]}）"
    lack = [k for k in need if k not in bd]
    if lack:
        return f"score_breakdown に観点が欠けています（{', '.join(lack)}）"
    bad = [k for k in need if not _num(bd[k])]
    if bad:
        return f"score_breakdown の値が数字ではありません（{', '.join(bad)}）"
    weak = weak_axes(meta)
    if weak:
        th, full = cutoff(bd)
        return f"観点足切り {weak}（各{th}/{full}以上が必要）"
    if need is keys:
        avg = round(sum(bd[k] for k in keys) / len(keys))
        if min(avg, sc) < PASS_TOTAL:
            return f"3観点の平均 {avg} < {PASS_TOTAL}（score には {sc} と書かれています）"
    return ""


def gate_ok(meta):
    """公開してよいか。総合が PASS_TOTAL 以上で、1観点も足切りを割っていないこと（理由は gate_why）。

    build.py と同じ規則。配信（publish.py など）もここを見れば、ビルドと判定がずれない
    """
    return not gate_why(meta)


def main():
    print(f"■ 採点の基準 {VERSION}\n")
    for a in AXES:
        print(f"  {a['name']}（{MAX}点）— {a['what']}")
        print(f"     {a['why']}")
        for pt, desc in a["anchors"][:2]:
            print(f"     {pt:>3}点: {desc[:60]}")
        print()
    print(f"  合格: {floor_text()}、かつ総合（3軸の平均）{PASS_TOTAL}点以上"
          f"（各{MAX}点満点・推奨{RECOMMEND}点）")
    print("\n  機械で数えられることは score_check と build.py が判定します。"
          "ここでは中身の質だけを見ます。")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
