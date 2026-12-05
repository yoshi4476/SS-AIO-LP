// AI のクローラーの訪問を Workers Analytics Engine に1行ずつ記録する（2026-12-05）。
// 7senses.co.jp の DNS は GMO で Cloudflare にゾーンが無く、ゾーンのログ・AI Crawl Control が使えないため、
// Pages の入口で UA を見る。一覧は data/ai_bots.json の1か所（配信先の別リポジトリには site_files.py が
// functions/_ai_bots.json として写し、下の import の行も書き換える）。
// 守ること（門 gates_history_h230_crawl_mention）:
//   - 応答は必ず next() のものをそのまま返す。binding（AI_CRAWLS）が無い・書き込みが落ちても配信を止めない・遅らせない
//   - 当たらない要求では何もしない。IP・クエリ文字列は残さない（個人情報を増やさない）
import LIST from "../data/ai_bots.json" with { type: "json" };

const BOTS = LIST.bots.filter((b) => b.match).map((b) => [b.name, String(b.match).toLowerCase()]);

function botOf(ua) {
  const s = String(ua || "").toLowerCase();
  if (!s) return null;
  for (const [name, m] of BOTS) if (s.includes(m)) return name;
  return null;
}

function record(context, res, name) {
  const ds = context.env && context.env.AI_CRAWLS;
  if (!ds || typeof ds.writeDataPoint !== "function") return;
  const u = new URL(context.request.url);
  const cf = context.request.cf || {};
  // blob1 ボット・blob2 ホスト・blob3 パス・blob4 状態・blob5 Cloudflare が確かめたボットの区分（無ければ空）
  const point = {
    blobs: [name, u.hostname, u.pathname.slice(0, 300), String(res.status), String(cf.verifiedBotCategory || "")],
    doubles: [1],
    indexes: [name],
  };
  const work = Promise.resolve().then(() => ds.writeDataPoint(point)).catch(() => {});
  if (typeof context.waitUntil === "function") context.waitUntil(work);
}

export async function onRequest(context) {
  const res = await context.next();
  try {
    const name = botOf(context.request.headers.get("user-agent"));
    if (name) record(context, res, name);
  } catch (e) {
    // 記録の失敗で応答を変えない
  }
  return res;
}
