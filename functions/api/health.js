/**
 * Webサイト健康診断（簡易版）の API（Cloudflare Pages Functions）。
 *   POST { url }                  → その場で測る項目（ページ・ヘッダー・DNS・証明書の公開記録・WordPress.org・TLS の版）を判定して返す
 *   POST { url, part: "speed" }   → Google の PageSpeed（スマホ）で速度・文字・ボタン・コントラスト・キーボードを測って返す（20〜40秒）
 *   POST { url, part: "comp" }    → 競合1社を同じ物差し（その場の項目＋速度）で測り、総合点・LCP・更新日だけを返す
 *   POST { url, part: "ai", area, industry } → 「地域 業種 おすすめ」を AI（Gemini と Google 検索）に1問だけ聞き、そのサイトが挙がるかを返す
 * 判定と採点は functions/_health.js。4サイト（AI集客ラボ・コーポレート・許可した別事業のサイト）の画面から呼ぶ。
 *
 * 守ること（/api/audit と同じ）:
 * - 他人のサイトへの負荷の踏み台にさせない: 回線ごと・全体の回数に上限。1回で相手のサイトへ取りに行くのは最大11回
 *   （ページ・robots.txt・GPTBot を名乗る1回・ログイン画面・プライバシー・問い合わせ・サイトマップ2つ・同じサイトの JS 3つ）と TLS の試し1回
 * - 社内のアドレス・転送先が社内のアドレスなら取りに行かない（SSRF）。取りに行くのは入力されたサイトと同じドメインだけ
 * - 返す文字は HTML として安全な形にする（診断したサイトの文字が当社のドメインの上でスクリプトとして動かないように）
 * - 申し込みに使う結果は署名する（/api/health-apply が確かめる。画面が送った点数を信用しない）
 * - 診断したサイトの URL・結果は残さない（台帳に入るのは、詳しい版を申し込んだときだけ）
 * - AI の1問は有料（検索1回ごと）。管制塔の月の合計（gemini_usage）が上限に近ければ聞かない。聞いたら回数を残す（gemini_log）
 */
import { analyzeQuick, analyzeSpeed, score, signHealth, findLink, isWordPress, pluginsOf, wpVersion, sitemapInfo, modifiedOf, tlsHello, tlsVerdict, aiVerdict } from "../_health.js";
import { digest, ipKey, rateHit } from "../_sign.js";
import { partnerOf, withCors, preflight } from "../_partners.js";
import { cleanWord, searchWord } from "../_industries.js";
import { ask, hub } from "../_gemini.js";
import { siteOf } from "./audit.js";

const OWN = { "https://ai.7senses.co.jp": "ai-lab", "https://corp.7senses.co.jp": "corporate" };
const RATE = {
  quick: [["health_ip_h_", 8, 3600], ["health_ip_6h_", 24, 21600]], speed: [["health_sp_h_", 6, 3600], ["health_sp_6h_", 18, 21600]],
  comp: [["health_cp_h_", 6, 3600], ["health_cp_6h_", 12, 21600]], ai: [["health_ai_h_", 2, 3600], ["health_ai_6h_", 3, 21600]],
};
const RATE_ALL = {
  quick: { key: "health_all", limit: 300, sec: 3600 }, speed: { key: "health_sp_all", limit: 200, sec: 3600 },
  comp: { key: "health_cp_all", limit: 120, sec: 3600 }, ai: { key: "health_ai_all", limit: 12, sec: 21600 },
};
// 月の検索の上限（管制塔の monthCap・batchCap）に、この余白を残して止める
const AI_MARGIN = 50;
const PRIVATE = /^(localhost|127\.|10\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.|0\.|\[::1\]|\[f[cd]|\[fe80)/i;
const UA = "SevenSenses-SiteHealth/1.0 (+https://ai.7senses.co.jp/tools/site-health/)";
const GPTBOT_UA = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GPTBot/1.1; +https://openai.com/gptbot";
// よく使われる DKIM の名前（Google・Microsoft 365・レンタルサーバー・配信サービス）
const DKIM = ["google", "selector1", "selector2", "default", "k1", "k2", "s1", "s2", "mail", "dkim", "sig1", "fm1", "mx"];

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });

