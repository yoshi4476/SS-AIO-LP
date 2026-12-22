/**
 * 3サイト共通のフォーム受付（管制塔GASへ同居させる）
 * ------------------------------------------------------------------
 * これまでフォームの受付は、コーポレート用に作った1つのGASを
 * 補助金サイトと共用していた。そのため補助金サイト固有の
 *   ・無料診断（type: diagnosis）
 *   ・サイト無料診断（type: site_audit）
 * が「必須項目が入力されていません」で弾かれ、動いていなかった。
 * （corp用の受付は name / email / message の3つを必須にしているが、
 *   診断フォームは message を送らないため）
 *
 * ここでは種別ごとに必要な項目を分けて判定し、リードの温度・診断結果まで
 * 1枚のスプレッドシートに記録する。通知と自動返信も種別に合わせて出し分ける。
 *
 * hub.gs と同じプロジェクトに置くこと（SHEETS/SITES/sheet_/json_ を共用する）。
 */

// 相談本文にこれらが含まれていれば、温度をWARMからHOTへ上げる
const LEAD_HOT_WORDS = ['補助金', '見積', '見積もり', '見積り', '導入', '申請',
                        '予算', '急ぎ', '至急', '締め切り', '締切'];
const LEAD_TYPE_LABELS = {
  contact: '無料相談', diagnosis: '無料診断',
  download: '資料ダウンロード', site_audit: 'サイト無料診断', ai_check: 'AIチェック',
  newsletter: 'ニュースレター登録',
};
const DIAG_KIND_LABELS = { hojokin: 'AI補助金診断', meo: 'MEO集客診断', ai: 'AI活用診断' };
// 同じメールから24時間以内の再送信は、新しい行を作らず既存行に追記する
const LEAD_DUP_WINDOW_MS = 24 * 60 * 60 * 1000;
// 問い合わせフォームから届く営業メール（イベント登壇・広告枠・業務提携の売り込み）。
// 相談と同じ温度で通知すると担当の手が取られ、送り主に「3営業日以内にご連絡します」と
// 約束した自動返信まで出てしまう。行は残す（誤判定でも後から読める）が、温度を「営業」にして
// 通知・自動返信・フォローを止める。表記は送り主の定型文から採った
const SALES_PATTERNS = [
  /突然のご連絡(大変)?失礼(いた)?します/, /ご案内でご連絡/, /登壇/, /掲載のご案内/, /広告枠/,
  /リード単価/, /提携のご提案/, /弊社サービス/, /営業代行/, /業務提携/, /SEO対策のご提案/,
  /御社のサイトを拝見/,
  // 2026-10-10 に台帳で取りこぼしていた売り込みの定型文（GPU機器の協業・アフィリエイト広告・アポ獲得代行）
  /協業の機会/, /(ご提案|ご案内)(いた)?しております/, /アフィリエイト広告/, /完全成果報酬/,
];

// 定型文の一覧だけでは追いつかない（2026-12-11 に台帳を読み直すと、相談として数えていた行の大半が
// 売り込みだった。多いのは制作の下請けの売り込みと英語の自動投稿）。1つでは決めず、売り込みらしい特徴を数える。
// 相談らしい言い回しが1つでもあれば、その2つ分を引く（相談を売り込みと誤るのが一番まずい）
const SALES_SIGNS = [
  /(貴社|御社|貴サイト|貴協会|貴院|貴店)[^。\n]{0,60}(拝見|お見受け|存じ|魅力|共感|実績|取り組み)/,
  /(弊社|弊協会|弊所|当協会|私ども|私たち)(では|は|の|で|が)/,
  /(コーダー|デザイナー|ディレクター|エンジニア|フリーランス|ライター)(の|として|です|で|歴|を|×)/,
  /(コーディング|LPの実装|サイト制作|Web制作|WordPress|ワードプレス)[^。]{0,30}(お手伝い|お引き受け|お力|承|メイン|中心|負担|担当し|支援|お受け|業務)/,
  /お力添え|お力になれ|お手伝い(でき|いたし|させ|が|を)|お引き受け|お役に立て/,
  /[0-9０-９,]+(件|社|本|サイト|名|万件|加盟)[^。\n]{0,12}(以上|を超え|の(経験|実績|制作|支援)|担当|携わ|支援|加盟)/,
  /協業|パートナー(を)?募集|相互リンク|下請け|買い取(り|ら)|販売代理|代理店募集|資本提携|M&A|リスト(の)?販売|無料(の)?(会員登録|プレゼント|お試し)|プレゼントしてい/,
  /突然(の|に|で)?[^。\n]{0,8}(ご連絡|ご案内|メール|失礼)|初めてご連絡|お忙しい(中|ところ|とは)|お目通し|(このメール|本メール|メール)(に|を)[^。\n]{0,12}(ご覧|目を通|拝読)/,
  /ご返信(で|を|いただけ|ください)|ご興味|ご関心(が|を|ご)|いかがでしょうか|お声がけ|ご検討(いただけ|ください|のほど)/,
  /(提供|展開|運営|販売|開発|支援|ご案内|ご提案|ご紹介)(を)?(して|いたして|させていただいて)(おり|い)ます|(担当|代表|開発)(の|しております)[^。\n]{1,14}(と申し|です)/,
  /(^|\n)[\s]*[□■━─＝=／＼▽▼◆◇●＜【「『][□■━─＝=▽▼\s]*/,
  /https?:\/\//,
  // 2026-12-23 に台帳で取りこぼしていた型（宛名の行・社名つきの名乗り・断りの案内・無料の申し出・組む話の持ちかけ）
  /(^|\n)[^\n]{0,40}(御中|様)[ 　]*(\n|$)/,
  /(株式会社|有限会社|合同会社|社団法人|代表取締役|事業責任者)[^。]{0,40}と申します/,
  /ご不要(でしたら|の場合|であれば)|今後(お送り|ご連絡|ご案内)(する|いたす|は)|配信(停止|不要)/,
  /完全無料|無料でお(作り|付け|試し)|無料でご(提供|紹介|案内|掲載)/,
  /ご一緒(でき|させ|に)|お任せいただけ|パートナーを目指|外部(の)?(メンバー|パートナー|運用担当)/,
];
// 「費用は」「料金は」は、売り込みの「費用は月額◯万円から」にも当たって2つ分を引いていた（2026-12-23）。尋ねる形だけを相談とみる
const CONSULT_SIGNS = [
  /(相談|依頼|お願い|委託|導入|検討)(を)?(したい|したく|しており|しています|できます|させて(いただき|ください)|をお願い)/,
  /見積|教えて(ください|いただ|ほしい|欲しい)|伺いたく|知りたい|困って|悩んで|どのくらい(かか|の費用)|費用感|(費用|料金)(は|を|が)[^。\n]{0,15}(どの|いくら|教え|知り|ですか|でしょうか|[？?])/,
];
const SALES_SCORE = 4;

/** 日本語が1文字も無い長めの文。相談の入口は日本語だけなので、英語の自動投稿（フォームへの一斉送信）と見なす */
function noJapanese_(s) {
  return s.replace(/\s/g, '').length >= 60 && !/[ぁ-んァ-ヶ一-龥]/.test(s);
}

function salesScore_(s) {
  const n = function (list) { return list.filter(function (re) { return re.test(s); }).length; };
  return n(SALES_SIGNS) + (s.length >= 700 ? 1 : 0) - 2 * n(CONSULT_SIGNS);
}

function isSales_(text) {
  const s = String(text || '');
  // 「突然のご連絡失礼します」で始まる本物の相談もある。頼みごとの言い回しが2つとも揃えば、定型文だけでは決めない
  const asks = CONSULT_SIGNS.every(function (re) { return re.test(s); });
  return (!asks && SALES_PATTERNS.some(function (re) { return re.test(s); })) || noJapanese_(s) || salesScore_(s) >= SALES_SCORE;
}

// ── 問い合わせの見分け（相談・売り込み・テスト）────────────────────
// 温度の列（13列目）に HOT/WARM/COOL のほか「営業」（売り込み）と「テスト」（社内の試し送信）を入れる。
// 問い合わせの件数は「営業」「テスト」以外の行で数える（scripts/lead_reconcile.py の ledger_counts）。
// 見分けは2段: 1) 当社のドメイン・送信先のサイトと同じドメイン・運用者のアドレスはテスト 2) 売り込みの定型文（isSales_）は売り込み。
// AI（Gemini）は使わない。お客様の情報を外の AI に送らないため（2026-10-11 運用者「メールまわりで AI を使っているのは2か所いらない」）。
// **相談を売り込み・テストと誤って落とすのが一番まずい**ので、判定に関係なく担当への通知は必ず送り、件名に印を付けるだけにする
// （送り主への自動返信だけは、従来どおり売り込みには出さない）。2026-10-10 運用者の指示
// 別事業のサイト・お客様のサイトの名前とドメインはここに書かない（公開リポジトリ）。サイト一覧の登録から引く
const LEAD_SALES = '営業';
const LEAD_TEST = 'テスト';
// 問い合わせの「対応状況」の選択肢（台帳のプルダウン・lead_status）。未対応の行だけが自動の後追いの対象。
// 既存客・契約中・成約にした人は配信除外へ写る（syncClientExcludes_）
const LEAD_NO_ACTION = '対応不要';
const LEAD_STATUSES = ['未対応', '対応中', '商談中', '成約', '失注', '対応済み', '対応不要', '既存客', '契約中'];
const OWN_MAIL_DOMAINS = ['7senses.co.jp'];
// 運用者の個人のアドレス（カンマ区切り）。公開リポジトリに書かない: Script Properties の OWNER_EMAILS か、
// gas_deploy.py が .env の HUB_OWNER_EMAILS で埋める
const OWNER_EMAILS_FILL = 'OWNER_EMAILS_XXXXXXXX';

function ownerEmails_() {
  const p = String(PropertiesService.getScriptProperties().getProperty('OWNER_EMAILS') || '');
  const f = OWNER_EMAILS_FILL.indexOf('XXXXXXXX') < 0 ? OWNER_EMAILS_FILL : '';
  return (p + ',' + f).split(/[,\s]+/).map(function (a) { return a.trim().toLowerCase(); }).filter(isEmail_);
}

/** 片方がもう片方と同じか、そのサブドメイン（ai.7senses.co.jp と 7senses.co.jp） */
function sameDomain_(a, b) {
  a = normHost_(a);
  b = normHost_(b);
  return !!a && !!b && (a === b || a.slice(-b.length - 1) === '.' + b || b.slice(-a.length - 1) === '.' + a);
}

/** 送信先のサイトのドメイン。site はサイトID か、台帳のサイト欄の表示名「名前 (ドメイン)」 */
function siteDomainOf_(site) {
  let m = null;
  try { m = siteMap_()[site]; } catch (e) { m = null; }     // サイト一覧を読めなくても受付は止めない
  if (m && m.domain) return normHost_(m.domain);
  return normHost_((String(site || '').match(/\(([^)\s]+)\)\s*$/) || [])[1] || '');
}

/**
 * 機械で決まるテスト。当たれば理由、当たらなければ ''。
 * 当社のドメイン・送信先のサイトと同じドメイン（そのサイトの運営者の試し送信）・運用者のアドレス。
 * フリーメールのドメインはサイトと同じでもテストにしない
 */
function leadTestRule_(email, site) {
  const e = String(email || '').trim().toLowerCase();
  const dom = e.split('@')[1] || '';
  if (OWN_MAIL_DOMAINS.some(function (d) { return dom === d || dom.slice(-d.length - 1) === '.' + d; })) {
    return '自社のドメインのアドレス';
  }
  const sd = siteDomainOf_(site);
  if (dom && sd && !FREE_MAIL.test(dom) && sameDomain_(dom, sd)) return '送信先のサイトと同じドメインのアドレス';
  return ownerEmails_().indexOf(e) >= 0 ? '運用者のアドレス' : '';
}

/** 理由の文は台帳の詳細欄に入る。後追い・自動回答が読む印（AI紹介チェック・再送信・総合 N/100・対象 URL）と取り違えない形にする */
function leadReason_(s) {
  return clean_(s).replace(/AI紹介チェック|再送信|checklist|総合|対象\s*https?:\S*|https?:\/\/\S+|\d+\s*\/\s*100/g, '')
    .replace(/\s+/g, ' ').trim().slice(0, 60);
}

/**
 * 1件の送信を「相談・売り込み・テスト」に分ける。{ kind, reason, by }
 * テストの決まり → 売り込みの定型文（正規表現）の順。どちらにも当たらなければ相談（AI は使わない）
 */
function leadKind_(site, type, d, email) {
  const rule = leadTestRule_(email, site);
  if (rule) return { kind: 'テスト', reason: rule, by: '決まり' };
  if (type === 'contact' && isSales_(body_(d.message))) return { kind: '売り込み', reason: '営業の定型文に当たる', by: '正規表現' };
  return { kind: '相談', reason: '', by: '正規表現' };
}

/** 見分けの結果から温度の列の値。相談はこれまでどおりの温度（HOT/WARM/COOL） */
function leadTempOf_(k, type, d, referer) {
  if (k.kind === '売り込み') return LEAD_SALES;
  if (k.kind === 'テスト') return LEAD_TEST;
  return leadTemp_(type, d.message, d, referer);
}

function leadKindNote_(k) {
  return '判定: ' + k.kind + (k.reason ? '（' + k.reason + '）' : '') + '／' + k.by;
}

/**
 * 見分けた結果を台帳の行に書く（温度の列と、詳細の列の末尾の理由）。
 * 新しい行はそのまま入れる。24時間以内の再送信でまとめた行は、温度を上げるときだけ変える（前の送信が相談なら、
 * 後の送信の見分けで売り込み・テストに下げない）
 */
function leadSetKind_(saved, temp, note) {
  const sh = sheet_('問い合わせ');
  const r = saved.row;
  const RANK = { HOT: 3, WARM: 2, COOL: 1 };
  const before = String(sh.getRange(r, 13).getValue() || '');
  if (saved.merged ? (RANK[temp] || 0) > (RANK[before] || 0) : before !== temp) sh.getRange(r, 13).setValue(temp);
  // テストは対応の要らない行。未対応の一覧に残さない（売り込みは誤判定のおそれがあるので、未対応のまま運用者が決める）
  if (temp === LEAD_TEST && !saved.merged) sh.getRange(r, 14).setValue(LEAD_NO_ACTION);
  const cur = String(sh.getRange(r, 10).getValue() || '');
  sh.getRange(r, 10).setValue(cells_([(cur ? cur + '\n' : '') + note])[0]);
}

// ── 流入経路（台帳の「送信元ページ」の列）──────────────────────────
// 各サイトのフォームが、最初に来たときの参照元のドメイン（first_ref）・utm（first_utm「source|medium|campaign」）・
// 広告のクリック（first_ad）・最初に見たページ（first_land）・その日（first_at）と、送信したページ（send_page）を送る。
// ここで「流入: Google検索｜入口: /記事/｜送信: /contact/」の1つの文字列にして12列目へ入れる（列は増やさない）。
// AI の参照元の分類は scripts/daily_kpi.py の AI_DOMAINS・AI_LABELS と同じ中身（門 gates_history_h82_leads が一致を確かめる）
const LEAD_AI_DOMAINS = {"chatgpt": ["chatgpt.com", "chat.openai.com", "openai"], "perplexity": ["perplexity.ai"], "gemini": ["gemini.google.com", "bard.google.com"], "copilot": ["copilot.microsoft.com", "bing.com/chat", "edgeservices.bing.com"], "claude": ["claude.ai", "anthropic.com"], "grok": ["grok.com", "x.ai", "grok.x.com"], "その他AI": ["you.com", "poe.com", "felo.ai", "genspark.ai", "chat-assistant.persol-group.co.jp", "chat.mistral.ai", "phind.com", "kagi.com", "duckduckgo.com/aichat", "meta.ai", "iask.ai", "andisearch.com", "deepseek.com", "chat.qwen.ai", "notebooklm.google", "aistudio.google.com", "search.brave.com/summarizer"]};
const LEAD_AI_LABELS = {"chatgpt": "ChatGPT", "perplexity": "Perplexity", "gemini": "Gemini", "copilot": "Copilot", "claude": "Claude", "grok": "Grok", "その他AI": "その他AI"};
// AI 以外の参照元（上から順に当てる）。scripts/lead_reconcile.py の REF_LABELS と同じ（門が一致を確かめる）
const LEAD_REF_LABELS = [
  ['mail.google.com', 'Gmail（メール）'], ['outlook.live.com', 'Outlook（メール）'], ['outlook.office.com', 'Outlook（メール）'],
  ['mail.yahoo.co.jp', 'Yahoo!メール'], ['googleadservices.com', 'Google広告'], ['doubleclick.net', 'Google広告'],
  ['google.', 'Google検索'], ['bing.com', 'Bing検索'], ['search.yahoo.co.jp', 'Yahoo!検索'], ['yahoo.co.jp', 'Yahoo! JAPAN'],
  ['duckduckgo.com', 'DuckDuckGo'],
  ['ecosia.org', 'Ecosia'], ['naver.com', 'NAVER'], ['baidu.com', 'Baidu'], ['yandex.', 'Yandex'],
  ['facebook.com', 'Facebook'], ['fb.com', 'Facebook'], ['instagram.com', 'Instagram'], ['t.co', 'X'], ['x.com', 'X'],
  ['twitter.com', 'X'], ['linkedin.com', 'LinkedIn'], ['lnkd.in', 'LinkedIn'], ['youtube.com', 'YouTube'], ['youtu.be', 'YouTube'],
  ['threads.net', 'Threads'], ['threads.com', 'Threads'], ['note.com', 'note'], ['tiktok.com', 'TikTok'], ['line.me', 'LINE'],
];

function hostIs_(host, d) {
  if (d.indexOf('/') >= 0) return false;          // 場所つき（bing.com/chat）は参照元のドメインだけでは見分けられない
  if (d.slice(-1) === '.') return host.indexOf(d) === 0 || host.indexOf('.' + d) >= 0;     // google. → google.co.jp・www.google.com
  return host === d || host.slice(-d.length - 1) === '.' + d;
}

