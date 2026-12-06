/**
 * Webサイト健康診断の項目・聞き取り・判定ランク・採点（ブラウザと API の両方が読む、ただ1つの元）。
 * API（functions/_health.js）は判定を作り、画面（site/js/site-health.js）は同じ採点で速度の結果を足して点を出し直す。
 * 項目を変えるときはここだけを直す（画面と申込みとメールの点がずれないように）。
 */
export const PTS = { good: 100, warn: 50, danger: 0 };
export const R = (j, v, d = "") => ({ j, v: String(v ?? ""), d: String(d ?? "") });

export const FIELDS = [
  { key: "sec", no: 1, name: "セキュリティ", plain: "家の鍵が古いままだと、泥棒（攻撃者）は自動で探して入ってきます。古い部品が残っていないかを見ます。" },
  { key: "spd", no: 2, name: "表示速度", plain: "お店の入口で待たされると、スマホのお客様はページを閉じてしまいます。" },
  { key: "mob", no: 3, name: "スマホ対応", plain: "拡大しないと読めない・押せないサイトは、スマホのお客様にとって入りにくいお店です。" },
  { key: "aio", no: 4, name: "AIO・SEO", plain: "看板が古いと、案内係（検索やAI）が正しく紹介できません。紹介されなければ比較の候補に入れません。" },
  { key: "ops", no: 5, name: "運用・保守", plain: "サイトは作って終わりではありません。守る仕組みと、成果を測る仕組みがあるかを見ます。" },
  { key: "mail", no: 6, name: "メール到達・なりすまし", plain: "差出人の証明が無いメールは、受け取った側で迷惑メールに入れられたり、偽メールに使われたりします。" },
  { key: "ec", no: 7, name: "ECサイト決済", plain: "ネットショップでは、決済の守りの不足がカード情報の盗難や返金に直結します。" },
  { key: "a11y", no: 8, name: "アクセシビリティ", plain: "段差や手すりの無いお店のように、読めない・操作できない人がいないかを見ます。" },
  { key: "conv", no: 9, name: "問い合わせ導線・個人情報", plain: "レジが奥にしかなく記入用紙が長いと、買う気のあるお客様も途中で帰ってしまいます。" },
  { key: "comp", no: 10, name: "競合比較", plain: "お客様は並べて比べてから問い合わせ先を選びます。同じ地域・業種の3社と比べます。" },
  { key: "ads", no: 11, name: "広告・表示の法令", plain: "根拠を聞かれて答えられない「No.1」の看板は、法律に触れるおそれがあります。" },
];