async function get(url, { limit = 400000, ua = UA, ms = 9000, head = false } = {}) {
  const none = { ok: false, status: 0, text: "", finalUrl: url, headers: new Headers() };
  try {
    const res = await fetch(url, { method: head ? "HEAD" : "GET", redirect: "follow", headers: { "User-Agent": ua }, signal: AbortSignal.timeout(ms) });
    if (PRIVATE.test(new URL(res.url).hostname)) return none;
    const text = head ? "" : (await res.text()).slice(0, limit);
    return { ok: res.ok, status: res.status, text, finalUrl: res.url, headers: res.headers };
  } catch (_) {
    return none;
  }
}

async function getJson(url, ms = 8000, headers = {}) {
  try {
    const r = await fetch(url, { headers: { "User-Agent": UA, ...headers }, signal: AbortSignal.timeout(ms) });
    return r.ok ? await r.json() : null;
  } catch (_) {
    return null;
  }
}

/** DNS の TXT などを DNS over HTTPS で引く */
async function dns(name, type) {
  const j = await getJson(`https://cloudflare-dns.com/dns-query?name=${encodeURIComponent(name)}&type=${type}`, 6000, { accept: "application/dns-json" });
  return j && Array.isArray(j.Answer) ? j.Answer.filter((a) => a.data).map((a) => String(a.data).replace(/"\s+"/g, "").replace(/^"|"$/g, "")) : [];
}

/** 証明書の公開記録（Certificate Transparency）から、そのホストのいちばん新しい証明書 */
async function certOf(host) {
  const j = await getJson(`https://api.certspotter.com/v1/issuances?domain=${encodeURIComponent(host)}&expand=dns_names&expand=issuer`, 8000);
  if (!Array.isArray(j)) return null;
  const mine = j.filter((c) => (c.dns_names || []).some((n) => n === host || (n.startsWith("*.") && host.endsWith(n.slice(1)))));
  const now = Date.now();
  const live = mine.filter((c) => new Date(c.not_after) > now && new Date(c.not_before) <= now).sort((a, b) => new Date(b.not_before) - new Date(a.not_before))[0];
  return live ? { issuer: (live.issuer && (live.issuer.friendly_name || live.issuer.name)) || "", notBefore: live.not_before, notAfter: live.not_after } : null;
}

async function domainExpires(domain) {
  if (/\.jp$/i.test(domain)) return "";   // .jp は公開の RDAP で期限が取れない（詳しい版で確かめる）
  const j = await getJson(`https://rdap.org/domain/${encodeURIComponent(domain)}`, 8000);
  const ev = j && Array.isArray(j.events) ? j.events.find((e) => e.eventAction === "expiration") : null;
  return ev ? ev.eventDate : "";
}

async function plugin(slug) {
  const j = await getJson(`https://api.wordpress.org/plugins/info/1.2/?action=plugin_information&request%5Bslug%5D=${encodeURIComponent(slug)}&request%5Bfields%5D%5Bsections%5D=0`, 6000);
  if (!j) return {};
  if (j.closed || j.error === "closed") return { closed: true, closedDate: j.closed_date || "" };
  return j.version ? { latest: j.version } : {};
}

/**
 * TLS 1.0/1.1 だけを名乗って1回つなぐ。相手の応答（ServerHello か警告）を読めたらそれで決める。
 * Cloudflare を通るサイトにはつなげないので、応答を読めず、応答の見出しが Cloudflare なら { cf: true }。分からなければ null。
 * 応答の見出しだけで先に Cloudflare と決めると、本番では取得の応答に Cloudflare の印が付き、GitHub まで Cloudflare と出た（2026-12-07）
 */
