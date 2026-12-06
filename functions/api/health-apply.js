/**
 * Webサイト健康診断（詳しい版）の申込み（Cloudflare Pages Functions）。
 * POST JSON { quick, speed?, compTokens[]?, ai?, company, name, email, tel?, answers{q_*}, competitors[], options[], website(空) }
 *
 * - 簡易版の結果は /api/health の署名（quick・speed・comp・ai）だけを信用する。点数は署名の判定に聞き取りを足し、
 *   画面と同じ採点（health-core.js の applyAnswers・compResults・score）でやり直す
 * - 聞き取りの答え・オプションは決まった選択肢だけ受け取る（自由な文を台帳・メールに流さない）
 * - 競合の URL は3件まで、形を確かめて台帳に書く（取りに行くのは詳しい版を作る管制塔）
 * - 管制塔（GAS）の「無料診断」（type: diagnosis）として台帳に入れる。紹介元は申込みのあったサイト（許可したサイトの ID）
 * - 回線ごと・全体の回数に上限。自動返信で他人のアドレスへ当社のメールを出させないよう、ロボットよけの代わりに
 *   「その場の診断を先に通した証明（3時間）」と回数の上限で絞る
 */
import { readHealth, score, applyAnswers, compResults, ASK, OPTIONS } from "../_health.js";
import { digest, ipKey, rateHit } from "../_sign.js";
import { partnerOf, withCors, preflight } from "../_partners.js";

const OWN = { "https://ai.7senses.co.jp": "ai-lab", "https://corp.7senses.co.jp": "corporate" };
const PRIVATE = /^(localhost|127\.|10\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.|0\.|\[::1\])/i;
const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
const JL = { danger: "危険", warn: "注意", good: "良好", na: "対象外" };
const one = (s, n) => String(s ?? "").replace(/[\r\n\t]+/g, " ").trim().slice(0, n);

