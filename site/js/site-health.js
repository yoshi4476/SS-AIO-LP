/**
 * Webサイト健康診断の画面（4サイト共通）。<div class="sh" data-sh-mode="tool|sample" ...> に描く。
 *   data-api       … 診断の API の置き場（既定 https://ai.7senses.co.jp）
 *   data-privacy   … 申込みフォームの個人情報の説明のページ
 *   data-provider  … 申込みを受けて報告する者の名前（サイトごと）
 *   data-sample    … 見本のページ（tool のとき「見本を見る」に使う）
 *   data-tool      … 診断のページ（sample のとき最後の「無料で作成」に使う）
 *   data-pdf       … 見本の PDF（sample のとき）
 * 採点は health-core.js（API と同じ1か所）。API が返す文字は HTML の安全な形なので、文字に戻して textContent で入れる。
 */
import { FIELDS, ITEMS, ASK, OPTIONS, RANKS, score, applyAnswers, compResults } from "./health-core.js";
import { SAMPLE } from "./health-sample.js";

const JL = { danger: "危険", warn: "注意", good: "良好", pending: "未確認", na: "対象外" };
const ENT = { amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" };
const plain = (s) => String(s ?? "").replace(/&(amp|lt|gt|quot|#39);/g, (_, k) => ENT[k]);

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    // style 属性は CSP（style-src 'self'）で止まるサイトがある。CSSOM で入れれば止まらない
    else if (k === "style") el.style.cssText = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return el;
}

// まだ測っていない項目の説明（測り方ごと）
const HOW = { quick: "外からは判定できませんでした。詳しい版で確かめます", speed: "Googleの計測（PageSpeed）で測ります。混み合っているときは詳しい版で測ります",
  comp: "下の「競合と比べる」に競合のURLを入れると判定します", ai: "下の「AIの回答で確かめる」に地域と業種を入れると判定します",
  ask: "下の「聞き取り」に答えると判定します", deep: "詳しい版で、担当が確かめます（検索順位は有料の道具で測るため）" };
// 詳しい版のレポート（opts.detail）では、まだの項目を「担当が確認」と書く（「詳しい版で」と書くと自分を指してしまう）
const PEND = { short: "未確認", label: "未確認", how: null,
  note: "総合スコアは、判定できた項目だけで出した点です。下の聞き取り・競合・AIの確認で項目を足すと変わります。" };
const PEND_DETAIL = { short: "確認中", label: "担当が確認", how: "担当が確認します",
  note: "総合スコアは、判定できた項目だけで出した点です。担当が確認中の項目は、確認のあとで点数に加えます。" };

const badge = (j) => h("span", { class: `sh-j sh-j-${j}` }, JL[j] || j);

function rankScale(rank) {
  return h("ol", { class: "sh-scale", "aria-label": "判定ランク" },
    RANKS.map((r) => h("li", { class: r.r === rank ? "is-on" : "", "aria-current": r.r === rank ? "true" : null }, h("b", {}, r.r), h("small", {}, r.label))));
}

function fieldBars(s, target, P = PEND) {
  return h("div", { class: "sh-bars" }, s.fields.map((f) => {
    const sc = f.score;
    const tgt = target && target[f.key];
    return h("div", { class: "sh-bar" },
      h("span", { class: "sh-bar-name" }, `${f.no}. ${f.name}`),
      h("span", { class: "sh-bar-track", role: "img", "aria-label": sc === null ? `${f.name}: ${f.na ? "対象外" : P.label}` : `${f.name}: ${sc}点` },
        sc === null ? null : h("span", { class: `sh-bar-fill ${sc < 35 ? "is-d" : sc < 70 ? "is-w" : "is-g"}`, style: `width:${sc}%` }),
        tgt ? h("span", { class: "sh-bar-target", style: `left:${tgt}%`, title: `改善後の目標 ${tgt}点` }) : null),
      h("span", { class: "sh-bar-num" }, sc === null ? (f.na ? "対象外" : P.short) : `${sc}`));
  }));
}

function summary(s, opts) {
  const c = s.count;
  const P = opts.detail ? PEND_DETAIL : PEND;
  return h("section", { class: "sh-sum", "aria-label": "診断結果のまとめ" },
    h("div", { class: "sh-total" },
      h("p", { class: "sh-k" }, "総合スコア"),
      h("p", { class: "sh-rank" }, h("b", {}, s.rank), h("span", {}, s.rankLabel)),
      h("p", { class: "sh-score" }, h("b", {}, s.total), " / 100"),
      rankScale(s.rank),
      h("ul", { class: "sh-count" },
        h("li", { class: "is-d" }, h("b", {}, c.danger), "危険"), h("li", { class: "is-w" }, h("b", {}, c.warn), "注意"),
        h("li", { class: "is-g" }, h("b", {}, c.good), "良好"), opts.sample ? null : h("li", { class: "is-p" }, h("b", {}, c.pending), P.label)),
      !opts.sample && c.pending ? h("p", { class: "sh-note" }, P.note) : null),
    h("div", { class: "sh-fields" }, h("p", { class: "sh-k" }, "分野別スコア"), fieldBars(s, opts.target, P),
      opts.target ? h("p", { class: "sh-legend" }, h("span", { class: "sh-legend-now" }), "現状　", h("span", { class: "sh-legend-target" }), "改善後の目標") : null),
    s.key.length ? h("div", { class: "sh-key" }, h("p", { class: "sh-k" }, "特に重要な3つのポイント"),
      h("ol", {}, s.key.map((k) => h("li", {}, badge(k.j), h("b", {}, k.name), h("span", {}, plain(k.v)), h("small", {}, plain(k.d)))))) : null);
}

function fieldSection(f, s, opts) {
  const its = ITEMS.filter((i) => i.f === f.key);
  const fs = s.fields.find((x) => x.key === f.key);
  const bad = its.filter((i) => ["danger", "warn"].includes(s.items[i.id].j));
  const extra = opts.extra && opts.extra[f.key];
  return h("section", { class: "sh-field", id: `sh-${f.key}`, "aria-labelledby": `sh-${f.key}-h` },
    h("header", {},
      h("p", { class: "sh-no" }, String(f.no + (opts.sample ? 2 : 0)).padStart(2, "0")),
      h("h3", { id: `sh-${f.key}-h` }, `${f.name}の診断結果`),
      h("p", { class: "sh-fscore" }, "分野スコア ", h("b", {}, fs.score === null ? (fs.na ? "対象外" : "—") : fs.score), fs.score === null ? "" : " / 100")),
    extra && extra.lead ? h("p", { class: "sh-lead" }, extra.lead) : null,
    h("div", { class: "sh-tablewrap" }, h("table", { class: "sh-table" },
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "診断項目"), h("th", { scope: "col" }, "結果"), h("th", { scope: "col" }, "判定"), h("th", { scope: "col" }, "解説"))),
      h("tbody", {}, its.map((i) => {
        const r = s.items[i.id];
        const how = (opts.detail && PEND_DETAIL.how) || HOW[i.how] || HOW.deep;
        return h("tr", { class: `is-${r.j}` },
          h("th", { scope: "row" }, i.name),
          h("td", { "data-label": "結果" }, plain(r.v) || (r.j === "pending" ? "未計測" : "")),
          h("td", { "data-label": "判定" }, badge(r.j)),
          h("td", { "data-label": "解説" }, plain(r.d) || (r.j === "pending" ? how : "")));
      })))),
    extra && extra.panel ? extra.panel : null,
    h("div", { class: "sh-plain" }, h("p", { class: "sh-k" }, "わかりやすく言うと"), h("p", {}, f.plain)),
    bad.length ? h("div", { class: "sh-fix" }, h("p", { class: "sh-k" }, "おすすめの対策"), h("ul", {}, bad.sort((a, b) => b.w - a.w).slice(0, 4).map((i) => h("li", {}, i.fix)))) : null,
    extra && extra.note ? h("p", { class: "sh-note" }, extra.note) : null);
}