async function tlsProbe(host, headers) {
  const cfLike = /cloudflare/i.test(headers.server || "") || Boolean(headers["cf-ray"]);
  const unread = cfLike ? { cf: true } : null;
  let sock;
  const wait = (p, ms) => Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error("timeout")), ms))]);
  try {
    // 使うときだけ読む: Cloudflare の外（node の門・詳しい版）では読めず、ここで「試せない」に落ちる
    const { connect } = await import("cloudflare:sockets");
    sock = connect({ hostname: host, port: 443 });
    await wait(sock.opened, 5000);
  } catch (_) {
    return unread;
  }
  try {
    const w = sock.writable.getWriter();
    await w.write(tlsHello(host));
    const first = await wait(sock.readable.getReader().read(), 5000);
    if (first.done || !first.value || !first.value.length) return cfLike ? unread : { old: "" };   // 何も返さず閉じた＝断った
    const v = tlsVerdict(first.value);
    return v === null ? unread : { old: v };
  } catch (e) {
    if (cfLike || (e && e.message === "timeout")) return unread;
    return { old: "" };   // つないだあとに切られた＝古い版を断った
  } finally {
    try { sock.close(); } catch (_) {}
  }
}

/** 同じサイトの JS（計測のタグを JS から入れるサイトがある）。ライブラリは読まない。最大3つ */
function scriptsOf(html, base) {
  const origin = new URL(base).origin;
  const out = [];
  for (const m of String(html).matchAll(/<script\b[^>]*\bsrc=["']([^"']+)["']/gi)) {
    let u;
    try { u = new URL(m[1], base); } catch (_) { continue; }
    if (u.origin !== origin || /jquery|wp-includes|bootstrap|swiper|slick|lightbox|polyfill|vendor|chunk|framework|webpack/i.test(u.pathname)) continue;
    out.push(u.toString());
    if (out.length >= 3) break;
  }
  return out;
}

async function quick(target) {
  const page = await get(target);
  if (!page.ok) return { error: `ページを取得できませんでした（HTTP ${page.status || "接続失敗"}）` };
  const html = page.text;
  const fu = new URL(page.finalUrl);
  const origin = fu.origin;
  const host = fu.hostname;
  const domain = siteOf(host);
  const wp = isWordPress(html);
  const privacyUrl = findLink(html, page.finalUrl, /プライバシー|個人情報保護方針|個人情報の取り?扱い|privacy/i);
  const contactUrl = findLink(html, page.finalUrl, /お問い?合わせ|お問合せ|ご相談|ご予約|contact|inquiry/i);
  const headers = {};
  page.headers.forEach((v, k) => { headers[k.toLowerCase()] = v; });
  const needJs = !/G-[A-Z0-9]{6,}|googletagmanager\.com|GTM-[A-Z0-9]{4,}/.test(html);

  const [robots, asBot, wpLogin, core, dnsRes, cert, exp, privacy, contact, plugins, tls, scripts] = await Promise.all([
    get(origin + "/robots.txt", { limit: 50000 }),
    get(page.finalUrl, { limit: 20000, ua: GPTBOT_UA }),
    wp ? get(origin + "/wp-login.php", { limit: 60000 }) : null,
    wp && wpVersion(html) ? getJson("https://api.wordpress.org/core/version-check/1.7/", 6000) : null,
    Promise.all([dns(domain, "TXT"), dns("_dmarc." + domain, "TXT"),
      Promise.all(DKIM.map(async (s) => ((await dns(`${s}._domainkey.${domain}`, "TXT")).some((t) => /v=DKIM1|k=rsa|p=/i.test(t)) ? s : "")))]),
    fu.protocol === "https:" ? certOf(host) : null,
    domainExpires(domain),
    privacyUrl ? get(privacyUrl, { limit: 300000 }) : null,
    contactUrl && contactUrl !== page.finalUrl ? get(contactUrl, { limit: 300000 }) : null,
    wp ? Promise.all(pluginsOf(html).map(async (p) => ({ ...p, ...(await plugin(p.slug)) }))) : [],
    fu.protocol === "https:" ? tlsProbe(host, headers) : null,
    needJs ? Promise.all(scriptsOf(html, page.finalUrl).map(async (u) => (await get(u, { limit: 300000, ms: 6000 })).text)) : [],
  ]);
  const sm = (robots.ok && (robots.text.match(/^\s*Sitemap:\s*(\S+)/im) || [])[1]) || origin + "/sitemap.xml";
  const sameSite = (u) => { try { return new URL(u).hostname === host || siteOf(new URL(u).hostname) === domain; } catch (_) { return false; } };
  let sitemapOk = false, updated = "";
  if (sameSite(sm)) {
    const r = await get(sm, { limit: 3000000 });
    sitemapOk = r.ok;
    if (r.ok) {
      const info = sitemapInfo(r.text);
      updated = info.latest;
      if (!updated && info.child && sameSite(info.child)) updated = sitemapInfo((await get(info.child, { limit: 3000000 })).text).latest;
    }
  }
  updated = updated || modifiedOf(html);

  const results = analyzeQuick({
    finalUrl: page.finalUrl, status: page.status, headers, html,
    robots: { ok: robots.ok, text: robots.text }, sitemapOk, gptbotStatus: asBot.status,
    wpLogin: wpLogin ? { status: wpLogin.status, html: wpLogin.text } : null,
    wpLatest: core && Array.isArray(core.offers) && core.offers[0] ? core.offers[0].current || core.offers[0].version : "",
    plugins: plugins.map((p) => (p.ver && core && core.offers && core.offers[0] && p.ver === core.offers[0].current ? { ...p, ver: "" } : p)),
    dns: { spf: dnsRes[0], dmarc: dnsRes[1], dkim: dnsRes[2].filter(Boolean) },
    cert, domainExpires: exp,
    privacy: privacy && privacy.ok ? { url: privacyUrl, html: privacy.text } : privacyUrl ? { url: privacyUrl, html: "" } : null,
    contact: contact && contact.ok ? { url: contactUrl, html: contact.text } : null,
    scripts, tls, updated,
    now: new Date().toISOString(),
  });
  return { url: page.finalUrl, results, updated };
}

