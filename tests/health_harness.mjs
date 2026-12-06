// Webサイト健康診断の門（gates_history_h231_site_health.py）が node で動かす。外への通信は偽の fetch に差し替える。
// 使い方: node health_harness.mjs <リポジトリの根>   → 最後の行に結果の JSON を出す
import { pathToFileURL } from "node:url";

const ROOT = process.argv[2];
const load = (p) => import(pathToFileURL(ROOT + "/" + p));
const H = await load("functions/_health.js");
const C = await load("site/js/health-core.js");
const SMP = await load("site/js/health-sample.js");
const out = {};
const NOW = "2026-12-06T00:00:00Z";
const base = { finalUrl: "https://zz.example/", headers: {}, robots: { ok: true, text: "" }, sitemapOk: true, now: NOW };
const q = (c) => H.analyzeQuick({ ...base, ...c });

// --- 判定
out.php = ["PHP/7.4.33", "PHP/8.2.20", "PHP/8.4.1", ""].map((v) => q({ headers: v ? { "x-powered-by": v } : {} }).php.j);
const wp = '<meta name="generator" content="WordPress 6.6.2"><link href="/wp-content/plugins/old-thing/a.css?ver=1.0">';
out.cms = [q({ html: wp, wpLatest: "7.1.5" }).cms.j, q({ html: '<meta name="generator" content="WordPress 7.0.1">', wpLatest: "7.1.5" }).cms.j,
  q({ html: '<meta name="generator" content="WordPress 7.1.5">', wpLatest: "7.1.5" }).cms.j, q({ html: "<p>静的</p>" }).cms.j];
out.plugins = [q({ html: wp, plugins: [{ slug: "old-thing", ver: "1.0", closed: true }] }).plugins.j,
  q({ html: wp, plugins: [{ slug: "a", ver: "1.0", latest: "1.2" }] }).plugins.j,
  q({ html: wp, plugins: [{ slug: "a", ver: "1.2", latest: "1.2" }] }).plugins.j];
out.pluginsOf = H.pluginsOf('<script src="/wp-content/plugins/contact-form-7/x.js?ver=5.9"></script><link href="/wp-content/plugins/contact-form-7/y.css">');
out.crawl = [q({ html: '<meta name="robots" content="noindex">' }).crawl.j, q({ robots: { ok: true, text: "User-agent: GPTBot\nDisallow: /" } }).crawl.j,
  q({ gptbotStatus: 403 }).crawl.j, q({ sitemapOk: false }).crawl.j, q({}).crawl.j];
out.mail = [q({ dns: { spf: [], dmarc: [] } }), q({ dns: { spf: ["v=spf1 include:_spf.google.com ~all"], dmarc: ["v=DMARC1; p=none"], dkim: ["google"] } }),
  q({ dns: { spf: ["v=spf1 +all"], dmarc: ["v=DMARC1; p=reject"] } })].map((r) => [r.spf.j, r.dmarc.j, r.dkim.j]);
out.no1 = [q({ html: "<p>地域No.1の実績</p>" }).no1.j, q({ html: "<p>地域No.1 ※2025年の当社調査（対象: 300人）</p>" }).no1.j, q({ html: "<p>普通の文</p>" }).no1.j];
out.price = ["<p>SEOの費用は0円？</p>", "<p>上限450万円の補助</p>", "<p>月額 30,000円（税込）</p>", "<p>初期費用 50,000円</p>"].map((h) => q({ html: h }).price.j);
out.ec = [q({ html: "<p>WooCommerce の使い方</p>" }).tokusho.j, q({ html: '<button class="add-to-cart">カートに入れる</button>' }).tokusho.j,
  q({ html: '<button>カートに入れる</button><a href="/law/">特定商取引法に基づく表記</a>' }).tokusho.j];
out.privacy = [q({ html: "" }).privacy.j, q({ privacy: { url: "https://zz.example/privacy/", html: "<p>2019年4月1日 制定</p>" } }).privacy.j,
  q({ privacy: { url: "https://zz.example/privacy/", html: "<p>2023年6月1日 改定。安全管理措置を講じます。</p>" } }).privacy.j];
const deco = '<div class="strip" aria-hidden="true"><div><img src="a.webp" alt=""><img src="b.webp" alt=""></div></div>';
const content = '<img src="c.webp" alt="写真"><img src="d.webp" alt="">';
out.alt = [q({ html: deco + content }), q({ html: '<svg aria-hidden="true"/><div aria-hidden="true"></div>' + content }),
  q({ html: '<img src="e.webp" role="presentation" alt=""><img src="f.webp" alt="写真">' })].map((r) => [r.alt.j, r.alt.d]);
out.findLinkOther = H.findLink('<a href="https://evil.example/privacy">プライバシー</a>', "https://zz.example/", /プライバシー/);
out.cert = [q({ cert: { issuer: "Let's Encrypt", notBefore: "2026-11-01T00:00:00Z", notAfter: "2027-01-30T00:00:00Z" } }).sslrenew.j,
  q({ cert: { issuer: "Sectigo", notBefore: "2026-01-01T00:00:00Z", notAfter: "2027-01-01T00:00:00Z" } }).sslrenew.j,
  q({ finalUrl: "http://zz.example/" }).ssl.j];
out.speed = H.analyzeSpeed({ lighthouseResult: { audits: { "largest-contentful-paint": { numericValue: 4800 }, "cumulative-layout-shift": { numericValue: 0.05 },
  "total-blocking-time": { numericValue: 700 }, "color-contrast": { score: 0, details: { items: [1, 2] }, title: "x" }, label: { scoreDisplayMode: "notApplicable" } } } });