/** 参照元のドメイン・utm から流入の名前。自社の別サイトは「自社サイト（名前）」、送ったサイトそのものは未記録 */
function leadSource_(ref, utm, ad, ownHost) {
  const host = String(ref || '').trim().toLowerCase().replace(/^www\./, '');
  const u = String(utm || '').split('|');
  const src = String(u[0] || '').trim().toLowerCase();
  const med = String(u[1] || '').trim().toLowerCase();
  const name = function (h) {
    if (!h) return '';
    for (const k in LEAD_AI_DOMAINS) {
      if (LEAD_AI_DOMAINS[k].some(function (d) { return d.indexOf('.') < 0 ? h.indexOf(d) >= 0 : hostIs_(h, d); })) {
        return LEAD_AI_LABELS[k] || k;
      }
    }
    for (let i = 0; i < LEAD_REF_LABELS.length; i++) if (hostIs_(h, LEAD_REF_LABELS[i][0])) return LEAD_REF_LABELS[i][1];
    return '';
  };
  if (src) {
    const tag = '（utm: ' + u.map(function (x) { return String(x || '').trim(); }).filter(String).join(' / ') + '）';
    const paid = /^(cpc|ppc|paid|paidsearch|display|cpm)$/.test(med);
    const mail = /^(e-?mail|newsletter)$/.test(med) || /newsletter|mail/.test(src);
    return (name(src) || (mail ? 'メール' : src)) + (paid ? '（広告）' : '') + tag;
  }
  if (ad) return 'Google広告';
  if (!host) return '直接（ブックマーク・URLの入力・アプリなど）';
  const own = String(ownHost || '').toLowerCase().replace(/^www\./, '');
  if (own && (host === own)) return '未記録（記録を始める前の来訪）';
  const ai = name(host);
  if (ai) return ai;
  let m = {};
  try { m = siteMap_(); } catch (e) { m = {}; }               // サイト一覧を読めなくても受付は止めない
  for (const id in m) {
    const dom = String(m[id].domain || '').toLowerCase().replace(/^www\./, '');
    if (dom && host === dom) return '自社サイト（' + m[id].name + '）';
  }
  return '他サイト（' + host + '）';
}