export function renderReport(root, data, opts = {}) {
  const base = score(data.results);
  // 見本は資料と同じ数字を出す（分野の点・件数・3つのポイントを固定で持つ）
  const fx = data.summary;
  const s = fx ? { ...base, total: fx.total, rank: fx.rank, rankLabel: fx.rankLabel, count: fx.count, key: fx.key,
    fields: base.fields.map((f) => ({ ...f, score: fx.fields[f.key] ?? null, na: false })) } : base;
  const wrap = h("div", { class: "sh-report" },
    h("div", { class: "sh-head" },
      opts.sample ? h("p", { class: "sh-tag" }, "SAMPLE") : null,
      h("p", { class: "sh-k" }, opts.sample ? "WEBSITE TOTAL HEALTH CHECK REPORT" : "診断の結果"),
      h("h2", {}, opts.title || "Webサイト総合健康診断レポート"),
      h("dl", { class: "sh-meta" },
        h("div", {}, h("dt", {}, "対象"), h("dd", {}, plain(data.url))),
        h("div", {}, h("dt", {}, "診断日"), h("dd", {}, data.date || new Date().toLocaleDateString("ja-JP"))),
        h("div", {}, h("dt", {}, "範囲"), h("dd", {}, opts.sample ? "全11分野・67項目" : `全11分野・67項目のうち ${67 - s.count.pending}項目を測定`)),
        opts.provider ? h("div", {}, h("dt", {}, "診断"), h("dd", {}, opts.provider)) : null)),
    summary(s, opts),
    opts.before || null,
    h("div", { class: "sh-fieldlist" }, FIELDS.map((f) => fieldSection(f, s, opts))),
    opts.after || null);
  root.replaceChildren(wrap);
  return s;
}

