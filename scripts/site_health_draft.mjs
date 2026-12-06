// Webサイト健康診断の詳しい版のレポートを、公開の画面と同じ部品（site/js/site-health.js）で描く。
// site_health_report.py が一時の場所に site-health.js・health-core.js・health-sample.js と一緒に置き、
// ブラウザで開いて描けた画面を HTML と PDF に保存する。ここはブラウザで動く（公開のサイトには置かない）。
// 入力は window.__DRAFT = { url, date, provider, results, comps:[{label, total, rank, lcp, updated}], options:[{name, lines}], answers:[...] }
import { renderReport } from "./site-health.js";
import { ITEMS, FIELDS, score } from "./health-core.js";

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined && v !== false) el.setAttribute(k, v);
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return el;
}
const sec = (no, title, ...body) => h("section", { class: "sh-field sh-extra" },
  h("header", {}, h("p", { class: "sh-no" }, no), h("h3", {}, title)), ...body);
const table = (head, rows) => h("div", { class: "sh-tablewrap" }, h("table", { class: "sh-table" },
  h("thead", {}, h("tr", {}, head.map((c) => h("th", { scope: "col" }, c)))),
  h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => (i ? h("td", { "data-label": head[i] }, c) : h("th", { scope: "row" }, c))))))));

const D = window.__DRAFT;
const secs = (v) => (v === null || v === undefined || v === "" ? "未計測" : typeof v === "number" ? `${v}秒` : String(v));
const root = document.getElementById("report");
const s = score(D.results);

// 改善プラン: 危険は2週間以内、注意は1か月以内。重い順（重要度）に、決まった直し方を並べる
const fieldName = Object.fromEntries(FIELDS.map((f) => [f.key, f.name]));
const bad = (j) => ITEMS.filter((i) => s.items[i.id].j === j).sort((a, b) => b.w - a.w);
const planRows = [...bad("danger").map((i) => ["最優先（2週間以内）", fieldName[i.f], i.name, i.fix]),
  ...bad("warn").map((i) => ["次に（1か月以内）", fieldName[i.f], i.name, i.fix])];
const plan = sec("12", "改善プラン",
  h("p", { class: "sh-lead" }, `危険 ${s.count.danger}項目・注意 ${s.count.warn}項目を、急ぐ順に並べました。危険の項目は、放置すると改ざん・情報の流出・メールの不達につながるおそれがあります。`),
  planRows.length ? table(["時期", "分野", "項目", "対策"], planRows) : h("p", {}, "急いで直す項目はありませんでした。"));

const comp = D.comps && D.comps.length ? sec("13", "競合との比較",
  h("p", { class: "sh-lead" }, "同じ方法（外から確かめられる項目）で競合のサイトも診断し、並べました。AIの回答での言及と検索順位は、担当が別に確かめた結果を加えます。"),
  table(["比べるもの", "貴社", ...D.comps.map((c) => c.label)],
    [["総合スコア（外から測れた項目）", `${s.total}`, ...D.comps.map((c) => c.total === null ? "取得できず" : `${c.total}`)],
      ["判定", s.rank, ...D.comps.map((c) => c.rank || "—")],
      ["スマホ表示（LCP）", secs(D.selfLcp), ...D.comps.map((c) => secs(c.lcp))],
      ["サイトマップの最終更新", D.selfUpdated || "不明", ...D.comps.map((c) => c.updated || "不明")]])) : null;

const opts = D.options && D.options.length ? sec("14", "オプション診断",
  ...D.options.map((o) => h("div", { class: "sh-plain" }, h("p", { class: "sh-k" }, o.name), h("ul", {}, o.lines.map((l) => h("li", {}, l)))))) : null;

const next = sec("15", "次のステップ",
  h("ul", {}, [
    "このレポートの内容を、オンラインで30分ほどご説明します（ご質問もその場でお受けします）。",
    "危険の項目から、社内で直せるもの・制作会社に頼むもの・当方でお手伝いできるものを分けます。",
    "直したあとは、同じ診断でもう一度測り、点数の変化をお知らせします。",
  ].map((t) => h("li", {}, t))),
  h("p", { class: "sh-note" }, "※ 外から見えた情報と聞き取りでの判定です。実際の設定と違う場合があります。法令に関わる判定は目安で、法的な判断は専門家にご確認ください。"));

renderReport(root, { url: D.url, date: D.date, results: D.results }, {
  provider: D.provider, title: "Webサイト総合健康診断レポート", detail: true,
  after: h("div", {}, plan, comp, opts, next),
});
document.body.dataset.ready = "1";