function pathOf_(u) {
  const s = String(u || '').trim();
  if (!s) return '';
  const m = s.match(/^https?:\/\/[^\/?#]+([^?#]*)/i);
  return (m ? (m[1] || '/') : s.replace(/[?#].*$/, '')).slice(0, 120);
}

function hostOf_(u) {
  const m = String(u || '').match(/^https?:\/\/([^\/?#:]+)/i);
  return m ? m[1].toLowerCase() : '';
}

/** 12列目の文字列。「流入: …｜入口: …｜送信: …」。フォームが流入元を送ってこない（古いページ・転送）ときは「流入: 未記録」 */
function leadRoute_(d, referer) {
  const sent = pathOf_(d.send_page) || pathOf_(referer);
  const has = d.first_ref !== undefined || d.first_utm !== undefined || d.first_land !== undefined;
  const at = String(d.first_at || '').match(/^\d{4}-(\d{2})-(\d{2})$/);
  const src = has ? leadSource_(d.first_ref, d.first_utm, d.first_ad, hostOf_(referer)) : '未記録';
  const parts = ['流入: ' + src + (at ? '（初回 ' + at[1] + '/' + at[2] + '）' : '')];
  if (pathOf_(d.first_land)) parts.push('入口: ' + pathOf_(d.first_land));
  if (sent) parts.push('送信: ' + sent);
  return parts.join('｜');
}

// ── ロボットよけ（Cloudflare Turnstile）────────────────────────
// 合言葉の無い送信（補助金・コーポレートのページから直接届くもの）は、ページの部品が出した答え（cf-turnstile-response）を
// Cloudflare に確かめる。機械で大量に送られると台帳が埋まるうえ、送り主への自動返信で他人のアドレスへ当社のメールを
// 出させられ、MailApp の1日の上限を食い切ると本物の問い合わせの通知・自動返信まで止まる（2026-10-10 運用者の承認）。
// 合言葉つき（AI集客ラボの /api/lead・/api/subscribe）はサーバー側で確かめ済みなので、届いた結果を記録するだけ。
// false の間は記録するだけで断らない。3サイトとも本物のブラウザで ok が記録されたのを確かめ、合言葉なしでサーバーから
// 記録だけを送ってくる別事業のサイト（silent つき）に合言葉が届くようにしてから true にする（そのままだとその記録が落ちる）
const TURNSTILE_ENFORCE = false;
// 止めるかは、実際の記録を見て週次の bot_enforce.py が決める（本物の相談が断られていないことを確かめてから。
// 2026-10-11 運用者「自動ですべて」）。Script Properties の TURNSTILE_ENFORCE='1' で止める。上の決まりは手で止めるとき用
function turnstileEnforce_() {
  return TURNSTILE_ENFORCE || PropertiesService.getScriptProperties().getProperty('TURNSTILE_ENFORCE') === '1';
}

/**
 * 個人情報の保存期間（2026-10-11 運用者「顧客情報が漏れないように」「自動ですべて」）。持っていなければ漏れない。
 * 期限を過ぎた行は、お名前・メール・電話・本文などの個人の情報だけを消し、日付・サイト・種別・会社名・温度・対応状況は残す
 * （件数の集計と効果の測定はこれまでどおり）。既存客・契約中・成約の行は取引が続くので消さない。週次の pii_retention.py が呼ぶ
 */
const PII_KEEP_STATUS = { '成約': true, '契約中': true, '既存客': true };
const PII_DAYS = { lead: 365 * 3, noise: 365, check_mail: 365, check_ip: 90, review: 365 };
const PII_ERASED = '（保存期間を過ぎたため個人の情報を消しました ';

function piiOld_(v, days, now) {
  // 数値（行番号や件数が日付の列に入った行）は日付と見なさない。new Date(数値) は1970年になり、全部を古いと判定して消していた
  if (typeof v === 'number' || (typeof v === 'string' && /^\s*\d+(\.\d+)?\s*$/.test(v))) return false;
  const at = v && typeof v.getTime === 'function' ? v : new Date(v);
  return !isNaN(at.getTime()) && now - at.getTime() > days * 864e5;
}

function piiRetention_(b) {
  const now = Date.now();
  const dry = b && b.dry === true;
  const stamp = PII_ERASED + Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd') + '）';
  const out = { ok: true, dry: dry, lead: 0, noise: 0, check_mail: 0, check_ip: 0, review: 0 };
  // 問い合わせ: E お名前・F ご担当者様・G メール・H 電話・I ご相談内容・J 診断・詳細
  const sh = sheet_('問い合わせ');
  if (sh.getLastRow() > 1) {
    const rows = sh.getRange(2, 1, sh.getLastRow() - 1, 14).getValues();
    rows.forEach(function (r, i) {
      if (String(r[8] || '').indexOf(PII_ERASED) === 0 || PII_KEEP_STATUS[String(r[13] || '').trim()]) return;
      const noise = r[12] === LEAD_SALES || r[12] === LEAD_TEST || String(r[13] || '').trim() === '対応不要';
      if (!piiOld_(r[0], noise ? PII_DAYS.noise : PII_DAYS.lead, now)) return;
      out[noise ? 'noise' : 'lead']++;
      if (!dry) sh.getRange(i + 2, 5, 1, 6).setValues([['', '', '', '', stamp, '']]);
    });
  }
  // AI紹介チェック: B メール（1年）・K IPアドレス（90日。1日の回数の上限にしか使わない）
  const ck = book_().getSheetByName('AI紹介チェック');
  if (ck && ck.getLastRow() > 1) {
    const rows = ck.getRange(2, 1, ck.getLastRow() - 1, 11).getValues();
    rows.forEach(function (r, i) {
      if (r[1] && piiOld_(r[0], PII_DAYS.check_mail, now)) {
        out.check_mail++;
        if (!dry) ck.getRange(i + 2, 2).setValue('');
      }
      if (r[10] && piiOld_(r[0], PII_DAYS.check_ip, now)) {
        out.check_ip++;
        if (!dry) ck.getRange(i + 2, 11).setValue('');
      }
    });
  }
  // 自動回答: B メール（1年）
  const rv = book_().getSheetByName('自動回答');
  if (rv && rv.getLastRow() > 1) {
    rv.getRange(2, 1, rv.getLastRow() - 1, 2).getValues().forEach(function (r, i) {
      if (r[1] && piiOld_(r[0], PII_DAYS.review, now)) {
        out.review++;
        if (!dry) rv.getRange(i + 2, 2).setValue('');
      }
    });
  }
  return out;
}

/**
 * 止める・戻す（合言葉つきの action。AI 用の合言葉では通らない）。
 * 手で止めた（manual）印は、週次の自動の判断が「断る」へ戻すのを止める。断られた本物の相談は台帳に残らないため、
 * 印が無いと翌週の判断が同じ材料で再び切り替えていた（2026-10-11 の点検）。resume で印を外し、その時刻より後の記録で判断し直す
 */
function botEnforce_(b) {
  const props = PropertiesService.getScriptProperties();
  if (b.resume === true) {
    props.deleteProperty('TURNSTILE_MANUAL_OFF');
    props.setProperty('TURNSTILE_RESUMED_AT', new Date().toISOString());
  }
  if (b.on === true) {
    if (props.getProperty('TURNSTILE_MANUAL_OFF')) return Object.assign({ ok: false, error: 'manual_off' }, botEnforceState_());
    props.setProperty('TURNSTILE_ENFORCE', '1');
  } else if (b.on === false) {
    props.deleteProperty('TURNSTILE_ENFORCE');
    if (b.manual === true) props.setProperty('TURNSTILE_MANUAL_OFF', new Date().toISOString());
  }
  return Object.assign({ ok: true }, botEnforceState_());
}

function botEnforceState_() {
  const props = PropertiesService.getScriptProperties();
  return { enforce: turnstileEnforce_(), manual_off: props.getProperty('TURNSTILE_MANUAL_OFF') || '',
           resumed_at: props.getProperty('TURNSTILE_RESUMED_AT') || '' };
}
// gas_deploy.py が .env の TURNSTILE_SECRET で埋める。Script Properties に同じ名前があればそちらを使う
const TURNSTILE_KEY_FILL = 'TURNSTILE_SECRET_XXXXXXXX';
// サーバー側でロボットよけを確かめてから記録だけを送ってくる別事業のサイトのための、フォーム専用の合言葉。
// 本体の合言葉（SHARED_SECRET）と違って管理の操作は開けず、フォームの送信を「サーバーで確認済み」と扱うことにだけ使う
// （2026-10-10 運用者の承認）。gas_deploy.py が .env の HUB_FORM_SECRET で埋める。短い・空のままなら誰も信用しない
const FORM_SECRET = 'FORM_SECRET_XXXXXXXX';

function formTrusted_(body) {
  return FORM_SECRET.length >= 24 && FORM_SECRET.indexOf('XXXXXXXX') < 0 && body.form_secret === FORM_SECRET;
}
const BOT_REFUSAL = 'ロボットでないことの確認ができませんでした。ページを読み込み直してもう一度お送りいただくか、'
  + '06-4305-7547 までお電話ください。';
// 断った送信を表に残すのは1時間に60件まで。大量に送られたときに、記録の表まで埋めさせない
const BOT_LOG_REFUSED_PER_HOUR = 60;

function turnstileSecret_() {
  const p = PropertiesService.getScriptProperties().getProperty('TURNSTILE_SECRET');
  if (p) return p;
  return TURNSTILE_KEY_FILL.indexOf('XXXXXXXX') < 0 ? TURNSTILE_KEY_FILL : '';
}

/** 答えを Cloudflare に確かめる。result は ok / none（答えが無い）/ invalid / error（確かめられない）/ unset（鍵が無い） */
function turnstileVerify_(token) {
  const secret = turnstileSecret_();
  if (!secret) return { result: 'unset' };
  const t = String(token || '').trim();
  if (!t) return { result: 'none' };
  // 形の明らかに違う答えは問い合わせずに不正とする（外への問い合わせの1日の上限を食わせない）
  if (t.length > 2048 || !/^[\x21-\x7e]+$/.test(t)) return { result: 'invalid', codes: 'format' };
  try {
    const r = UrlFetchApp.fetch('https://challenges.cloudflare.com/turnstile/v0/siteverify',
      { method: 'post', payload: { secret: secret, response: t }, muteHttpExceptions: true });
    if (r.getResponseCode() >= 500) return { result: 'error', codes: 'http' + r.getResponseCode() };
    const j = JSON.parse(r.getContentText() || '{}');
    return { result: j.success ? 'ok' : 'invalid', host: String(j.hostname || ''),
             codes: (j['error-codes'] || []).join(',') };
  } catch (err) {
    return { result: 'error', codes: String(err).slice(0, 80) };
  }
}

/**
 * 1件の送信を確かめて記録し、断るかを返す。答えの欄は台帳に残さないよう d から消す。
 * 確かめられない（error）・鍵が無い（unset）ときは断らない（Cloudflare の不調で本物の問い合わせを落とさない）。
 * 疎通確認（@pipeline-check.invalid）は断らない（答えがあれば確かめて記録はする）
 */
function botCheck_(body, d, site, type, probe) {
  const token = d['cf-turnstile-response'] || body['cf-turnstile-response'] || '';
  delete d['cf-turnstile-response'];
  delete body['cf-turnstile-response'];
  // 答えが無いまま送ったときの、ページの部品の状態（「状態:待った秒」）。記録の codes に page-<状態> と残し、台帳には残さない。
  // 本物の相談が none になった2件（2026-11-06・11-10）は、読めなかったのか待ち切れなかったのかが分からなかった
  const state = String(d.ts_state || body.ts_state || '').replace(/[^a-z0-9:]/gi, '').slice(0, 16);
  delete d.ts_state;
  delete body.ts_state;
  const trusted = (!!SHARED_SECRET && body.secret === SHARED_SECRET) || formTrusted_(body);
  // フォーム専用の合言葉は、台帳の「その他項目」や通知に残さない（d と body が同じものの送り元がある）
  delete d.form_secret;
  delete body.form_secret;
  let v;
  if (trusted) {
    const s = body.turnstile || {};
    if (!s.result) return { refuse: false };     // 確かめない送り元（転送・AI紹介チェックの記録）は記録もしない
    v = { result: clean_(s.result), host: s.host, codes: s.codes };
  } else {
    v = turnstileVerify_(token);
    if (v.result === 'unset') return { refuse: false };
    if (v.result === 'none') v.codes = 'page-' + (state || 'unknown');
  }
  const refuse = turnstileEnforce_() && !trusted && !probe && (v.result === 'none' || v.result === 'invalid');
  botLog_(site, trusted ? 'サーバーで確認' : 'ページから直接', type, v, probe, refuse);
  return { refuse: refuse, result: v.result };
}

function botSheet_() {
  const ss = book_();
  let sh = ss.getSheetByName('ロボットよけ');
  if (!sh) {
    sh = ss.insertSheet('ロボットよけ');
    sh.appendRow(['日時', 'サイト', '経路', '種別', '結果', 'ドメイン', '理由', '疎通確認', '処置']);
  }
  return sh;
}

/** 記録は失敗しても問い合わせを止めない（記録より受付が先） */
function botLog_(site, route, type, v, probe, refused) {
  try {
    if (refused) {
      const c = CacheService.getScriptCache();
      const k = 'bot_refused_' + Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyyMMddHH');
      const n = Number(c.get(k) || 0) + 1;
      c.put(k, String(n), 3700);
      if (n > BOT_LOG_REFUSED_PER_HOUR) return;
    }
    botSheet_().appendRow(cells_([new Date(), clean_(site), route, clean_(type), clean_(v.result), clean_(v.host),
                                  clean_(v.codes), probe ? '疎通確認' : '', refused ? '断った' : '受付']));
  } catch (err) {
    console.error('ロボットよけの記録に失敗: ' + err);
  }
}

/** AI集客ラボの受付（lead.js が断った送信・subscribe.js）から合言葉つきで届く記録 */
function botLogAction_(b) {
  const s = b.turnstile || {};
  if (!s.result) return { ok: false, error: 'turnstile.result が必要です' };
  botLog_(siteLabel_(b.site) || '（不明）', 'サーバーで確認', b.type || '', s, b.probe === true, b.refused === true);
  return { ok: true };
}

/** 直近の記録の集計（断るかを決める前に読む）。個人の情報は記録していない */
function botStatus_(b) {
  const days = Math.min(Number(b.days) || 7, 90);
  const since = new Date(Date.now() - days * 864e5);
  const sh = botSheet_();
  const counts = {};
  const recent = [];
  if (sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 9).getValues().forEach(function (r) {
      const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
      if (!(at >= since)) return;
      const k = [r[1], r[2], r[4], r[7] ? '疎通確認' : '', r[8]].join('｜');
      counts[k] = (counts[k] || 0) + 1;
      recent.push([at.toISOString()].concat(r.slice(1).map(String)));
    });
  }
  // all: 切り替えの判断（bot_enforce.py）が全部の行を時刻で台帳と突き合わせる。行に個人の情報は無い
  return Object.assign({ ok: true, days: days, secret: !!turnstileSecret_(), counts: counts,
           recent: b.all ? recent : recent.slice(-20) }, botEnforceState_());
}

/**
 * フォーム受付の入口。hub.gs の doPost から、action が無いときに呼ばれる。
 * @param {Object} body  { site, type, name, email, ... } もしくは { data: {...} }
 */
function form_(body) {
  // 転送（forwardToHub_）は data の中に入れて送ってくる。直接送信は平置き。
  const d = body.data && Object.keys(body.data).length ? body.data : body;
  // 本文の項目名はサイトごとに違う（コーポレートは detail）。message に寄せないと
  // 転送された問い合わせが「必須項目が入力されていません」で弾かれ、台帳に残らなかった
  if (!body_(d.message)) d.message = d.detail || d.body || d.topic || '';
  // コーポレートは「ご相談内容」（service）が必須の選択で、詳細（detail）は任意。詳細が空でも相談として受け付ける。
  // 以前は本文が空だと「必須項目が入力されていません」で弾き、詳細を書かない相談がすべて失われていた（2026-10-07 判明）
  if (!body_(d.message) && clean_(d.service)) d.message = '【ご相談の種類】' + clean_(d.service) + '（詳細は未記入）';
  // 必須の判定は、下で任意の項目を添える前の本文で行う（添えた後だと、本文が空でも通ってしまう）
  const hasBody = !!body_(d.message);
  // 任意の「希望の連絡方法」「相談したい時期」は列を増やさず本文の末尾に添える（3サイト共通・台帳の列ずれを起こさない）
  const extra = [['希望の連絡方法', d.contact_way], ['相談したい時期', d.contact_when]]
    .filter(function (p) { return clean_(p[1]); })
    .map(function (p) { return '【' + p[0] + '】' + clean_(p[1]); });
  if (extra.length) d.message = (body_(d.message) ? String(d.message) + '\n\n' : '') + extra.join('\n');
  const type = String(d.type || 'contact');
  const site = siteLabel_(body.site || d.site) || '（不明）';
  const name = clean_(d.name);
  const email = clean_(d.email);

  if (d.website) return { ok: true };            // 隠しフィールド＝Bot

  // 種別ごとに必要な項目が違う。診断は本文を書かせないため message を求めない。
  if (!email || !isEmail_(email)) {
    return { ok: false, error: 'メールアドレスの形式をご確認ください。' };
  }
  if (type === 'contact' && (!name || !hasBody)) {
    return { ok: false, error: '必須項目が入力されていません。' };
  }
  if ((type === 'diagnosis' || type === 'site_audit') && !name) {
    return { ok: false, error: 'お名前をご入力ください。' };
  }

  // 自動返信に送り主の文（診断の直し方・AI紹介チェックの結果）を載せてよいのは、当社のサーバーが作って合言葉つきで送ったものだけ。
  // フォーム専用の合言葉（form_secret）はお客様のページに書かれて誰でも読めるので、ここでは信用しない（2026-10-24 の点検）
  const server = !!SHARED_SECRET && body.secret === SHARED_SECRET;
  // ロボットよけ（Turnstile）。記録だけの間（TURNSTILE_ENFORCE=false）は断らない。疎通確認は断らない
  const probe = /@pipeline-check\.invalid$/i.test(email);
  const bot = botCheck_(body, d, site, type, probe);

  // 週次の疎通確認（lead_probe.py）。本物と同じ経路を通ったことだけを記録し、台帳にも通知にも出さない。
  // 2026-09-18 に診断の送信2件が台帳にもメールにも残らず失われ、気づくまで10日かかった
  // 送信元の列は本物の台帳と同じ「流入: …｜入口: …｜送信: …」の形（各サイトのフォームが流入の欄を送っているかも確かめられる）
  if (probe) {
    probeSheet_().appendRow(cells_([new Date(), site, type, leadRoute_(d, String(body.referer || d.referer || '')).slice(0, 200)]));
    return { ok: true, probe: true };
  }
  // 台帳・通知・自動返信・配信停止のどれにも入る前に断る（配信停止も、他人のアドレスへ確認メールを出させられる）
  if (bot.refuse) return { ok: false, error: BOT_REFUSAL };

  // 配信停止（補助金サイトの /unsubscribe/）は問い合わせではない。台帳・担当への通知・自動返信・後追いに入れず、
  // 配信除外に残して本人へ停止の確認だけを返す。以前は問い合わせの1行として台帳に入り、担当へ通知され、
  // 本人には問い合わせ用の自動返信（3営業日以内にご連絡します・動画の案内）が届いていた（2026-10-08）
  if (type === 'unsubscribe') return unsubscribe_(email, site);

  // 相談・売り込み・テストの見分け（決まりと正規表現だけ。AI は使わない）。先に台帳へ書いてから見分けた結果を温度の列に入れる。
  // 売り込みは送り主への自動返信だけを止める。担当への通知は判定に関係なく、件名に印を付けて必ず出す
  // （「弊社サービス」「業務提携」は本物の相談にも入りうる。最後は人が判断する）
  const referer = String(body.referer || d.referer || '');
  const testRule = leadTestRule_(email, site);
  const pre = testRule ? LEAD_TEST
    : (type === 'contact' && isSales_(body_(d.message)) ? LEAD_SALES : leadTemp_(type, d.message, d, referer));
  const saved = leadSave_(site, type, pre, d, leadRoute_(d, referer));
  let kind = { kind: pre === LEAD_TEST ? 'テスト' : (pre === LEAD_SALES ? '売り込み' : '相談'), reason: testRule, by: '決まり' };
  let temp = pre;
  try {
    kind = leadKind_(site, type, d, email);
    temp = leadTempOf_(kind, type, d, referer);
    leadSetKind_(saved, temp, leadKindNote_(kind));
  } catch (err) {
    console.error('問い合わせの見分けに失敗（記録は済んでいます）: ' + err);
  }
  const sales = temp === LEAD_SALES;
  const silent = body.silent === true || body.silent === 'true';
  // 記録は済んでいる。メールで失敗しても、送信者にはエラーを返さない。
  // ここで例外を投げると、問い合わせが届いていないと誤解される。
  const warn = [];
  if (!silent) {
    try {
      leadNotify_(site, type, temp, d, referer, kind, leadRoute_(d, referer));
    } catch (err) {
      warn.push('通知メール: ' + err);
    }
    if (!sales) {
      try {
        leadReply_(site, type, d, server);
      } catch (err) {
        warn.push('自動返信: ' + err);
      }
    }
  }
  if (warn.length) {
    console.error('メール送信に失敗（記録は済んでいます）: ' + warn.join(' / '));
    try {
      // 列は 日時・サイト・工程・エラー内容・対応・状態 の6つ。5列で書くと「未対応」が
      // 対応の列に入り、状態（6列目）を数えるダッシュボードと errorSync_ から見えなくなる
      sheet_('エラーログ').appendRow(cells_([new Date(), site, 'メール送信', warn.join(' / '), '', '未対応']));
    } catch (e2) {}
  }
  // 温度（社内の見立て）と台帳の行番号（＝問い合わせの総数）は送信者に返さない。誰でも送れるフォームの返事のため
  return { ok: true };
}

/**
 * 配信停止の受付（form_ から）。配信除外に「配信停止」の区分で足す。
 * ステップメール・自動フォロー・測り直しは、送る前にこの一覧を見る（excluded_）。
 * 本人へは停止の確認を1通だけ返す。停止済みのアドレスには送り直さない（同じ宛先へ何度も送らせない）。
 * ページは already を見て「確認メールをお送りしました」と書くかを決める
 */
function unsubscribe_(email, site) {
  const addr = String(email || '').trim().toLowerCase();
  if (excludeSet_().emails[addr]) return { ok: true, already: true };
  excludeSheet_().appendRow(cells_([addr, '', '配信停止', '配信停止のフォーム（' + site + '）',
    Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd'), '配信停止フォーム']));
  // 停止の記録は済んでいる。確認メールで失敗しても、送信者にはエラーを返さない（停止できていないと誤解される）
  try {
    MailApp.sendEmail({ to: addr, subject: '配信停止のお手続きが完了しました（セブンセンシズ株式会社）',
      body: ['当社からのご案内メールの配信を停止しました。',
             '今後、ご案内メールはお送りしません（お問い合わせへの返信など、お取引に必要なご連絡は除きます）。'].join('\n')
            + '\n' + REPLY_FOOT,
      name: 'セブンセンシズ株式会社', replyTo: NOTIFY_TO });
  } catch (err) {
    console.error('配信停止の確認メールに失敗（停止の記録は済んでいます）: ' + err);
  }
  return { ok: true };
}

/** リードの温度。診断とサイト診断は、自社の情報を差し出しているので高く見る */
// 流入経路で温度を1段上げる。料金・サービス・診断・費用系の記事から来た人は、
// 「相談」と書いていなくても導入を検討している
const LEAD_HOT_PATHS = /\/lp\b|\/service|\/diagnosis|\/tools\/|\/price|\/plan|hiyou|souba|daikou|gaichuu|contact/i;

function leadTemp_(type, message, d, referer) {
  if (type === 'diagnosis' || type === 'site_audit') return 'HOT';
  let level = 0;                                   // 0=COOL 1=WARM 2=HOT
  if (type === 'contact') {
    const msg = String(message || '');
    level = LEAD_HOT_WORDS.some(function (w) { return msg.indexOf(w) !== -1; }) ? 2 : 1;
  }
  // 会社名と電話番号の両方がある＝連絡を受ける前提で書いている
  if (d && clean_(d.company) && clean_(d.tel || d.phone)) level++;
  if (referer && LEAD_HOT_PATHS.test(String(referer))) level++;
  return ['COOL', 'WARM', 'HOT'][Math.min(level, 2)];
}

/** 「問い合わせ」タブへ記録する。24時間以内の同一メールは既存行にまとめる。{ row, merged } を返す。
 * route は12列目（送信元ページ）に入れる流入経路の文字列（leadRoute_） */
function leadSave_(site, type, temp, d, route) {
  const sh = sheet_('問い合わせ');
  const email = clean_(d.email);
  const now = new Date();

  const last = sh.getLastRow();
  if (last > 1) {
    const vals = sh.getRange(2, 1, last - 1, 7).getValues();
    for (let i = vals.length - 1; i >= 0; i--) {
      const t = vals[i][0];
      if (String(vals[i][6]).toLowerCase() !== email.toLowerCase()) continue;
      if (!(t instanceof Date) || now - t > LEAD_DUP_WINDOW_MS) break;
      // 既存行の「その他項目」へ追記する（別々の行にすると同一人物と分からない）
      // 追記先は「診断・詳細」(10列目)。13列目は温度なので上書きしてはいけない。
      const r = i + 2;
      const RANK = { HOT: 3, WARM: 2, COOL: 1 };
      const before = String(sh.getRange(r, 13).getValue() || '');
      // 診断を出した人が後から相談してきたときに、温度が下がらないようにする
      if ((RANK[temp] || 0) > (RANK[before] || 0)) sh.getRange(r, 13).setValue(temp);
      const cur = String(sh.getRange(r, 10).getValue() || '');
      // 読み戻した値は先頭の ' が外れているので、書き戻す前にもう一度消毒する
      sh.getRange(r, 10).setValue(cells_([
        (cur ? cur + '\n' : '') + Utilities.formatDate(now, 'Asia/Tokyo', 'MM/dd HH:mm')
        + ' 再送信(' + (LEAD_TYPE_LABELS[type] || type) + ') ' + leadDetail_(type, d)])[0]);
      return { row: r, merged: true };
    }
  }

  // AI紹介チェック（受付の type は diagnosis）は、30秒のサイト診断などの「無料診断」と分けて「AIチェック」と書く
  // （2026-10-20 運用者の決定: 問い合わせの台帳に AIチェックとして入れ、後追いの対象にする。後追いは toolKind_ が詳細欄で見分ける）
  const label = /AI紹介チェック/.test(String(d.form_type || '')) ? LEAD_TYPE_LABELS.ai_check : (LEAD_TYPE_LABELS[type] || type);
  sh.appendRow(cells_([
    now, site, label, clean_(d.company), clean_(d.name), '',
    email, clean_(d.tel || d.phone), body_(d.message || d.body),
    // 流入経路は80字で切る clean_ を通さない（入口・送信のページまで入れると80字を超える）
    leadDetail_(type, d), '', String(route || '').replace(/[\r\n]+/g, ' ').slice(0, 200), temp, '未対応',
  ]));
  return { row: sh.getLastRow(), merged: false };
}

/** 診断・監査の結果を1つの文字列にまとめる（列を増やさず後から読める形にする） */
function leadDetail_(type, d) {
  // パートナー経由（/lp/?ref=ID）なら、どの種別でも紹介元を先頭に書く
  const base = leadDetailBase_(type, d);
  const ref = clean_(d.ref);
  return ref && base.indexOf('紹介元') < 0 ? ('紹介元 ' + ref + (base ? ' / ' + base : '')) : base;
}

function leadDetailBase_(type, d) {
  if (type === 'diagnosis' && d.diagnosis) {
    const g = d.diagnosis;
    const parts = [DIAG_KIND_LABELS[g.kind] || g.kind || '診断'];
    if (g.total !== undefined) parts.push('総合 ' + g.total + '/100');
    if (g.grade) parts.push('判定 ' + g.grade);
    if (g.scores) {
      for (const k in g.scores) parts.push(k + ':' + g.scores[k]);
    }
    return parts.join(' / ');
  }
  if (type === 'site_audit' && d.audit) {
    const a = d.audit;
    const n = a.fixes ? String(a.fixes).split('\n').filter(String).length : 0;
    return ['対象 ' + (a.url || ''), '総合 ' + (a.total || '') + '/100',
            a.grade ? '判定 ' + a.grade : '', n ? '未対応 ' + n + '項目' : ''].filter(String).join(' / ');
  }
  // secret・action・data は転送や直接の送信に付く運びの項目（合言葉を台帳の詳細欄へ書き写さない）
  const known = ['type', 'site', 'name', 'company', 'email', 'tel', 'phone', 'secret', 'action', 'data',
                 'message', 'body', 'referer', 'website', 'ts', 'formKey', 'ref', 'cf-turnstile-response', 'turnstile', 'form_secret',
                 'audit_url', 'audit_score', 'audit_grade', 'audit_fixes',
                 // 流入経路の欄は12列目にまとめて入れる（leadRoute_）。silent は別事業のサイトが送る通知止めの印
                 'first_ref', 'first_utm', 'first_ad', 'first_land', 'first_at', 'send_page', 'silent'];
  return Object.keys(d)
    .filter(function (k) { return known.indexOf(k) < 0 && k.charAt(0) !== '_'; })
    .map(function (k) { return k + ': ' + JSON.stringify(d[k]); }).join(' / ');
}

/**
 * 相談内容など、長い本文のためのもの。
 *
 * clean_() は件名や会社名のための関数で、改行を空白に潰して80字で切る。
 * これを相談内容にも使っていたため、**届いた相談が80字で切れていた**。
 * 実際に「インド人新卒採用支援サービスを…検索され」でちょうど80字で途切れた
 * 問い合わせが届き、続きが読めなかった。台帳にも切れたまま保存されていた。
 *
 * 本文は改行が意味を持つ。潰さずに残す。長さの上限は、送信側
 * （functions/api/lead.js）が 2000字で切っているので、それを超える値にして
 * ここでは実質切らない。ただし無制限にはしない（壊れた入力で台帳が壊れるため）。
 */
function body_(s) {
  return String(s == null ? '' : s)
    .replace(/\r\n?/g, '\n')      // 改行コードを揃える。改行自体は残す
    .replace(/\u0000/g, '')       // 制御文字だけ落とす
    .slice(0, 5000)
    .trim();
}

/** 社内向けの通知。温度を件名に出して、見た瞬間に優先度が分かるようにする */
function leadNotify_(site, type, temp, d, referer, kind, route) {
  // 売り込み・テストも必ず届ける（見分けを誤っても、担当が件名と判定の理由を見て拾える）
  const tag = { HOT: '🔥【HOT】', WARM: '🌤【WARM】', COOL: '❄️【COOL】', '営業': '📮【売り込みの可能性】',
                'テスト': '🧪【テスト】' }[temp] || '';
  const label = LEAD_TYPE_LABELS[type] || type;
  const lines = ['サイト: ' + site, '種別: ' + label, '温度: ' + temp];
  if (kind) {
    lines.push(leadKindNote_(kind));
    if (kind.kind !== '相談') {
      lines.push('※ 相談でしたら、台帳の温度の列を HOT・WARM・COOL のどれかに直してください（問い合わせの件数に入ります）'
        + (temp === LEAD_SALES ? '。送り主への自動返信は送っていません' : ''));
    }
  }
  lines.push('');
  lines.push('会社・店舗: ' + clean_(d.company), 'お名前: ' + clean_(d.name),
             'メール: ' + clean_(d.email), '電話: ' + clean_(d.tel || d.phone), '');
  if (body_(d.message)) lines.push('ご相談内容:', body_(d.message), '');
  const detail = leadDetail_(type, d);
  if (detail) lines.push('詳細: ' + detail, '');
  // 既存のお客様からの連絡は、担当が一目で分かるようにする（ステップメールも送られない）。
  // 配信除外には配信停止の手続きをしただけの人も入るので、「既存のお客様」と決めつけない
  try {
    const a = d.audit || {};
    if (excluded_(excludeSet_(), d.email, a.url ? '対象 ' + a.url : '')) {
      lines.unshift('※ 配信除外に登録があります（既存のお客様か、配信停止の手続き済みの方。自動のご案内メールは送りません）', '');
    }
  } catch (e) {}
  lines.push('流入経路: ' + (route || leadRoute_(d, referer)),
             '台帳: ' + book_().getUrl());

  const opts = {
    to: NOTIFY_TO,
    subject: tag + '【' + site.split(' ')[0] + '】' + label + ': '
           + clean_(d.company) + ' ' + clean_(d.name) + '様',
    body: lines.join('\n'),
  };
  if (isEmail_(d.email)) opts.replyTo = clean_(d.email);
  MailApp.sendEmail(opts);
  // HOTは待たせない。スクリプトのプロパティに SLACK_WEBHOOK_URL があればSlackにも送る
  if (temp === 'HOT') {
    try {
      const hook = PropertiesService.getScriptProperties().getProperty('SLACK_WEBHOOK_URL');
      if (hook) {
        UrlFetchApp.fetch(hook, { method: 'post', contentType: 'application/json',
          payload: JSON.stringify({ text: opts.subject + '\n' + lines.join('\n') }),
          muteHttpExceptions: true });
      }
    } catch (e) { Logger.log('Slack通知に失敗: ' + e); }
  }
}

const REPLY_FOOT = ['', '─────────────', 'セブンセンシズ株式会社',
                    '〒537-0003 大阪府大阪市東成区神路1丁目7-4 コンフォートビル901・902',
                    'TEL 06-4305-7547 / info.ai@7senses.co.jp', ''].join('\n');
// 無料ツールの結果メールに添える案内（文言は運用者が決めたもの。変えない）。
// 返信はAIが結果をもとに返す（reviewReply）。人が見ているとは書かない
const REVIEW_OFFER = ['', '▼ 最初に直す1か所を、無料でお返事します',
  '今回の結果をもとに、御社がまず直すべき1か所と、その直し方をお返事します。',
  'このメールに「見てほしい」とだけご返信ください（2〜3営業日以内）。', ''].join('\n');

// 問い合わせへの自動返信に添える「ご連絡までの間にご覧いただける資料」。サイトごとに、そのサイトの公開済みのものだけ。
// 補助金の相談に AI集客ラボ（AIO）の動画と LP を添えていて、相談した内容と関係のない営業メールになっていた
// （followUp が補助金・コーポレートの行を外しているのと同じ理由。2026-10-08）。コーポレート（経理BPO）には添える資料が無い。
// サイト欄は表示名「名前 (ドメイン)」か、サイト一覧に無ければサイトID。ID・ドメイン・名前のどれかを含めば当てる
const REPLY_MATERIALS = [
  { keys: ['ai-lab', 'ai.7senses.co.jp', 'AI集客ラボ'], lines: [
    '・なぜ今AI検索対策なのか（PR動画・約21分）',
    '  https://ai.7senses.co.jp/videos/aio-pr.mp4',
    '・運用の実態（システムの画面そのまま・約14分）',
    '  https://ai.7senses.co.jp/videos/console-demo.mp4',
    '・提案資料の説明動画（約18分）',
    '  https://ai.7senses.co.jp/videos/doc-guide.mp4',
    '・サービス案内と無料診断',
    '  https://ai.7senses.co.jp/lp/'] },
  { keys: ['subsidy', 'lp.7senses.co.jp', 'AI導入補助金サポート'], lines: [
    '・補助金申請サポートの内容と、ご相談から申請までの流れ（申請はお客様、当社は相談・助言）',
    '  https://lp.7senses.co.jp/service/hojokin/',
    '・AI導入補助金の要項・必要書類のまとめ',
    '  https://lp.7senses.co.jp/youkou/',
    '・AIに補助金のことを聞いた調査（答えが割れた問いと、公募要領での確かめ方）',
    '  https://lp.7senses.co.jp/research/ai-hojokin/'] },
];

function replyMaterials_(site) {
  const s = String(site || '');
  const hit = REPLY_MATERIALS.filter(function (m) {
    return m.keys.some(function (k) { return s.indexOf(k) >= 0; });
  })[0];
  if (!hit) return '';
  return ['', '▼ ご連絡までの間にご覧いただける資料'].concat(hit.lines).concat(['']).join('\n');
}

// 自動返信の回数の上限。他人のアドレスを入れて当社名義のメールを何通も出させない・MailApp の1日の上限を食い切らせない。
// 宛先ごとは6時間（Apps Script のキャッシュが持てる最長。24時間を渡すと例外になり、数えられずに素通りした）
const REPLY_PER_ADDRESS = 3;
const REPLY_PER_HOUR = 40;
const CACHE_MAX_SEC = 21600;

/**
 * 回数の上限（Cloudflare の受付から合言葉つきで呼ばれる）。limits: [{ key, limit, sec }]。
 * 全部が上限の内なら全部を1つ数えて allowed: true。どれかが上限なら数えずに allowed: false と、その名前を返す
 */
function rateHit_(b) {
  const limits = (Array.isArray(b.limits) ? b.limits : []).slice(0, 6).filter(function (x) {
    return x && /^[A-Za-z0-9_:-]{1,80}$/.test(String(x.key)) && Number(x.limit) > 0;
  });
  if (!limits.length) return { ok: false, error: 'limits が必要です' };
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return { ok: false, error: 'busy' };
  try {
    const c = CacheService.getScriptCache();
    const keys = limits.map(function (x) { return 'rate_' + x.key; });
    const now = c.getAll(keys) || {};
    for (let i = 0; i < limits.length; i++) {
      if (Number(now[keys[i]] || 0) >= Number(limits[i].limit)) return { ok: true, allowed: false, hit: String(limits[i].key).split('_')[0] };
    }
    limits.forEach(function (x, i) {
      c.put(keys[i], String(Number(now[keys[i]] || 0) + 1), Math.min(Math.max(Number(x.sec) || 3600, 60), CACHE_MAX_SEC));
    });
    return { ok: true, allowed: true };
  } finally {
    lock.releaseLock();
  }
}

/** 自動返信を送ってよいか（宛先ごと6時間・全体1時間）。数えられないときは送る（本物の返信を落とさない） */
function replyAllowed_(email) {
  try {
    const c = CacheService.getScriptCache();
    const ka = 'reply_addr_' + Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,
      String(email).toLowerCase())).slice(0, 32);
    const kh = 'reply_hour_' + Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyyMMddHH');
    const na = Number(c.get(ka) || 0), nh = Number(c.get(kh) || 0);
    if (na >= REPLY_PER_ADDRESS || nh >= REPLY_PER_HOUR) return false;
    c.put(ka, String(na + 1), CACHE_MAX_SEC);
    c.put(kh, String(nh + 1), 3700);
    return true;
  } catch (err) {
    console.error('自動返信の回数を数えられませんでした: ' + err);
    return true;
  }
}

/** 宛名。長い文や URL は宛名にしない（当社名義のメールに外から好きな文を載せさせない） */
function replyName_(s) {
  const n = clean_(s).trim();
  return n && n.length <= 50 && !/:\/\/|www\.|https?:/i.test(n) ? n : 'ご担当者';
}

/** 診断の点数（数字だけ。0〜100 に収まらない値・数字でない値は載せない） */
function score_(v) {
  const n = Number(v);
  return typeof v !== 'boolean' && v !== '' && v !== null && isFinite(n) && n >= 0 && n <= 100 ? Math.round(n) : null;
}

/** 診断の見出し・判定（短い文だけ。URL を含むものは載せない） */
function label_(s, max) {
  const t = clean_(s).trim();
  return t && t.length <= max && !/:\/\/|www\.|https?:|@/i.test(t) ? t : '';
}

/**
 * 送信者への自動返信。種別ごとに文面を変える。
 * server: 当社のサーバーが合言葉つきで送ったか。そうでない送信は、送り主の文（直し方・URL・結果の文）を本文に載せない
 */
function leadReply_(site, type, d, server) {
  const email = clean_(d.email);
  if (!isEmail_(email)) return;
  if (!replyAllowed_(email)) {
    console.warn('自動返信の上限に達したため送りませんでした（記録と担当への通知は済んでいます）');
    return;
  }
  const name = replyName_(d.name);
  const foot = REPLY_FOOT;
  let subject = 'お問い合わせありがとうございます';
  let body = '';
  let inquiry = false;
  let offer = '';

  if (type === 'diagnosis' && d.diagnosis) {
    const g = d.diagnosis;
    subject = '【診断結果】' + (DIAG_KIND_LABELS[g.kind] || '無料診断') + 'のご回答ありがとうございます';
    // 診断はページ（補助金・コーポレート）で計算して直接届く。見出しは短い文・点数は数字だけ載せる
    const rows = [];
    if (g.scores && typeof g.scores === 'object') {
      Object.keys(g.scores).slice(0, 12).forEach(function (k) {
        const label = label_(k, 30), v = score_(g.scores[k]);
        if (label && v !== null) rows.push('  ' + label + ': ' + v + ' / 100');
      });
    }
    const total = score_(g.total), grade = label_(g.grade, 30);
    body = [name + ' 様', '', 'このたびは無料診断にご回答いただきありがとうございます。',
            '結果をお送りします。', '',
            '総合スコア: ' + (total !== null ? total + ' / 100' : '算出中'),
            grade ? '判定: ' + grade : '', '',
            rows.length ? '項目別' : '', rows.join('\n'), '',
            '結果の読み解きや、次に何から着手すべきかのご相談は無料で承っています。',
            'このメールにご返信ください。3営業日以内にご連絡します。'].filter(function (x) {
      return x !== '';
    }).join('\n');
    offer = REVIEW_OFFER;
  } else if (type === 'site_audit' && d.audit) {
    // 対象URL・判定・直し方は、/api/lead が診断の署名を確かめて決まった文から作り直したもの（合言葉つき）だけ載せる。
    // 直接届いた診断の結果を載せると、他人のアドレスへ好きな本文の当社名義のメールを出させられた（2026-10-24 の点検）
    const a = server ? d.audit : { total: d.audit.total };
    const total = score_(a.total);
    subject = '【診断結果】サイト無料診断のご依頼ありがとうございます';
    body = [name + ' 様', '', 'サイト無料診断のご依頼をいただきありがとうございます。', '',
            a.url ? '対象URL: ' + String(a.url).replace(/\s+/g, ' ').slice(0, 300) : '',
            '総合スコア: ' + (total !== null ? total + ' / 100' : '算出中'),
            a.grade ? '判定: ' + clean_(a.grade) : '', '',
            // 画面で「直し方をお送りします」と約束しているので、担当の連絡を待たせずに本文へ載せる
            a.fixes ? '▼ 直す項目と直し方（点数の大きい順）\n' + String(a.fixes).slice(0, 4000) : '', '',
            '自社で直すのが難しい項目は、このメールにご返信ください。無料でご相談を承ります。'].filter(function (x) {
      return x !== '';
    }).join('\n');
    offer = REVIEW_OFFER;
  } else if (type === 'download') {
    // 資料ダウンロード。ページで「メールでダウンロードリンクをお送りします」と約束している。
    // 以前は普通の問い合わせと同じ文面で、リンクが入っていなかった（2026-10-02 修正）
    const CL = { dental: '歯科医院版', clinic: 'クリニック版', fudosan: '不動産会社版',
                 koumuten: '工務店・リフォーム会社版', shigyou: '士業事務所版' };
    const key = CL[String(d.checklist || '')] ? String(d.checklist) : '';
    const links = (key ? [key] : Object.keys(CL)).map(function (k) {
      return '・AI検索対策チェックリスト（' + CL[k] + '）\n  https://ai.7senses.co.jp/download/checklist-' + k + '.pdf';
    });
    subject = '【資料】AI検索対策チェックリストをお送りします';
    body = [name + ' 様', '', '資料をご請求いただきありがとうございます。',
            '下のリンクから、チェックリスト（PDF）をダウンロードしてください。', '']
      .concat(links).concat(['',
        '印をつけ終えたら、AIに御社がどう紹介されているかも確かめてみてください（無料）。',
        '  https://ai.7senses.co.jp/tools/ai-check/', '',
        '何から直せばよいかのご相談は、このメールにご返信ください。無料で承ります。']).join('\n');
  } else if (server && String(d.form_type || '').indexOf('AI紹介チェック') >= 0) {
    // 結果の文は /api/ai-check が作って合言葉つきで送ったものだけ（ほかの入口から種別を名乗らせない）
    // 相談ではないので「担当よりご連絡します」とは書かない（約束していない連絡を待たせない）
    const msg = String(d.message || '');
    const failed = msg.indexOf('チェック未実行') === 0;
    subject = failed ? 'AI紹介チェックを受け付けました' : '【結果】AIにどう紹介されているか無料チェック';
    body = [name + ' 様', '', '「AIにどう紹介されているか無料チェック」をご利用いただきありがとうございます。', '']
      .concat(failed
        ? (msg.indexOf('quota') >= 0 ? ['今月の受付数に達していたため、チェックが完了していません。結果は担当からメールでお送りします。']
                                     : ['AIへの問い合わせが完了しませんでした。時間をおいて、もう一度お試しください。',
                                        '  https://ai.7senses.co.jp/tools/ai-check/'])
        : ['▼ 結果', msg.split('\n')[0].replace(/^AI紹介チェック: /, '')]
            .concat((msg.match(/^主な出典: .+$/m) || []).map(function (x) {
              return x + '（御社の代わりに、AIがこれらのサイトを根拠にしています）'; }))
            .concat(['', '質問ごとの出典は、チェックした画面に表示しています。',
           '出典に入るための直し方は、業種別のチェックリスト（PDF・無料）にまとめています。',
           '  https://ai.7senses.co.jp/download/?utm_source=email&utm_medium=email&utm_campaign=aicheck_result']))
      .concat(['', '詳しく調べたい場合は、このメールにご返信ください。']).join('\n');
    // チェックが動かなかった回は結果が無いので、直す1か所も返せない
    if (!failed) offer = REVIEW_OFFER;
  } else {
    inquiry = true;
    body = [name + ' 様', '', 'お問い合わせいただきありがとうございます。',
            '内容を確認のうえ、3営業日以内に担当よりご連絡します。', '',
            'なお、こちらのメールは自動送信です。', ''].join('\n');
  }
  // 返信を待つ間に、判断に必要な材料を先に渡す（商談化を機械が進める）。
  // 載せるのは公開済みのものだけ。個別の見積りや約束は人が書く。
  // 無料ツール・資料請求の結果メールには付けない（運用者の判断 2026-10-05。結果だけを渡す）
  // 中身は問い合わせが来たサイトのもの（REPLY_MATERIALS）。当てはまるサイトが無ければ付けない
  const materials = !inquiry ? '' : replyMaterials_(site);
  // 診断は「弱かった項目にまず効く記事」を3本添える。対応表はサイトのビルドが
  // /data/reco.json に出す（記事が増えれば自動で新しくなる）。取れなければ何も足さない
  let reco = '';
  if (type === 'diagnosis' && d.diagnosis) {
    try {
      const map = JSON.parse(UrlFetchApp.fetch('https://ai.7senses.co.jp/data/reco.json',
                                               { muteHttpExceptions: true }).getContentText());
      const rows = map[String(d.diagnosis.kind || '')] || [];
      if (rows.length) {
        reco = ['', '▼ 結果を踏まえて、まず読んでいただきたい記事']
          .concat(rows.slice(0, 3).map(function (r) { return '・' + r.title + '\n  ' + r.url; }))
          .concat(['']).join('\n');
      }
    } catch (e) {}
  }
  // 結果メールへの返信は reviewReply が拾う受信箱へ向ける（既定は NOTIFY_TO のまま）
  MailApp.sendEmail({ to: email, subject: subject, body: body + offer + reco + materials + foot,
                      name: 'セブンセンシズ株式会社', replyTo: offer ? reviewInbox_() : NOTIFY_TO });
}

/**
 * リード温度別の自動フォロー（時間トリガーで毎日）。
 * HOT は翌日、WARM は3日後に1通だけ。COOL は送らない。対応状況が「未対応」のままの行だけ。
 * 送ったら15列目（フォロー）に日付を書き、二度は送らない。内容は公開済みの資料だけ。
 * 有効化: installFollowUpTrigger を1回実行する（毎日 09:00 に followUp が動く）
 */
const FOLLOW_COL = 15;
const FOLLOW_AFTER_DAYS = { HOT: 1, WARM: 3 };

/**
 * 受信の日以降に、このアカウント（info.ai の別名を含む）からこの人へ送ったメールがあるか。
 * 返信したのに対応状況を「未対応」のまま置くと、自動の後追いが重なって届く（2026-10-10 運用者「今対応している場合は
 * どのように管理すればいいのか」）。メールを読めないときは見つからなかった扱いにし、今までどおり対応状況で決める
 */
function repliedSince_(email, at) {
  try {
    const day = Utilities.formatDate(at && typeof at.getTime === 'function' ? at : new Date(at), 'Asia/Tokyo', 'yyyy/MM/dd');
    return GmailApp.search('in:sent to:' + email + ' after:' + day, 0, 1).length > 0;
  } catch (e) {
    console.error('返信済みかを確かめられません: ' + e);
    return false;
  }
}

/**
 * 問い合わせの対応状況をまとめて変える（合言葉つきの action でだけ呼ばれる）。行番号と受信日の両方が合う行だけ。
 * 名前・本文・温度は変えない。選べるのは LEAD_STATUSES のどれか
 */
function leadStatus_(b) {
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  const out = { ok: true, changed: [], skipped: [] };
  (b.items || []).forEach(function (it) {
    const row = Number(it.row);
    const st = String(it.status || '');
    if (!(row >= 2 && row <= last) || LEAD_STATUSES.indexOf(st) < 0) {
      out.skipped.push({ row: it.row, why: '行番号か対応状況が違う' });
      return;
    }
    const v = sh.getRange(row, 1, 1, 14).getValues()[0];
    if (leadDay_(v[0]) !== String(it.day || '')) {
      out.skipped.push({ row: row, why: '受信日が合わない（' + leadDay_(v[0]) + '）' });
      return;
    }
    sh.getRange(row, 14).setValue(st);
    out.changed.push({ row: row, status: st });
  });
  return out;
}

/** 問い合わせの「対応状況」の列をプルダウンにする（手で書いた別の値も残す） */
function leadStatusMenu_() {
  const sh = sheet_('問い合わせ');
  sh.getRange(2, 14, Math.max(sh.getMaxRows() - 1, 1), 1).setDataValidation(SpreadsheetApp.newDataValidation()
    .requireValueInList(LEAD_STATUSES, true).setAllowInvalid(true).build());
  sh.getRange(1, 14).setNote('返信したら「対応中」、商談に進んだら「商談中」、結果が出たら「成約」「失注」に変えてください。\n'
    + '「未対応」の行だけに自動の後追いメールが届きます（AI集客ラボの問い合わせ・診断のみ）。返信済みの人には自動で「対応中」になり、送りません。\n'
    + '「成約」「契約中」「既存客」にした人は、配信除外に自動で追加されます。テストは自動で「対応不要」になります。');
  return '問い合わせの対応状況をプルダウンにしました';
}

function followUp() {
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  if (last < 2) return;
  const vals = sh.getRange(2, 1, last - 1, FOLLOW_COL).getValues();
  const now = new Date();
  // 既存のお客様には送らない。状態を「成約・契約中・既存客」にした行は、先に配信除外へ写す
  const ex = excludeSet_();
  const moved = syncClientExcludes_(vals, ex);
  if (moved) console.log('配信除外に自動追加: ' + moved + '件');
  // 添える資料は AI集客ラボ（AIO）のものだけ。コーポレートや補助金の問い合わせに
  // AIOの動画を送ると、相談した内容と関係のない営業メールになる。
  // サイト列には表示名が入る（未登録ならIDのまま）ので、両方で見る
  const aiLab = { 'ai-lab': true };
  aiLab[siteLabel_('ai-lab')] = true;
  const tool = toolFollowCtx_(vals);
  let sent = 0;
  for (let i = 0; i < vals.length; i++) {
    const r = vals[i];
    if (!aiLab[String(r[1] || '').trim()]) continue;
    const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
    const temp = String(r[12] || '').toUpperCase();
    const status = String(r[13] || '');
    const done = String(r[FOLLOW_COL - 1] || '');
    const email = String(r[6] || '');
    // 担当が対応を始めた（未対応でなくなった）行と、「停止」と返信があった行には送らない
    if (status !== '未対応' || !isEmail_(email)) continue;
    if (temp === '営業') continue;                 // 営業メールの送り主にフォローを送らない
    if (excluded_(ex, email, r[9])) continue;
    // 担当が返信済みなのに「未対応」のまま置かれた行。後追いが重なって届かないよう「対応中」にして送らない
    if (repliedSince_(email, at)) {
      sh.getRange(i + 2, 14).setValue('対応中');
      continue;
    }
    // AI紹介チェックと資料ダウンロードは相談ではない。「お問い合わせ…行き違い」の文面は送らず、
    // 道具ごとの後追い（数日後に1通だけ）に回す
    const kind = toolKind_(r);
    if (kind) {
      if (toolFollow_(sh, i + 2, r, kind, now, tool)) sent++;
      continue;
    }
    // 診断の点数がある行は、点数帯ごとのステップメールで送る（1通で終わらせない）
    const score = scoreOf_(r[9]);
    if (score !== null) {
      if (stepMail_(sh, i + 2, r, score, now)) sent++;
      continue;
    }
    const wait = FOLLOW_AFTER_DAYS[temp];
    if (!wait || done) continue;
    if ((now - at) / 86400000 < wait || (now - at) / 86400000 > wait + 7) continue;
    const name = String(r[4] || '') || 'ご担当者';
    const body = [name + ' 様', '',
      '先日はお問い合わせいただきありがとうございます。担当からのご連絡が行き違いになっていましたら申し訳ありません。', '',
      'ご都合の良い曜日・時間帯をこのメールにご返信いただければ、担当が合わせてご連絡します。', '',
      '▼ お待ちいただく間にご覧いただける資料',
      '・なぜ今AI検索対策なのか（PR動画・約21分）', '  https://ai.7senses.co.jp/videos/aio-pr.mp4',
      '・運用の実態（システムの画面そのまま・約14分）', '  https://ai.7senses.co.jp/videos/console-demo.mp4',
      '・サービス案内と無料診断', '  https://ai.7senses.co.jp/lp/', '',
      '─────────────', 'セブンセンシズ株式会社', 'TEL 06-4305-7547 / info.ai@7senses.co.jp', ''].join('\n');
    try {
      MailApp.sendEmail({ to: email, subject: 'ご相談内容の確認とご案内（セブンセンシズ株式会社）',
                          body: body, name: 'セブンセンシズ株式会社', replyTo: NOTIFY_TO });
      sh.getRange(i + 2, FOLLOW_COL).setValue(Utilities.formatDate(now, 'Asia/Tokyo', 'yyyy-MM-dd') + ' ' + temp);
      sent++;
    } catch (e) {
      console.error('フォロー送信に失敗: ' + e);
    }
  }
  console.log('フォロー送信: ' + sent + '件');
}

/**
 * 無料ツールの後追い（followUp から呼ぶ。1人に1種類1通だけ）。
 *   aicheck:   AI紹介チェックで、どの回も出典に御社サイトが入らなかった人へ3日後
 *   checklist: チェックリストを受け取った人へ7日後
 * 相談・サイト診断を送ってきた人には送らない（担当が直接やり取りする）。
 * 本文に数字は入れない（入れるなら調査ページの値を人が確かめてから）。
 */
const TOOL_FOLLOW_DAYS = { aicheck: 3, checklist: 7 };
const CHECKLIST_LP = { dental: 'medical', clinic: 'medical', fudosan: 'fudosan', koumuten: 'koumuten', shigyou: 'shigyou' };
const CHECKLIST_LABEL = { dental: '歯科医院版', clinic: 'クリニック版', fudosan: '不動産会社版',
                          koumuten: '工務店・リフォーム会社版', shigyou: '士業事務所版' };
const AI_CHECK_WORD_KEY = { '歯医者': 'dental', 'クリニック': 'clinic', '不動産会社': 'fudosan', '工務店': 'koumuten',
  'リフォーム会社': 'koumuten', '税理士': 'shigyou', '社労士': 'shigyou', '行政書士': 'shigyou', '司法書士': 'shigyou', '弁護士': 'shigyou' };
// 受付（functions/_industries.js）が決めた業種のキー → 案内の版。業種は自由入力なので、言い方（「矯正歯科」など）では引けない。
// 14列目が空の行（2026-10-11 より前）は、これまでどおり言い方で引く
const AI_CHECK_IND_KEY = { dental: 'dental', clinic: 'clinic', fudosan: 'fudosan', koumuten: 'koumuten', reform: 'koumuten',
  zeirishi: 'shigyou', sharoushi: 'shigyou', gyousei: 'shigyou', shihou: 'shigyou', bengoshi: 'shigyou' };

function toolKind_(r) {
  if (/AI紹介チェック/.test(String(r[9] || '') + String(r[8] || ''))) return 'aicheck';
  if (String(r[2] || '') === LEAD_TYPE_LABELS.download) {
    // 2026-10-02 より前の資料ダウンロードは別の資料。チェックリストの後追いは送らず、従来のフォローに任せる
    return /checklist: "(dental|clinic|fudosan|koumuten|shigyou)"/.test(String(r[9] || '')) ? 'checklist' : '';
  }
  return '';
}

/** 送るかの判断に使う材料を、台帳とAI紹介チェックのシートから1回だけ集める */
function toolFollowCtx_(vals) {
  const ctx = { contacted: {}, done: {}, ai: {} };
  vals.forEach(function (r) {
    const email = String(r[6] || '').trim().toLowerCase();
    if (!email) return;
    const type = String(r[2] || '');
    if (type === LEAD_TYPE_LABELS.contact || type === LEAD_TYPE_LABELS.site_audit
        || /再送信\((無料相談|サイト無料診断)\)/.test(String(r[9] || ''))) ctx.contacted[email] = true;
    const f = String(r[FOLLOW_COL - 1] || '').match(/^(aicheck|checklist) /);
    if (f) ctx.done[f[1] + ' ' + email] = true;
  });
  const sh = book_().getSheetByName('AI紹介チェック');
  if (sh && sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 14).getValues().forEach(function (r) {
      const email = String(r[1] || '').trim().toLowerCase();
      if (!email) return;
      const a = ctx.ai[email] || { cited: 0, word: '', ind: '', optin: null };
      a.cited = Math.max(a.cited, Number(r[5]) || 0);
      a.word = String(r[3] || '') || a.word;
      a.ind = String(r[13] || '') || a.ind;
      // 13列目が空の行は、同意の欄を足す前の申し込み（従来どおり0問の人だけに送る）
      if (String(r[12] || '')) a.optin = a.optin === true || String(r[12]) === '希望';
      ctx.ai[email] = a;
    });
  }
  return ctx;
}

function toolFollow_(sh, row, r, kind, now, ctx) {
  const email = String(r[6] || '').trim().toLowerCase();
  if (String(r[FOLLOW_COL - 1] || '') || ctx.contacted[email] || ctx.done[kind + ' ' + email]) return false;
  if (String(r[12] || '') === '営業') return false;
  // チェックが最後まで動いた記録（AI紹介チェックのシート）がある人だけ。1回でも出典に入っていれば送らない
  const ai = ctx.ai[email];
  if (kind === 'aicheck') {
    if (!ai || ai.cited >= 3) return false;
    if (ai.optin === false) return false;                         // 受け取らないを選んだ人には送らない
    if (ai.optin === null && ai.cited > 0) return false;          // 同意の欄の前の申し込みは、従来どおり0問の人だけ
  }
  const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
  const age = (now - at) / 86400000;
  const wait = TOOL_FOLLOW_DAYS[kind];
  if (age < wait || age > wait + 7) return false;
  const name = String(r[4] || '') || 'ご担当者';
  const who = (String(r[3] || '') ? String(r[3]) + ' ' : '') + name + ' 様';
  const mail = kind === 'aicheck'
    ? (ai.cited > 0 ? aiCheckPartialText_(who, ai) : aiCheckFollowText_(who, r, ai))
    : checklistFollowText_(who, r);
  const foot = ['', '─────────────',
    'このご案内が不要な場合は、このメールに「停止」とだけご返信ください。以降はお送りしません。', '',
    'セブンセンシズ株式会社（AI集客ラボ）',
    '〒537-0003 大阪府大阪市東成区神路1丁目7-4 コンフォートビル901・902',
    'TEL 06-4305-7547 / info.ai@7senses.co.jp', ''].join('\n');
  try {
    MailApp.sendEmail({ to: email, subject: mail.subject, body: mail.body + foot,
                        name: 'セブンセンシズ株式会社', replyTo: NOTIFY_TO });
    sh.getRange(row, FOLLOW_COL).setValue(kind + ' ' + Utilities.formatDate(now, 'Asia/Tokyo', 'yyyy-MM-dd'));
    ctx.done[kind + ' ' + email] = true;
    return true;
  } catch (e) {
    console.error('ツールの後追いの送信に失敗: ' + e);
    return false;
  }
}

/** 1〜2問で出典に入った人へ。残りの質問で入らない理由を確かめる順番（数字は書かない） */
function aiCheckPartialText_(who, a) {
  return { subject: '出典に入った質問と、入らなかった質問の差', body: [who, '',
    '先日は「AIにどう紹介されているか無料チェック」をご利用いただきありがとうございます。',
    '3つの質問のうち' + a.cited + 'つで、AIの答えの出典に御社のサイトが入っていました。', '',
    '入らなかった質問は、次の順に確かめると差が見つかります。',
    '1. その質問の言い回し（「おすすめ」「評判」など）に答えるページが、御社のサイトにあるか',
    '2. 出典になったほかのサイトが書いていて、御社のページに無い事実（料金・対応地域・実績など）は何か',
    '3. 会社の情報（社名・所在地・電話番号）が、ページの中で文章としても書かれているか', '',
    'どの質問で差が出ているか、無料でお調べします。このメールにご返信いただくか、こちらからご相談ください。',
    '  https://ai.7senses.co.jp/lp/?utm_source=email&utm_medium=email&utm_campaign=aicheck_day3#form'].join('\n') };
}

function aiCheckFollowText_(who, r, a) {
  const has = Object.prototype.hasOwnProperty;
  const key = (has.call(AI_CHECK_IND_KEY, a.ind || '') ? AI_CHECK_IND_KEY[a.ind] : '')
    || (has.call(AI_CHECK_WORD_KEY, a.word || '') ? AI_CHECK_WORD_KEY[a.word] : '');
  // サイトのURLを入れずに調べた人は、出典に入ったかを判定できていない
  const noSite = /サイト: 未入力/.test(String(r[8] || ''));
  return { subject: 'AIの答えの出典に入るための3つの手順', body: [who, '',
    '先日は「AIにどう紹介されているか無料チェック」をご利用いただきありがとうございます。',
    noSite ? 'サイトのURLが未入力だったため、出典に御社のサイトが入ったかは判定できていません。'
           : '3つの質問のどれでも、AIの答えの出典に御社のサイトは入っていませんでした。',
    '出典に入るために、まず次の3つを確かめてください。', '',
    '1. AIが御社のサイトを読めるか確かめる',
    '   robots.txt やCDNの設定でAIのクローラーを止めていると、内容が良くても出典に使われません。',
    '   URLを入れるだけの30秒診断（無料）で確かめられます。',
    '   https://ai.7senses.co.jp/lp/' + (key ? CHECKLIST_LP[key] + '/' : '') + '?utm_source=email&utm_medium=email&utm_campaign=aicheck_day3#scan-start', '',
    '2. 御社にしか無い事実を、文字で書く',
    '   料金の決まり方・対応エリア・実績の数（集計の期間つき）・よくある質問への答えです。',
    '   AIが根拠に選ぶのは、他のサイトに無い事実です。画像の中の文字は読まれません。', '',
    '3. 予約・比較サイトの掲載情報を最新にする',
    '   「地域名＋業種 おすすめ」のような探す質問では、AIは予約・比較サイトも出典にします。',
    '   営業時間・料金・住所が古いと、その情報がそのまま答えに出ます。', '',
    '項目ごとに印をつけて確かめられるチェックリスト（PDF）もお送りできます。',
    '  https://ai.7senses.co.jp/download/?utm_source=email&utm_medium=email&utm_campaign=aicheck_day3' + (key ? '&ind=' + key : ''), '',
    'ご自身で進めるのが難しい場合は、このメールにご返信ください。ご相談は無料です。'].join('\n') };
}

function checklistFollowText_(who, r) {
  const key = (String(r[9] || '').match(/checklist: "(\w+)"/) || [])[1] || '';
  const lp = 'https://ai.7senses.co.jp/lp/' + (CHECKLIST_LP[key] ? CHECKLIST_LP[key] + '/' : '');
  return { subject: 'チェックリストで印がつかなかった項目の直し方', body: [who, '',
    '先日はAI検索対策チェックリスト' + (CHECKLIST_LABEL[key] ? '（' + CHECKLIST_LABEL[key] + '）' : '') + 'をお受け取りいただきありがとうございます。',
    '印がつかなかった項目の直し方を、章ごとにまとめました。', '',
    '■ 1. AIと検索に読まれる状態か',
    '・robots.txt に GPTBot などを拒否する行があれば消します。Cloudflare などを使っている場合は、AIクローラーを止める設定も確かめます。',
    '・公開したいページに noindex が残っていれば外します。',
    '・電話番号・所在地が画像の中にしか無ければ、文字で書き直します。',
    '・この章の項目は、URLを入れるだけの30秒診断（無料）でまとめて確かめられます。', '  ' + lp + '#scan-start', '',
    '■ 2.「探される」場面',
    '・社名・住所・電話番号の書き方を1つに決め、自社サイトと掲載サイトのすべてで揃えます。',
    '・掲載サイトの営業時間・料金・写真は、月に1回見直す日を決めておくと古くなりません。', '',
    '■ 3.「調べられる」場面',
    '・印がつかなかったテーマは、1テーマ1ページで書きます。冒頭の1〜2文で質問に答え、費用は幅と条件をつけて書きます。', '',
    '■ 4. 事実と書き方',
    '・実績の数字には、集計の期間と母数をつけます（「2025年4月〜2026年3月の42件」のように）。',
    '・ページに監修者・執筆者の名前と資格を載せ、更新日を表示します。', '',
    'AIに御社が今どう紹介されているかも、無料で確かめられます。',
    '  https://ai.7senses.co.jp/tools/ai-check/', '',
    'どこから直すか迷う場合は、このメールにご返信ください。ご相談は無料です。'].join('\n') };
}

/**
 * 診断の点数帯ごとのステップメール（followUp から呼ぶ）。
 *
 * 全員に同じ文面を送ると、点数が高い会社には押し売りに、低い会社には遠回りになる。
 * 帯ごとに送る日と中身を変える。送ったら15列目に「stepN 日付」と書き、次の段へ進む。
 * 担当が対応を始めた（状態が未対応でなくなった）行と、「停止」と返信があった行には送らない。
 * 数字は data/first_party_facts.json に登録済みのものと、出典つきの調査の値だけを使う。
 */
const STEP_DAYS = { low: [1, 4, 10], mid: [2, 7, 14], high: [3, 30] };

/**
 * 配信の除外（既存のお客様にステップメールや自動フォローを送らない）。
 *
 * 行の状態で止めるだけでは足りない。既存のお客様が自社サイトをもう一度診断すると、
 * 新しい行が「未対応」でできて、案内が始まってしまう。そこで相手そのもので除外する。
 * 除外に入るのは次の4つ。
 *   1) 「配信除外」シートに書いたメールアドレスかドメイン（手で足す）
 *   2) 台帳の状態を「成約」「契約中」「既存客」にした行のメールと、診断したサイトのドメイン（自動で足す）
 *   3) 「サイト一覧」に登録した受託先のドメイン（自社の7senses.co.jpは除く）
 *   4) 配信停止のフォーム（補助金サイトの /unsubscribe/）から手続きしたメール（unsubscribe_ が区分「配信停止」で足す）
 * メールのドメインは、会社のドメインのときだけ使う（gmail.com などで除外すると他人まで止まる）。
 */
const CLIENT_STATUS = /成約|契約中|既存客/;
const FREE_MAIL = /^(gmail\.com|googlemail\.com|yahoo\.co\.jp|ymail\.ne\.jp|icloud\.com|me\.com|outlook\.(com|jp)|hotmail\.(com|co\.jp)|live\.(com|jp)|docomo\.ne\.jp|ezweb\.ne\.jp|au\.com|softbank\.ne\.jp|i\.softbank\.jp|nifty\.com|biglobe\.ne\.jp|ocn\.ne\.jp|so-net\.ne\.jp)$/i;

function excludeSheet_() {
  const ss = book_();
  let sh = ss.getSheetByName('配信除外');
  if (!sh) {
    sh = ss.insertSheet('配信除外');
    sh.appendRow(EXCLUDE_HEAD);
  }
  return sh;
}

// 判定に使うのは1列目だけ。2列目以降は人が一覧を管理するための欄（会社名・区分で並べ替え・絞り込みできる）
const EXCLUDE_HEAD = ['メールアドレスかドメイン', '会社名', '区分', 'メモ', '追加日', '追加元'];

function normHost_(v) {
  return String(v || '').trim().toLowerCase().replace(/^https?:\/\//, '').replace(/^www\./, '').replace(/[\/?#].*$/, '');
}

function excludeSet_() {
  const set = { emails: {}, domains: {} };
  const sh = excludeSheet_();
  if (sh.getLastRow() >= 2) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 1).getValues().forEach(function (r) {
      const v = String(r[0] || '').trim().toLowerCase();
      if (!v) return;
      if (v.indexOf('@') > 0) set.emails[v] = true; else set.domains[normHost_(v)] = true;
    });
  }
  const site = book_().getSheetByName('サイト一覧');
  if (site && site.getLastRow() >= 2) {
    site.getRange(2, 3, site.getLastRow() - 1, 1).getValues().forEach(function (r) {
      const d = normHost_(r[0]);
      if (d && !/(^|\.)7senses\.co\.jp$/.test(d)) set.domains[d] = true;
    });
  }
  return set;
}

/** ドメインの一致（sub.example.co.jp は example.co.jp の登録でも当たる） */
function domainHit_(set, host) {
  host = normHost_(host);
  while (host && host.indexOf('.') > 0) {
    if (set.domains[host]) return true;
    host = host.slice(host.indexOf('.') + 1);
  }
  return false;
}

function excluded_(set, email, detail) {
  email = String(email || '').trim().toLowerCase();
  if (set.emails[email]) return true;
  const ed = email.split('@')[1] || '';
  if (ed && !FREE_MAIL.test(ed) && domainHit_(set, ed)) return true;
  const url = (String(detail || '').match(/対象 (https?:\/\/\S+)/) || [])[1];
  return !!(url && domainHit_(set, url));
}

/**
 * ニュースレター（Resend の購読者）のうち、配信除外に当たるメールアドレス（newsletter_exclude.py が送る直前に聞く）。
 * 補助金サイトの /unsubscribe/ で配信停止した人に、AI集客ラボのニュースレター（同じ会社）が届き続けていた（2026-10-08）。
 * 判定は自動フォローと同じ excluded_。聞かれたアドレスのうち当たった分だけを返す（一覧そのものは渡さない）
 */
function newsletterExcluded_(body) {
  const set = excludeSet_();
  const emails = (body && body.emails) || [];
  return { ok: true, excluded: emails.filter(function (e) { return excluded_(set, e, ''); }) };
}

/** 状態を「成約・契約中・既存客」にした行を、配信除外へ自動で写す（二重には足さない） */
function syncClientExcludes_(vals, set) {
  const sh = excludeSheet_();
  const today = Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
  let added = 0;
  vals.forEach(function (r) {
    if (!CLIENT_STATUS.test(String(r[13] || ''))) return;
    const email = String(r[6] || '').trim().toLowerCase();
    const company = String(r[3] || '');
    const memo = '問い合わせの状態「' + String(r[13]) + '」';
    const put = function (v) { sh.appendRow([v, company, '既存客', memo, today, '台帳から自動']); added++; };
    if (email && !set.emails[email]) { put(email); set.emails[email] = true; }
    const ed = email.split('@')[1] || '';
    if (ed && !FREE_MAIL.test(ed) && !set.domains[ed]) { put(ed); set.domains[ed] = true; }
    const url = (String(r[9] || '').match(/対象 (https?:\/\/\S+)/) || [])[1];
    const h = normHost_(url);
    if (h && !set.domains[h]) { put(h); set.domains[h] = true; }
  });
  return added;
}

/** 詳細欄から最新の点数を取り出す（「総合 54/100」）。無ければ null */
function scoreOf_(detail) {
  const m = String(detail || '').match(/総合 (\d{1,3})\/100/g);
  return m ? Number(m[m.length - 1].replace(/\D+/g, ' ').trim().split(' ')[0]) : null;
}

function stepMail_(sh, row, r, score, now) {
  const band = score < 65 ? 'low' : score < 85 ? 'mid' : 'high';
  const done = String(r[FOLLOW_COL - 1] || '');
  // 以前の1通だけのフォローを送った行は、そこで終わっている
  if (done && done.indexOf('step') !== 0) return false;
  const k = done ? Number((done.match(/^step(\d+)/) || [0, 0])[1]) : 0;
  const days = STEP_DAYS[band];
  if (k >= days.length) return false;
  const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
  const age = (now - at) / 86400000;
  if (age < days[k] || age > days[k] + 7) return false;
  // 前の1通から最低2日は空ける（1通目が遅れて出たとき、翌日すぐ2通目が出ないように）
  const prev = (done.match(/(\d{4}-\d{2}-\d{2})/) || [])[1];
  if (prev && (now - new Date(prev + 'T00:00:00+09:00')) / 86400000 < 2) return false;
  const name = String(r[4] || '') || 'ご担当者';
  const company = String(r[3] || '');
  const url = (String(r[9] || '').match(/対象 (https?:\/\/\S+)/) || [])[1] || '';
  const mail = stepText_(band, k, { name: name, company: company, score: score, url: url });
  const foot = ['', '─────────────',
    'このご案内が不要な場合は、このメールに「停止」とだけご返信ください。以降はお送りしません。', '',
    'セブンセンシズ株式会社（AI集客ラボ）',
    '〒537-0003 大阪府大阪市東成区神路1丁目7-4 コンフォートビル901・902',
    'TEL 06-4305-7547 / info.ai@7senses.co.jp', ''].join('\n');
  try {
    MailApp.sendEmail({ to: String(r[6]), subject: mail.subject, body: mail.body + foot,
                        name: 'セブンセンシズ株式会社', replyTo: NOTIFY_TO });
    sh.getRange(row, FOLLOW_COL).setValue('step' + (k + 1) + ' ' +
      Utilities.formatDate(now, 'Asia/Tokyo', 'yyyy-MM-dd') + ' ' + band);
    return true;
  } catch (e) {
    console.error('ステップメールの送信に失敗: ' + e);
    return false;
  }
}

/** 帯（low/mid/high）と段（0始まり）ごとの件名と本文 */
function stepText_(band, k, v) {
  const who = (v.company ? v.company + ' ' : '') + v.name + ' 様';
  const consult = ['30分のオンラインで、診断結果の読み方と直す順番をご説明します（無料・営業電話なし）。',
    'ご都合の良い曜日と時間帯を、このメールにご返信ください。担当が合わせてご連絡します。'];
  const facts = ['・AIO・SEO・MEOで累計3,200件以上の集客を支援してきました（うちMEO「G-ran」で2,000件以上・2026年10月時点）',
    '・2020年からSEO対策の運用を37件、2026年2月からAIO対策の運用を22件支援しています',
    '・2026年5月にAIO運用を始めた10件は、10件すべてが3か月以内に主要な検索語の平均順位が上がりました（2026年5月〜8月の集計・わずかな上昇も含みます）'];
  const why = ['・「質問」の形で検索された場合、AIの回答（AI Overview）が出る割合は64.7%でした（全体では13.7%。arXiv 2605.14021・55,393件の調査）',
    '・当社3サイトの実測では、1〜3位のクリック率は6.28%、4〜10位は1.02%でした（2026年6月23日〜9月20日・表示7,015回）'];
  const T = {
    low: [
      { s: '【' + (v.company || '診断結果') + '】読まれない原因の直し方（' + v.score + '点）',
        b: [who, '', '先日はサイト診断をご利用いただきありがとうございます。', '',
            '御社のサイトは ' + v.score + '点でした。点数の大きい未対応の項目から直すと、少ない手間で点数が戻ります。',
            '直す項目と直し方は、診断直後のメールに一覧でお送りしています。', '',
            'ご自身で直すのが難しい項目があれば、そのままご相談ください。'].concat(consult) },
      { s: '読めない状態のままだと、候補に入らない理由',
        b: [who, '', 'AIの回答にも検索結果にも、読めないページは出てきません。数字で見ると、差ははっきりしています。', ''].concat(why)
            .concat(['', '診断で見つかった項目を直すことが、最初の一歩です。'], consult) },
      { s: '最後のご案内：直す順番のご相談について',
        b: [who, '', 'サイト診断のご案内は、今回で最後です。', '', '当社の実績（数字は集計の期間つき）:'].concat(facts)
            .concat(['', '料金は、現状を見たうえで必要な施策だけを組み合わせてお見積りします。ご契約前に費用はかかりません。'], consult) },
    ],
    mid: [
      { s: '【' + (v.company || '診断結果') + '】あと一歩の項目と、その先の差（' + v.score + '点）',
        b: [who, '', '先日はサイト診断をご利用いただきありがとうございます。', '',
            '御社のサイトは ' + v.score + '点で、土台はあと一歩です。残りの項目を直したあとの差は、',
            '「その会社にしか書けない事実」（料金の決まり方・対応エリア・実績の数字）が文字で書かれているかで付きます。', ''].concat(consult) },
      { s: '当社の実績（集計の期間つき）',
        b: [who, '', 'ご判断の材料として、当社の数字をお送りします。', ''].concat(facts).concat(['', ''], consult) },
      { s: '最後のご案内：御社の場合の進め方',
        b: [who, '', 'サイト診断のご案内は、今回で最後です。', '', ''].concat(why)
            .concat(['', '御社の場合に何から手をつけるかを、30分でご説明できます。'], consult) },
    ],
    high: [
      { s: '【' + (v.company || '診断結果') + '】土台は整っています（' + v.score + '点）',
        b: [who, '', '先日はサイト診断をご利用いただきありがとうございます。', '',
            '御社のサイトは ' + v.score + '点で、技術の土台は整っています。急いで何かを頼む必要はありません。', '',
            'この先の差は、AIや検索が答えに使える「その会社にしか無い事実」で付きます。',
            '当社は自社の実測データを公開しています。書き方の参考にどうぞ。', '  https://ai.7senses.co.jp/data/', '',
            '気になったときは、いつでもこのメールにご返信ください。'] },
      { s: '1か月たちました：もう一度測ってみませんか',
        b: [who, '', 'サイト診断から1か月がたちました。ページを更新すると、点数も変わります。',
            v.url ? 'このリンクから、同じURLで30秒で測り直せます。' : 'このページから、30秒で測り直せます。',
            '  https://ai.7senses.co.jp/lp/' + (v.url ? '?check=' + encodeURIComponent(v.url) + '#scan' : ''), '',
            'ご案内は今回で最後です。'] },
    ],
  };
  const m = T[band][k];
  return { subject: m.s, body: m.b.join('\n') };
}

/**
 * サイト名が「（不明）」の問い合わせの行にサイト名を入れる（lead_reconcile.py --fix。合言葉つきの action でだけ呼ばれる）。
 * 入れるのは、その日の（不明）の行がちょうど1行で、渡した id が「サイト一覧」にあるときだけ。名前の入った行は変えない。
 * 補助金のサービスのページのフォームがサイトIDを送っていなかった時期の行が、サイト別の件数から漏れていた（2026-10-10）
 */
function leadFixSite_(b) {
  const day = String(b.day || '');
  const m = siteMap_()[b.site];
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !m) return { ok: false, error: 'day（yyyy-MM-dd）と、サイト一覧にある site が必要です' };
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  if (last < 2) return { ok: false, error: '台帳に行がありません' };
  const hit = [];
  sh.getRange(2, 1, last - 1, 2).getValues().forEach(function (r, i) {
    const t = r[0] && typeof r[0].getTime === 'function' ? Utilities.formatDate(r[0], 'Asia/Tokyo', 'yyyy-MM-dd')
      : String(r[0]).slice(0, 10).replace(/\//g, '-');
    const s = String(r[1] || '').trim();
    if (t === day && (s === '' || s === '（不明）')) hit.push(i + 2);
  });
  if (hit.length !== 1) return { ok: false, error: 'その日のサイト名の無い行が1行ではありません', rows: hit.length };
  sh.getRange(hit[0], 2).setValue(m.label);
  return { ok: true, fixed: 1, label: m.label };
}

/** 台帳の行の受信日（yyyy-MM-dd・日本時間） */
function leadDay_(v) {
  return v && typeof v.getTime === 'function' ? Utilities.formatDate(v, 'Asia/Tokyo', 'yyyy-MM-dd')
    : String(v || '').slice(0, 10).replace(/\//g, '-');
}

/**
 * 既にある行の温度を「営業」「テスト」にする（運用者の判断。合言葉つきの action でだけ呼ばれる）。
 * items: [{ row, day: 'yyyy-MM-dd', kind: '営業' | 'テスト', note }]。行番号と受信日の両方が合う行だけ直す
 * （並べ替えで行がずれていたら直さない）。名前・本文は変えない。詳細の列の末尾に判断の印を足す。dry なら書かずに照合だけ
 */
function leadMark_(b) {
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  const out = { ok: true, marked: [], skipped: [] };
  (b.items || []).forEach(function (it) {
    const row = Number(it.row);
    const kind = String(it.kind || '');
    if (!(row >= 2 && row <= last) || (kind !== LEAD_SALES && kind !== LEAD_TEST)) {
      out.skipped.push({ row: it.row, why: '行番号か kind（営業・テスト）が違う' });
      return;
    }
    const v = sh.getRange(row, 1, 1, 14).getValues()[0];
    if (leadDay_(v[0]) !== String(it.day || '')) {
      out.skipped.push({ row: row, why: '受信日が合わない（' + leadDay_(v[0]) + '）' });
      return;
    }
    if (String(v[12] || '') === kind) {
      out.skipped.push({ row: row, why: '既に' + kind });
      return;
    }
    if (!b.dry) {
      sh.getRange(row, 13).setValue(kind);
      const note = '判定: ' + (kind === LEAD_SALES ? '売り込み' : 'テスト') + '（' + leadReason_(it.note || '運用者の判断')
        + ' ' + Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd') + '）';
      sh.getRange(row, 10).setValue(cells_([(String(v[9] || '') ? String(v[9]) + '\n' : '') + note])[0]);
    }
    out.marked.push({ row: row, from: String(v[12] || ''), to: kind });
  });
  out.dry = !!b.dry;
  return out;
}

/**
 * 既にある行の送信元ページの列に流入経路を入れる（GA4 から推定した分。合言葉つきの action でだけ呼ばれる）。
 * items: [{ row, day, route }]。入れるのは列が空・URL だけ（流入経路の形になる前の行）・前の推定のときだけ。
 * route は「推定」で始める（受付で受け取った流入経路と見分けられるように）
 */
function leadRouteFix_(b) {
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  const out = { ok: true, fixed: [], skipped: [] };
  (b.items || []).forEach(function (it) {
    const row = Number(it.row);
    const route = String(it.route || '').replace(/[\r\n]+/g, ' ').slice(0, 200);
    if (!(row >= 2 && row <= last) || route.indexOf('推定') !== 0) {
      out.skipped.push({ row: it.row, why: '行番号か route（「推定」で始める）が違う' });
      return;
    }
    const v = sh.getRange(row, 1, 1, 12).getValues()[0];
    const cur = String(v[11] || '').trim();
    if (leadDay_(v[0]) !== String(it.day || '')) {
      out.skipped.push({ row: row, why: '受信日が合わない' });
      return;
    }
    if (cur && !/^https?:\/\/\S+$/.test(cur) && cur.indexOf('推定') !== 0) {
      out.skipped.push({ row: row, why: '受付で受け取った流入経路がある' });
      return;
    }
    if (!b.dry) sh.getRange(row, 12).setValue(cells_([route])[0]);
    out.fixed.push({ row: row });
  });
  out.dry = !!b.dry;
  return out;
}

/** 疎通確認の送信元に残った「不明」（AI集客ラボの受付が参照元の無い送信に入れていた）を空けて、何が入っていたかを書く */
function probeTidy_() {
  const sh = probeSheet_();
  if (sh.getLastRow() < 2) return { ok: true, fixed: 0 };
  const rg = sh.getRange(2, 4, sh.getLastRow() - 1, 1);
  const v = rg.getValues();
  let n = 0;
  v.forEach(function (r) {
    const s = String(r[0]).trim();
    if (s === '不明') { r[0] = '未記録（自動の疎通確認は参照元を送らない）'; n++; }
    else if (s.indexOf('｜送信: 不明') >= 0) { r[0] = s.replace('｜送信: 不明', ''); n++; }   // 受付の直しより前の「不明」
  });
  if (n) rg.setValues(v);
  return { ok: true, fixed: n };
}

/**
 * 既にある行を、受付と同じ見分け（leadKind_）にかけた結果を返す。台帳には書かない（見分けの確かめ用。合言葉つき）。
 * rows: [行番号…]。返すのは行番号・判定・理由だけ（個人の情報は返さない）
 */
function leadClassify_(b) {
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  const keyOf = {};
  Object.keys(LEAD_TYPE_LABELS).forEach(function (k) { keyOf[LEAD_TYPE_LABELS[k]] = k; });
  const out = [];
  (b.rows || []).slice(0, 40).forEach(function (n) {
    const row = Number(n);
    if (!(row >= 2 && row <= last)) return;
    const v = sh.getRange(row, 1, 1, 14).getValues()[0];
    const type = keyOf[String(v[2])] || 'contact';
    // 詳細の列に前の判定（「判定: …」）があれば外して渡す（前の答えに引きずられないように）
    const extra = String(v[9] || '').split('\n').filter(function (x) { return x.indexOf('判定: ') !== 0; }).join(' / ');
    const d = { company: v[3], name: v[4], email: v[6], tel: v[7], message: v[8], note: extra.slice(0, 300) };
    const k = leadKind_(String(v[1] || ''), type, d, String(v[6] || ''));
    out.push({ row: row, kind: k.kind, reason: k.reason, by: k.by });
  });
  return { ok: true, items: out };
}

/**
 * 取りこぼした問い合わせを台帳へ戻す（合言葉つきの action でだけ呼ばれる）。
 * 列は leadSave_ と同じ。メール・自動返信・フォローは一切しない（相手に今さら届かないように）。
 * 同じメール・同じ受信日の行が既にあれば書かない（2回流しても重複しない）。
 */
function restoreLead_(body) {
  const d = body.data || {};
  const email = clean_(d.email).toLowerCase();
  const at = new Date(body.received_at);
  if (!email || isNaN(at.getTime())) return { ok: false, error: 'email と received_at が必要です' };
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  const day = Utilities.formatDate(at, 'Asia/Tokyo', 'yyyy-MM-dd');
  if (last > 1) {
    const vals = sh.getRange(2, 1, last - 1, 7).getValues();
    for (const v of vals) {
      if (String(v[6]).toLowerCase() === email && v[0] instanceof Date
          && Utilities.formatDate(v[0], 'Asia/Tokyo', 'yyyy-MM-dd') === day) {
        return { ok: true, skipped: 'already' };
      }
    }
  }
  const site = siteLabel_(body.site) || '（不明）';
  sh.appendRow([
    at, site, LEAD_TYPE_LABELS[body.type] || '無料相談', clean_(d.company), clean_(d.name), '',
    email, clean_(d.tel), body_(d.message), clean_(body.note || ''), '', clean_(d.referer), 'WARM', '未対応',
  ]);
  return { ok: true, row: sh.getLastRow() };
}

/**
 * 診断の記録（同業平均のため）。LPとサイトチェックの診断のたびに audit.js が送る。
 * 残すのは業種・点数・紹介元と、サイトを特定できない形に変換した値（ハッシュ）だけ。
 */
function scanLog_(body) {
  const ss = book_();
  let sh = ss.getSheetByName('診断ログ');
  if (!sh) {
    sh = ss.insertSheet('診断ログ');
    sh.appendRow(['日時', '業種', 'サイト（ハッシュ）', '点数', '紹介元']);
  }
  const score = Number(body.score);
  if (!(score >= 0 && score <= 100)) return { ok: false, error: 'score' };
  sh.appendRow([new Date(), clean_(body.industry).slice(0, 30), clean_(body.host).slice(0, 64), score,
                clean_(body.ref).slice(0, 40)]);
  return { ok: true };
}

/**
 * AI紹介チェック（ai.7senses.co.jp/tools/ai-check/）の回数制限と記録。
 * 問い合わせ台帳は同じメールの送信を1行にまとめるため、回数は数えられない。専用のシートに1回1行で残す。
 * メールアドレスごとに累計3回まで。架空のアドレスを変えれば何度でも申し込めるため、
 * 同じ回線（IPアドレス）からは1日2回まで。
 * 月の上限は、実際に行われた検索の回数で 5,000回。検索つきの Gemini は無料枠では使えず
 * （公式の料金表: Free Tier は Not available。2026-10-04 確認）、有料プランの「月5,000回まで検索料0円」に収める。
 * 1回の質問で検索が何回も行われるため、質問の数ではなく検索の回数で数える。
 */
const AI_CHECK_PER_EMAIL = 3;
const AI_CHECK_PER_IP_DAY = 2;
const AI_CHECK_MONTH_SEARCHES = 5000;
const AI_CHECK_MAX_SEARCHES_PER_CHECK = 15;   // 1回の診断で行われうる検索の上限の見込み。残りがこれ未満なら受け付けない

function aiCheckSheet_() {
  const ss = book_();
  let sh = ss.getSheetByName('AI紹介チェック');
  if (!sh) {
    sh = ss.insertSheet('AI紹介チェック');
    sh.appendRow(['日時', 'メール', '会社名', '業種', '地域', '出典に御社サイト', '回答に社名']);
  }
  // 翌月の測り直し（2026-10-03 追加）。既存のシートには見出しだけ足す
  if (String(sh.getRange(1, 8).getValue() || '') === '') {
    sh.getRange(1, 8, 1, 3).setValues([['サイト', '翌月の測り直し', '測り直し済み']]);
  }
  // 回線ごとの回数と、実際の検索回数（2026-10-04 追加）
  if (String(sh.getRange(1, 11).getValue() || '') === '') {
    sh.getRange(1, 11, 1, 2).setValues([['IPアドレス', '検索回数']]);
  }
  // 改善のご案内（3日後のメール）を受け取るか。特定電子メール法の同意として、本人が選んだ人にだけ送る（2026-10-04 追加）
  if (String(sh.getRange(1, 13).getValue() || '') === '') {
    sh.getRange(1, 13).setValue('改善のご案内');
  }
  // 業種のキー（受付が決めたもの。3日後のご案内の版を選ぶ。2026-10-11 追加）
  if (String(sh.getRange(1, 14).getValue() || '') === '') {
    sh.getRange(1, 14).setValue('業種のキー');
  }
  return sh;
}

/**
 * 翌月の測り直し（AI診断で「来月の結果を受け取る」に印をつけた人だけ）。
 * 28〜40日前のチェックのうち、まだ測り直していない行。同じメールは最新の1行だけ。
 * 配信除外（「停止」の返信・既存のお客様）は返さない。測り直しはこのシートに行を足さない（3回の上限に数えない）。
 */
function aiRecheckList_() {
  const sh = aiCheckSheet_();
  if (sh.getLastRow() < 2) return { ok: true, items: [] };
  const vals = sh.getRange(2, 1, sh.getLastRow() - 1, 10).getValues();
  const now = new Date(), ex = excludeSet_(), latest = {};
  vals.forEach(function (r, i) {
    const email = String(r[1] || '').trim().toLowerCase();
    if (!email) return;
    const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
    if (!latest[email] || latest[email].at < at) latest[email] = { at: at, i: i, r: r };
  });
  const items = [];
  Object.keys(latest).forEach(function (email) {
    const x = latest[email], r = x.r;
    const age = (now - x.at) / 86400000;
    if (String(r[8]) !== '希望' || String(r[9] || '') || age < 28 || age > 40) return;
    if (excluded_(ex, email, '')) return;
    items.push({ row: x.i + 2, email: email, company: String(r[2] || ''), word: String(r[3] || ''),
                 area: String(r[4] || ''), cited: Number(r[5]) || 0, mentioned: Number(r[6]) || 0,
                 site: String(r[7] || ''), at: Utilities.formatDate(x.at, 'Asia/Tokyo', 'yyyy-MM-dd') });
  });
  return { ok: true, items: items };
}

function aiRecheckDone_(body) {
  const row = Number(body.row);
  if (!(row >= 2)) return { ok: false, error: 'row' };
  aiCheckSheet_().getRange(row, 10).setValue(Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd') + ' '
    + clean_(body.result || '').slice(0, 60));
  return { ok: true };
}

/**
 * 記事の自動処理（語の調査・引用の実測・測り直し）が Gemini で行った検索の回数。
 * AI診断と同じ「月5,000回まで検索料0円」を分け合うため、両方をここで数える（2026-10-04）。
 * 自動処理は月 GEMINI_BATCH_MONTH まで。残りを AI診断に回す。
 */
const GEMINI_BATCH_MONTH = 2000;

function geminiSheet_() {
  const ss = book_();
  let sh = ss.getSheetByName('Gemini利用');
  if (!sh) {
    sh = ss.insertSheet('Gemini利用');
    sh.appendRow(['日時', '工程', '検索回数']);
  }
  return sh;
}

function geminiBatchSearches_() {
  const sh = geminiSheet_();
  const now = new Date();
  let n = 0;
  if (sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 3).getValues().forEach(function (r) {
      const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
      if (at.getFullYear() === now.getFullYear() && at.getMonth() === now.getMonth()) n += Number(r[2]) || 0;
    });
  }
  return n;
}

function geminiUsage_() {
  const batch = geminiBatchSearches_();
  const diag = aiCheckQuota_({ email: '_usage_', ip: '' }).searches;
  return { ok: true, batch: batch, diagnosis: diag, total: batch + diag,
           batchCap: GEMINI_BATCH_MONTH, monthCap: AI_CHECK_MONTH_SEARCHES };
}

/**
 * AI診断の段階ごとの数（週次の aicheck_funnel が読む）。GA4 では人をまたいで追えない
 * 「診断した人のうち、あとで相談に来た人」を、台帳のメールアドレスで突き合わせる（F5・2026-10-04）
 */
function aiCheckStats_(body) {
  const days = Number(body.days) || 28;
  const since = new Date(Date.now() - days * 86400000);
  const sh = aiCheckSheet_();
  const first = {};
  const out = { ok: true, days: days, checks: 0, people: 0, cited0: 0, cited12: 0, cited3: 0, optin: 0, consult: 0 };
  if (sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 13).getValues().forEach(function (r) {
      const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
      if (at < since) return;
      out.checks++;
      const email = String(r[1] || '').trim().toLowerCase();
      if (!email || first[email]) return;
      first[email] = at;
      const c = Number(r[5]) || 0;
      if (c === 0) out.cited0++; else if (c < 3) out.cited12++; else out.cited3++;
      if (String(r[12]) === '希望') out.optin++;
    });
  }
  out.people = Object.keys(first).length;
  const led = book_().getSheetByName('問い合わせ');
  if (led && led.getLastRow() > 1) {
    const seen = {};
    // 台帳は同じメールの送信を1行にまとめる。診断の後の相談は、診断の行に「再送信(無料相談)」と追記される
    led.getRange(2, 1, led.getLastRow() - 1, 10).getValues().forEach(function (r) {
      const email = String(r[6] || '').trim().toLowerCase();
      const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
      if (!first[email] || seen[email]) return;
      const type = String(r[2] || '');
      const later = /再送信\((無料相談|サイト無料診断)\)/.test(String(r[9] || ''));
      if (later || (at >= first[email] && (type === LEAD_TYPE_LABELS.contact || type === LEAD_TYPE_LABELS.site_audit))) {
        seen[email] = true;
        out.consult++;
      }
    });
  }
  return out;
}

function probeSheet_() {
  const ss = book_();
  let sh = ss.getSheetByName('疎通確認');
  if (!sh) {
    sh = ss.insertSheet('疎通確認');
    sh.appendRow(['日時', 'サイト', '種別', '送信元']);
  }
  return sh;
}

/** サイトごとの最後の疎通確認の日時（lead_probe.py が送った直後に読む） */
function probeStatus_() {
  const sh = probeSheet_();
  const last = {};
  if (sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 2).getValues().forEach(function (r) {
      const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
      const k = String(r[1] || '');
      if (!last[k] || last[k] < at) last[k] = at;
    });
  }
  const out = {};
  Object.keys(last).forEach(function (k) { out[k] = last[k].toISOString(); });
  return { ok: true, last: out };
}

function geminiLog_(body) {
  geminiSheet_().appendRow([new Date(), clean_(body.job).slice(0, 40), Number(body.searches) || 0]);
  return { ok: true };
}

/**
 * ラッコキーワードの消費（クレジット）。利用記録は公開リポジトリに置けず、手元とCIで別々に数えると
 * 上限が2倍に効くため、両方がここへ差分を写して同じ合計で判断する（2026-10-08）。
 * 上限（1サイト月150・全体月600）の判断は scripts/rakko.py の allow。ここは数えるだけ。
 * 応答の rakko: true は、配る前の古いコード（action を知らずフォームとして扱う）と見分ける印
 */
function rakkoSheet_() {
  const ss = book_();
  let sh = ss.getSheetByName('ラッコ利用');
  if (!sh) {
    sh = ss.insertSheet('ラッコ利用');
    sh.appendRow(['日時', 'サイト', '環境', 'クレジット', '内容', '目的']);
  }
  return sh;
}

function rakkoUsage_(body) {
  const month = String(body.month || Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM'));
  const out = { ok: true, rakko: true, month: month, total: 0, sites: {}, purposes: {}, envs: {}, blocked: {} };
  const sh = rakkoSheet_();
  if (sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 6).getValues().forEach(function (r) {
      const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
      if (Utilities.formatDate(at, 'Asia/Tokyo', 'yyyy-MM') !== month) return;
      const site = String(r[1] || ''), env = String(r[2] || ''), credit = Number(r[3]) || 0;
      const purpose = String(r[5] || 'reserve');
      out.total += credit;
      if (site) {
        out.sites[site] = (out.sites[site] || 0) + credit;
        out.purposes[site] = out.purposes[site] || {};
        out.purposes[site][purpose] = (out.purposes[site][purpose] || 0) + credit;
      }
      // 環境ごとの写した量（社|目的）。rakko.py の sync_shared が差分だけを写すのに使う
      out.envs[env] = out.envs[env] || {};
      out.envs[env][site + '|' + purpose] = (out.envs[env][site + '|' + purpose] || 0) + credit;
      if (String(r[4] || '').indexOf('止めた') === 0) out.blocked[site] = (out.blocked[site] || 0) + 1;
    });
  }
  return out;
}

function rakkoLog_(body) {
  const credit = Number(body.credit) || 0;
  if (credit < 0) return { ok: false, error: 'credit' };
  rakkoSheet_().appendRow([new Date(), clean_(body.site).slice(0, 40), clean_(body.env).slice(0, 10), credit,
                           clean_(body.note).slice(0, 80), clean_(body.purpose).slice(0, 20)]);
  return { ok: true, rakko: true };
}

/** 回線の数え方。IPv6 は同じ契約の中でアドレスを替えられるので、先頭の /64 で数える */
function ipKey_(ip) {
  const s = String(ip || '').trim().toLowerCase();
  if (s.indexOf(':') < 0) return s;
  const head = s.split('::')[0].split(':');
  while (head.length < 4) head.push('0');
  return head.slice(0, 4).join(':') + '::/64';
}

// 確かめてから記録するまでの間（AIへの問い合わせの数秒）に同時に送られた分も数えるため、確かめた時点で枠を予約する。
// 記録（ai_check_log）で予約を外す。AIが失敗して記録されなかった予約は10分で消える（2026-10-24 の点検）
const AI_CHECK_HOLD_SEC = 600;

function aiHoldKeys_(email, ip) {
  const h = function (x) {
    return Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, String(x))).slice(0, 32);
  };
  return { e: 'aiq_e_' + h(email), i: ip ? 'aiq_i_' + h(ipKey_(ip)) : '',
           m: 'aiq_m_' + Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyyMM') };
}

function aiHold_(keys, delta) {
  const c = CacheService.getScriptCache();
  const out = {};
  ['e', 'i', 'm'].forEach(function (k) {
    if (!keys[k]) return;
    const n = Math.max(0, Number(c.get(keys[k]) || 0) + delta);
    if (delta) c.put(keys[k], String(n), AI_CHECK_HOLD_SEC);
    out[k] = n;
  });
  return out;
}

function aiCheckQuota_(body) {
  const email = clean_(body.email).toLowerCase();
  if (!email) return { ok: false, error: 'email' };
  const ip = clean_(body.ip);
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(15000)) return { ok: false, error: 'busy' };
  try {
    return aiCheckQuotaLocked_(email, ip);
  } finally {
    lock.releaseLock();
  }
}

function aiCheckQuotaLocked_(email, ip) {
  const keys = aiHoldKeys_(email, ip);
  const held = aiHold_(keys, 0);
  const sh = aiCheckSheet_();
  let used = 0, ipToday = 0, searches = 0;
  const now = new Date();
  const today = Utilities.formatDate(now, 'Asia/Tokyo', 'yyyy-MM-dd');
  if (sh.getLastRow() > 1) {
    sh.getRange(2, 1, sh.getLastRow() - 1, 12).getValues().forEach(function (r) {
      const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
      if (String(r[1]).toLowerCase() === email) used++;
      if (ip && ipKey_(r[10]) === ipKey_(ip) && Utilities.formatDate(at, 'Asia/Tokyo', 'yyyy-MM-dd') === today) ipToday++;
      // 検索回数の列が無い古い行は、1回3問×最大の見込みで数える（少なく数えて上限を越えないように）
      if (at.getFullYear() === now.getFullYear() && at.getMonth() === now.getMonth())
        searches += r[11] === '' || r[11] === null ? AI_CHECK_MAX_SEARCHES_PER_CHECK : Number(r[11]) || 0;
    });
  }
  // 予約中（確かめた後、まだ記録されていない分）も使ったものとして数える
  const reason = used + (held.e || 0) >= AI_CHECK_PER_EMAIL ? 'email'
    : (ipToday + (held.i || 0) >= AI_CHECK_PER_IP_DAY ? 'ip'
    : (searches + (held.m || 0) * AI_CHECK_MAX_SEARCHES_PER_CHECK + geminiBatchSearches_() + AI_CHECK_MAX_SEARCHES_PER_CHECK
       > AI_CHECK_MONTH_SEARCHES ? 'month' : ''));
  if (!reason) aiHold_(keys, 1);
  return { ok: true, used: used, perEmail: AI_CHECK_PER_EMAIL, perIpDay: AI_CHECK_PER_IP_DAY,
           searches: searches, allowed: !reason, reason: reason };
}

function aiCheckLog_(body) {
  // 記録した分の予約を外す（予約と記録の両方で二重に数えない）
  try {
    aiHold_(aiHoldKeys_(clean_(body.email).toLowerCase(), clean_(body.ip)), -1);
  } catch (err) {
    console.error('AI紹介チェックの予約を外せませんでした（10分で消えます）: ' + err);
  }
  // 会社名・地域・サイトは誰でも入れられるので、数式として読まれないようにする（cells_）
  aiCheckSheet_().appendRow(cells_([new Date(), clean_(body.email).toLowerCase(), clean_(body.company).slice(0, 80),
    clean_(body.word).slice(0, 20), clean_(body.area).slice(0, 40), Number(body.cited) || 0, Number(body.mentioned) || 0,
    String(body.site || '').replace(/[\r\n\s]+/g, '').slice(0, 200), body.recheck ? '希望' : '', '',
    clean_(body.ip).slice(0, 64), Number(body.searches) || 0, body.optin ? '希望' : 'なし',
    String(body.ind || '').replace(/[^a-z_]/g, '').slice(0, 20)]));
  return { ok: true };
}

/**
 * 業種ごとの平均点（同じサイトは最新の1回だけ数える）。10社未満の業種は出さない。
 * 公開の入口から呼ばれるので、返すのは集計値だけ（個々の行は返さない）。
 */
const BENCH_MIN = 10;
function scanBench_() {
  const sh = book_().getSheetByName('診断ログ');
  if (!sh || sh.getLastRow() < 2) return { ok: true, industries: {}, since: '' };
  const vals = sh.getRange(2, 1, sh.getLastRow() - 1, 4).getValues();
  const latest = {};
  let since = null;
  vals.forEach(function (r) {
    const at = r[0] instanceof Date ? r[0] : new Date(r[0]);
    if (!since || at < since) since = at;
    const key = String(r[2] || '');
    if (!key) return;
    if (!latest[key] || latest[key].at < at) latest[key] = { at: at, ind: String(r[1] || ''), score: Number(r[3]) };
  });
  const agg = {};
  Object.keys(latest).forEach(function (k) {
    const x = latest[k];
    // 業種を選ばずに診断した分は、全体の平均にだけ数える
    [x.ind, '全体'].filter(String).forEach(function (g) {
      agg[g] = agg[g] || { n: 0, sum: 0 };
      agg[g].n++; agg[g].sum += x.score;
    });
  });
  const out = {};
  Object.keys(agg).forEach(function (g) {
    if (agg[g].n >= BENCH_MIN) out[g] = { n: agg[g].n, avg: Math.round(agg[g].sum / agg[g].n) };
  });
  return { ok: true, industries: out, min: BENCH_MIN,
           since: since ? Utilities.formatDate(since, 'Asia/Tokyo', 'yyyy-MM-dd') : '' };
}

function installFollowUpTrigger() {
  const has = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'followUp'; });
  if (has) { console.log('followUp のトリガーは既にあります'); return; }
  ScriptApp.newTrigger('followUp').timeBased().everyDays(1).atHour(9).create();
  console.log('followUp を毎日 09:00 に動かすトリガーを作りました');
}