out.speed = Object.fromEntries(Object.entries(out.speed).map(([k, v]) => [k, v.j]));

// --- 採点・項目の数・見本
out.items = C.ITEMS.length;
out.perField = C.FIELDS.map((f) => C.ITEMS.filter((i) => i.f === f.key).length);
out.ids = new Set(C.ITEMS.map((i) => i.id)).size;
const s = C.score(SMP.SAMPLE.data.results);
out.sample = [s.total, s.rank, s.count.danger, s.count.warn, s.count.good, Object.keys(SMP.SAMPLE.data.results).length];
const fs = SMP.SAMPLE.data.summary.fields;
out.sampleFixed = [Math.round(Object.values(fs).reduce((a, b) => a + b) / 11), SMP.SAMPLE.data.summary.total,
  Math.round(Object.values(SMP.SAMPLE.target).reduce((a, b) => a + b) / 11)];
out.empty = C.score({}).count.pending;

// --- 署名
const sec = "secret-for-test";
const tok = await H.signHealth(sec, "quick", "https://zz.example/", { php: { j: "danger" }, ssl: { j: "good" } });
const r1 = await H.readHealth(sec, "quick", tok);
out.token = [Boolean(r1), r1 && r1.results.php.j, await H.readHealth(sec, "speed", tok), await H.readHealth("other", "quick", tok),
  await H.readHealth(sec, "quick", tok.slice(0, -2) + "xx")];

// --- API（偽の fetch）
const pages = {
  "https://zz.example/": { body: '<html><head><title>&lt;img src=x onerror=alert(1)&gt;<script>alert(1)</script>題</title><meta name="viewport" content="width=device-width"></head><body><h1>x</h1><a href="/privacy/">プライバシーポリシー</a></body></html>', headers: { "x-powered-by": "PHP/7.4.33" } },
};
let gasBody = null;
const calls = [];
globalThis.fetch = async (url, init = {}) => {
  const u = new URL(String(url)).href;
  calls.push(u);
  if (u.startsWith("https://gas.example/")) {
    gasBody = JSON.parse(init.body);
    if (gasBody.action === "rate_hit") return new Response(JSON.stringify({ ok: true, allowed: true }));
    return new Response(JSON.stringify({ ok: true }));
  }
  const p = pages[u];
  const res = new Response(p ? p.body : "nf", { status: p ? 200 : 404, headers: p ? p.headers : {} });
  Object.defineProperty(res, "url", { value: u });
  return res;
};
const api = await load("functions/api/health.js");
const env = { GAS_SHARED_SECRET: sec, GAS_WEBHOOK_URL: "https://gas.example/x", AI_CHECK_PARTNERS: JSON.stringify({ "https://partner.example": "zz-partner" }) };
const post = (path, body, headers = {}) => new Request("https://ai.7senses.co.jp" + path, { method: "POST", headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.9", ...headers }, body: JSON.stringify(body) });
let res = await api.onRequestPost({ request: post("/api/health", { url: "zz.example" }), env });
const j = await res.json(); if (!j.results) { console.error("API", res.status, JSON.stringify(j), JSON.stringify(calls)); }
out.api = [res.status, j.results.php.j, /<script|<img/i.test(JSON.stringify(j)), typeof j.token === "string" && j.token.length > 20];
out.apiPrivate = (await api.onRequestPost({ request: post("/api/health", { url: "http://192.168.0.1/" }), env })).status;
out.apiOtherHost = calls.filter((u) => !/zz\.example|gas\.example|cloudflare-dns\.com|certspotter|rdap\.org|wordpress\.org/.test(u));
const cors = await api.onRequestPost({ request: post("/api/health", { url: "zz.example" }, { Origin: "https://partner.example" }), env });
const nocors = await api.onRequestPost({ request: post("/api/health", { url: "zz.example" }, { Origin: "https://evil.example" }), env });
out.cors = [cors.headers.get("Access-Control-Allow-Origin"), nocors.headers.get("Access-Control-Allow-Origin")];

// --- 申込み
const apply = await load("functions/api/health-apply.js");
const good = { quick: j.token, company: "例示株式会社", name: "山田", email: "a@zz.example", answers: { q_backup: "取っていない", q_ec: "好きな文を入れる" },
  competitors: ["rival.example", "http://10.0.0.1/", "https://b.example/x?y=1", "https://c.example", "https://d.example"], options: ["fake", "evil"] };
res = await apply.onRequestPost({ request: post("/api/health-apply", good, { Origin: "https://partner.example" }), env });
const d = gasBody && gasBody.data;
out.apply = [res.status, d && d.type, d && d.ref, d && /取っていない/.test(d.message), d && /好きな文/.test(d.message), d && /10\.0\.0\.1/.test(d.message),
  d && /d\.example/.test(d.message), d && /偽サイト/.test(d.message), d && /evil/.test(d.message), d && d.diagnosis.total, d && d.diagnosis.grade];
res = await apply.onRequestPost({ request: post("/api/health-apply", { ...good, quick: "x.y" }), env });
out.applyBadToken = res.status;
res = await apply.onRequestPost({ request: post("/api/health-apply", { ...good, name: "https://evil.example" }), env });
out.applyUrlName = res.status;
gasBody = null;
res = await apply.onRequestPost({ request: post("/api/health-apply", { ...good, website: "bot" }), env });
out.applyBot = [res.status, gasBody];

console.log(JSON.stringify(out));