/* ---------- 診断の画面（tool） ---------- */

// data-api が空なら同じサイトの /api（AI集客ラボ）。属性が無ければ AI集客ラボの API を呼ぶ（別のサイト）
const apiOf = (root) => (root.dataset.api ?? "https://ai.7senses.co.jp").replace(/\/$/, "");

async function call(api, path, body) {
  const r = await fetch(api + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.error) throw new Error(j.error || `通信に失敗しました（${r.status}）`);
  return j;
}

function applyForm(root, state) {
  const api = apiOf(root);
  const msg = h("p", { class: "sh-msg", role: "status", "aria-live": "polite" });
  const field = (label, input, note) => h("label", { class: "sh-in" }, h("span", {}, label), input, note ? h("small", {}, note) : null);
  const form = h("form", { class: "sh-apply", novalidate: true },
    h("h3", {}, "詳しい版のレポートを無料で申し込む"),
    h("p", {}, "この画面の結果（聞き取り・競合・AIの確認を含む）に、担当の確認（実際の画面での操作・複数のページ・検索順位など）を加え、見本と同じ形のレポートにまとめてお送りします。"),
    h("fieldset", {}, h("legend", {}, "連絡先"),
      field("会社名（必須）", h("input", { name: "company", required: true, maxlength: "80", autocomplete: "organization" })),
      field("お名前（必須）", h("input", { name: "name", required: true, maxlength: "50", autocomplete: "name" })),
      field("メールアドレス（必須）", h("input", { name: "email", type: "email", required: true, maxlength: "80", autocomplete: "email" })),
      field("電話番号", h("input", { name: "tel", type: "tel", maxlength: "20", autocomplete: "tel" }), "任意")),
    h("fieldset", {}, h("legend", {}, "オプション診断（任意・無料）"),
      h("div", { class: "sh-optlist" }, OPTIONS.map((o) => h("label", {}, h("input", { type: "checkbox", name: "options", value: o.id }),
        h("b", {}, o.name), h("small", {}, o.what + (o.auto ? "（自動で確認）" : "（担当が確認）")))))),
    h("p", {}, h("small", {}, "競合を入れていなければ、同じ地域・業種からこちらで選んで比べます。")),
    h("input", { name: "website", tabindex: "-1", autocomplete: "off", class: "sh-hp", "aria-hidden": "true" }),
    h("p", { class: "sh-consent" }, "送信すると、", h("a", { href: root.dataset.privacy || "/privacy/", target: "_blank", rel: "noopener" }, "個人情報の取り扱い"),
      "に同意したものとします。", root.dataset.provider ? `申込みは${root.dataset.provider}が受け付けます。` : "", "診断だけでも大丈夫です。無理な営業はしません。"),
    h("button", { type: "submit", class: "sh-btn" }, "詳しい版を無料で申し込む"),
    msg);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    if (!fd.get("company") || !fd.get("name") || !fd.get("email")) { msg.textContent = "会社名・お名前・メールアドレスをご入力ください。"; return; }
    const btn = form.querySelector("button");
    btn.disabled = true;
    msg.textContent = "送信しています…";
    try {
      await call(api, "/api/health-apply", {
        quick: state.quickToken, speed: state.speedToken || "", company: fd.get("company"), name: fd.get("name"), email: fd.get("email"),
        tel: fd.get("tel") || "", answers: state.answers, competitors: state.compUrls, compTokens: state.comps.map((c) => c.token),
        ai: state.ai ? state.ai.token : "", options: fd.getAll("options"), website: fd.get("website") || "",
      });
      form.replaceChildren(h("h3", {}, "お申込みを受け付けました"),
        h("p", {}, "ご入力のメールアドレスに受付のメールをお送りしました。担当が確認を加えたうえで、詳しい版のレポートをお送りします。"));
      // 受付に届いたときだけ1回数える（ほかのツールと同じ lead_capture・経路つき。form_submit は出さない）
      const p = { lead_route: "site_health", form_type: "Webサイト健康診断（詳しい版）" };
      if (window.trackLead) window.trackLead("lead_capture", p);
      else if (window.gtag) window.gtag("event", "lead_capture", p);
    } catch (err) {
      msg.textContent = err.message;
      btn.disabled = false;
    }
  });
  return form;
}

