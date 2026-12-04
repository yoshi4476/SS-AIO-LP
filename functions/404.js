// /404（/404.html は Cloudflare Pages が /404 へ転送する）を 404 の状態で返す。
// 静的な配信のままだと site/404.html が 200 で返り、「ページが見つかりません」が検索に載りうる。
// noindex で外すのはやめた（2026-12-04 運用者「どのサイトにも noindex を置かない」）。存在しない URL は
// これまでどおり Pages が 404.html を 404 の状態で返す。門 gates_history_h229_noindex_live
export async function onRequest({ request, env }) {
  const page = await env.ASSETS.fetch(new URL("/404", request.url));
  return new Response(page.body, { status: 404, headers: page.headers });
}