function urlOf(s) {
  let v = one(s, 200);
  if (!v) return "";
  if (!/^https?:\/\//i.test(v)) v = "https://" + v;
  try {
    const u = new URL(v);
    return u.hostname.includes(".") && !PRIVATE.test(u.hostname) ? u.origin + u.pathname : "";
  } catch (_) {
    return "";
  }
}

async function handle(request, env, partner) {
  let b;
  try { b = await request.json(); } catch (_) { return json({ error: "送信の形式が正しくありません" }, 400); }
  if (!b || typeof b !== "object") return json({ error: "送信の形式が正しくありません" }, 400);
  if (b.website) return json({ ok: true });   // 人には見えない欄に値があれば機械の送信（受けたふりをする）

  const company = one(b.company, 80), name = one(b.name, 50), email = one(b.email, 80), tel = one(b.tel, 20);
  if (!company || !name || !email) return json({ error: "会社名・お名前・メールアドレスをご入力ください" }, 400);
  if (!/^[^\s@]{1,64}@[^\s@]+\.[^\s@]+$/.test(email)) return json({ error: "メールアドレスの形式をご確認ください" }, 400);
  if (/:\/\/|www\.|https?:/i.test(name + company)) return json({ error: "会社名・お名前に URL を含めないでください" }, 400);
  if (tel && !/^[0-9０-９\-－‐ー()（）+ ]{8,20}$/.test(tel)) return json({ error: "電話番号の形式をご確認ください" }, 400);

  const q = await readHealth(env.GAS_SHARED_SECRET, "quick", b.quick);
  if (!q) return json({ error: "診断の結果の有効期限（3時間）が切れました。もう一度診断してからお申し込みください" }, 400);
  const same = (x) => x && new URL(x.url).host === new URL(q.url).host;
  const sp = await readHealth(env.GAS_SHARED_SECRET, "speed", b.speed);
  const measured = { ...q.results, ...(same(sp) ? sp.results : {}) };
  // 画面と同じ順で足す: 測った項目 → 聞き取り → 競合（測った項目だけの点で比べる） → AIの1問
  const a = b.answers && typeof b.answers === "object" ? b.answers : {};
  const compToks = (Array.isArray(b.compTokens) ? b.compTokens : []).slice(0, 3);
  const comps = (await Promise.all(compToks.map((t) => readHealth(env.GAS_SHARED_SECRET, "comp", t)))).filter((c) => c && !same(c));
  const ai = await readHealth(env.GAS_SHARED_SECRET, "ai", b.ai);
  const me = { total: score(measured).total, lcp: same(sp) ? sp.lcp : null, updated: q.updated };
  const s = score({
    ...applyAnswers(measured, a),
    ...compResults(me, comps.map((c, i) => ({ label: `競合${"ABC"[i]}`, total: c.total, lcp: c.lcp, updated: c.updated }))),
    ...(same(ai) && ai.results.cai ? { cai: ai.results.cai } : {}),
  });

  const who = await digest(ipKey(request.headers.get("CF-Connecting-IP") || ""));
  const rate = await rateHit(env, [{ key: "health_apply_ip_" + who, limit: 3, sec: 21600 }, { key: "health_apply_all", limit: 60, sec: 3600 }]);
  if (rate.allowed === false) return json({ error: "短い時間に申込みが続いたため、いったん止めています。時間をおいてお試しください" }, 429);

  const answers = [];
  for (const x of ASK) if (x.a.includes(a[x.id])) answers.push(`・${x.q}: ${a[x.id]}`);
  const opts = OPTIONS.filter((o) => Array.isArray(b.options) && b.options.includes(o.id)).map((o) => o.name);
  const urls = [...new Set([...comps.map((c) => urlOf(c.url)), ...(Array.isArray(b.competitors) ? b.competitors : []).slice(0, 3).map(urlOf)].filter(Boolean))].slice(0, 3);
  const src = partner ? partner.site : "ai-lab";
  const aiLine = same(ai) && ai.results.cai ? [`・判定: ${JL[ai.results.cai.j] || "未確認"}（${ai.results.cai.v}）`] : [];

  const message = [
    `【Webサイト健康診断（詳しい版）の申込み】`,
    `対象: ${q.url}`,
    `簡易版: 総合 ${s.total}点（${s.rank}判定・${s.rankLabel}）／危険 ${s.count.danger}・注意 ${s.count.warn}・良好 ${s.count.good}・未確認 ${s.count.pending}`,
    sp ? "（表示速度の計測を含む）" : "（表示速度は未計測）",
    "", "■ 聞き取り", answers.length ? answers.join("\n") : "（回答なし）",
    "", "■ 比べる競合", urls.length ? urls.map((u) => "・" + u).join("\n") : "（指定なし。こちらで選ぶ）",
    ...(aiLine.length ? ["", "■ AIの回答（簡易版で1問）", ...aiLine] : []),
    "", "■ オプション", opts.length ? opts.map((o) => "・" + o).join("\n") : "（なし）",
    "", `申込みのあったサイト: ${src}`,
  ].join("\n");

  if (!env.GAS_WEBHOOK_URL) return json({ error: "受付の設定が未完了です。恐れ入りますがお問い合わせのページからご連絡ください" }, 500);
  const scores = {};
  for (const f of s.fields) if (f.score !== null) scores[f.name] = f.score;
  const data = {
    type: "diagnosis", form_type: "Webサイト健康診断（詳しい版）", company, name, email, tel, ref: src, message,
    diagnosis: { kind: "Webサイト健康診断（簡易版の結果）", total: s.total, grade: `${s.rank}（${s.rankLabel}）`, scores },
  };
  try {
    const r = await fetch(env.GAS_WEBHOOK_URL, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ secret: env.GAS_SHARED_SECRET || "", site: "ai-lab", data, referer: request.headers.get("referer") || "" }),
    });
    const out = await r.json().catch(() => ({}));
    if (r.ok && out.ok) return json({ ok: true });
  } catch (_) {}
  return json({ error: "送信に失敗しました。時間をおいてもう一度お試しください" }, 502);
}

export async function onRequestPost(context) {
  const env = context.env || {};
  const partner = partnerOf(context.request, env, OWN);
  const res = await handle(context.request, env, partner);
  return partner ? withCors(res, partner.origin) : res;
}

export async function onRequestOptions(context) {
  const partner = partnerOf(context.request, context.env || {}, OWN);
  return partner ? preflight(partner) : context.next();
}