/**
 * 無料ツールの結果メールに「見てほしい」と返信した人へ、AIが「まず直す1か所と直し方」を返す。
 * 時間トリガー（15分ごと）で、このスクリプトを動かすアカウントの Gmail を読む。
 * 結果メールの返信先（reviewInbox_）がこのアカウントの受信箱に届くことが前提。届かなければ何も拾えない。
 * 有効化: Script Properties に GEMINI_API_KEY を入れ、installReviewReplyTrigger を1回実行する
 */
const REVIEW_LABEL = 'ss-review-done';          // 1スレッド1回だけ返す（返した・返せないと決めたものに付ける）
const REVIEW_FAIL_LABEL = 'ss-review-failed';   // 運用者が受信箱で探せるように、作れなかったものにも付ける
const REVIEW_DAILY_MAX = 30;
const REVIEW_MAX_TRY = 3;                       // Gemini の 429・5xx は次の回にやり直す。3回で諦めて運用者へ
const REVIEW_WORD = /見て(ほ|欲)しい|みてほしい/;
const REVIEW_SUBJECT = /【診断結果】|【結果】AIにどう紹介されているか/;
// 料金・保証・名乗りを書いた返信は、事実と違う約束になる。1文字でも入れば送らない
const REVIEW_NG = ['円', '万円', '保証', '必ず', '確実', '担当の'];
// 指示は400〜700字。日本語の字数は揺れるので、検査は少し幅を持たせる
const REVIEW_LEN = { min: 350, max: 800 };
const REVIEW_FORM_URL = 'https://ai.7senses.co.jp/lp/#form';
const REVIEW_FORM_TEXT = '詳しくお聞きになりたい場合は、お問い合わせフォームからご連絡ください。\n  ' + REVIEW_FORM_URL;
// gas_deploy.py は埋めない（メールまわりで AI を使わない。2026-10-11 運用者）。空のあいだ自動回答は止まったまま
const GEMINI_KEY_FILL = 'GEMINI_KEY_XXXXXXXX';
const REVIEW_MODEL = 'gemini-3.6-flash';        // scripts/ai_cite_check.py の既定と同じ。GEMINI_MODEL で上書き