// w は重要度（1〜3）。fix は直し方（決まった文。画面とメールはここからだけ作る）
export const ITEMS = [
  { id: "php", f: "sec", w: 3, how: "quick", name: "PHPのバージョン", fix: "サポート中の PHP（8.4 以降を目安）へ移す。移す前に、テーマとプラグインが動くかを試験環境で確かめる" },
  { id: "cms", f: "sec", w: 3, how: "quick", name: "CMS（WordPress）のバージョン", fix: "WordPress 本体を最新版へ更新し、自動の更新を有効にする" },
  { id: "plugins", f: "sec", w: 3, how: "quick", name: "プラグインの更新", fix: "更新が止まった・配布が終わったプラグインを置き換え、使っていないものは削除する" },
  { id: "ssl", f: "sec", w: 3, how: "quick", name: "SSL証明書（https）", fix: "全ページを https で表示し、http からは https へ転送する" },
  { id: "tls", f: "sec", w: 2, how: "deep", name: "TLSのバージョン", fix: "TLS 1.2 以上だけを受け付ける設定にする" },
  { id: "admin", f: "sec", w: 2, how: "quick", name: "管理画面のURL", fix: "ログイン画面の URL を変えるか、接続元を限定する" },
  { id: "login", f: "sec", w: 3, how: "ask", name: "ログインの保護（回数制限・2段階認証）", fix: "ログインの試行回数の制限と2段階認証を入れる" },
  { id: "headers", f: "sec", w: 2, how: "quick", name: "セキュリティヘッダー", fix: "HSTS・X-Content-Type-Options・X-Frame-Options（または frame-ancestors）・Content-Security-Policy を設定する" },
  { id: "sslrenew", f: "sec", w: 1, how: "quick", name: "SSL証明書の更新方法", fix: "証明書を自動で更新する仕組みにする（有効期間は2026年3月から最長200日、2029年には47日へ短くなる）" },

  { id: "lcp", f: "spd", w: 3, how: "speed", name: "主要部分の表示時間（LCP・スマホ）", fix: "最初に見える画像を軽くし、表示を妨げる読み込みを後回しにする（2.5秒以内が良好）" },
  { id: "inp", f: "spd", w: 2, how: "speed", name: "操作への反応（INP）", fix: "重い JavaScript を減らし、使っていない部品の読み込みを止める（200ミリ秒以内が良好）" },
  { id: "cls", f: "spd", w: 2, how: "speed", name: "レイアウトのずれ（CLS）", fix: "画像や広告の枠の大きさを先に決めておく（0.1以下が良好）" },
  { id: "weight", f: "spd", w: 2, how: "speed", name: "ページの容量（スマホ）", fix: "画像を WebP などの軽い形式にし、不要な読み込みを減らす" },
  { id: "images", f: "spd", w: 1, how: "speed", name: "画像の最適化", fix: "画像を軽い形式にし、画面の外の画像は遅れて読み込む" },
  { id: "ttfb", f: "spd", w: 1, how: "speed", name: "サーバーの応答", fix: "ページのキャッシュを設定し、サーバーの応答を速くする" },

  { id: "viewport", f: "mob", w: 3, how: "quick", name: "表示幅の対応（スマホ表示の設定）", fix: "スマホの画面幅に合わせて表示する設定（viewport）を入れ、レイアウトを画面幅に合わせる" },
  { id: "fontsize", f: "mob", w: 2, how: "speed", name: "文字サイズ", fix: "本文の文字を16px前後にする" },
  { id: "tap", f: "mob", w: 2, how: "speed", name: "ボタンの大きさ", fix: "押す場所を指で押しやすい大きさ（44px 前後）と間隔にする" },
  { id: "tel", f: "mob", w: 1, how: "quick", name: "電話番号のタップ発信", fix: "電話番号を文字で載せ、タップで発信できるリンクにする" },
  { id: "menu", f: "mob", w: 1, how: "deep", name: "スマホのメニュー", fix: "スマホでもメニューを開いて目的のページへ進めるようにする" },

  { id: "jsonld", f: "aio", w: 2, how: "quick", name: "構造化データ", fix: "会社情報（Organization・LocalBusiness）を構造化データで書く。検索結果の表示と会社情報の読み取りに使われる" },
  { id: "operator", f: "aio", w: 2, how: "quick", name: "運営者・会社情報", fix: "会社名・所在地・電話番号・代表者・実績を、会社概要のページにまとめる" },
  { id: "headings", f: "aio", w: 1, how: "quick", name: "見出し構造（h1）", fix: "ページの主題を表す h1 を1つにし、見出しの順番をそろえる" },
  { id: "meta", f: "aio", w: 2, how: "quick", name: "タイトル・説明文", fix: "ページごとに違うタイトル（15〜45字）と説明文（60〜160字）を付ける" },
  { id: "qa", f: "aio", w: 1, how: "quick", name: "Q&A型の内容", fix: "お客様がよく聞く質問に、1〜2文で答える欄を作る" },
  { id: "crawl", f: "aio", w: 3, how: "quick", name: "検索・AIのクローラーの許可とサイトマップ", fix: "noindex と robots.txt の拒否を外し、サイトマップを置いて Search Console に送る" },
  { id: "gbp", f: "aio", w: 1, how: "ask", name: "Googleビジネスプロフィール", fix: "営業時間・写真・サービスを最新にし、サイトと情報をそろえる" },

  { id: "spam", f: "ops", w: 2, how: "quick", name: "フォームの迷惑送信対策", fix: "ロボットよけ（reCAPTCHA・Turnstile など）を入れる" },
  { id: "formtls", f: "ops", w: 3, how: "quick", name: "フォームの通信の暗号化", fix: "フォームを https のページに置き、送信先も https にする" },
  { id: "stored", f: "ops", w: 2, how: "ask", name: "問い合わせデータの保存", fix: "サーバーに残った過去の問い合わせを消し、保存しない設定にする" },
  { id: "backup", f: "ops", w: 3, how: "ask", name: "バックアップ", fix: "自動で定期的にバックアップを取り、戻せることを試しておく" },
  { id: "owner", f: "ops", w: 2, how: "ask", name: "保守の担当と頻度", fix: "更新の担当と頻度を決め、契約で明確にする" },
  { id: "domain", f: "ops", w: 2, how: "quick", name: "ドメインの有効期限と契約名義", fix: "自動更新にし、契約の名義と連絡先を会社にそろえる" },
  { id: "analytics", f: "ops", w: 1, how: "quick", name: "アクセス解析（計測）", fix: "Google アナリティクス4 を入れ、問い合わせの完了を成果として数える" },

  { id: "spf", f: "mail", w: 2, how: "quick", name: "SPF", fix: "メールを送るサーバーを SPF に登録する" },
  { id: "dkim", f: "mail", w: 2, how: "quick", name: "DKIM（電子署名）", fix: "メールのサービスで DKIM を有効にし、DNS に公開鍵を載せる" },
  { id: "dmarc", f: "mail", w: 3, how: "quick", name: "DMARC", fix: "DMARC を設定し、レポートを受け取りながら p=quarantine 以上へ進める" },
  { id: "autoreply", f: "mail", w: 2, how: "ask", name: "フォームの自動返信の到達", fix: "自動返信の送信元を会社のドメインにし、Gmail などで受信トレイに届くかを試す" },
  { id: "sender", f: "mail", w: 1, how: "quick", name: "送信元アドレス（フリーメール）", fix: "お客様への連絡は会社のドメインのアドレスからに統一する" },

  { id: "tds", f: "ec", w: 3, how: "ask", name: "カード決済の本人認証（EMV 3-Dセキュア）", fix: "決済代行会社と EMV 3-Dセキュアを導入する（2025年3月末までに原則すべてのEC加盟店に求められている）" },
  { id: "card", f: "ec", w: 3, how: "ask", name: "カード情報の扱い（非保持）", fix: "カード番号を自社のサーバーに通さない・残さない決済の方式にする" },
  { id: "tamper", f: "ec", w: 3, how: "ask", name: "決済画面の改ざん対策", fix: "決済画面の改ざんの検知と WAF を入れる" },
  { id: "ecver", f: "ec", w: 2, how: "ask", name: "ECシステムのバージョン", fix: "ECシステムを最新版にし、公表済みの脆弱性の修正を当てる" },
  { id: "member", f: "ec", w: 2, how: "ask", name: "会員ログインの保護", fix: "ログインの試行回数の制限と、不審なログインの通知を入れる" },
  { id: "tokusho", f: "ec", w: 2, how: "quick", name: "特定商取引法に基づく表記", fix: "販売事業者・所在地・連絡先・返品の条件などを表記のページにまとめる" },

  { id: "contrast", f: "a11y", w: 2, how: "speed", name: "文字と背景のコントラスト", fix: "薄い文字の色を濃くし、背景との差を基準以上にする" },
  { id: "alt", f: "a11y", w: 2, how: "quick", name: "画像の代替テキスト", fix: "意味のある画像に、内容を伝える説明（alt）を付ける" },
  { id: "keyboard", f: "a11y", w: 2, how: "deep", name: "キーボード操作", fix: "メニューとフォームをキーボードだけで操作できるようにする" },
  { id: "zoom", f: "a11y", w: 1, how: "quick", name: "文字の拡大", fix: "拡大を禁止する設定（user-scalable=no など）を外す" },
  { id: "labels", f: "a11y", w: 1, how: "speed", name: "フォームの入力補助（ラベル）", fix: "入力欄ごとに名前（label）を付け、エラーは色だけでなく文字でも伝える" },

  { id: "cta", f: "conv", w: 2, how: "quick", name: "問い合わせの入口の位置", fix: "問い合わせ・電話の入口を画面の上部にも置く（スマホは画面下に固定）" },
  { id: "fields", f: "conv", w: 1, how: "quick", name: "フォームの入力項目の数", fix: "入力項目を必要な分だけに絞る" },
  { id: "channels", f: "conv", w: 1, how: "quick", name: "相談の窓口の数", fix: "電話のほかにフォーム・LINE など、営業時間外も受けられる窓口を置く" },
  { id: "privacy", f: "conv", w: 3, how: "quick", name: "プライバシーポリシー", fix: "2022年施行の改正個人情報保護法に合わせて改定し、改定日を書く" },
  { id: "extsend", f: "conv", w: 2, how: "quick", name: "外部送信（Cookie等）の公表", fix: "計測・広告のタグで外部へ送る情報と送り先を公表する（2023年6月施行の改正電気通信事業法）" },
  { id: "thanks", f: "conv", w: 1, how: "ask", name: "問い合わせ完了ページ（成果の計測）", fix: "送信後に完了ページを出し、成果として数える" },

  { id: "cscore", f: "comp", w: 2, how: "deep", name: "総合スコアの比較", fix: "差の大きい分野から直す" },
  { id: "cspeed", f: "comp", w: 2, how: "deep", name: "スマホ表示の速さの比較", fix: "速さで競合の平均を上回る" },
  { id: "cai", f: "comp", w: 2, how: "deep", name: "AIの回答での言及", fix: "実績・お客様の声・Q&Aを充実させ、AIの回答で紹介されるようにする" },
  { id: "crank", f: "comp", w: 2, how: "deep", name: "主要な語の検索順位", fix: "順位の差がある語のページを、競合に無い一次情報で強くする" },
  { id: "cupdate", f: "comp", w: 1, how: "deep", name: "更新の新しさ", fix: "月に一度は内容を見直し、更新日を出す" },

  { id: "voices", f: "ads", w: 2, how: "quick", name: "「お客様の声」の表記", fix: "謝礼・特典と引き換えの声なら、広告であることを明記する" },
  { id: "no1", f: "ads", w: 3, how: "quick", name: "「No.1」「満足度◯%」の根拠", fix: "調査の方法・時期・対象を書くか、表示をやめる" },
  { id: "review", f: "ads", w: 2, how: "quick", name: "口コミ投稿のお願いの仕方", fix: "「高評価で割引」のような特典つきの依頼をやめる" },
  { id: "price", f: "ads", w: 1, how: "quick", name: "料金の表示（総額表示）", fix: "税込みの総額を表示する" },
  { id: "superl", f: "ads", w: 2, how: "quick", name: "比較・最上級の表現", fix: "「業界最安」などは、比べた相手と時点の根拠を示すか、言い方を変える" },
  { id: "pr", f: "ads", w: 1, how: "ask", name: "広告・PRの表記", fix: "提携・依頼の記事に「PR」「広告」と表示する" },
];

