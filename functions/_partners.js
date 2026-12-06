/**
 * 別のサイトのページから、利用者のブラウザが直接呼ぶときの許可（CORS）。
 * 許すサイトは Cloudflare の環境変数 AI_CHECK_PARTNERS（{"<Origin>": "<台帳のサイトID>"}）。公開のリポジトリに
 * お客様の名前・ドメインを書かないため、deploy.yml が GitHub Secrets から入れる。own は当社のドメイン（公開してよい）。
 * CORS は * にせず、その Origin だけを返す。ほかの Origin・Origin なしはこれまでどおり
 */
export function partnerOf(request, env, own = {}) {
  const origin = request.headers.get("Origin") || "";
  if (!origin) return null;
  let map = {};
  try { map = JSON.parse(env.AI_CHECK_PARTNERS || "{}") || {}; } catch (_) { map = {}; }
  const has = (m) => Object.prototype.hasOwnProperty.call(m, origin);
  const site = has(map) ? map[origin] : has(own) ? own[origin] : "";
  return typeof site === "string" && /^[a-z0-9-]{1,40}$/.test(site) ? { origin, site } : null;
}

export function withCors(res, origin) {
  const h = new Headers(res.headers);
  h.set("Access-Control-Allow-Origin", origin);
  h.append("Vary", "Origin");
  return new Response(res.body, { status: res.status, headers: h });
}

export function preflight(partner, methods = "POST") {
  return new Response(null, {
    status: 204,
    headers: {
      "Access-Control-Allow-Origin": partner.origin,
      "Access-Control-Allow-Methods": methods,
      "Access-Control-Allow-Headers": "Content-Type",
      "Access-Control-Max-Age": "86400",
      Vary: "Origin",
    },
  });
}
