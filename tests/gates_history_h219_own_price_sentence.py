# -*- coding: utf-8 -*-
"""2026-11-26 AI集客ラボの費用比較の記事が、公開前の機械採点「相場: 当社の価格を書かない」で隔離された。
当たった金額は「記事作成ツールで月◯万円前後」という市場の相場の文にあり、「当社」は次の文（支援の実績）にあった。
前後40字の範囲が文の切れ目をまたいでいた。別のものの値段の文で、その文に当社の語が無ければ当社の価格としない。
当社の価格を書いた文は、これまでどおり拾う。"""
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_own_price_does_not_cross_sentences():
    from price_claims import OWN_PRICE_MAN as P, own_price
    print("\n■ 相場: 当社の価格の判定が、別のものの値段の文から次の文の「当社」へまたがない")
    # 落ちたときに当社の本当の額が CI の記録に出ないよう、拾った件数だけを比べる
    check("ツールの相場の文の後ろに当社の実績の文があっても拾わない",
          len(own_price(f"相場は記事作成ツールで月{P - 1}〜{P}万円前後、外部委託で月99万円以上です。当社が支援した7件のうち1件でした。")), 0)
    check("当社の価格を書いた文は拾う", bool(own_price(f"当社のAIO対策は月{P}万円です。")), True)
    check("当社の語が前の文でも、金額の文がほかのものの値段でなければ拾う",
          bool(own_price(f"当社の料金です。月{P}万円で始められます。")), True)
    check("ツールの語があっても、同じ文に当社の語があれば拾う",
          bool(own_price(f"当社は記事作成ツールと同じ月{P}万円で支援します。")), True)


def test_allowed_range_is_not_own_price():
    """2026-11-29 相場の台帳の「一括の外部委託は月◯万円以上」の下限が当社の額と同じ数字で、相場をそのまま書いた
    記事が当社の語の近くにあるたびに隔離・門の失敗になった（公開済み1本・新規1本）。許した相場をそのまま書いた額は拾わない"""
    import price_claims as PC
    print("\n■ 相場: 許した相場をそのまま書いた額は当社の価格としない（当社の料金を主語にした文は拾う）")
    keep = PC.ALLOWED_RANGES
    PC.ALLOWED_RANGES = [f"月{PC.OWN_PRICE_MAN}万円以上"]
    try:
        P = PC.OWN_PRICE_MAN
        check("相場を括弧で書き、次の文が当社の判断でも拾わない",
              len(PC.own_price(f"一括の外部委託（相場の見立てで月{P}万円以上）と比べてください。当社の判断では、本数が増えるためです。")), 0)
        check("同じ文に当社の判断があっても、相場をそのまま書いた額は拾わない",
              len(PC.own_price(f"当社の判断では、月額固定型の月{P}万円以上を超えるなら、月額固定型を先に比べてください。")), 0)
        check("当社の料金を主語にした文は、相場と同じ書き方でも拾う",
              bool(PC.own_price(f"当社の料金は月{P}万円以上です。")), True)
        check("相場の書き方でない当社の額は拾う", bool(PC.own_price(f"当社は月{P}万円で支援します。")), True)
    finally:
        PC.ALLOWED_RANGES = keep
