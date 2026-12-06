// Webサイト健康診断の詳しい版（scripts/site_health_report.py）が、公開の診断と同じ判定を手元で走らせる。
// functions/api/health.js をそのまま呼ぶ（判定を2か所に持たない）。台帳の回数の上限は使わない（GAS の鍵を渡さない）。
// 使い方: node scripts/site_health_run.mjs <リポジトリの根> <URL>   → 標準出力に JSON 1行
//   {"quick": {url, results, updated, measured_at} | {"error"}, "speed": {results, lcp} | {"error"}, total, rank}
//   --meta  … 聞き取りの質問・オプション・項目の一覧
//   --judge … 標準入力の { results, answers{q_*}, me{total,lcp,updated}, comps[{label,total,lcp,updated}], now } に
//             聞き取りと競合の比較を足した results を返す（health-core.js の applyAnswers・compResults）
import { pathToFileURL } from "node:url";

const [root, url] = process.argv.slice(2);
const core = await import(pathToFileURL(root + "/site/js/health-core.js"));
if (url === "--meta") {
  // 聞き取りの質問・オプションの一覧（site_health_report.py が申込みの文を読むのに使う。1か所の定義を使う）
  console.log(JSON.stringify({ ask: core.ASK, options: core.OPTIONS, items: core.ITEMS.map(({ id, f, w, how, name, fix }) => ({ id, f, w, how, name, fix })) }));
  process.exit(0);
}
if (url === "--judge") {
  let raw = "";
  for await (const chunk of process.stdin) raw += chunk;
  const x = JSON.parse(raw);
  const now = x.now ? new Date(x.now) : new Date();
  console.log(JSON.stringify({ ...core.applyAnswers(x.results || {}, x.answers || {}), ...core.compResults(x.me || {}, x.comps || [], now) }));
  process.exit(0);
}

const api = await import(pathToFileURL(root + "/functions/api/health.js"));
const env = { PAGESPEED_API_KEY: process.env.PAGESPEED_API_KEY || "" };

async function call(part) {
  const req = new Request("https://ai.7senses.co.jp/api/health", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url, part }),
  });
  const res = await api.onRequestPost({ request: req, env });
  const j = await res.json().catch(() => ({ error: `応答を読めません（${res.status}）` }));
  if (!res.ok || j.error) return { error: j.error || `HTTP ${res.status}` };
  delete j.token;
  return j;
}

const quick = await call("quick");
const speed = quick.error ? { error: "ページを取得できないため測っていません" } : await call("speed");
const all = { ...(quick.results || {}), ...(speed.results || {}) };
const s = core.score(all);
console.log(JSON.stringify({ quick, speed, total: quick.error ? null : s.total, rank: quick.error ? null : s.rank }));