function reviewInbox_() {
  return PropertiesService.getScriptProperties().getProperty('REVIEW_INBOX') || NOTIFY_TO;
}

function geminiKey_() {
  // お客様の返信の中身を送るので、有料の契約の鍵だけを読む（無料の契約は送った内容を Google が改善に使える。cbf4af981 の決まり）
  const p = PropertiesService.getScriptProperties().getProperty('GEMINI_API_KEY_PAID');
  if (p) return p;
  return GEMINI_KEY_FILL && GEMINI_KEY_FILL.indexOf('XXXXXXXX') < 0 ? GEMINI_KEY_FILL : '';
}

/** 自分（このアカウント・通知先・返信の受け口・エイリアス）のアドレス。自分の送ったメールを依頼と読まない */
function reviewSelf_() {
  const me = [NOTIFY_TO, reviewInbox_(), Session.getEffectiveUser().getEmail()];
  try { GmailApp.getAliases().forEach(function (a) { me.push(a); }); } catch (e) {}
  return me.map(function (a) { return String(a || '').trim().toLowerCase(); }).filter(String);
}

function addrOf_(from) {
  const m = String(from || '').match(/<([^>]+)>/);
  return (m ? m[1] : String(from || '')).trim().toLowerCase();
}

/**
 * 返信の本人が書いた部分だけ。引用（> の行・「◯◯ wrote:」以降）を落とす。
 * 引用の中の結果メールには「見てほしい」とだけご返信ください、が入っているので、
 * 落とさないと何も書いていない返信まで依頼と読む
 */
