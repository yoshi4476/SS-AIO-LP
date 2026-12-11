## 7. KPIレポート定義

### 取得データ

| データソース | 取得項目 |
|:--|:--|
| サイトリポジトリ（sitemap.xml / articles/） | 公開記事数、下書き数、カテゴリ別記事数 |
| GA4 Data API | PV、エンゲージメント時間、直帰率、ページ/セッション |
| GA4（AI参照元） | ChatGPT/Perplexity/Gemini/Copilot/Claude経由セッション数 |
| GSC Data API | 表示回数、クリック数、CTR、平均順位 |
| GSC 生成AI（API・`scripts/ai_traffic.py`） | AI Overview/AIモードの表示・クリック・検索に占める割合、ページ別 |
| Ahrefs API | DR、被リンク数、オーガニックKW数、推定トラフィック |
| サイトマップ | 登録URL数、最終更新日 |
| Workers Analytics Engine（Pages の入口の記録） | AI のクローラーの訪問（ボット・サイト・パス・状態・回数）。自社3サイトだけ |

### AI のクローラーの訪問（2026-12-05）

robots.txt の許可（`ai_crawler_check`）だけでは「実際に来たか」が分からない。7senses.co.jp の DNS は GMO で Cloudflare に
ゾーンが無く、ゾーンのログ・AI Crawl Control・Logpush は使えないので、Pages の入口で数える。

| 部品 | 役目 |
|:--|:--|
| `data/ai_bots.json` | AI のクローラーの一覧（唯一の置き場）。`kind`（search・user・training・engine・token）・UA に探す語（`match`）・robots.txt に明示するか（`robots`）・必ず許可するか（`require`）。`site_files.AI_AGENTS`・`ai_crawler_check`・`aio_check`・middleware がここを読む |
| `functions/_middleware.js` | UA が一覧に当たった要求だけ、binding `AI_CRAWLS` に1行（ボット・ホスト・パス・状態・Cloudflare の確かめた区分）。IP とクエリは残さない。binding が無い・書けないときも応答は `next()` のまま |
| `site/_routes.json` | 写真・CSS・JS・動画を Functions から外す（ページ・robots.txt・llms.txt・sitemap は数える） |
| `site_files.ensure_crawl_log` | コーポレート・補助金の配信のたびに、同じ middleware（`functions/_middleware.js`＋`functions/_ai_bots.json`）・`_routes.json`・wrangler 設定の binding を置く。`sites/<id>.json` の `ai_crawl_log: true` の自社だけ（お客様の社には置かない） |
| `scripts/ai_crawl_log.py` | daily-kpi の `ai-crawls` ジョブ。Analytics Engine の SQL API で前日（JST）と抜けた日（7日前まで）を `data/ai_crawls.jsonl` に積む（検索エンジンはページごとにせずサイトごとの合計）。印 `AI_CRAWL_OK=yes/no/unset`、集計が動かなかったときだけ終了コード1 |
| 週次レポート | ボット別・サイト別の回数と「30日間で検索用（`kind: search`）の AI のクローラーが1回も来ていない記事の数」（記事は本番の sitemap の末端のページ） |

運用者がする操作（1回）:
1. Cloudflare で API トークンを作る（権限 **Account → Account Analytics → Read**）→ GitHub の Secret `CLOUDFLARE_ANALYTICS_TOKEN`
   （無ければ `CLOUDFLARE_API_TOKEN` を試すが、Pages の編集だけの鍵では読めない）
2. binding を作る。AI集客ラボ（`ss-aio-lp`）・補助金（`seven-hpunyou`）は wrangler の設定が無いので Pages の設定で足す。
   **日次KPI の ai-crawls ジョブが毎日 `--bind --apply` を流す**（あれば何もしない。Secret `CLOUDFLARE_API_TOKEN` の Pages: Edit を使う）ので、操作は要らない。
   手元で確かめるなら `python scripts/ai_crawl_log.py --bind`（読むだけ）→ `--bind --apply`（足す。前後で環境変数が消えていないかも見る）。
   管理画面なら Workers & Pages → 該当の project → 設定 → バインディング → Analytics Engine → 変数名 `AI_CRAWLS`・データセット `ai_crawls`（本番）。
   コーポレート（`ss-corporate`）は `wrangler.jsonc` が binding の正本なので、配信のたびに `site_files` が足す（管理画面では足さない）
3. binding は次の配信から効く。記録が1件も無いうちは `ai_crawl_log.py` が「binding が無い見込み」と知らせる

UA は名乗りなので、なりすましも数に入る（Cloudflare が確かめたボットの区分を blob5 に残している）。

### 成功パターン（kpi_feedback.md「成功パターン」に追記）

- 公開7日以内にGSC表示回数が発生した記事 → 構造・KW特性を記録
- 品質スコア117点以上の記事 → 特徴（文字数・一次情報数・Schema種類）を記録
- クラスター完成後に全体順位上昇 → クラスター効果を記録
- 【AIO】AI Overview/AIモードでインプレッション発生 → 冒頭回答・H2結論・FAQ・テーブル構造を記録し以降踏襲
- 【AIO】AI参照元セッション発生 → プラットフォームと引用された独自ファクトを記録

### 失敗パターン（kpi_feedback.md「失敗パターン」に追記）

- Vol=200以下のKWで作成 → 月間推定セッション上限が低い
- インデックス未登録 → サイトマップ・Schema・内部リンクの問題特定
- カニバリ発生KW → 対処法（統合 or 差別化）を記録
- 【AIO】順位10位以内なのにAI Overview引用なし → 冒頭回答・抽出構造・鮮度不足を特定しリライト候補に
- 【AIO】AI Overview表示クエリでCTR大幅低下 → 引用獲得+CV導線強化リライトを優先

### kpi_feedback.md 生成フォーマット

```markdown
# KPIフィードバック（自動更新: YYYY-MM-DD）

## サイト概況
| 指標 | 値 | 前日比 | 備考 |
|:----|:--|:------|:----|
| 累計公開記事数 | N本 | +N | |
| ドメインレーティング | N | +N | |
| オーガニックKW数 | N | +N | |
| 推定オーガニックトラフィック | N | +N | |
| Google生成AIの表示 | N | +N | GSC生成AI（API） |
| Google生成AIのクリック | N | +N | GSC生成AI（API） |
| AIの答えに出たページ数 | N本 | +N | GSC生成AI（API） |
| AI参照セッション | N | +N | GA4 |

## 今日の主な動き
## 成功パターン（これを踏襲せよ）
## 失敗パターン（これを避けよ）
## リライト優先度リスト
| 記事 | 順位 | AI引用 | 改善ポイント | 期待効果 |
```

### 翌朝パイプラインへの反映

Morning/Afternoon Pipeline 冒頭で kpi_feedback.md を読み込み:
1. 成功パターンの構造を新規記事に踏襲（AI引用獲得構造を最優先）
2. 失敗パターン該当要素を回避
3. リライト優先リストがあれば新規記事より優先してリライト実行

---

