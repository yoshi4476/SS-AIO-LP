/**
 * Gemini（Google 検索つき）に1問聞く処理と、管制塔（GAS）への短い呼び出し。
 * AI紹介チェック（/api/ai-check）と Webサイト健康診断の「AIの回答での言及」（/api/health の part: "ai"）が使う。
 * 料金は実際に行われた検索1回ごと。月の合計は管制塔が数える（gemini_usage・ai_check_quota）。
 * ファイル名の先頭の _ は、ここが受付の URL にならないことを示す
 */
export const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, "").toLowerCase(); } catch (_) { return ""; } };

async function realHost(uri, title) {
  // Gemini の出典は中継アドレス。題がドメインならそれを使い、違えば行き先を1回だけ見る
  if (/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(String(title || "").trim())) return String(title).trim().toLowerCase().replace(/^www\./, "");
  try {
    const r = await fetch(uri, { method: "HEAD", redirect: "manual" });
    return host(r.headers.get("location") || uri);
  } catch (_) { return host(uri); }
}

export async function ask(env, q) {
  const model = env.GEMINI_MODEL || "gemini-3.6-flash";
  const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${env.GEMINI_API_KEY}`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ contents: [{ parts: [{ text: q }] }], tools: [{ google_search: {} }] }),
  });
  if (r.status === 429) throw new Error("quota");
  if (!r.ok) throw new Error("http" + r.status);
  const d = await r.json();
  const c = (d.candidates || [])[0] || {};
  const text = ((c.content || {}).parts || []).map((p) => p.text || "").join("");
  const chunks = ((c.groundingMetadata || {}).groundingChunks || []).map((x) => x.web || {}).filter((w) => w.uri);
  const hosts = [...new Set(await Promise.all(chunks.slice(0, 12).map((w) => realHost(w.uri, w.title))))].filter(Boolean);
  // 料金は「実際に行われた検索」1回ごと（1つの質問で何回も検索されうる）。台帳に残して月の上限に使う
  const searches = Math.max(1, ((c.groundingMetadata || {}).webSearchQueries || []).length);
  return { text, hosts, searches };
}

export async function hub(env, body) {
  if (!env.GAS_WEBHOOK_URL) return null;
  try {
    const r = await fetch(env.GAS_WEBHOOK_URL, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...body, secret: env.GAS_SHARED_SECRET || "" }),
    });
    return await r.json().catch(() => null);
  } catch (_) { return null; }
}