/** 聞き取り。答えるたびにその場で判定に入れる（when の質問は、その答えのときだけ出す） */
function askForm(state, redraw) {
  const qs = ASK.map((q) => {
    const box = h("div", { class: "sh-q", role: "radiogroup", "aria-label": q.q }, h("p", {}, q.q),
      h("div", { class: "sh-opts" }, q.a.map((a) => h("label", {}, h("input", { type: "radio", name: q.id, value: a }), a))));
    return { q, box };
  });
  const show = () => { for (const { q, box } of qs) box.hidden = Boolean(q.when) && state.answers[q.when[0]] !== q.when[1]; };
  const form = h("form", { class: "sh-apply sh-more", id: "sh-more-ask" },
    h("h3", {}, "聞き取り（外から測れない項目）"),
    h("p", {}, "わかる範囲で選ぶと、その場で判定に入ります。バックアップ・ログインの守り・自動返信・決済の守りなど、外から測ると攻撃に近くなる項目です。"),
    h("fieldset", {}, h("legend", {}, "運用と守り"), qs.map((x) => x.box)));
  form.addEventListener("change", (e) => {
    if (e.target.type !== "radio") return;
    state.answers[e.target.name] = e.target.value;
    show();
    redraw();
  });
  form.addEventListener("submit", (e) => e.preventDefault());
  show();
  return form;
}

/** 競合と比べる（3社まで）。1社ずつ同じ物差しで測る（1社に20〜40秒） */
function compForm(root, state, redraw) {
  const api = apiOf(root);
  const msg = h("p", { class: "sh-msg", role: "status", "aria-live": "polite" });
  const inputs = [1, 2, 3].map((n) => h("input", { name: `comp${n}`, type: "url", inputmode: "url", placeholder: "https://", "aria-label": `競合のURL ${n}` }));
  const btn = h("button", { type: "submit", class: "sh-btn" }, "競合と比べる");
  const form = h("form", { class: "sh-apply sh-more", id: "sh-more-comp", novalidate: true },
    h("h3", {}, "競合と比べる（3社まで）"),
    h("p", {}, "同じ地域・業種の競合のURLを入れると、総合スコア・スマホ表示の速さ・更新の新しさを同じ物差しで比べます（1社に20〜40秒）。"),
    h("div", { class: "sh-row" }, inputs), btn, msg);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const urls = inputs.map((i) => i.value.trim()).filter(Boolean).slice(0, 3);
    if (!urls.length) { msg.textContent = "競合のURLを1つ以上入れてください。"; return; }
    btn.disabled = true;
    msg.textContent = `${urls.length}社を測っています（20〜40秒）…`;
    state.compUrls = urls;
    const got = await Promise.all(urls.map((u) => call(api, "/api/health", { url: u, part: "comp" }).catch((err) => ({ error: err.message }))));
    state.comps = got.filter((g) => !g.error).map((g, i) => ({ label: `競合${"ABC"[i]}`, total: g.total, lcp: g.lcp, updated: g.updated, token: g.token }));
    const fails = got.filter((g) => g.error);
    msg.textContent = state.comps.length ? `${state.comps.length}社と比べました。${fails.length ? `${fails.length}社は測れませんでした（${fails[0].error}）` : ""}`
      : `測れませんでした（${fails[0].error}）`;
    btn.disabled = false;
    redraw();
  });
  return form;
}