function replyTop_(text) {
  const out = [];
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  for (let i = 0; i < lines.length; i++) {
    const s = lines[i];
    if (/^\s*>/.test(s) || /^On .+wrote:\s*$/.test(s) || /^\d{4}年\d{1,2}月\d{1,2}日.*[:：]\s*$/.test(s)
        || /^(差出人|From|-----Original Message|─────)/.test(s.trim()) || s.indexOf('最初に直す1か所を') >= 0) break;
    out.push(s);
  }
  return out.join('\n').replace(/\s+/g, '').slice(0, 200);
}

/** スレッドの中で、外から届いた「見てほしい」の返信（新しい順に最初の1通） */
function reviewAsk_(thread, me) {
  const msgs = thread.getMessages();
  for (let i = msgs.length - 1; i >= 0; i--) {
    const addr = addrOf_(msgs[i].getFrom());
    if (!isEmail_(addr) || me.indexOf(addr) >= 0) continue;
    if (REVIEW_WORD.test(replyTop_(msgs[i].getPlainBody()))) return { msg: msgs[i], email: addr };
  }
  return null;
}

/** 台帳から、その人の直近の結果（診断・サイト診断・AI紹介チェック）。結果の無い行は使わない */
function reviewResult_(email) {
  const sh = sheet_('問い合わせ');
  const last = sh.getLastRow();
  if (last < 2) return null;
  const vals = sh.getRange(2, 1, last - 1, 14).getValues();
  for (let i = vals.length - 1; i >= 0; i--) {
    const r = vals[i];
    if (String(r[6] || '').trim().toLowerCase() !== email) continue;
    const msg = String(r[8] || '');
    const detail = String(r[9] || '').split('\n')[0].replace(/^紹介元 \S+( \/ )?/, '');
    if (/AI紹介チェック: /.test(msg)) {
      if (msg.indexOf('チェック未実行') === 0) continue;
      return { kind: 'AI紹介チェック', name: String(r[4] || ''), url: (msg.match(/サイト: (\S+)/) || [])[1] || '',
               text: msg.split('\n').slice(0, 3).join('\n') };
    }
    if (String(r[2]) === LEAD_TYPE_LABELS.site_audit && /\d+\/100/.test(detail)) {
      return { kind: 'サイト無料診断', name: String(r[4] || ''), url: (detail.match(/対象 (\S+)/) || [])[1] || '',
               text: detail };
    }
    if (String(r[2]) === LEAD_TYPE_LABELS.diagnosis && /\d+\/100/.test(detail)) {
      return { kind: detail.split(' / ')[0] || '無料診断', name: String(r[4] || ''), url: '', text: detail };
    }
  }
  return null;
}