// 聞き取り（詳しい版の申込み）。値は決まった選択肢だけ受け取る（自由な文を台帳・メールに流さない）
export const ASK = [
  { id: "q_cms", q: "サイトの作り", a: ["WordPress", "ほかのCMS", "HTMLだけ", "わからない"] },
  { id: "q_owner", q: "更新・管理の担当", a: ["社内に担当がいる", "制作会社に任せている", "担当がいない", "わからない"] },
  { id: "q_update", q: "最後にシステム（本体・プラグイン）を更新した時期", a: ["3か月以内", "1年以内", "1年以上前", "わからない"] },
  { id: "q_backup", q: "バックアップ", a: ["自動で定期的に取っている", "不定期・手動", "取っていない", "わからない"] },
  { id: "q_login", q: "管理画面のログインの守り", a: ["2段階認証がある", "パスワードだけ", "わからない"] },
  { id: "q_store", q: "問い合わせの内容の保存先", a: ["メールに届くだけ", "サーバーにも残る", "わからない"] },
  { id: "q_ec", q: "ネットショップ（カード決済）", a: ["運営している", "運営していない"] },
  { id: "q_mail", q: "お客様へのメールの送り方", a: ["会社のドメインのアドレスだけ", "フリーメールも使う", "わからない"] },
  { id: "q_gbp", q: "Googleビジネスプロフィール", a: ["登録して更新している", "登録したが更新していない", "登録していない", "わからない"] },
  { id: "q_contract", q: "ドメイン・サーバーの契約の名義", a: ["会社の名義", "個人・退職した人の名義", "わからない"] },
  { id: "q_ads", q: "Web広告", a: ["出している", "出していない"] },
];