/** AIの回答で確かめる（地域と業種で1問だけ。有料のため月の上限の内で受け付ける） */
function aiForm(root, state, redraw) {
  const api = apiOf(root);
  const msg = h("p", { class: "sh-msg", role: "status", "aria-live": "polite" });
  const area = h("input", { name: "area", maxlength: "20", placeholder: "例: 大阪市天王寺区", autocomplete: "address-level2" });
  const ind = h("input", { name: "industry", maxlength: "20", placeholder: "例: 歯科医院" });
  const btn = h("button", { type: "submit", class: "sh-btn" }, "AIの回答で確かめる");
  const field = (label, input) => h("label", { class: "sh-in" }, h("span", {}, label), input);
  const form = h("form", { class: "sh-apply sh-more", id: "sh-more-ai", novalidate: true },
    h("h3", {}, "AIの回答で確かめる（1問）"),
    h("p", {}, "「地域 業種 おすすめ」をAI（Google 検索つきの Gemini）に聞き、このサイトが出典か回答に挙がるかを見ます（10〜20秒）。"),
    h("div", { class: "sh-row" }, field("地域", area), field("業種", ind)), btn, msg);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!area.value.trim() || !ind.value.trim()) { msg.textContent = "地域と業種を入れてください。"; return; }
    btn.disabled = true;
    msg.textContent = "AIに聞いています（10〜20秒）…";
    try {
      const r = await call(api, "/api/health", { url: state.url, part: "ai", area: area.value.trim(), industry: ind.value.trim() });
      state.ai = { results: r.results, token: r.token };
      msg.textContent = `確かめました: ${plain(r.results.cai.v)}`;
      redraw();
    } catch (err) {
      msg.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });
  return form;
}

/** 測った項目に、聞き取り・競合・AIの1問を足した結果（申込みの採点と同じ順） */
function allResults(state) {
  const measured = { ...state.quick, ...(state.speed || {}) };
  const me = { total: score(measured).total, lcp: state.lcp, updated: state.updated };
  return { ...applyAnswers(measured, state.answers), ...compResults(me, state.comps), ...(state.ai ? state.ai.results : {}) };
}

function tool(root) {
  const api = apiOf(root);
  const state = {};
  const out = h("div", { class: "sh-out", "aria-live": "polite" });
  const status = h("p", { class: "sh-status", role: "status" });
  const input = h("input", { name: "url", type: "url", inputmode: "url", required: true, placeholder: "https://www.example.co.jp/", "aria-label": "診断するサイトのURL", autocomplete: "url" });
  const btn = h("button", { type: "submit", class: "sh-btn" }, "無料で診断する");
  const form = h("form", { class: "sh-start", role: "search" }, input, btn);
  root.replaceChildren(form, h("p", { class: "sh-hint" }, "URLを入れるだけ・登録不要。その場で全11分野・67項目のうち約50項目を判定し、聞き取り・競合・AIの確認を足すと66項目まで判定します（表示速度は続けて20〜40秒）。",
    root.dataset.sample ? [" ", h("a", { href: root.dataset.sample }, "レポートの見本を見る")] : null), status, out);

  const report = h("div", {});
  const redraw = () => renderReport(report, { url: state.url, results: allResults(state) }, { provider: root.dataset.provider });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const url = input.value.trim();
    if (!url) return;
    btn.disabled = true;
    out.replaceChildren();
    status.textContent = "診断しています（10秒ほど）…";
    Object.assign(state, { url: "", quick: null, speed: null, lcp: null, updated: "", quickToken: "", speedToken: "", answers: {}, comps: [], compUrls: [], ai: null });
    try {
      const q = await call(api, "/api/health", { url });
      Object.assign(state, { url: plain(q.url), quick: q.results, quickToken: q.token, updated: q.updated || "" });
      redraw();
      out.replaceChildren(report, askForm(state, redraw), compForm(root, state, redraw), aiForm(root, state, redraw), applyForm(root, state));
      status.textContent = "表示速度を計測しています（20〜40秒）…";
      if (window.gtag) window.gtag("event", "tool_use", { tool: "site_health" });
      try {
        const sp = await call(api, "/api/health", { url: state.url, part: "speed" });
        Object.assign(state, { speed: sp.results, speedToken: sp.token, lcp: sp.lcp ?? null });
        const s = redraw();
        status.textContent = `診断が終わりました。総合 ${s.total}点（${s.rank}判定）です。下の聞き取り・競合・AIの確認で項目を足せます。`;
      } catch (err) {
        status.textContent = err.message + "（ほかの項目の結果は下のとおりです）";
      }
    } catch (err) {
      status.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });
}

/* ---------- 見本（sample） ---------- */