/** サイト診断の「直す項目」は台帳に件数しか残らない。同じスレッドの自分が送った結果メールから取る */
function reviewFixes_(thread, me) {
  const msgs = thread.getMessages();
  for (let i = 0; i < msgs.length; i++) {
    if (me.indexOf(addrOf_(msgs[i].getFrom())) < 0) continue;
    const b = msgs[i].getPlainBody();
    const at = b.indexOf('▼ 直す項目と直し方');
    if (at < 0) continue;
    return b.slice(at).split(/自社で直すのが難しい項目は|▼ 最初に直す1か所|─────/)[0].trim().slice(0, 2000);
  }
  return '';
}

function reviewPrompt_(res, fixes) {
  return [
    'Webサイトの集客（検索・AI検索）の改善について、メールの本文を日本語で書いてください。',
    '下の「診断の結果」だけを根拠に、この方がまず直すべき1か所と、その直し方を伝えます。',
    '',
    '# 決まり',
    '- 根拠は「診断の結果」だけです。結果に書かれていないこと（サイトの中身・業種の事情・競合など）を推測で書かないでください。',
    '- 直すのは1か所だけです。結果の中で、点数が最も低い、または直したときに最も効く項目を1つ選んでください。',
    '- 次の3つの見出しを、この順に、この表記のまま使ってください。',
    '  【まず直す1か所】項目名と、結果にある点数や状態を1〜2文で。',
    '  【なぜそこからか】2〜3文で。',
    '  【直し方】番号つきで3〜5手順。業者に頼まなくても自分でできる範囲で。',
    '- 全体で400〜700字。ですます調。',
    '- 書かないこと: 料金・金額・費用、期間や時期の約束、「必ず」「確実に」、検索順位やAIに引用されることの保証、'
      + '当社や他社の実績の数字、人が書いたかのような名乗り（「担当の◯◯です」など）、宛名・挨拶・署名（こちらで付けます）。',
    '- 結果に無いURLは書かないでください。記号の装飾（#、*、表）は使わないでください。',
    '',
    '# 診断の結果',
    '種類: ' + res.kind,
    res.url ? 'URL: ' + res.url : '',
    '結果: ' + res.text,
    fixes ? '直す項目（点数の大きい順）:\n' + fixes : '',
  ].filter(String).join('\n');
}

