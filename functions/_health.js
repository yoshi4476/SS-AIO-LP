/**
 * Webサイト健康診断（/api/health・/api/health-apply）の項目・判定・採点。
 * 取りに行く処理は api/health.js、ここは取ってきた材料から判定するだけ（node の門で架空の HTML を当てて確かめる）。
 *
 * 11分野・67項目。測り方は4つ:
 *   quick … その場で外から測る（ページ・ヘッダー・DNS・証明書の公開記録・WordPress.org・TLS の版・サイトマップの更新日）
 *   speed … Google の PageSpeed で測る（鍵が無い・上限のときは「詳しい版で確認」）
 *   comp  … 利用者が入れた競合の URL を同じ物差しで測って比べる（part: "comp"）
 *   ai    … 利用者が入れた地域と業種で、AI（Gemini と Google 検索）に1問だけ聞く（part: "ai"。月の上限の内）
 *   ask   … 利用者の聞き取りの答え（バックアップ・決済の設定など。外から測れない・測ると攻撃に近い）
 *   deep  … 詳しい版で担当が測る（検索順位。無料で測る手段が無い）
 * 判定は 危険(0点)・注意(50点)・良好(100点)。分野の点は重みつきの平均、総合は測れた分野の平均。
 * 測れなかった項目（pending）と対象外（na）は点に入れない。外から推定した判定は「推定」と書き、断定しない。
 */
import { sign, read } from "./_sign.js";
import { FIELDS, ITEMS, ASK, OPTIONS, RANKS, PTS, R, score, applyAnswers, compResults, freshness } from "../site/js/health-core.js";
export { FIELDS, ITEMS, ASK, OPTIONS, RANKS, score, applyAnswers, compResults, freshness };

// php.net の supported-versions・eol（2026-12-06 に確認）。セキュリティの修正が届く最後の日
export const PHP_EOL = { "7.4": "2022-11-28", "8.0": "2023-11-26", "8.1": "2025-12-31", "8.2": "2026-12-31",
  "8.3": "2027-12-31", "8.4": "2028-12-31", "8.5": "2029-12-31", "8.6": "2030-12-31" };

const DAY = 86400000;

export const textOf = (html) => String(html || "").replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<noscript[\s\S]*?<\/noscript>/gi, " ")
  .replace(/<[^>]+>/g, " ").replace(/&nbsp;/g, " ").replace(/\s+/g, " ");

const vcmp = (a, b) => {
  const x = String(a).split(".").map(Number), y = String(b).split(".").map(Number);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (x[i] || 0) - (y[i] || 0);
    if (d) return d;
  }
  return 0;
};

/** 同じサイトの中のリンクで、文字か URL が合うもの（最初の1つ）。別のドメインへは取りに行かない */
export function findLink(html, base, re) {
  const origin = new URL(base).origin;
  for (const m of String(html).matchAll(/<a\b[^>]*href=["']([^"'#]+)["'][^>]*>([\s\S]{0,300}?)<\/a>/gi)) {
    let u;
    try { u = new URL(m[1], base); } catch (_) { continue; }
    if (u.origin !== origin) continue;
    if (re.test(textOf(m[2])) || re.test(decodeURIComponent(u.pathname))) return u.toString();
  }
  return "";
}