export const OPTIONS = [
  { id: "fake", name: "偽サイト・なりすまし", auto: true, what: "社名に似たドメイン、会社を名乗る偽サイト・偽SNSアカウント" },
  { id: "leak", name: "流出アカウント", auto: false, what: "社員のメールアドレスが、過去に漏えいしたデータに含まれていないか" },
  { id: "it", name: "社内IT・クラウド設定", auto: false, what: "Microsoft 365・Google Workspace の多要素認証、共有設定、退職者アカウント" },
  { id: "review", name: "口コミ・SNS（評判）", auto: false, what: "Googleマップの評価と返信状況、放置されたSNSアカウント" },
  { id: "i18n", name: "多言語・インバウンド", auto: true, what: "英語・中国語ページの有無、海外からの見え方" },
  { id: "recruit", name: "採用サイト", auto: true, what: "採用ページの情報量、スマホでの応募のしやすさ" },
  { id: "ads", name: "広告運用", auto: false, what: "リスティング広告・SNS広告のムダな出費、LPとのずれ" },
];

export const RANKS = [
  { r: "A", min: 85, label: "良好" }, { r: "B", min: 70, label: "おおむね良好" }, { r: "C", min: 55, label: "改善が必要" },
  { r: "D", min: 35, label: "要対策" }, { r: "E", min: 0, label: "危険" },
];