/** 送ってよいか。外れた理由を返す（空なら合格） */
function reviewCheck_(text, res) {
  const t = String(text || '').trim();
  if (!t) return '空';
  const n = t.replace(/\s/g, '').length;
  if (n < REVIEW_LEN.min || n > REVIEW_LEN.max) return '長さ ' + n + '字';
  const ng = REVIEW_NG.filter(function (w) { return t.indexOf(w) >= 0; });
  if (ng.length) return '禁止語 ' + ng.join('・');
  const urls = t.match(/https?:\/\/\S+/g) || [];
  if (urls.some(function (u) { return !res.url || u.indexOf(res.url) < 0; })) return '結果に無いURL';
  return '';
}

function geminiText_(prompt) {
  const key = geminiKey_();
  const model = PropertiesService.getScriptProperties().getProperty('GEMINI_MODEL') || REVIEW_MODEL;
  const r = UrlFetchApp.fetch('https://generativelanguage.googleapis.com/v1beta/models/' + model + ':generateContent', {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true, headers: { 'x-goog-api-key': key },
    payload: JSON.stringify({ contents: [{ parts: [{ text: prompt }] }], generationConfig: { temperature: 0.3 } }),
  });
  const code = r.getResponseCode();
  if (code === 429 || code >= 500) return { retry: true, error: 'Gemini HTTP ' + code };
  if (code !== 200) return { error: 'Gemini HTTP ' + code };
  try {
    const d = JSON.parse(r.getContentText());
    const parts = (((d.candidates || [])[0] || {}).content || {}).parts || [];
    return { text: parts.filter(function (p) { return !p.thought; }).map(function (p) { return p.text || ''; }).join('').trim() };
  } catch (e) {
    return { error: 'Gemini の応答を読めません' };
  }
}

function reviewSheet_() {
  const ss = book_();
  let sh = ss.getSheetByName('自動回答');
  if (!sh) {
    sh = ss.insertSheet('自動回答');
    sh.appendRow(['日時', 'メール', '種類', '結果', '理由', 'スレッド']);
  }
  return sh;
}

/** 今日（日本時間）相手に送った通数。上限は相手に届いたものだけで数える */
function reviewSentToday_(sh) {
  if (sh.getLastRow() < 2) return 0;
  const today = Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
  return sh.getRange(2, 1, sh.getLastRow() - 1, 4).getValues().filter(function (r) {
    return r[0] instanceof Date && Utilities.formatDate(r[0], 'Asia/Tokyo', 'yyyy-MM-dd') === today
      && (r[3] === '送信' || r[3] === '結果なし');
  }).length;
}

/** 相手には送らず、運用者に知らせる */
function reviewAlert_(thread, email, why) {
  try {
    MailApp.sendEmail({ to: NOTIFY_TO, subject: '【要対応】自動回答を作れませんでした: ' + email,
      body: ['「見てほしい」への自動回答を作れなかったため、相手には送っていません。', '',
             'メール: ' + email, '理由: ' + why, 'スレッド: ' + thread.getPermalink(), '',
             '必要なら、このスレッドから手で返信してください。'].join('\n') });
  } catch (e) { console.error('自動回答の失敗通知に失敗: ' + e); }
}

/** 1スレッドを処理する。'sent' / 'none'（結果なしを返した）/ 'failed' / 'retry'（ラベルを付けず次の回へ） */
function reviewOne_(thread, ask, me, log) {
  const props = PropertiesService.getScriptProperties();
  const tryKey = 'review_try_' + thread.getId();
  const res = reviewResult_(ask.email);
  const opts = { name: 'セブンセンシズ株式会社', replyTo: reviewInbox_() };
  if (!res) {
    ask.msg.reply(['ご担当者 様', '', 'ご返信ありがとうございます。',
      'お送りした結果が見つからなかったので、お問い合わせフォームからURLをお知らせください。',
      '  ' + REVIEW_FORM_URL].join('\n') + REPLY_FOOT, opts);
    log.appendRow([new Date(), ask.email, '', '結果なし', '', thread.getId()]);
    return 'none';
  }
  const prompt = reviewPrompt_(res, res.kind === 'サイト無料診断' ? reviewFixes_(thread, me) : '');
  let text = '';
  let why = '';
  // 検査に外れたら1回だけ作り直す。それでも外れたら相手には送らない
  for (let i = 0; i < 2; i++) {
    const g = geminiText_(prompt);
    if (g.retry) {
      const n = Number(props.getProperty(tryKey) || 0) + 1;
      if (n < REVIEW_MAX_TRY) { props.setProperty(tryKey, String(n)); return 'retry'; }
      why = g.error + '（' + n + '回）';
      break;
    }
    if (g.error) { why = g.error; break; }
    text = g.text;
    why = reviewCheck_(text, res);
    if (!why) break;
  }
  props.deleteProperty(tryKey);
  if (why) {
    reviewAlert_(thread, ask.email, why);
    log.appendRow([new Date(), ask.email, res.kind, '失敗', why, thread.getId()]);
    return 'failed';
  }
  const who = (res.name || 'ご担当者') + ' 様';
  ask.msg.reply([who, '', 'ご返信ありがとうございます。',
    'お送りした結果をもとに、まず直す1か所と、その直し方をお送りします。', '',
    text.trim(), '', REVIEW_FORM_TEXT].join('\n') + REPLY_FOOT, opts);
  log.appendRow([new Date(), ask.email, res.kind, '送信', '', thread.getId()]);
  return 'sent';
}

function reviewReply() {
  // メールの返信に AI を使わない（2026-10-11 運用者の決定）。鍵が残っていても、REVIEW_REPLY_AI を on にしない限り動かさない
  if (PropertiesService.getScriptProperties().getProperty('REVIEW_REPLY_AI') !== 'on') return;
  if (!geminiKey_()) { console.error('GEMINI_API_KEY が未設定のため、自動回答を止めています'); return; }
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) return;            // 前の回がまだ動いていれば重ねない（二重に返さない）
  try {
    const log = reviewSheet_();
    let left = REVIEW_DAILY_MAX - reviewSentToday_(log);
    if (left <= 0) return;
    const done = GmailApp.getUserLabelByName(REVIEW_LABEL) || GmailApp.createLabel(REVIEW_LABEL);
    const fail = GmailApp.getUserLabelByName(REVIEW_FAIL_LABEL) || GmailApp.createLabel(REVIEW_FAIL_LABEL);
    const me = reviewSelf_();
    // 検索は絞り込みだけ。依頼かどうかは件名と本文（引用を除いた先頭）でここで決める
    const threads = GmailApp.search('in:inbox newer_than:14d -label:' + REVIEW_LABEL
                                    + ' (見てほしい OR 見て欲しい OR みてほしい)', 0, 50);
    for (let i = 0; i < threads.length && left > 0; i++) {
      const th = threads[i];
      if (!REVIEW_SUBJECT.test(th.getFirstMessageSubject())) continue;
      const ask = reviewAsk_(th, me);
      if (!ask) continue;
      let out;
      try {
        out = reviewOne_(th, ask, me, log);
      } catch (e) {
        // 途中で落ちたスレッドに印を付けないと、毎回同じ失敗を繰り返して運用者へ知らせ続ける
        reviewAlert_(th, ask.email, String(e));
        log.appendRow([new Date(), ask.email, '', '失敗', String(e).slice(0, 200), th.getId()]);
        out = 'failed';
      }
      if (out === 'retry') continue;
      th.addLabel(done);
      if (out === 'failed') th.addLabel(fail);
      else left--;
    }
  } finally {
    lock.releaseLock();
  }
}

function installReviewReplyTrigger() {
  // 返信がこのアカウントの受信箱に届くかを先に確かめる（届かなければトリガーを作っても何も拾えない）
  // 結果を文字で返す（管制塔の admin タスクから呼んだときに、エディタを開かずに確かめられるように）
  const notes = [];
  const me = String(Session.getEffectiveUser().getEmail() || '').toLowerCase();
  const inbox = reviewInbox_().toLowerCase();
  const aliases = GmailApp.getAliases().map(function (a) { return String(a).toLowerCase(); });
  if (me !== inbox && aliases.indexOf(inbox) < 0) {
    notes.push('注意: このスクリプトは ' + me + ' で動いています。結果メールの返信先 ' + inbox
      + ' はこのアカウントのアドレスでもエイリアスでもないため、届いているかを確かめてください'
      + '（届かない場合は ' + inbox + ' からこのアカウントへ転送するか、Script Properties の REVIEW_INBOX に'
      + 'このアカウントで受けられるアドレスを入れてください）');
  }
  if (PropertiesService.getScriptProperties().getProperty('REVIEW_REPLY_AI') !== 'on') {
    notes.push('メールの返信に AI を使わない決まりのため、REVIEW_REPLY_AI を on にするまで自動回答は動きません');
  }
  if (!geminiKey_()) notes.push('有料の契約の Gemini の鍵（GEMINI_API_KEY_PAID）が未設定です（Script Properties に入れるまで自動回答は動きません）');
  const has = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'reviewReply'; });
  if (has) {
    notes.push('reviewReply のトリガーは既にあります');
  } else {
    ScriptApp.newTrigger('reviewReply').timeBased().everyMinutes(15).create();
    notes.push('reviewReply を15分ごとに動かすトリガーを作りました');
  }
  notes.forEach(function (n) { console.log(n); });
  return notes.join('\n');
}

/**
 * メール送信の権限を承認するための関数。
 *
 * setup を実行しても承認画面は出ない。スプレッドシート操作しか使っておらず、
 * その権限は既に承認済みだから。MailApp を実際に呼ぶこの関数を実行して初めて
 * 「メールの送信」の承認が求められる。
 *
 * 使い方: Apps Script エディタの関数一覧からこれを選んで実行する。
 *         承認画面が出たら許可する。テストメールが1通届けば完了。
 */
function メール権限を承認する() {
  const to = NOTIFY_TO;
  MailApp.sendEmail({
    to: to,
    subject: '【設定確認】メール送信の権限が有効になりました',
    body: [
      'このメールが届いていれば、管制塔からの通知メールが使えるようになっています。',
      '',
      'これ以降、次のメールが自動で送られます。',
      '  ・問い合わせ / 無料診断 / サイト無料診断 の受信通知（社内向け）',
      '  ・送信者への自動返信（診断は結果つき）',
      '',
      '台帳: ' + book_().getUrl(),
    ].join('\n'),
  });
  console.log('テストメールを ' + to + ' へ送りました。届いていれば承認は完了です。');
}