function sampleExtras(root) {
  const x = SAMPLE.sections;
  const tbl = (head, rows) => h("div", { class: "sh-tablewrap" }, h("table", { class: "sh-table" },
    h("thead", {}, h("tr", {}, head.map((c) => h("th", { scope: "col" }, c)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => (i ? h("td", { "data-label": head[i] }, c) : h("th", { scope: "row" }, c))))))));
  const sec = (no, title, ...kids) => h("section", { class: "sh-field sh-extra" }, h("header", {}, h("p", { class: "sh-no" }, no), h("h3", {}, title)), ...kids);
  const method = sec("02", "診断の方法と評価基準", h("p", { class: "sh-lead" }, x.method.lead),
    h("ol", { class: "sh-steps" }, x.method.steps.map(([t, d]) => h("li", {}, h("b", {}, t), h("span", {}, d)))),
    tbl(["分野", "主な診断内容", "項目数"], FIELDS.map((f) => [f.name, x.method.scope[f.key], `${ITEMS.filter((i) => i.f === f.key).length}項目`])),
    h("p", {}, x.method.scoring),
    tbl(["ランク", "スコア", "状態"], RANKS.map((r, i) => [r.r, i ? `${r.min}〜${RANKS[i - 1].min - 1}` : `${r.min}〜100`, r.label])));
  const options = sec("14", "オプション診断（ご希望の方に無料）", h("p", { class: "sh-lead" }, x.options.lead),
    h("div", { class: "sh-cards" }, OPTIONS.map((o, i) => h("div", { class: "sh-card" }, h("p", { class: "sh-no" }, String(i + 1).padStart(2, "0")), h("h4", {}, o.name),
      h("p", {}, o.what), h("p", {}, h("small", {}, "放置すると"), x.options.risk[o.id]), h("p", {}, h("small", {}, "サンプル結果"), h("b", {}, x.options.result[o.id]))))));
  const risk = sec("15", "このまま放置した場合のリスク評価", h("p", { class: "sh-lead" }, x.risk.lead),
    tbl(["", "想定されるリスク", "具体的な影響", "スコア"], x.risk.rows), h("p", { class: "sh-note" }, x.risk.note));
  const plan = sec("16", "優先順位つきの改善プラン", h("p", { class: "sh-lead" }, x.plan.lead), tbl(["優先度", "対策", "内容", "対応するリスク"], x.plan.rows));
  const road = sec("17", "改善ロードマップと目標", h("p", { class: "sh-lead" }, x.road.lead),
    h("ol", { class: "sh-steps" }, x.road.steps.map(([t, d]) => h("li", {}, h("b", {}, t), h("span", {}, d)))),
    tbl(["指標", "現状", "目標"], x.road.kpi), h("p", { class: "sh-note" }, x.road.note));
  const glossary = sec("18", "用語集", h("dl", { class: "sh-gloss" }, x.glossary.map(([t, d]) => h("div", {}, h("dt", {}, t), h("dd", {}, d)))));
  const cta = h("section", { class: "sh-cta" }, h("p", { class: "sh-k" }, "FREE CHECK"), h("h3", {}, "このレポートを、貴社サイトで無料作成します"),
    h("p", {}, "全11分野・オプション7種をすべて無料で診断します。WordPress・PHP・静的なHTMLなど、どんな作りのサイトでも対応します。診断だけでも大丈夫です。無理な営業はしません。"),
    root.dataset.tool ? h("a", { class: "sh-btn", href: root.dataset.tool }, "無料で診断する（URLを入れるだけ）") : null,
    root.dataset.pdf ? h("a", { class: "sh-link", href: root.dataset.pdf, download: "" }, "見本のPDFをダウンロード") : null,
    root.dataset.provider ? h("p", { class: "sh-note" }, `診断とレポートの作成: ${root.dataset.provider}`) : null);
  return { method, after: h("div", {}, options, risk, plan, road, glossary, cta) };
}

function sample(root) {
  const ex = sampleExtras(root);
  renderReport(root, SAMPLE.data, { sample: true, provider: root.dataset.provider, target: SAMPLE.target, extra: SAMPLE.extra(h), before: ex.method, after: ex.after });
  root.prepend(h("p", { class: "sh-disclaimer" }, "※ 本レポートは見本です。会社名・URL・数値はすべて架空です。"));
}

for (const root of document.querySelectorAll(".sh[data-sh-mode]")) {
  if (root.dataset.shMode === "sample") sample(root);
  else tool(root);
}
