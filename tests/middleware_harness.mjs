// functions/_middleware.js を Pages の外で動かす（門 gates_history_h230_crawl_mention が node で呼ぶ）。
// 引数: middleware のファイルの場所。標準出力に JSON 1行（場合ごとの結果）を出す
import { pathToFileURL } from "node:url";

const mod = await import(pathToFileURL(process.argv[2]).href);
const UAS = JSON.parse(process.argv[3] || "[]");

function ctx(ua, env, res) {
  const waits = [];
  return {
    request: new Request("https://ai.example/blog/x/?utm=1", { headers: ua ? { "user-agent": ua } : {} }),
    env,
    next: async () => res,
    waitUntil: (p) => waits.push(p),
    waits,
  };
}

const out = {};
const res = new Response("ok", { status: 200 });

// binding が無い
let c = ctx("Mozilla/5.0 (compatible; GPTBot/1.2)", {}, res);
out.noBinding = (await mod.onRequest(c)) === res;

// binding が投げる
c = ctx("OAI-SearchBot/1.0", { AI_CRAWLS: { writeDataPoint: () => { throw new Error("x"); } } }, res);
const r2 = await mod.onRequest(c);
await Promise.all(c.waits);
out.throwing = r2 === res;

// env が無い・waitUntil が無い
c = ctx("ClaudeBot/1.0", undefined, res);
delete c.waitUntil;
out.noEnv = (await mod.onRequest(c)) === res;

// 書ける: 当たった要求だけ1行。IP・クエリを残さない
const points = [];
const ds = { writeDataPoint: (p) => points.push(p) };
c = ctx("Mozilla/5.0 (compatible; PerplexityBot/1.0)", { AI_CRAWLS: ds }, new Response("x", { status: 404 }));
await mod.onRequest(c);
await Promise.all(c.waits);
c = ctx("Mozilla/5.0 (Windows NT 10.0) Chrome/131", { AI_CRAWLS: ds }, res);
await mod.onRequest(c);
await Promise.all(c.waits);
out.points = points;

// UA ごとの当たり（Python の ai_bots.match と比べる）
out.names = [];
for (const ua of UAS) {
  const got = [];
  const c2 = ctx(ua, { AI_CRAWLS: { writeDataPoint: (p) => got.push(p.blobs[0]) } }, res);
  await mod.onRequest(c2);
  await Promise.all(c2.waits);
  out.names.push(got[0] || null);
}
console.log(JSON.stringify(out));