/** 項目の結果をまとめて、分野の点・総合・判定・急ぐ3点を出す。results に無い項目は how に応じて pending にする */
export function score(results) {
  const all = {};
  for (const it of ITEMS) all[it.id] = results[it.id] || R("pending", "", "");
  const fields = FIELDS.map((f) => {
    const its = ITEMS.filter((i) => i.f === f.key);
    const m = its.filter((i) => PTS[all[i.id].j] !== undefined);
    const w = m.reduce((s, i) => s + i.w, 0);
    const sc = w ? Math.round(m.reduce((s, i) => s + i.w * PTS[all[i.id].j], 0) / w) : null;
    const ecOff = f.key === "ec" && all.tokusho.j === "na";
    return { key: f.key, no: f.no, name: f.name, score: ecOff ? null : sc, measured: m.length, total: its.length, na: ecOff };
  });
  const got = fields.filter((f) => f.score !== null);
  const total = got.length ? Math.round(got.reduce((s, f) => s + f.score, 0) / got.length) : 0;
  const rank = RANKS.find((r) => total >= r.min);
  const count = { danger: 0, warn: 0, good: 0, pending: 0, na: 0 };
  for (const it of ITEMS) count[all[it.id].j] = (count[all[it.id].j] || 0) + 1;
  const key = ITEMS.filter((i) => all[i.id].j === "danger" || all[i.id].j === "warn")
    .sort((x, y) => (PTS[all[x.id].j] - PTS[all[y.id].j]) || (y.w - x.w)).slice(0, 3)
    .map((i) => ({ id: i.id, j: all[i.id].j, name: i.name, v: all[i.id].v, d: all[i.id].d }));
  return { total, rank: rank.r, rankLabel: rank.label, fields, count, key, items: all };
}
