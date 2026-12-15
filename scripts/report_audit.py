# -*- coding: utf-8 -*-
"""出来上がったPDFの中の数字を、データ源から取り直して照合する。

**report_verify との違い**
  report_verify … レポートを作る前に、データ源どうしを突き合わせる
  report_audit  … 作った**PDFに実際に印字された数字**を読み、取り直した値と照合する

生成の途中で数字が入れ替わる事故（変数の取り違え・単位の誤り・
古い値の使い回し）は、データ源を見るだけでは見つからない。
**紙に出た数字を読んで確かめる**のが、最後の砦。

    python scripts/report_audit.py reports/2026-08/report.pdf --month 2026-08
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
# 「リード 10件」の「0件」を拾わないよう、0 の前に数字が無いことを見る。
# 「CV2件（前月0件）」の前月・前年の0件は比べる相手で誤記ではない（2026-11-15 の月次で AI集客ラボを止めた）
ZERO_LEADS = re.compile(r"(?:CV|リード)(?:(?!前月|先月|前年|前回)[^。]){0,8}(?<![0-9０-９,，])[0０]\s*件")


def pdf_text(path):
    import pymupdf
    d = pymupdf.open(path)
    return "\n".join(p.get_text() for p in d), d.page_count


def context_issues(text, through):
    """下がった指標に改善を添えたか・途中の月の但し書きがあるか。PDF の文字は行の端で改行が入り、「ただし同じ」と「期間に」に
    分かれて、添えてある改善を見落とした（2026-12-15）。語は空白と改行を除いた文字で探す"""
    flat = re.sub(r"\s", "", text)
    bad = []
    if "が下がりました" in flat and "ただし同じ期間に" not in flat and "改善した指標はありません" not in flat:
        bad.append("下がった指標に、同じ期間の改善が添えられていません")
    if through and "途中経過です" not in flat:
        bad.append("途中経過であることが書かれていません")
    return bad


def num(s):
    return int(str(s).replace(",", ""))


def audit(pdf, month, through=None):
    import report_verify as RV
    import monthly_report as M

    text, pages = pdf_text(pdf)
    start = f"{month}-01"
    end = through or M.month_end(month)
    # PDF と同じサイト（monthly_report --site）から取り直す。.env の GSC_SITE_URL は
    # AI集客ラボ固定のため、他社の PDF に AI集客ラボの数字を探して毎回「照合NG」にしていた
    site = f"https://{M.site_cfg()['domain']}/"

    # ── データ源から取り直す ────────────────────────
    tot = (RV._gsc(site, start, end).get("rows") or [{}])[0]
    真 = {"表示回数": int(tot.get("impressions", 0)),
         "クリック": int(tot.get("clicks", 0)),
         "平均順位": round(tot.get("position", 0), 1)}
    # GA4未設定の社は None。そのまま API に渡すと落ち、GSC の検算まで捨てて毎回照合NGになる
    pid = M.ga4_property()
    ev = RV._ga_events(pid, start, end) if pid else {}
    # レポートの CV と同じ数え方（lead_reconcile.leads）: 台帳の相談の数。台帳に無い社・期間は GA4 の送信
    import lead_reconcile as LR
    from datetime import date as _d
    _lead = LR.leads(M.SITE_ID, _d.fromisoformat(start), _d.fromisoformat(end), ga4_n=ev.get("lead_capture", 0))
    真["リード"] = _lead["n"] if _lead["n"] is not None else ev.get("lead_capture", 0)
    rows = RV._gsc(site, start, end, ["query"], 5000).get("rows", [])
    真["検索語数"] = len(M.drop_operator_queries(rows, lambda r: r["keys"][0]))

    print(f"■ {pdf}（{pages}ページ）の数字を、データ源から取り直して照合")
    bad = []

    # ── 1. 表示回数・クリックが本文に出ているか ─────────
    for key in ("表示回数", "クリック", "リード", "検索語数"):
        v = 真[key]
        # 3桁区切りの有無、どちらでも拾う
        pat = rf"{v:,}|{v}\b"
        found = bool(re.search(pat, text))
        mark = "OK" if found else "★見つからない"
        print(f"   {key:<8} データ源 {v:>8,}  … 本文に {mark}")
        if not found and v:
            bad.append(f"{key}（{v:,}）が本文に見当たりません")

    # ── 2. 「CV 0件」「0件」と書いていないか ───────────
    if 真["リード"] and ZERO_LEADS.search(text):
        bad.append(f"リードは{真['リード']}件あるのに「0件」と書かれています")
    print(f"   「0件」の誤記 … {'★あり' if bad and '0件' in bad[-1] else 'なし'}")

    # ── 3. 語数を「全体」と書いていないか ──────────────
    if re.search(r"全(検索語|語)\s*\d+語", text):
        bad.append("語数を『全体』として書いています"
                   "（query次元は一部しか返しません）")

    # ── 4・5. 下がった指標の文脈・途中の月の但し書き ──────────
    ctx = context_issues(text, through)
    bad += ctx
    print(f"   下落への文脈・途中経過の明記 … {'★あり' if ctx else 'OK'}")

    # ── 6. 同じ指標に2つの前月比が載っていないか ──────────
    # 実際に「セッション -13%」と「セッション +12%」が同じページに並んだ。
    # 月の合計をそのまま比べた値と、1日あたりに直した値が混在していた
    # 「AI経由セッション」は別の指標。名前の前に「経由」が付くものは数えない
    # （2026-10 に AI経由セッションの -31% を全体の +35% と並べて「混在」と誤判定し、3社とも送れなかった）
    for name in ("セッション", "検索クリック", "表示回数", "リード獲得", "CV"):
        pcts = set(re.findall(rf"(?<!経由){name}[^。<]{{0,40}}?([+\-]\d+)%", text))
        if len(pcts) > 1:
            bad.append(f"「{name}」の前月比が {sorted(pcts)} と複数あります"
                       f"（計算方法が混在しています）")
    print(f"   前月比の重複 … {'★あり' if any('前月比が' in b for b in bad) else 'なし'}")

    print()
    for b in bad:
        print(f"   ★ {b}")
    ok = not bad
    print(f"AUDIT_OK={'yes' if ok else 'no'}")
    return ok, bad


def audit_group(pdf, month, through=None):
    """3サイト合算レポートの照合。**サイトごとに取り直して足し、印字と突き合わせる。**

    合算は誤りが3倍になる。1サイトの取り違えが、そのまま合計に乗る。
    """
    import json
    import report_verify as RV
    import monthly_report as M

    text, pages = pdf_text(pdf)
    start = f"{month}-01"
    end = through or M.month_end(month)
    tot = {"表示回数": 0, "クリック": 0, "リード": 0}
    per = []
    zero_site = False
    # 合算レポートは自社のグループだけを足す（group_report.own_cfgs と同じ範囲）。全社で取り直すと、
    # お客様の数字が合計に入って照合が毎回食い違い、お客様の社の id と数字がログに出ていた（2026-10-20）
    import group_report as GR
    for cfg in GR.own_cfgs().values():
        if not cfg.get("domain"):
            continue
        url = cfg.get("gsc_site_url") or f"https://{cfg['domain']}/"
        row = (RV._gsc(url, start, end).get("rows") or [{}])[0]
        imp, clk = int(row.get("impressions", 0)), int(row.get("clicks", 0))
        lead = 0
        if cfg.get("ga4_property_id"):
            ev = RV._ga_events(cfg["ga4_property_id"], start, end)
            lead = ev.get("lead_capture", 0)
            parts = sum(ev.get(k, 0) for k in RV.LEAD_PARTS)
            # レポートの CV と同じ数え方（台帳の相談の数。台帳に無い社・期間は GA4 の送信）
            import lead_reconcile as LR
            from datetime import date as _d
            _lead = LR.leads(cfg["id"], _d.fromisoformat(start), _d.fromisoformat(end), ga4_n=lead)
            # 載せる数が台帳の相談なら、GA4 の印のずれは載せる数字を誤らせない（止めて1通も出なかった。2026-11-01）
            if parts != lead and _lead["source"] != "ledger":
                per.append((cfg["id"], f"リードの傘{lead}と内訳{parts}が不一致"))
            lead = _lead["n"] if _lead["n"] is not None else lead
        zero_site = zero_site or lead == 0
        tot["表示回数"] += imp
        tot["クリック"] += clk
        tot["リード"] += lead
        print(f"   {cfg['id']:<10} 表示 {imp:>7,} / クリック {clk:>5,} / リード {lead}")

    print(f"■ {pdf}（{pages}ページ）合算を、サイトごとに取り直して照合")
    bad = [f"{s}: {m}" for s, m in per]
    for key, v in tot.items():
        found = bool(re.search(rf"{v:,}|{v}\b", text))
        print(f"   {key:<8} 合計 {v:>8,}  … 本文に {'OK' if found else '★見つからない'}")
        if not found and v:
            bad.append(f"合算の{key}（{v:,}）が本文に見当たりません")
    # 合算はサイトごとの数も並ぶので、本当に0件のサイトがあれば「リード 0件」は正しい記載
    if tot["リード"] and not zero_site and ZERO_LEADS.search(text):
        bad.append(f"リードは合計{tot['リード']}件あるのに「0件」と書かれています")
    if through and "途中経過です" not in text:
        bad.append("途中経過であることが書かれていません")
    # 合算レポートは「3サイト分＋合計」で同じ指標の前月比が4つ並ぶのが正常。
    # 見るのは**同じ値に別の前月比が付いていないか**（353が+25%と+12%の両方など）
    for name in ("セッション", "検索クリック", "検索表示回数", "CV"):
        seen = {}
        pairs = re.findall(rf"{name}[^\d\n]{{0,30}}\n?([\d,]+)件?\n前月比 ([+\-]\d+)%", text)
        pairs += re.findall(rf"{name}は([\d,]+)件?（前月比([+\-]\d+)%）", text)
        pairs += re.findall(rf"{name}は([\d,]+)件?（([+\-]\d+)%）", text)
        for v, pct in pairs:
            seen.setdefault(v, set()).add(pct)
        for v, pcts in seen.items():
            if len(pcts) > 1:
                bad.append(f"「{name}」{v} の前月比が {sorted(pcts)} と食い違います")
    print()
    for b in bad:
        print(f"   ★ {b}")
    ok = not bad
    print(f"AUDIT_OK={'yes' if ok else 'no'}")
    return ok, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--month", required=True)
    ap.add_argument("--through")
    # どの社の PDF かを渡す。値は monthly_report が import 時に sys.argv から読む（無いと AI集客ラボで照合する）
    ap.add_argument("--site")
    a = ap.parse_args()
    try:
        ok, _ = audit(a.pdf, a.month, a.through)
    except Exception as e:
        print(f"検査そのものが動きませんでした: {type(e).__name__}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