// ページの画像と、読み上げから外した飾り（aria-hidden="true" の中・role="presentation"）かどうか。
// 飾りは説明を空にするのが正しい書き方で、数えると「説明が無い」と誤って出た（流れる写真の帯・最初の演出のロゴ。2026-12-07）
const VOID = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"]);
export function imgTags(html) {
  const s = String(html || "").replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<!--[\s\S]*?-->/gi, " ");
  const out = [];
  let hidden = "";
  let depth = 0;
  for (const m of s.matchAll(/<(\/?)([a-z][a-z0-9-]*)\b([^>]*)>/gi)) {
    const [tag, close, raw, attrs] = m;
    const name = raw.toLowerCase();
    if (name === "img") {
      out.push({ tag, deco: Boolean(hidden) || /\baria-hidden=["']true["']|\brole=["'](presentation|none)["']/i.test(attrs) });
      continue;
    }
    if (hidden) {
      if (name === hidden && !VOID.has(name) && !/\/\s*$/.test(attrs)) depth += close ? -1 : 1;
      if (depth === 0) hidden = "";
    } else if (!close && !VOID.has(name) && !/\/\s*$/.test(attrs) && /\baria-hidden=["']true["']/i.test(attrs)) {
      hidden = name;
      depth = 1;
    }
  }
  return out;
}

export const isWordPress = (html) => /\/wp-content\/|\/wp-includes\/|name=["']generator["'][^>]+content=["']WordPress/i.test(String(html));

export function wpVersion(html) {
  const g = String(html).match(/<meta[^>]+name=["']generator["'][^>]+content=["']WordPress\s+([\d.]+)/i);
  if (g) return g[1];
  const v = String(html).match(/\/wp-includes\/[^"'\s>]+\?ver=(\d+\.\d+(?:\.\d+)?)/i);
  return v ? v[1] : "";
}

/** ページの読み込みに出てくるプラグイン（?ver= は多くの場合そのプラグインの版。推定として扱う） */
export function pluginsOf(html, max = 6) {
  const out = new Map();
  for (const m of String(html).matchAll(/\/wp-content\/plugins\/([a-z0-9-]{2,60})\/[^"'\s>]*/gi)) {
    const slug = m[1].toLowerCase();
    const ver = (m[0].match(/[?&]ver=(\d+(?:\.\d+){0,3})/) || [])[1] || "";
    if (!out.has(slug)) out.set(slug, ver);
    else if (!out.get(slug) && ver) out.set(slug, ver);
    if (out.size >= max) break;
  }
  return [...out].map(([slug, ver]) => ({ slug, ver }));
}

// スマホのメニュー（書き方から判定。画面は開かない）。開閉のボタン（ヘッダーの aria-expanded・aria-controls か、menu などの名前）か、
// 項目の少ないナビ（そのまま並べられる）があれば良好。JavaScript で後から作るメニューは書き方に出ないので、断定しない。
// aria-expanded はページのどこでも数えない（よくある質問の開閉を、メニューと取り違える）
const TOGGLE_NAME = /<(button|a|label|summary|div|span|input)\b[^>]*\b(class|id|aria-label|data-[a-z-]+)=["'][^"']*(hamburger|burger|drawer|nav-?toggle|navbar-toggler|offcanvas|menu[-_]?(toggle|btn|button|open|trigger|icon)|(toggle|btn|open|sp|js)[-_]?menu|メニュー)/i;
export function menuOf(html, viewportOk) {
  const s = String(html || "").replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<!--[\s\S]*?-->/gi, " ");
  if (!viewportOk) return R("warn", "スマホ表示の設定なし", "スマホでPC向けのメニューが縮小されて表示されます");
  const top = (s.match(/<header\b[\s\S]*?<\/header>/gi) || []).join(" ") + " " + (s.match(/<nav\b[\s\S]*?<\/nav>/gi) || []).join(" ");
  const toggle = TOGGLE_NAME.test(s) || /<(button|a|summary)\b[^>]*\baria-(expanded|controls)=/i.test(top) || /<summary[^>]*>[^<]*(メニュー|menu)/i.test(s);
  const nav = (s.match(/<nav\b[\s\S]*?<\/nav>/i) || s.match(/<header\b[\s\S]*?<\/header>/i) || [""])[0];
  const links = (nav.match(/<a\b/gi) || []).length;
  if (toggle) return R("good", "開閉のメニューあり", "スマホでメニューを開くボタンがあります（書き方から判定）");
  if (links && links <= 5) return R("good", `メニュー${links}項目`, "項目が少なく、スマホでもそのまま並べられます（書き方から判定）");
  if (!links) return R("warn", "メニューが見つかりません", "ページの上部にメニューが見つかりません。スマホで目的のページへ進めるかを確かめてください");
  return R("warn", "開閉のボタンが見つかりません", `メニュー${links}項目に対して、スマホで開閉するボタンが見つかりません（JavaScript で後から作る場合は見つかりません）`);
}

/** ページに書かれた更新日（構造化データの dateModified・article:modified_time）。サイトマップに無いときに使う */
export function modifiedOf(html) {
  const m = String(html || "").match(/"dateModified"\s*:\s*"(\d{4}-\d{2}-\d{2})|article:modified_time["'][^>]*content=["'](\d{4}-\d{2}-\d{2})/i);
  return m ? m[1] || m[2] : "";
}

/** サイトマップの lastmod のうち、いちばん新しい日（未来の日付は数えない）。入れ子なら子のサイトマップの URL も返す */
export function sitemapInfo(xml, now = new Date()) {
  const s = String(xml || "");
  const today = new Date(now).toISOString().slice(0, 10);
  const days = [...s.matchAll(/<lastmod>\s*(\d{4}-\d{2}-\d{2})/g)].map((m) => m[1]).filter((d) => d <= today).sort();
  const child = /<sitemapindex/i.test(s) ? ((s.match(/<loc>\s*([^<\s]+)/) || [])[1] || "") : "";
  return { latest: days.length ? days[days.length - 1] : "", child };
}

// TLS 1.0/1.1 だけを名乗る ClientHello。相手が ServerHello を返せば古い版が残っている、警告（alert）なら断った
export function tlsHello(host) {
  const enc = new TextEncoder();
  const u16 = (n) => [(n >> 8) & 255, n & 255];
  const name = [...enc.encode(host)];
  const ext = (type, body) => [...u16(type), ...u16(body.length), ...body];
  const exts = [
    ...ext(0, [...u16(name.length + 3), 0, ...u16(name.length), ...name]),   // SNI
    ...ext(10, [...u16(6), 0, 29, 0, 23, 0, 24]),                            // 曲線: x25519・P-256・P-384
    ...ext(11, [1, 0]),                                                      // 点の形式
    ...ext(0xff01, [0]),                                                     // 再ネゴシエーションの情報
  ];
  const ciphers = [0xc013, 0xc014, 0xc009, 0xc00a, 0x002f, 0x0035, 0x000a].flatMap(u16);
  const random = [...crypto.getRandomValues(new Uint8Array(32))];
  const hello = [3, 2, ...random, 0, ...u16(ciphers.length), ...ciphers, 1, 0, ...u16(exts.length), ...exts];
  const hs = [1, (hello.length >> 16) & 255, ...u16(hello.length), ...hello];
  return new Uint8Array([22, 3, 1, ...u16(hs.length), ...hs]);
}

/** 相手の最初の応答（バイト列）から、古い版で接続できたか。"TLS 1.0"／"TLS 1.1"＝できた、""＝断った、null＝分からない */
export function tlsVerdict(bytes) {
  const b = bytes || [];
  if (!b.length) return "";                     // 何も返さず閉じた＝断った
  if (b[0] === 21) return "";                   // alert
  if (b[0] === 22 && b.length >= 11 && b[5] === 2) return b[9] === 3 && b[10] === 1 ? "TLS 1.0" : b[9] === 3 && b[10] === 2 ? "TLS 1.1" : "";
  return null;
}

// 自動更新（ACME）が普通の発行元。それ以外でも有効期間が100日以下なら自動とみなす
const ACME = /let'?s encrypt|google trust services|zerossl|amazon|cloudflare|buypass/i;

/**
 * その場で測る項目の判定。c は api/health.js が集めた材料:
 * { finalUrl, status, headers(小文字のキー), html, robots{ok,text}, sitemapOk, gptbotStatus, wpLogin{status,html},
 *   wpLatest, plugins[{slug,ver,latest,closed,closedDate}], dns{spf[],dmarc[],dkim[],mx[]}, cert{issuer,notBefore,notAfter},
 *   domainExpires, privacy{html}, contact{html}, scripts[同じサイトの JS の文], tls{old}|{cf}|null, updated, now }
 */
export function analyzeQuick(c) {
  const out = {};
  const html = String(c.html || "");
  const text = textOf(html);
  const h = c.headers || {};
  const now = c.now ? new Date(c.now) : new Date();
  const wp = isWordPress(html);
  const https = String(c.finalUrl || "").startsWith("https://");

  // --- セキュリティ
  const pv = String(h["x-powered-by"] || "").match(/PHP\/(\d+)\.(\d+)(?:\.(\d+))?/i);
  if (pv) {
    const branch = pv[1] + "." + pv[2];
    const eol = PHP_EOL[branch] || (vcmp(branch, "7.4") < 0 ? "2022-11-28" : "");
    const full = pv[0].replace(/^PHP\//i, "");
    if (!eol) out.php = R("good", full, "サポート中の版です");
    else if (now > new Date(eol + "T23:59:59Z")) out.php = R("danger", full, `${eol.slice(0, 4)}年${Number(eol.slice(5, 7))}月にサポートが終わった版です。新しい脆弱性の修正が届きません`);
    else if (new Date(eol) - now < 180 * DAY) out.php = R("warn", full, `${eol.slice(0, 4)}年${Number(eol.slice(5, 7))}月${Number(eol.slice(8, 10))}日でサポートが終わります`);
    else out.php = R("good", full, `サポート中（${eol.slice(0, 4)}年${Number(eol.slice(5, 7))}月まで）`);
  } else {
    out.php = R("pending", "外に出していません", wp ? "版を外に出さない設定は良い設定です。版は詳しい版で確かめます" : "PHPを使っていないか、版を外に出していません");
  }

  if (wp) {
    const v = wpVersion(html);
    if (!v) out.cms = R("pending", "WordPress（版は非公開）", "版を外に出していません。詳しい版で確かめます");
    else if (!c.wpLatest) out.cms = R("pending", "WordPress " + v, "最新版と比べられませんでした");
    else {
      const idx = (s) => { const [a, b] = String(s).split(".").map(Number); return a * 10 + (b || 0); };
      const behind = idx(c.wpLatest) - idx(v);
      if (behind <= 0) out.cms = vcmp(v, c.wpLatest) < 0 ? R("warn", "WordPress " + v, `小さな更新（${c.wpLatest}）が未適用です`) : R("good", "WordPress " + v, "最新版です");
      else if (behind <= 2) out.cms = R("warn", "WordPress " + v, `最新版は ${c.wpLatest}。${behind}世代前です`);
      else out.cms = R("danger", "WordPress " + v, `最新版は ${c.wpLatest}。${behind}世代前で、公表済みの脆弱性が残っているおそれがあります`);
    }
    const ps = c.plugins || [];
    if (!ps.length) out.plugins = R("pending", "読み込みから見つかりません", "詳しい版で確かめます");
    else {
      const closed = ps.filter((p) => p.closed);
      const old = ps.filter((p) => !p.closed && p.ver && p.latest && vcmp(p.ver, p.latest) < 0);
      const v = `${ps.length}件を確認・要更新${old.length}件・配布終了${closed.length}件`;
      if (closed.length) out.plugins = R("danger", v, `配布が終わったプラグイン（${closed.map((p) => p.slug).join("・")}）が使われています。修正版が出ません`);
      else if (old.length) out.plugins = R(old.length >= 3 ? "danger" : "warn", v, `更新が出ています: ${old.map((p) => `${p.slug}（${p.ver}→${p.latest}）`).join("・")}。読み込みの ?ver= から推定`);
      else out.plugins = R("good", v, "ページに出てくるプラグインは最新です（推定）");
    }
    const lp = c.wpLogin || {};
    const loginOpen = lp.status === 200 && /user_login|wp-submit|loginform/i.test(String(lp.html || ""));
    out.admin = loginOpen ? R("warn", "初期のまま（/wp-login.php）", "推測しやすく、パスワードの総当たりを受けやすい状態です")
      : R("good", "初期のURLでは開きません", "ログイン画面が初期の場所で見つかりませんでした");
  } else {
    const gen = (html.match(/<meta[^>]+name=["']generator["'][^>]+content=["']([^"']{1,60})/i) || [])[1] || "";
    out.cms = R("na", gen ? gen : "WordPress以外", "WordPressの項目は対象外です");
    out.plugins = R("na", "対象外", "WordPressのプラグインの項目です");
    out.admin = R("na", "対象外", "WordPressの管理画面の項目です");
  }

  const cert = c.cert;
  if (!https) out.ssl = R("danger", "https ではありません", "通信が暗号化されていません。入力した内容が途中で読まれるおそれがあります");
  else if (cert && cert.notAfter && new Date(cert.notAfter) - now < 14 * DAY) out.ssl = R("warn", "まもなく期限切れ", `有効期限 ${String(cert.notAfter).slice(0, 10)}`);
  else out.ssl = R("good", "有効", cert && cert.notAfter ? `有効期限 ${String(cert.notAfter).slice(0, 10)}・常時 https` : "常時 https で表示されています");

  const hs = [
    ["HSTS", Boolean(h["strict-transport-security"])],
    ["X-Content-Type-Options", /nosniff/i.test(h["x-content-type-options"] || "")],
    ["クリックジャッキング対策", Boolean(h["x-frame-options"]) || /frame-ancestors/i.test(h["content-security-policy"] || "")],
    ["Content-Security-Policy", Boolean(h["content-security-policy"])],
  ];
  const nh = hs.filter(([, ok]) => ok).length;
  out.headers = R(nh >= 3 ? "good" : nh >= 1 ? "warn" : "danger", `4項目中${nh}項目`,
    nh === 4 ? "主なヘッダーはそろっています" : "足りないもの: " + hs.filter(([, ok]) => !ok).map(([n]) => n).join("・"));

  if (!https) out.sslrenew = R("na", "対象外", "https ではありません");
  else if (!cert || !cert.notAfter || !cert.notBefore) out.sslrenew = R("pending", "確かめられませんでした", "証明書の公開記録が取れませんでした");
  else {
    const days = Math.round((new Date(cert.notAfter) - new Date(cert.notBefore)) / DAY);
    const auto = days <= 100 || ACME.test(String(cert.issuer || ""));
    out.sslrenew = auto ? R("good", "自動更新と推定", `発行元 ${cert.issuer || "不明"}・有効期間${days}日`)
      : R("warn", "手動の更新と推定", `有効期間${days}日（発行元 ${cert.issuer || "不明"}）。期間が短くなるため自動の更新が要ります`);
  }

  const t = c.tls;
  if (!https) out.tls = R("na", "対象外", "https ではありません");
  else if (t && typeof t.old === "string") out.tls = t.old ? R("warn", `${t.old} で接続できる`, "古い暗号方式が残っています。TLS 1.2 以上に限定します")
    : R("good", "TLS 1.2 以上", "古い暗号方式（TLS 1.0・1.1）での接続は断られました");
  // Cloudflare を通るサイトには、診断の仕組み（Cloudflare の上で動く）から直接つなげない。初期値は TLS 1.0 を受け付ける
  else if (t && t.cf) out.tls = R("pending", "Cloudflare の設定しだい", "Cloudflare の SSL/TLS の「最小 TLS バージョン」が 1.2 以上かを確かめてください（初期値は 1.0）");
  else out.tls = R("pending", "確かめられませんでした", "古い暗号方式で接続を試せませんでした");

  // --- スマホ
  const vp = (html.match(/<meta[^>]+name=["']viewport["'][^>]*content=["']([^"']*)["']/i) || html.match(/<meta[^>]+content=["']([^"']*)["'][^>]*name=["']viewport["']/i) || [])[1];
  out.viewport = vp && /width\s*=\s*device-width/i.test(vp) ? R("good", "対応済み", "スマホの画面幅に合わせる設定があります")
    : R("danger", "未対応", "スマホでPC向けの画面が縮小されて表示されます");
  const telRe = /0\d{1,4}[-‐－ー(（]\d{1,4}[-‐－ー)）]\d{3,4}/;
  const hasTel = telRe.test(text);
  const telLink = /href=["']tel:/i.test(html);
  out.tel = telLink ? R("good", "対応済み", "タップで発信できます")
    : hasTel ? R("warn", "未対応", "電話番号はありますが、タップで発信できません") : R("na", "電話番号の掲載なし", "");
  out.menu = menuOf(html, Boolean(vp && /width\s*=\s*device-width/i.test(vp)));

  // --- AIO・SEO
  const ld = [...html.matchAll(/<script[^>]+application\/ld\+json[^>]*>([\s\S]*?)<\/script>/gi)].map((m) => m[1]).join(" ");
  const orgLd = /"@type"\s*:\s*\[?\s*"(Organization|LocalBusiness|Corporation|ProfessionalService|MedicalClinic|Dentist|Physician|RealEstateAgent|HomeAndConstructionBusiness|Store|Restaurant|[A-Za-z]*Business)"/.test(ld);
  out.jsonld = !ld ? R("warn", "未設定", "会社情報やFAQを、検索エンジンが決まった形で読み取れません（AIの引用に必須ではありません）")
    : orgLd ? R("good", "設定あり", "会社・お店の情報が構造化データで書かれています") : R("warn", "一部のみ", "会社・お店の情報（Organization など）がありません");
  const hasAddr = /(北海道|東京都|京都府|大阪府|..県)[^\s]{0,10}?(市|区|町|村|郡)/.test(text);
  const about = findLink(html, c.finalUrl, /会社概要|会社案内|会社情報|企業情報|医院紹介|院の紹介|店舗情報|about|company/i);
  const np = [hasTel, hasAddr, Boolean(about)].filter(Boolean).length;
  out.operator = R(np === 3 ? "good" : np >= 1 ? "warn" : "danger", np === 3 ? "そろっています" : "不足",
    `電話番号${hasTel ? "あり" : "なし"}・所在地${hasAddr ? "あり" : "なし"}・会社概要のページ${about ? "あり" : "なし"}`);
  const h1 = (html.match(/<h1[\s>]/gi) || []).length;
  out.headings = R(h1 === 1 ? "good" : "warn", `h1が${h1}個`, h1 === 1 ? "ページの主題がはっきりしています" : h1 ? "ページの主題が伝わりにくい構成です" : "ページの主題を表す見出しがありません");
  const title = ((html.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || "").replace(/\s+/g, " ").trim();
  const desc = (html.match(/<meta[^>]+name=["']description["'][^>]+content=["']([^"']*)["']/i) || html.match(/<meta[^>]+content=["']([^"']*)["'][^>]+name=["']description["']/i) || [])[1] || "";
  const tOk = title.length >= 15 && title.length <= 45, dOk = desc.length >= 60 && desc.length <= 160;
  out.meta = !title ? R("danger", "タイトルなし", "検索結果に出す題がありません")
    : R(tOk && dOk ? "good" : "warn", `タイトル${title.length}字・説明文${desc.length}字`,
      tOk && dOk ? "長さは目安の範囲です（ページごとの重複は詳しい版で確かめます）" : "目安はタイトル15〜45字・説明文60〜160字です");
  const faq = /"FAQPage"/.test(ld) || /よくある(ご)?質問|Q&amp;A|Q&A|ＦＡＱ|FAQ/.test(text) || /<details[\s>]/i.test(html);
  out.qa = R(faq ? "good" : "warn", faq ? "あり" : "なし", faq ? "質問と答えの形の内容があります" : "お客様の質問に答える形の内容が見つかりません（トップページで確認）");
  const robotsMeta = ((html.match(/<meta[^>]+name=["']robots["'][^>]+content=["']([^"']*)["']/i) || [])[1] || "") + " " + (h["x-robots-tag"] || "");
  const rt = c.robots && c.robots.ok ? String(c.robots.text) : "";
  const group = (bot) => { const m = rt.match(new RegExp(`User-agent:\\s*${bot}[\\s\\S]*?(?=User-agent:|$)`, "i")); return m ? m[0] : null; };
  const blocked = ["Googlebot", "GPTBot", "OAI-SearchBot", "PerplexityBot", "ClaudeBot"].filter((b) => {
    const g = group(b) ?? group("\\*");
    return g ? /Disallow:\s*\/\s*$/im.test(g) : false;
  });
  const cdn = [401, 403, 429, 503].includes(Number(c.gptbotStatus));
  if (/noindex/i.test(robotsMeta)) out.crawl = R("danger", "noindex", "検索に出さない設定になっています");
  else if (blocked.length) out.crawl = R("danger", "拒否あり", `robots.txt で拒否: ${blocked.join("・")}`);
  else if (cdn) out.crawl = R("warn", "入口で拒否", `GPTBot を名乗るアクセスが HTTP ${c.gptbotStatus} で断られました（CDN・WAF の設定）`);
  else if (!c.sitemapOk) out.crawl = R("warn", "サイトマップなし", "検索やAIのクローラーは入れますが、サイトマップが見つかりません");
  else out.crawl = R("good", "許可・サイトマップあり", "検索とAIのクローラーが入れ、サイトマップもあります");

  // --- 運用・保守（問い合わせのページがあればそこで見る）
  const form = c.contact && c.contact.html ? String(c.contact.html) : (/<form[\s>]/i.test(html) ? html : "");
  const hasForm = /<form[\s>]/i.test(form);
  const formUrl = c.contact && c.contact.url ? c.contact.url : c.finalUrl;
  if (!hasForm) {
    out.spam = R("pending", "フォームが見つかりません", "問い合わせのページを詳しい版で確かめます");
    out.formtls = R("pending", "フォームが見つかりません", "");
  } else {
    const bot = /g-recaptcha|recaptcha\/api|grecaptcha|cf-turnstile|challenges\.cloudflare\.com\/turnstile|hcaptcha/i.test(form);
    out.spam = R(bot ? "good" : "warn", bot ? "対策あり" : "見つかりません", bot ? "ロボットよけが入っています" : "ページの中にロボットよけが見つかりません。無ければ迷惑送信が届きやすくなります（送信の直前に読み込む作りなら問題ありません。詳しい版で確かめます）");
    const httpAction = /<form[^>]+action=["']http:\/\//i.test(form) || !String(formUrl).startsWith("https://");
    out.formtls = R(httpAction ? "danger" : "good", httpAction ? "暗号化されていません" : "暗号化済み", httpAction ? "入力した内容が暗号化されずに送られます" : "入力内容は https で送られます");
  }
  if (c.domainExpires) {
    const left = Math.floor((new Date(c.domainExpires) - now) / DAY);
    out.domain = R(left < 60 ? "warn" : "good", `${String(c.domainExpires).slice(0, 10)}まで`, left < 60 ? `残り${left}日です。自動更新か確かめてください` : "契約の名義は詳しい版で確かめます");
  } else out.domain = R("pending", "確かめられませんでした", "このドメインは公開の記録から期限を取れません。詳しい版で確かめます");
  // 計測のタグを同じサイトの JS から読み込むサイトがある（ページの HTML だけ見て「見つかりません」と誤った。2026-12-07）
  const code = html + " " + (c.scripts || []).join(" ");
  const ga4 = /G-[A-Z0-9]{6,}|googletagmanager\.com\/(gtm|gtag)|GTM-[A-Z0-9]{4,}/.test(code);
  const ua = /UA-\d{4,}-\d+/.test(code);
  out.analytics = ga4 ? R("good", "設定あり", "Google のタグが入っています（成果の数え方は詳しい版で確かめます）")
    : ua ? R("warn", "旧設定のまま", "終了した旧版のアナリティクスのタグだけが残っています") : R("warn", "見つかりません", "アクセスや問い合わせの数を測る仕組みが見当たりません");

  // --- メール
  const d = c.dns || {};
  const spf = (d.spf || []).find((t) => /^"?v=spf1/i.test(t));
  out.spf = !spf ? R("danger", "未設定", "送信元のサーバーが登録されていません。Gmail で迷惑メールに入りやすくなります")
    : /[+]all/i.test(spf) ? R("danger", "誰でも送れる設定", "+all はどのサーバーからでも送れてしまう設定です") : R("good", "設定あり", "送信元のサーバーが登録されています");
  out.dkim = (d.dkim || []).length ? R("good", "設定あり", `電子署名の鍵が見つかりました（${d.dkim.join("・")}）`)
    : R("warn", "見つかりません", "よく使われる名前では電子署名の鍵が見つかりません（名前が違う場合は詳しい版で確かめます）");
  const dm = (d.dmarc || []).find((t) => /v=DMARC1/i.test(t)) || "";
  const pol = (dm.match(/;\s*p\s*=\s*(\w+)/i) || [])[1] || "";
  out.dmarc = !dm ? R("danger", "未設定", "なりすましメールを防げず、取引先が偽メールの被害に遭うおそれがあります")
    : /^none$/i.test(pol) ? R("warn", "p=none（監視だけ）", "なりすましメールを止める設定まで進めていません") : R("good", `p=${pol}`, "なりすましメールを止める設定です");
  const free = text.match(/[\w.+-]+@(gmail\.com|yahoo\.co\.jp|ymail\.ne\.jp|outlook\.(jp|com)|hotmail\.(co\.jp|com)|icloud\.com|docomo\.ne\.jp|ezweb\.ne\.jp|softbank\.ne\.jp)/i);
  out.sender = free ? R("warn", "フリーメールの掲載あり", "連絡先にフリーメールのアドレスがあり、信頼性が下がります") : R("good", "会社のドメイン", "サイトに載っている連絡先はフリーメールではありません");

  // --- EC（カートなどが見つかったときだけ対象）
  const ec = /カートに入れる|カートを見る|ショッピングカート|ご購入手続き|add[-_]to[-_]cart|\/wp-content\/plugins\/woocommerce\/|cdn\.shopify\.com|makeshop\.jp|futureshop|ecbeing|thebase\.in|\.base\.shop|stores\.jp|shop-pro\.jp/i.test(html);
  const tok = findLink(html, c.finalUrl, /特定商取引法|特商法|tokushoho|law/i);
  if (!ec) out.tokusho = R("na", "ネットショップは見つかりません", "ECサイトでなければ対象外です");
  else out.tokusho = tok ? R("good", "記載あり", "表記のページがあります") : R("danger", "見つかりません", "通信販売では表記が必要です");

  // --- アクセシビリティ
  const all = imgTags(html);
  const imgs = all.filter((i) => !i.deco).map((i) => i.tag);
  const deco = all.length - imgs.length;
  const withAlt = imgs.filter((t) => /\balt=["'][^"']+["']/i.test(t)).length;
  const rate = imgs.length ? withAlt / imgs.length : 1;
  const decoNote = deco ? `（読み上げから外した飾りの${deco}枚は数えていません）` : "";
  out.alt = R(rate >= 0.8 ? "good" : "warn", imgs.length ? `${Math.round((1 - rate) * 100)}%が未設定` : "画像なし",
    imgs.length ? `${imgs.length}枚中${imgs.length - withAlt}枚に説明がありません${decoNote}` : decoNote);
  const noZoom = vp && (/user-scalable\s*=\s*(no|0)/i.test(vp) || /maximum-scale\s*=\s*1(\.0)?\b/i.test(vp));
  out.zoom = R(noZoom ? "warn" : "good", noZoom ? "拡大を禁止" : "拡大できます", noZoom ? "スマホで指で広げて拡大できません" : "");

  // --- 問い合わせ導線・個人情報
  const ctaRe = /お問い?合わせ|お問合せ|ご相談|ご予約|予約する|資料請求|無料相談|見積|contact/i;
  const first = [...html.matchAll(/<a\b[^>]*href=["']([^"']+)["'][^>]*>([\s\S]{0,200}?)<\/a>/gi)]
    .find((m) => ctaRe.test(textOf(m[2])) || /contact|inquiry|toiawase|form/i.test(m[1]) || /^tel:/i.test(m[1]));
  const pos = first ? first.index / Math.max(html.length, 1) : 1;
  out.cta = !first ? R("danger", "見つかりません", "問い合わせ・予約・電話の入口が見つかりません")
    : R(pos < 0.4 ? "good" : "warn", pos < 0.4 ? "上部にあり" : "下部のみ", pos < 0.4 ? "読み始めてすぐ相談できます" : "読み始めてすぐ相談したい人を取りこぼします");
  if (hasForm) {
    const fields = (form.match(/<(input|select|textarea)\b[^>]*>/gi) || [])
      .filter((t) => !/type=["']?(hidden|submit|button|image|reset)/i.test(t) && !/g-recaptcha|cf-turnstile|website|_gotcha|honeypot/i.test(t));
    const req = fields.filter((t) => /\brequired\b|aria-required=["']true/i.test(t)).length;
    out.fields = R(fields.length > 10 ? "warn" : "good", `${fields.length}項目（必須${req}）`, fields.length > 10 ? "項目が多く、途中でやめる原因になります" : "項目の数は目安の範囲です");
  } else out.fields = R("pending", "フォームが見つかりません", "");
  const ch = [hasForm || Boolean(c.contact), telLink || hasTel, /line\.me|lin\.ee/i.test(html), /href=["']mailto:/i.test(html)];
  const names = ["フォーム", "電話", "LINE", "メール"].filter((_, i) => ch[i]);
  out.channels = R(names.length >= 2 ? "good" : names.length ? "warn" : "danger", names.length ? names.join("・") : "なし",
    names.length >= 2 ? "複数の窓口があります" : "営業時間外の相談を受け付けにくい状態です");
  const pv2 = c.privacy && c.privacy.html ? textOf(c.privacy.html) : "";
  const pLink = c.privacy && c.privacy.url;
  if (!pLink) out.privacy = R("danger", "見つかりません", "個人情報の扱いを説明するページが見つかりません");
  else {
    const years = [...pv2.matchAll(/(20\d\d|令和\s*(\d+))\s*年[^。]{0,20}?(制定|改定|改訂|更新|施行|最終)|(制定|改定|改訂|更新|施行)[^。]{0,12}?(20\d\d|令和\s*(\d+))\s*年/g)]
      .map((m) => { const y = m[1] || m[5]; const r = m[2] || m[6]; return r ? 2018 + Number(r) : Number(y); }).filter((y) => y > 1990);
    const latest = years.length ? Math.max(...years) : 0;
    const modern = /安全管理措置|保有個人データ[^。]{0,40}(開示|利用停止)|外国にある第三者/.test(pv2);
    out.privacy = latest >= 2022 || (modern && !latest) ? R("good", latest ? `${latest}年の改定` : "改正後の内容", "2022年施行の改正に沿った記載があります")
      : latest ? R("danger", `${latest}年版`, "2022年施行の改正個人情報保護法の前の版です") : R("warn", "改定日なし", "改定日が書かれておらず、改正への対応を確かめられません");
  }
  const tags = /googletagmanager|google-analytics|gtag\(|connect\.facebook\.net|fbq\(|clarity\.ms|yjtag|ytag|line-scdn|analytics\.tiktok/i.test(code);
  const notice = /外部送信|Cookie[^。]{0,60}(送信|第三者|Google)|(Google|送信先|第三者)[^。]{0,60}(Cookie|クッキー)/i.test(pv2 + " " + text);
  out.extsend = !tags ? R("na", "計測・広告のタグなし", "外部へ送るタグが見当たりません")
    : notice ? R("good", "公表あり", "外部送信の内容の説明があります") : R("warn", "記載なし", "計測・広告のタグがありますが、外部送信の公表が見つかりません");

  // --- 広告・表示（トップページの文で見る。法的な判断は専門家に）
  const voices = /お客様の声|お客さまの声|利用者の声|患者様の声|喜びの声|体験談/.test(text);
  out.voices = voices ? R("warn", "掲載あり", "謝礼・特典と引き換えの声なら、広告であることの明示が要る場合があります（確認が必要）") : R("na", "掲載なし", "");
  const no1 = text.match(/No\.?\s?1|ナンバーワン|ナンバー1|第\s?1\s?位|1位獲得|満足度\s?\d{2,3}\s?[%％]|顧客満足度/);
  const basis = /調査(機関|方法|期間|時期|対象|概要)|※[^。]{0,60}調査/.test(text);
  out.no1 = !no1 ? R("good", "該当なし", "「No.1」「満足度◯%」の表示は見つかりません")
    : basis ? R("good", "根拠の記載あり", `「${no1[0]}」に調査の説明があります`) : R("danger", "根拠の記載なし", `「${no1[0]}」に調査の方法・時期・対象の記載が見つかりません`);
  const rv = /(口コミ|クチコミ|レビュー)[^。]{0,40}(割引|特典|プレゼント|クーポン|進呈|サービス)|(割引|特典|プレゼント|クーポン|進呈)[^。]{0,40}(口コミ|クチコミ|レビュー)/.test(text);
  out.review = rv ? R("warn", "特典つきの依頼", "特典と引き換えの口コミの依頼は、ステマ規制の対象になるおそれがあります") : R("good", "該当なし", "特典つきの口コミの依頼は見つかりません");
  // 「0円」（記事の題など）は料金の表示にしない
  const N = "(?:[1-9]\\d{0,2}(?:,\\d{3})+|[1-9]\\d*)\\s?万?円";
  const yen = new RegExp(`(料金|価格|費用|月額|年額|初期費用|プラン|税抜|税別|税込)[^。]{0,30}${N}|${N}\\s?[（(]?(税|〜|～|/月|／月)`).test(text);
  out.price = !yen ? R("na", "料金の掲載なし", "")
    : /税込|税込み|（税\s?\d|税\s?\d+%込/.test(text) ? R("good", "税込表示", "総額表示に対応しています")
    : R("warn", "総額表示が見当たらない", "税込みの総額が書かれていない料金の表示があります（一般のお客様向けの価格は総額表示が必要です）");

  // --- 競合比較のうち、自社だけで決まるもの（更新の新しさ。競合と並べるのは画面の「競合と比べる」）
  out.cupdate = freshness(c.updated, now);
  const sp =text.match(/業界最安|最安値|日本一|業界No|業界初|地域一番|最高品質|地域最安/);
  out.superl = sp ? R("warn", `「${sp[0]}」あり`, "比べた相手と時点の根拠を示せない表現は見直しが必要です") : R("good", "該当なし", "");

  return out;
}

/** PageSpeed の結果（モバイル）から速度・スマホ・アクセシビリティの項目を判定する */
export function analyzeSpeed(psi) {
  const out = {};
  const a = (psi && psi.lighthouseResult && psi.lighthouseResult.audits) || {};
  const fld = (psi && psi.loadingExperience && psi.loadingExperience.metrics) || {};
  const num = (k) => (a[k] && typeof a[k].numericValue === "number" ? a[k].numericValue : null);
  const lcp = num("largest-contentful-paint");
  if (lcp !== null) out.lcp = R(lcp <= 2500 ? "good" : lcp <= 4000 ? "warn" : "danger", `${(lcp / 1000).toFixed(1)}秒`, "スマホでの計測。2.5秒以内が良好、4秒を超えると不良（Google の基準）");
  const inpField = fld.INTERACTION_TO_NEXT_PAINT && fld.INTERACTION_TO_NEXT_PAINT.percentile;
  const tbt = num("total-blocking-time");
  if (typeof inpField === "number") out.inp = R(inpField <= 200 ? "good" : inpField <= 500 ? "warn" : "danger", `${inpField}ミリ秒`, "実際の利用者の値（Chrome の利用者の記録）");
  else if (tbt !== null) out.inp = R(tbt <= 200 ? "good" : tbt <= 600 ? "warn" : "danger", `操作の妨げ ${Math.round(tbt)}ミリ秒`, "利用者の記録が無いため、計測時の妨げの合計（TBT）で推定");
  const cls = num("cumulative-layout-shift");
  if (cls !== null) out.cls = R(cls <= 0.1 ? "good" : cls <= 0.25 ? "warn" : "danger", cls.toFixed(2), "0.1以下が良好（Google の基準）");
  const kb = num("total-byte-weight");
  if (kb !== null) { const mb = kb / 1048576; out.weight = R(mb <= 1.6 ? "good" : mb <= 3 ? "warn" : "danger", `${mb.toFixed(1)}MB`, "目安は1.6MB前後まで"); }
  const imgAudits = ["modern-image-formats", "offscreen-images", "uses-optimized-images", "image-delivery-insight"].filter((k) => a[k] && typeof a[k].score === "number");
  if (imgAudits.length) {
    const bad = imgAudits.filter((k) => a[k].score < 0.9);
    out.images = R(bad.length ? "warn" : "good", bad.length ? "改善の余地あり" : "最適化済み", bad.map((k) => a[k].title).join("・"));
  }
  const ttfb = num("server-response-time") ?? num("document-latency-insight");
  if (ttfb !== null) out.ttfb = R(ttfb <= 600 ? "good" : ttfb <= 1500 ? "warn" : "danger", `${(ttfb / 1000).toFixed(1)}秒`, "0.6秒以内が目安");
  const bin = (k, id, good, bad) => {
    const x = a[k];
    if (!x) return;
    if (x.scoreDisplayMode === "notApplicable") { out[id] = R("na", "対象なし", ""); return; }
    if (typeof x.score !== "number") return;
    const n = x.details && Array.isArray(x.details.items) ? x.details.items.length : 0;
    out[id] = x.score >= 0.9 ? R("good", good, "") : R("warn", n ? `${bad} ${n}か所` : bad, x.title || "");
  };
  bin("font-size", "fontsize", "読みやすい大きさ", "小さい文字");
  bin("target-size", "tap", "押しやすい大きさ", "小さい・近すぎるボタン");
  bin("color-contrast", "contrast", "基準を満たす", "基準未満");
  bin("label", "labels", "ラベルあり", "ラベルなし");
  // キーボード操作（自動の確認。今いる場所の目印の見え方は、画面で Tab を押して確かめる詳しい版で見る）
  const keys = [["tabindex", "移る順番の乱れ"], ["button-name", "名前の無いボタン"], ["link-name", "名前の無いリンク"], ["bypass", "本文へ飛ぶ手段なし"]]
    .filter(([k]) => a[k] && typeof a[k].score === "number");
  if (keys.length) {
    const bad = keys.filter(([k]) => a[k].score < 0.9).map(([k, n]) => {
      const c = a[k].details && Array.isArray(a[k].details.items) ? a[k].details.items.length : 0;
      return c ? `${n} ${c}か所` : n;
    });
    out.keyboard = bad.length ? R("warn", bad.join("・"), "キーボードや読み上げで使う人が、どこにいるか・何のボタンかが分からなくなります（自動の確認）")
      : R("good", "問題なし（自動の確認）", "移る順番と、ボタン・リンクの名前に問題はありません");
  }
  return out;
}

/** AIの回答での言及（1問）。出典にそのサイトがある、か、回答の文にサイトの名前がある、を「挙がった」とする */
export function aiVerdict({ host, name, text, hosts, question }) {
  const norm = (s) => String(s || "").toLowerCase().replace(/[\s　・（）()「」]/g, "");
  const own = String(host || "").replace(/^www\./, "").toLowerCase();
  const cited = (hosts || []).some((h) => h === own || h.endsWith("." + own) || own.endsWith("." + h));
  const named = norm(name).length >= 2 && norm(text).includes(norm(name));
  const others = (hosts || []).filter((h) => h !== own && !h.endsWith("." + own)).slice(0, 4);
  const q = `「${question}」で`;
  if (cited || named) return R("good", cited && named ? "出典と回答の両方に登場" : cited ? "出典に登場" : "回答に名前が登場", `${q}AIの回答に挙がりました（1問だけの確認）`);
  return R("warn", "挙がりませんでした", `${q}AIの回答に挙がりませんでした（1問だけの確認）。${others.length ? "出典になったのは: " + others.join("・") : ""}`);
}


// 結果の証明（詳しい版の申込みが確かめる。画面が送った点数を信用しない）。
// 項目ごとの判定だけを1文字で持ち、申込みの側で同じ採点（health-core.js の score）をやり直す。
// kind は quick（その場の項目）と speed（PageSpeed の項目）。同じ URL の2つを合わせて点を出す
const TTL = 3 * 3600 * 1000;
const J2C = { good: "g", warn: "w", danger: "d", na: "n", pending: "p" };
const C2J = Object.fromEntries(Object.entries(J2C).map(([k, v]) => [v, k]));

// kind は quick・speed・comp（競合1社）・ai（AIの1問）。x は比べるのに要る値（総合点 t・LCP の秒 l・更新日 d）。
// ai は判定に加えて結果の文（v）も持つ（申込みの文に載せる）
export async function signHealth(secret, kind, url, results, x = {}) {
  const j = {};
  for (const it of ITEMS) if (results[it.id] && J2C[results[it.id].j]) j[it.id] = J2C[results[it.id].j];
  const keep = {};
  for (const k of ["t", "l", "d", "v"]) if (x[k] !== undefined && x[k] !== null && x[k] !== "") keep[k] = typeof x[k] === "string" ? x[k].slice(0, 200) : x[k];
  return sign(secret, "ss-health-" + kind, { u: String(url).slice(0, 300), j, ...keep }, TTL);
}

export async function readHealth(secret, kind, token) {
  const p = await read(secret, "ss-health-" + kind, token);
  if (!p || !/^https?:\/\//.test(String(p.u)) || !p.j || typeof p.j !== "object") return null;
  const results = {};
  for (const it of ITEMS) if (C2J[p.j[it.id]]) results[it.id] = R(C2J[p.j[it.id]], it.id === "cai" && p.v ? p.v : "");
  return { url: p.u, results, total: typeof p.t === "number" ? p.t : null, lcp: typeof p.l === "number" ? p.l : null, updated: p.d || "" };
}
