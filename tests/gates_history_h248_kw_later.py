# -*- coding: utf-8 -*-
"""2026-12-23 運用者「狙う語の変更を進めて」。
別事業のサイトで、公開30日以上の55本のうち23本が28日間表示ゼロだった。21本は登録済みで、登録の問題ではない。
ゼロの記事は大手が上位を占める型（「〜会社 選び方」など）に集中し、表示が出た記事は業種や場面を絞った語だった。
社ごとの設定 kw_later（語の型の正規表現の並び）に当たる語は、次に書く語でも在庫を積むときも後に回す。
ほかの語が尽きたら書く（書かない選択はしない）。社の語の型は非公開の設定にだけ置く（ここは架空の社と語）"""
import contextlib
import sys

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


@contextlib.contextmanager
def patched(obj, **kw):
    saved = {k: getattr(obj, k) for k in kw}
    try:
        for k, v in kw.items():
            setattr(obj, k, v)
        yield obj
    finally:
        for k, v in saved.items():
            setattr(obj, k, v)


CFG = {"client-zz": {"id": "client-zz", "kw_later": ["会社 ?選び方", "例の手法"]}}


def _next(first, todo, aiq=()):
    import hub_client as H
    import kw_reach
    import sites as S
    rows = [{"site": "client-zz", "status": "未着手", "keyword": k} for k in todo]
    with patched(S, load_all=lambda: CFG, resolve=lambda s: s), \
            patched(H, enabled=lambda: True, _get=lambda p: {"ok": True, "keyword": first},
                    all_kw=lambda: rows, _ai_targets=lambda s: {H._norm(k) for k in aiq},
                    _drop_pattern=lambda s: "", _unfit=lambda s: (lambda k: False),
                    _with_material=lambda *a: None, _main_offer_pattern=lambda s: ""), \
            patched(kw_reach, held_queries=lambda s: []):
        return (H.next_kw("client-zz") or {}).get("keyword")


def test_kw_later_goes_last():
    import kw_reach
    import sites as S
    print("\n■ 狙う語: 社ごとの「後に回す型」（kw_later）に当たる語は、ほかの語が尽きるまで書かない")
    with patched(S, load_all=lambda: CFG, resolve=lambda s: s):
        p = kw_reach.later_pattern("client-zz")
        check("型に当たる語・当たらない語", (bool(p.search("例の道具 制作会社 選び方")),
                                         bool(p.search("例の手法 費用")), bool(p.search("例の業種 例の台帳"))),
              (True, True, False))
        check("設定の無い社は何も後に回さない", kw_reach.later_pattern("ai-lab"), None)
    check("台帳の先頭が型に当たれば、当たらない語を先に書く",
          _next("例の手法 費用", ["例の手法 費用", "例の業種 例の台帳"]), "例の業種 例の台帳")
    check("AIが答えを出している語でも、型に当たれば先に書かない",
          _next("例の手法 費用", ["例の手法 費用", "例の業種 例の台帳"], aiq=["例の手法 費用"]), "例の業種 例の台帳")
    check("当たらない語が尽きたら、型に当たる語を書く（書かない選択はしない）",
          _next("例の手法 費用", ["例の手法 費用"]), "例の手法 費用")
    src = (ROOT / "scripts" / "kw_plan.py").read_text(encoding="utf-8")
    body = src[src.index("def choose("):src.index("def _toks(")]
    check("在庫を積むときも、型に当たる語を点の順の後ろに回す", "later_pattern(site_id)" in body, True)