async function speed(target, env) {
  const key = env.PAGESPEED_API_KEY || "";
  const q = new URLSearchParams([["url", target], ["strategy", "mobile"], ["category", "performance"], ["category", "accessibility"], ["category", "seo"], ["locale", "ja"]]);
  if (key) q.set("key", key);
  try {
    const r = await fetch("https://www.googleapis.com/pagespeedonline/v5/runPagespeed?" + q, { signal: AbortSignal.timeout(60000) });
    // 番号を添える: 混雑（429）と鍵の断り（400・403）が同じ文で区別できず、本番で鍵が効かない原因を追えなかった
    if (!r.ok) return { error: `表示速度の計測ができませんでした（Google の応答 ${r.status}）。速度は詳しい版で測ります。` };
    const psi = await r.json();
    const lcp = (((psi.lighthouseResult || {}).audits || {})["largest-contentful-paint"] || {}).numericValue;
    return { results: analyzeSpeed(psi), lcp: typeof lcp === "number" ? Math.round(lcp / 100) / 10 : null };
  } catch (_) {
    return { error: "表示速度の計測が時間内に終わりませんでした。速度は詳しい版で測ります。" };
  }
}

/** AI に1問。月の上限の内のときだけ聞き、聞いたら検索の回数を管制塔に残す */
async function aiOne(target, area, word, env) {
  if (!env.GEMINI_API_KEY || !env.GAS_WEBHOOK_URL) return { error: "AIの回答の確認は、いまは受け付けていません。" };
  const use = await hub(env, { action: "gemini_usage" });
  if (!use || !use.ok) return { error: "AIの回答の確認は、いまは受け付けていません（回数の確認ができません）。" };
  if (use.total + AI_MARGIN > use.monthCap || use.batch + AI_MARGIN > use.batchCap) return { error: "今月のAIの回答の確認は受付数に達しました。詳しい版で確かめます。" };
  const page = await get(target, { limit: 200000 });
  const html = page.text || "";
  const og = (html.match(/<meta[^>]+property=["']og:site_name["'][^>]+content=["']([^"']{2,40})/i) || [])[1];
  const title = ((html.match(/<title[^>]*>([\s\S]{0,120}?)<\/title>/i) || [])[1] || "").split(/\s*[|｜\-–—:：]\s*/).filter(Boolean).pop() || "";
  const question = `${area} ${word} おすすめ`;
  let a;
  try {
    a = await ask(env, question);
  } catch (e) {
    return { error: e.message === "quota" ? "AIの回答の確認が混み合っています。時間をおいてお試しください。" : "AIの回答を確かめられませんでした。時間をおいてお試しください。" };
  }
  await hub(env, { action: "gemini_log", job: "site_health_ai", searches: a.searches });
  return { result: aiVerdict({ host: new URL(page.finalUrl || target).hostname, name: og || title.trim(), text: a.text, hosts: a.hosts, question }) };
}

const safeResults = (res) => {
  const out = {};
  for (const [k, v] of Object.entries(res || {})) out[k] = { j: v.j, v: esc(v.v), d: esc(v.d) };
  return out;
};

async function handle({ request, env }) {
  let body;
  try { body = await request.json(); } catch (_) { return json({ error: "リクエストの形式が正しくありません" }, 400); }
  if (!body || typeof body !== "object") body = {};
  const part = ["speed", "comp", "ai"].includes(body.part) ? body.part : "quick";
  let target = String(body.url || "").trim().slice(0, 300);
  if (!/^https?:\/\//i.test(target)) target = "https://" + target;
  let host;
  try { host = new URL(target).hostname; } catch (_) { return json({ error: "URLの形式が正しくありません" }, 400); }
  if (PRIVATE.test(host) || !host.includes(".")) return json({ error: "このURLは診断できません" }, 400);
  const area = cleanWord(body.area), word = searchWord(body.industry);
  if (part === "ai" && (!area || !word)) return json({ error: "地域と業種を、言葉で入れてください（20字まで）" }, 400);

  const who = await digest(ipKey(request.headers.get("CF-Connecting-IP") || ""));
  const rate = await rateHit(env, [...RATE[part].map(([k, limit, sec]) => ({ key: k + who, limit, sec })), RATE_ALL[part]]);
  if (rate.allowed === false) return json({ error: "短い時間に診断が続いたため、いったん止めています。1時間ほどおいてもう一度お試しください。" }, 429);
  // AI は有料。回数の台帳に届かないときは聞かない（上限が効かないまま呼ばない）
  if (part === "ai" && rate.allowed !== true) return json({ error: "AIの回答の確認は、いまは受け付けていません。" }, 503);

  if (part === "speed") {
    const s = await speed(target, env);
    if (s.error) return json({ error: s.error }, 503);
    return json({ results: safeResults(s.results), lcp: s.lcp, token: await signHealth(env.GAS_SHARED_SECRET, "speed", target, s.results, { l: s.lcp }) });
  }
  if (part === "comp") {
    const [q, s] = await Promise.all([quick(target), speed(target, env)]);
    if (q.error) return json({ error: q.error }, 422);
    const total = score({ ...q.results, ...(s.results || {}) }).total;
    const lcp = s.error ? null : s.lcp;
    return json({ url: esc(q.url), total, lcp, updated: q.updated,
      token: await signHealth(env.GAS_SHARED_SECRET, "comp", q.url, {}, { t: total, l: lcp, d: q.updated }) });
  }
  if (part === "ai") {
    const a = await aiOne(target, area, word, env);
    if (a.error) return json({ error: a.error }, 503);
    const results = { cai: a.result };
    return json({ results: safeResults(results), token: await signHealth(env.GAS_SHARED_SECRET, "ai", target, results, { v: `${a.result.v}（${area} ${word} おすすめ）` }) });
  }
  const q = await quick(target);
  if (q.error) return json({ error: q.error }, 422);
  const s = score(q.results);
  const token = await signHealth(env.GAS_SHARED_SECRET, "quick", q.url, q.results, { d: q.updated });
  return json({ url: esc(q.url), results: safeResults(q.results), updated: q.updated, total: s.total, rank: s.rank, token, measured_at: new Date().toISOString() });
}

export async function onRequestPost(context) {
  const env = context.env || {};
  const partner = partnerOf(context.request, env, OWN);
  const res = await handle({ request: context.request, env });
  return partner ? withCors(res, partner.origin) : res;
}

export async function onRequestOptions(context) {
  const partner = partnerOf(context.request, context.env || {}, OWN);
  return partner ? preflight(partner) : context.next();
}
