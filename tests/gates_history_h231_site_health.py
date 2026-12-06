# -*- coding: utf-8 -*-
"""2026-12-06 Webサイト健康診断（11分野・67項目）を AI集客ラボ・コーポレート・CONFLUX・提携先に置いた。

- その場の判定（/api/health）は外から見えるものだけで決める。誤りやすかった所を門で押さえる:
  0円や補助金の上限額を料金と読まない・本文で WooCommerce に触れただけで EC と読まない・
  generator の印だけの WordPress も見つける・別のドメインへのリンクを読みに行かない
- 見本（架空の会社）は資料と同じ数字（総合42点・D・危険18／注意39／良好10）。前は EC を45点と写し違え、総合が41点になっていた
- 申込み（/api/health-apply）は署名した結果だけを受け取り、選択肢・オプションは決まった語だけ、競合の URL は3つまでで
  内側のアドレスを除く。ロボットよけの欄に入った送信は管制塔へ渡さない
- ページの題に混ぜた <script> を返さない。提携先の Origin にだけ CORS を返す
"""
import json
import shutil
import subprocess

from test_gates import check, ROOT


def _run():
    node = shutil.which("node")
    if not node:
        return None
    r = subprocess.run([node, str(ROOT / "tests" / "health_harness.mjs"), str(ROOT)], capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    lines = [x for x in r.stdout.splitlines() if x.strip()]
    if r.returncode != 0 or not lines:
        print("  NG の明細:", (r.stderr or "")[-600:])
        return {}
    return json.loads(lines[-1])


def test_site_health():
    o = _run()
    if o is None:
        print("  WARN  node が無いため確かめられません")
        return
    check("試験の道具が最後まで動く", bool(o), True)
    if not o:
        return
    check("PHP: 7.4 は危険・8.2 は注意（期限まで1年以内）・8.4 は良好・見えなければ保留", o["php"], ["danger", "warn", "good", "pending"])
    check("WordPress: 古い版は危険・generator の印だけでも見つける・最新は良好・静的は対象外", o["cms"], ["danger", "warn", "good", "na"])
    check("プラグイン: 配布終了は危険・古い版は注意・最新は良好", o["plugins"], ["danger", "warn", "good"])
    check("プラグインの名前と版をページから拾う（同じものは1つ）", o["pluginsOf"], [{"slug": "contact-form-7", "ver": "5.9"}])
    check("クロール: noindex・GPTBot の拒否は危険、403 とサイトマップ無しは注意", o["crawl"], ["danger", "danger", "warn", "warn", "good"])
    check("メール: SPF・DMARC・DKIM の判定（+all は危険）", o["mail"],
          [["danger", "danger", "warn"], ["good", "warn", "good"], ["danger", "good", "warn"]])
    check("No.1 の表示は根拠（調査の時期・対象）が無ければ危険", o["no1"], ["danger", "good", "good"])
    check("0円・補助金の上限額は料金と読まない。税込の書き方を見る", o["price"], ["na", "na", "good", "warn"])
    check("EC は作りで見分ける（本文で触れただけは対象外）・特商法の表記", o["ec"], ["na", "danger", "good"])
    check("プライバシーポリシー: 無い・2022年の改正の前は危険", o["privacy"], ["danger", "danger", "good"])
    # 2026-12-07 流れる写真の帯（aria-hidden）の空の説明まで数え、正しく書いたサイトを「57%が未設定」と出していた
    check("画像の説明: 読み上げから外した飾りは数えない・飾りでない空の説明は数える・閉じた飾りの後は普通に数える", o["alt"],
          [["warn", "2枚中1枚に説明がありません（読み上げから外した飾りの2枚は数えていません）"],
           ["warn", "2枚中1枚に説明がありません"],
           ["good", "1枚中0枚に説明がありません（読み上げから外した飾りの1枚は数えていません）"]])
    check("別のドメインへのリンクは読みに行かない", o["findLinkOther"], "")
    check("証明書: 自動更新は良好・1年ものは注意・http は危険", o["cert"], ["good", "warn", "danger"])
    check("速度: LCP 4.8秒・TBT 700ms は危険、CLS 0.05 は良好、測れない項目は対象外", o["speed"],
          {"lcp": "danger", "inp": "danger", "cls": "good", "contrast": "warn", "labels": "na"})
    check("67項目・分野ごとの数（資料と同じ）・名前の重複なし", [o["items"], o["perField"], o["ids"]],
          [67, [9, 6, 5, 7, 7, 5, 6, 5, 6, 5, 6], 67])
    check("見本の判定の数は資料と同じ（危険18／注意39／良好10・67項目）で、式で出してもD", o["sample"], [41, "D", 18, 39, 10, 67])
    check("見本に出す点数は資料の値（分野の平均＝総合42点。EC は62点）、目標の平均は91", o["sampleFixed"], [42, 42, 91])
    check("何も測れていなければ全部保留", o["empty"], 67)
    check("署名: 読める・別の種類／別の合言葉／書き換えは読まない", o["token"], [True, "danger", None, None, None])
    check("API: 判定を返し、題に混ぜた <script>・<img> を返さず、署名をつける", o["api"], [200, "danger", False, True])
    check("内側のアドレスは調べない", o["apiPrivate"], 400)
    check("決まった先（対象・DNS・証明書・ドメイン・WordPress）の外へ通信しない", o["apiOtherHost"], [])
    check("提携先の Origin にだけ CORS を返す", o["cors"], ["https://partner.example", None])
    check("申込み: 診断として管制塔へ・紹介元・選択肢だけ・内側と4つ目以降の競合とオプション以外は渡さない・採点し直す",
          o["apply"], [200, "diagnosis", "zz-partner", True, False, False, False, True, False, 54, "D（要対策）"])
    # 2026-12-07 「詳しい版で確かめます」の項目を、その場で判定に入れた（運用者「ほか未確認のところを全て対応」）
    check("TLS: 古い版でつながれば注意・断れば良好・Cloudflare 経由と試せないときは保留・http は対象外", o["tls"],
          ["warn", "good", "pending", "pending", "na"])
    check("TLS の試し: TLS 1.0 の記録で TLS 1.1 を名乗る ClientHello", o["tlsHello"], [22, 3, 1, 1, 3, 2])
    check("TLS の応答: ServerHello の版で 1.0/1.1、警告と無応答は断った、ほかは分からない", o["tlsVerdict"], ["TLS 1.0", "TLS 1.1", "", "", None])
    check("スマホのメニュー: 開閉のボタン（名前・ヘッダーの aria）か少ない項目は良好、よくある質問の開閉はメニューと見ない、viewport 無しは注意",
          o["menu"], ["good", "good", "good", "warn", "warn"])
    check("キーボード: PageSpeed の自動の確認で、名前の無いボタンは箇所の数を出す・監査が無ければ判定しない", o["keyboard"],
          ["good", "名前の無いボタン 2か所", None])
    check("計測のタグ: 同じサイトの JS で入れていても見つける", o["analytics"], ["warn", "good"])
    check("更新の新しさ: 30日以内は良好・半年以内は注意・それより前は危険・日付が無ければ保留", o["cupdate"], ["good", "warn", "danger", "pending"])
    check("サイトマップ: いちばん新しい lastmod（未来の日付は数えない）・入れ子は子の URL", o["sitemapInfo"],
          [{"latest": "2026-12-01", "child": ""}, {"latest": "", "child": "https://zz.example/s1.xml"}])
    check("ページの更新日（dateModified）を拾う", o["modifiedOf"], "2026-10-02")
    check("聞き取り: 決済の答えを判定に入れる・ショップを運営していれば特商法は保留に戻す・運営していなければ対象外・"
          "自動返信は届いていても SPF が無ければ注意・PR の答えが広告なしより先・選択肢に無い答えは使わない", o["answers"],
          [{"tds": "danger", "card": "good", "tokusho": "pending"},
           {"tds": "na", "card": "na", "tamper": "na", "ecver": "na", "member": "na"},
           {"spf": "danger", "dmarc": "good", "autoreply": "warn"}, {"pr": "danger"}, {}])
    check("EC の分野: 答えがあれば点を出し、運営していなければ対象外", o["ecField"], [100, True])
    check("競合: 3社中2位で平均以上は注意・速さは平均以内で注意・更新は30日以内で良好・競合が無ければ何も足さない", o["comp"],
          ["warn", "70点・3社中2位", "warn", "good", 0])
    check("AIの回答: 出典にサイトか、回答に名前があれば良好", o["aiVerdict"], ["good", "good", "warn"])
    check("API 競合: 点・LCP・更新日と署名だけを返す（項目の明細は返さない）", o["apiComp"], ["number", False, True])
    check("API AI: 1問だけ聞き回数を残す・地域に URL は 400・月の上限に近ければ聞かない（503）", o["apiAi"],
          [200, "good", [["site_health_ai", 2]], 400, 503, 1])
    check("申込み: 競合（偽の証明は捨てる）と AI の結果を署名から読み、文と点に入れる", o["applyMore"], [200, True, True, True])
    check("申込み: 偽の署名・URL のお名前は 400", [o["applyBadToken"], o["applyUrlName"]], [400, 400])
    check("申込み: ロボットよけの欄に入った送信は管制塔へ渡さない", o["applyBot"], [200, None])
